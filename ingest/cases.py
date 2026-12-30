"""Case building (stage C): stitch initiatives end-to-end by diarienummer.

The dnr is printed in the initiating document, the committee report, and the
protocol's decision heading, so it identifies the case across the whole chain.
This pass scans current document versions for dnr mentions, links the
documents to cases, and pairs initiative documents that never print a dnr
(interpellations/frågor) with the agenda item of their answer via titles
("Interpellation om X" vs "Svar på interpellation om X"). Remaining documents
without a dnr take the one of the agenda item they are attached to: the item's
decision prints it, or the committee's report does. Decisions and votes
reach the case through the same dnr / agenda items at view time. Re-running
rebuilds the document links; cases themselves are keyed on authority and dnr,
and each authority is built on its own.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from .db import transaction
from .dnrs import clean_title, dnr_pattern, normalize_dnr

# Document types that can belong to a case. Protocols reach cases through
# their decisions' printed dnr; kallese/föredragningslista only list items.
CASE_DOC_TYPES = ("motion", "interpellation", "fraga", "arende", "yttrande", "bilaga")

# Title precedence when several documents share a case: the initiating
# document describes the case better than later treatment documents.
_KIND_PRIORITY = {"motion": 0, "interpellation": 1, "fraga": 2, "arende": 3, "yttrande": 4, "bilaga": 5}

_MIN_PAIR_TITLE_CHARS = 10


def _normalized_title(title: str) -> str:
    return re.sub(r"\s+", " ", clean_title(title)).lower().rstrip(".")


def _pair_title(title: str) -> str:
    """The title with a leading "Svar på " removed, for question/answer pairing."""
    t = _normalized_title(title)
    return t.removeprefix("svar på ")


def _kind_from_title(title: str) -> str:
    t = title.lower()
    if "motion" in t:
        return "motion"
    if "interpellation" in t:
        return "interpellation"
    if "fråga" in t or "fraga" in t:
        return "fraga"
    return "arende"


def build_cases(db: sqlite3.Connection) -> dict:
    """(Re)build the cases of every authority."""
    stats = {"cases": 0, "links": 0, "paired": 0}
    for authority in db.execute("SELECT id, slug FROM core_authority ORDER BY name").fetchall():
        for key, count in _build_authority_cases(db, authority["id"], authority["slug"]).items():
            stats[key] += count
    return stats


@dataclass
class _Document:
    id: int
    title: str
    type: str
    text: str
    items: set[int]  # the agenda items it is attached to
    dnrs: set[str]


def _read_documents(db: sqlite3.Connection, authority_id: int, pattern: re.Pattern[str]) -> list[_Document]:
    """The authority's documents that can belong to a case, with their current text."""
    rows = db.execute(
        """SELECT d.id, d.title, d.doc_type, v.markdown,
             (SELECT json_group_array(DISTINCT a.agenda_item_id) FROM core_documentassociation a
              WHERE a.document_id = d.id AND a.agenda_item_id IS NOT NULL) AS items
           FROM core_document d JOIN core_documentversion v ON v.id = d.current_version_id
           WHERE d.doc_type IN (SELECT value FROM json_each(?)) AND EXISTS (
             SELECT 1 FROM core_documentassociation a JOIN core_meeting m ON m.id = a.meeting_id
             JOIN core_body b ON b.id = m.body_id WHERE a.document_id = d.id AND b.authority_id = ?)
           ORDER BY d.title, d.id""",
        (json.dumps(CASE_DOC_TYPES), authority_id),
    )
    return [
        _Document(
            id=row["id"],
            title=row["title"],
            type=row["doc_type"],
            text=row["markdown"],
            items=set(json.loads(row["items"])),
            dnrs={normalize_dnr(found) for found in pattern.findall(row["markdown"])},
        )
        for row in rows
    ]


def _dnr_by_agenda_item(docs: list[_Document], pattern: re.Pattern[str], decisions: list[sqlite3.Row]) -> dict[int, str]:
    """Agenda item id -> the dnr of its case, when there is no doubt."""
    decided: dict[int, set[str]] = defaultdict(set)
    for row in decisions:
        if row["agenda_item_id"]:
            decided[row["agenda_item_id"]].add(normalize_dnr(row["printed_dnr"]))
    # A report prints its own dnr first and may refer to other cases further on.
    reported: dict[int, set[str]] = defaultdict(set)
    for doc in docs:
        if doc.type == "arende" and (match := pattern.search(doc.text)):
            for item_id in doc.items:
                reported[item_id].add(normalize_dnr(match.group()))
    return {item_id: next(iter(dnrs)) for item_id, dnrs in (reported | decided).items() if len(dnrs) == 1}


