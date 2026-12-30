"""Link decisions and votes to agenda items (stage C, after parsing).

The protocol's § numbers run through the whole year while agenda numbers
restart at every meeting, so the numbers say nothing about which item a
decision belongs to. Titles do: they are compared within one meeting, strictest
rule first. A decision without a clear counterpart stays unlinked, as do the
formalities (election of adjusters, approval of the agenda) that the published
agenda does not list.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from .db import transaction
from .dnrs import clean_title

log = logging.getLogger(__name__)

# "… från Jonas Segersam (KD)": the mover is printed in one source, not always
# in the other. Starts at the last "från" so titles containing the word survive.
_MOVER_RE = re.compile(r"\s+från\s+(?:(?!\sfrån\s).)*\([a-zåäö]{1,3}\).*$")
# "Inlämnade frågor till kommunfullmäktige 3–4 november 2025": the date is the
# meeting's own, and protocols sometimes carry over the previous meeting's.
_MEETING_SUFFIX_RE = re.compile(r"\s+(?:till|vid)\s+kommunfullmäktige\b.*$")
_ADOPTION_RE = re.compile(r"^antagande av\s+|,?\s+antagande$")

# Elections are decided one by one but published as a single agenda item.
_ELECTION_GROUPS = (
    (re.compile(r"^(?:avsägelser|fyllnadsval|val av (?!justerare))"), re.compile(r"^valärenden$")),
    (re.compile(r"^val till\b"), re.compile(r"^val till nya bolag$")),
)

MIN_PREFIX_CHARS = 20
MIN_SIMILARITY = 0.9
MIN_MARGIN = 0.05


@dataclass(frozen=True)
class _Title:
    pk: int
    text: str  # lowercase, without agenda number
    key: str  # only the characters that identify the subject
    numbers: frozenset[str]


def _title(pk: int, raw: str) -> _Title:
    text = re.sub(r"\s+", " ", clean_title(raw)).lower().strip(" .")
    subject = _MOVER_RE.sub("", text)
    subject = _MEETING_SUFFIX_RE.sub("", subject)
    subject = _ADOPTION_RE.sub("", subject)
    return _Title(pk, text, re.sub(r"[\W_]+", "", subject), frozenset(re.findall(r"\d+", subject)))


def _only(matches: list[_Title]) -> _Title | None:
    return matches[0] if len(matches) == 1 else None


def _by_election(decision: _Title, items: list[_Title]) -> _Title | None:
    for decision_re, item_re in _ELECTION_GROUPS:
        if decision_re.search(decision.text):
            return _only([item for item in items if item_re.search(item.text)])
    return None


def _by_prefix(decision: _Title, items: list[_Title]) -> _Title | None:
    return _only(
        [
            item
            for item in items
            if min(len(item.key), len(decision.key)) >= MIN_PREFIX_CHARS
            and (item.key.startswith(decision.key) or decision.key.startswith(item.key))
        ]
    )


def _by_similarity(decision: _Title, items: list[_Title]) -> _Title | None:
    scored = sorted(
        ((SequenceMatcher(None, decision.key, item.key, autojunk=False).ratio(), item) for item in items),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if not scored or scored[0][0] < MIN_SIMILARITY:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MIN_MARGIN:
        return None
    best = scored[0][1]
    # Property and year numbers distinguish otherwise identical titles.
    if not (best.numbers <= decision.numbers or decision.numbers <= best.numbers):
        return None
    return best


def match_titles(decisions: list[tuple[int, str]], items: list[tuple[int, str]]) -> dict[int, int]:
    """Decision pk -> agenda item pk, from (pk, title) pairs of one meeting."""
    item_titles = [_title(pk, raw) for pk, raw in items]
    links: dict[int, int] = {}
    remaining: list[_Title] = []
    for decision in (_title(pk, raw) for pk, raw in decisions):
        match = _by_election(decision, item_titles) or _only(
            [item for item in item_titles if item.key and item.key == decision.key]
        )
        if match:
            links[decision.pk] = match.pk
        else:
            remaining.append(decision)

    # Looser rules only choose among items no decision has claimed yet, and an
    # item wanted by two decisions goes to neither.
    for rule in (_by_prefix, _by_similarity):
        free = [item for item in item_titles if item.pk not in links.values()]
        claims: dict[int, list[_Title]] = defaultdict(list)
        for decision in remaining:
            if match := rule(decision, free):
                claims[match.pk].append(decision)
        for item_pk, claimants in claims.items():
            if len(claimants) == 1:
                links[claimants[0].pk] = item_pk
        remaining = [decision for decision in remaining if decision.pk not in links]
    return links


def link_agenda_items(db: sqlite3.Connection) -> dict:
    """(Re)link every decision and vote. Only changed rows are written."""
    meetings_by_document: dict[int, set[int]] = defaultdict(set)
    items_by_document: dict[int, set[int | None]] = defaultdict(set)
    for row in db.execute("SELECT document_id, meeting_id, agenda_item_id FROM core_documentassociation"):
        meetings_by_document[row["document_id"]].add(row["meeting_id"])
        items_by_document[row["document_id"]].add(row["agenda_item_id"])
    items_by_meeting: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for row in db.execute("SELECT id, meeting_id, title FROM core_agendaitem ORDER BY agenda_number, id"):
        items_by_meeting[row["meeting_id"]].append((row["id"], row["title"]))

    decisions = db.execute(
        """SELECT d.id, d.document_version_id, d.printed_agenda_number, d.printed_agenda_title, d.agenda_item_id,
             v.document_id
           FROM core_decision d JOIN core_documentversion v ON v.id = d.document_version_id
           ORDER BY d.document_version_id, d.sequence"""
    ).fetchall()
    decisions_by_version: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for decision in decisions:
        decisions_by_version[decision["document_version_id"]].append(decision)

    item_by_decision: dict[int | None, int] = {}
    for version_decisions in decisions_by_version.values():
        meetings = meetings_by_document[version_decisions[0]["document_id"]]
        if len(meetings) == 1:
            titles = [(d["id"], d["printed_agenda_title"]) for d in version_decisions]
            item_by_decision |= match_titles(titles, items_by_meeting[next(iter(meetings))])
    changed_decisions = [
        (item_by_decision.get(d["id"]), d["id"]) for d in decisions if d["agenda_item_id"] != item_by_decision.get(d["id"])
    ]

    # A vote belongs to the decision printed under the same § in the same
    # protocol. Votes in other documents follow the item the document is for.
    votes = db.execute(
        """SELECT o.id, o.document_version_id, o.printed_agenda_number, o.decision_id, o.agenda_item_id, v.document_id
           FROM core_vote o JOIN core_documentversion v ON v.id = o.document_version_id"""
    ).fetchall()
    linked_votes = 0
    changed_votes = []
    for vote in votes:
        same_paragraph = [
            decision["id"]
            for decision in decisions_by_version.get(vote["document_version_id"], [])
            if vote["printed_agenda_number"] is not None
            and decision["printed_agenda_number"] == vote["printed_agenda_number"]
        ]
        decision_id = same_paragraph[0] if len(same_paragraph) == 1 else None
        item_id = item_by_decision.get(decision_id)
        document_items = items_by_document[vote["document_id"]]
        if item_id is None and len(document_items) == 1:
            item_id = next(iter(document_items))
        linked_votes += item_id is not None
        if (vote["decision_id"], vote["agenda_item_id"]) != (decision_id, item_id):
            changed_votes.append((decision_id, item_id, vote["id"]))

    with transaction(db):
        db.executemany("UPDATE core_decision SET agenda_item_id = ? WHERE id = ?", changed_decisions)
        db.executemany("UPDATE core_vote SET decision_id = ?, agenda_item_id = ? WHERE id = ?", changed_votes)

    stats = {
        "decisions": len(decisions),
        "linked_decisions": len(item_by_decision),
        "votes": len(votes),
        "linked_votes": linked_votes,
    }
    log.info("Agenda links: %s", stats)
    return stats