def _build_authority_cases(db: sqlite3.Connection, authority_id: int, slug: str) -> dict:
    """Build one authority's cases from dnr mentions and title pairing."""
    pattern = dnr_pattern(slug)
    docs = _read_documents(db, authority_id, pattern)

    # Decisions of current protocol versions: dnrs per printed agenda-item
    # title, for pairing initiative documents that lack their own dnr.
    decisions = db.execute(
        """SELECT printed_dnr, printed_agenda_title, agenda_item_id FROM core_decision
           WHERE printed_dnr <> '' AND document_version_id IN (
             SELECT d.current_version_id FROM core_document d
             JOIN core_documentassociation a ON a.document_id = d.id JOIN core_meeting m ON m.id = a.meeting_id
             JOIN core_body b ON b.id = m.body_id WHERE d.doc_type = 'protokoll' AND b.authority_id = ?)
           ORDER BY document_version_id, sequence""",
        (authority_id,),
    ).fetchall()
    titles_by_dnr: dict[str, list[str]] = defaultdict(list)
    dnr_by_item_title: dict[str, list[str]] = defaultdict(list)
    for row in decisions:
        dnr = normalize_dnr(row["printed_dnr"])
        titles = titles_by_dnr[dnr]
        if row["printed_agenda_title"]:
            titles.append(row["printed_agenda_title"])
            dnr_by_item_title[_pair_title(row["printed_agenda_title"])].append(dnr)

    # Pair interpellations/frågor without a dnr to their answer's agenda item.
    paired = 0
    for doc in docs:
        if doc.dnrs or doc.type not in ("interpellation", "fraga"):
            continue
        title = _pair_title(doc.title)
        if len(title) < _MIN_PAIR_TITLE_CHARS:
            continue
        candidates = dnr_by_item_title.get(title)
        if not candidates:
            for item_title, item_dnrs in dnr_by_item_title.items():
                if len(item_title) >= _MIN_PAIR_TITLE_CHARS and (
                    item_title.startswith(title) or title.startswith(item_title)
                ):
                    candidates = item_dnrs
                    break
        if candidates:
            doc.dnrs = {candidates[0]}
            paired += 1

    dnr_by_item = _dnr_by_agenda_item(docs, pattern, decisions)
    docs_by_dnr: dict[str, list[_Document]] = defaultdict(list)
    for doc in docs:
        for dnr in doc.dnrs or {dnr_by_item[item] for item in doc.items if item in dnr_by_item}:
            docs_by_dnr[dnr].append(doc)

    cases = []
    for dnr in sorted(docs_by_dnr.keys() | titles_by_dnr.keys()):
        case_docs = sorted(docs_by_dnr.get(dnr, []), key=lambda d: (_KIND_PRIORITY.get(d.type, 9), d.title))
        titles = titles_by_dnr.get(dnr) or [doc.title for doc in case_docs]
        title = clean_title(titles[0]) if titles else ""
        kind = _kind_from_title(title)
        if kind == "arende":
            kind = next((doc.type for doc in case_docs if doc.type in ("motion", "interpellation", "fraga")), kind)
        cases.append((dnr, title[:400], kind, case_docs))

    links = 0
    with transaction(db):
        db.execute(
            "DELETE FROM core_casedocument WHERE case_id IN (SELECT id FROM core_case WHERE authority_id = ?)",
            (authority_id,),
        )
        for dnr, title, kind, case_docs in cases:
            # A case keeps its id for as long as its dnr appears somewhere.
            case_id = db.execute(
                """INSERT INTO core_case (authority_id, dnr, title, kind) VALUES (?, ?, ?, ?)
                   ON CONFLICT (authority_id, dnr) DO UPDATE SET title = excluded.title, kind = excluded.kind
                   RETURNING id""",
                (authority_id, dnr, title, kind),
            ).fetchone()["id"]
            db.executemany(
                "INSERT INTO core_casedocument (case_id, document_id) VALUES (?, ?)",
                [(case_id, doc.id) for doc in case_docs],
            )
            links += len(case_docs)
        db.execute(
            "DELETE FROM core_case WHERE authority_id = ? AND dnr NOT IN (SELECT value FROM json_each(?))",
            (authority_id, json.dumps([dnr for dnr, *_ in cases])),
        )
    return {"cases": len(cases), "links": links, "paired": paired}
