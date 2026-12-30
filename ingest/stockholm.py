"""Decisions and votes in Stockholm's protocols (stage C).

These protocols carry real structure in the IR markdown, so the parser works on
headings: "§ N <title>", the diarienummer, then sections such as "Beslut",
"Reservationer", "Ärendet" and "Omröstningsresultat". § numbers restart at
every meeting. The table of contents prints "§1", without the space.

Named votes are printed by the voting system in appendices, one per vote. Their
headings vary, but each repeats the counts ("Antal Ja: 92 Antal Nej: 8 …"). The
§ states the same result ("Med 92 ja-röster och 8 nej-röster beslutar …, bilaga
2."), and both come in the order the votes were held, so the counts pair them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .decisions import MAX_DECISION_CHARS, ParsedDecision
from .dnrs import dnr_pattern, normalize_dnr
from .votes import (
    ParsedRecord,
    ParsedReservation,
    ParsedVote,
    _classify_vote,
    _finalize,
    _find_tallies,
    _normalize,
)

DECISION_PARSER_VERSION = "stockholm-beslut-v1"
VOTE_PARSER_VERSION = "stockholm-votering-v1"

_DNR_RE = dnr_pattern("stockholms-stad")

_FURNITURE_RE = re.compile(
    r"^(?:Kommunfullmäktige|Protokoll nr \d+|STOCKHOLMS STAD|Underskriftens äkthet valideras.*|\|.*)$"
)
# Some vote lists are tables: "| 56 | (S) | Nassir Abdullahi Ali | Ledamot | Ja |".
_VOTE_ROW_RE = re.compile(
    r"^\|[^|]*\| ?\((?P<party>[^()]+)\) ?\| ?(?P<name>[^|]+?) ?\|[^|]*\| ?(?P<stance>Ja|Nej|Avstår|Frånvarande|Kvittad) ?\|$"
)
_VOTE_ROW_TEXT_RE = re.compile(r"^(?P<name>.+) \((?P<party>.+)\) röstat (?P<stance>ja|nej|avstår|frånvarande|kvittad)$")
# Can share a line with the text that follows the page break.
_PAGE_NUMBER_RE = re.compile(r"^Sida \d+ ?\(\d+\)(?: \d{4}-\d{2}-\d{2})? ?")
_PARAGRAPH_RE = re.compile(r"^§ (?P<number>\d{1,3}) (?P<title>\S.*)$")
_APPENDIX_RE = re.compile(r"^Bilaga \d+\b(?!.*\b(?:till|se)\b)")
_VOTE_LIST_RE = re.compile(r"^Antal Ja: (?P<yes>\d+) Antal Nej: (?P<no>\d+) Antal Avstår: (?P<abstain>\d+)")
_VOTE_LIST_END_RE = re.compile(r"^(?:Bilaga \d|Ärende:|Mötesdatum|Voteringsresultat|Voteringsbilaga)")
# The proposing board or member is printed under the title and often merged into it.
_PROPOSER_RE = re.compile(
    r"\s+(?:(?:Hemställan|Framställan|Framställning|Förslag|Skrivelse|Anmälan|Initiativärende) (?:från|av) .*"
    r"|Motion (?:av|från) .*\((?:båda |alla )?[A-ZÅÄÖ]+\).*)$"
)
_SECTIONS = {
    "beslut", "reservationer", "reservation", "särskilda uttalanden", "särskilt uttalande", "ärendet",
    "interpellationen", "motionen", "förslag till beslut", "beslutsordning", "omröstning",
    "omröstningsresultat", "deltar inte i beslutet", "jäv", "handlingar i ärendet", "nya interpellationer",
    "ny interpellation", "ersättaryttrande",
}
# Some paragraphs state the decision without a "Beslut" heading.
_PLAIN_DECISION_RE = re.compile(
    r"^Kommunful+mäktige (?:bordlägger|beslutar|godkänner|medger|väljer|utser|avslår|bifaller)\b"
    r"|^(?:Motion|Interpellation)(?:en|erna) med nummer .*\bbordläggs\b"
)

_OUTCOME_RES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (outcome, re.compile(pattern, re.IGNORECASE))
    for outcome, pattern in (
        ("ateremittera", r"återremitteras|återremitterar"),
        ("val", r"\bval förrättas\b"),
        ("bordlaggning", r"\bbordl(?:ägg|ades)"),
        ("bifall", r"\bbif(?:alls|aller|ölls)\b"),
        ("besvarad", r"\b(?:motion|interpellation|att-sats)\w*\b[^.]*\bbesvara(?:s|d|de)\b"),
        ("avslag", r"\bavsl(?:ås|år|agits)\b"),
        ("val", r"\butses\b|\bväljs\b|\bentledigande"),
        (
            "bifall",
            r"\b(?:godkänns|godkänner|fastställs|antas|beviljas|medges|bemyndigas|inrättas|ges i uppdrag)\b",
        ),
    )
)

_LIST_LABELS = {
    "röstat ja": "ja",
    "röstat nej": "nej",
    "röstat avstår": "avstar",
    "frånvarande": "franvarande",
    # Paired off with an absent opponent: the member does not vote.
    "kvittade": "franvarande",
}
_ROW_STANCES = {
    "ja": "ja", "nej": "nej", "avstår": "avstar", "frånvarande": "franvarande", "kvittad": "franvarande",
}
_LIST_LABEL_RE = re.compile(r"\b(Röstat JA|Röstat NEJ|Röstat Avstår|Frånvarande|Kvittade)(?!:)(?=\s|$)")
_LISTED_MEMBER_RE = re.compile(r"\s*(?P<name>[^,()]+?)\s*\((?P<party>[A-ZÅÄÖa-zåäö]{1,3}|[5$])\)\s*,?")
_ROUND_RE = re.compile(r"^Omröstning (\d+)\b")
_PARTY_CODES = {
    "Socialdemokraterna": "S",
    "Vänsterpartiet": "V",
    "Miljöpartiet": "MP",
    "Centerpartiet": "C",
    "Liberalerna": "L",
    "Kristdemokraterna": "KD",
    "Moderaterna": "M",
    "Sverigedemokraterna": "SD",
}
_PARTY_NAME_RE = re.compile("|".join(_PARTY_CODES))


@dataclass
class _Line:
    text: str
    heading: bool


@dataclass
class _Paragraph:
    number: int
    title: str
    lines: list[_Line] = field(default_factory=list)


@dataclass
class _VoteList:
    yes: int
    no: int
    abstain: int
    lines: list[_Line] = field(default_factory=list)


def _lines(markdown: str) -> list[_Line]:
    """Non-empty lines without page furniture and markdown syntax."""
    lines = []
    for raw in markdown.splitlines():
        raw = raw.strip()
        heading = bool(re.match(r"^#{1,6} ", raw) or re.match(r"^\*\*[^*]+\*\*$", raw))
        text = re.sub(r"\\([^\w\s])", r"\1", re.sub(r"^#{1,6} |\*\*|\*", "", raw))
        text = _PAGE_NUMBER_RE.sub("", _normalize(text))
        if row := _VOTE_ROW_RE.match(text):
            text = f"{row['name']} ({row['party']}) röstat {row['stance'].lower()}"
        if text and not _FURNITURE_RE.match(text):
            lines.append(_Line(text, heading))
    return lines


def _split(markdown: str) -> tuple[list[_Paragraph], list[_VoteList]]:
    """The protocol's paragraphs, and the vote lists in its appendices."""
    paragraphs: list[_Paragraph] = []
    vote_lists: list[_VoteList] = []
    current: _Paragraph | _VoteList | None = None
    for line in _lines(markdown):
        if paragraph := _PARAGRAPH_RE.match(line.text):
            number = int(paragraph["number"])
            previous = paragraphs[-1].number if paragraphs else None
            # Text can cite a paragraph at the start of a line; only the next
            # number is believable without heading markup.
            if (line.heading and (previous is None or number > previous)) or (
                previous is not None and number == previous + 1
            ):
                current = _Paragraph(number, paragraph["title"])
                paragraphs.append(current)
                continue
        if counts := _VOTE_LIST_RE.match(line.text):
            current = _VoteList(int(counts["yes"]), int(counts["no"]), int(counts["abstain"]))
            vote_lists.append(current)
        elif isinstance(current, _VoteList) and _VOTE_LIST_END_RE.match(line.text):
            current = None
        elif isinstance(current, _Paragraph) and line.heading and _APPENDIX_RE.match(line.text):
            current = None
        elif current is not None:
            current.lines.append(line)
    return paragraphs, vote_lists


def _title(paragraph: _Paragraph) -> str:
    title = re.sub(r"\s+(?:Beslut|Fråga 1)$", "", paragraph.title)
    return _PROPOSER_RE.sub("", title)[:300]


def _section(paragraph: _Paragraph, name: str) -> list[str]:
    """The lines printed under one section heading."""
    collecting = name == "beslut" and paragraph.title.endswith(" Beslut")
    collected: list[str] = []
    for line in paragraph.lines:
        label = line.text.lower()
        if label in _SECTIONS and (line.heading or label == name):
            if collected:
                break
            collecting = label == name
        elif collecting:
            if line.heading and collected:
                break
            collected.append(line.text)
    return collected


def _dnr(paragraph: _Paragraph) -> str:
    for line in paragraph.lines[:4]:
        if line.text.lower() == "beslut":
            break
        if match := _DNR_RE.match(line.text):
            return normalize_dnr(match.group())
    return ""


def _outcome(text: str) -> str:
    if text.startswith("Följande ärenden anmäls"):
        return "annat"  # a list of other cases' titles
    return next((outcome for outcome, pattern in _OUTCOME_RES if pattern.search(text)), "annat")


def parse_decisions(markdown: str) -> list[ParsedDecision]:
    paragraphs, _ = _split(markdown)
    parsed = []
    for paragraph in paragraphs:
        text = " ".join(re.sub(r"^- (?=\d+\.)", "", line) for line in _section(paragraph, "beslut"))
        if not text and paragraph.lines and _PLAIN_DECISION_RE.match(paragraph.lines[0].text):
            text = paragraph.lines[0].text
        if not text:
            continue
        parsed.append(
            ParsedDecision(
                printed_agenda_number=paragraph.number,
                printed_agenda_title=_title(paragraph),
                printed_dnr=_dnr(paragraph),
                decision_text=text[:MAX_DECISION_CHARS],
                outcome=_outcome(text),
            )
        )
    return parsed


def _party(printed: str) -> str:
    """The party code; scanned protocols can have a misread S."""
    code = printed.strip().upper()
    return "S" if code in ("5", "$") else code


def _records(vote_list: _VoteList) -> list[ParsedRecord]:
    rows = [row for line in vote_list.lines if (row := _VOTE_ROW_TEXT_RE.match(line.text))]
    if rows:
        return [
            ParsedRecord(position, row["name"], _party(row["party"]), _ROW_STANCES[row["stance"]])
            for position, row in enumerate(rows, start=1)
        ]
    text = " ".join(line.text for line in vote_list.lines)
    labels = list(_LIST_LABEL_RE.finditer(text))
    records = []
    for i, label in enumerate(labels):
        end = labels[i + 1].start() if i + 1 < len(labels) else len(text)
        for position, match in enumerate(_LISTED_MEMBER_RE.finditer(text[label.end():end]), start=1):
            records.append(
                ParsedRecord(
                    position,
                    _normalize(match["name"]),
                    _party(match["party"]),
                    _LIST_LABELS[label.group(1).lower()],
                )
            )
    return records


def _take_vote_list(vote_lists: list[_VoteList], tally: dict) -> _VoteList | None:
    """The first unused list with the stated counts."""
    for vote_list in vote_lists:
        if (vote_list.yes, vote_list.no) == (tally["yes"], tally["no"]):
            vote_lists.remove(vote_list)
            return vote_list
    return None


def _decided(outcome_text: str) -> str:
    """"enligt kommunstyrelsens förslag", from the sentence with the result."""
    match = re.search(r"beslutar kommunfullmäktige (.+?)(?:,? (?:se )?bilaga \d.*|\.(?: .*)?)$", outcome_text, re.IGNORECASE)
    return match.group(1).rstrip(",. ") if match else ""


def _reservations(paragraph: _Paragraph) -> list[ParsedReservation]:
    reservations = []
    for text in _section(paragraph, "reservationer") or _section(paragraph, "reservation"):
        subject, reserves, _ = text.partition(" reserverar sig")
        codes = [_PARTY_CODES[name] for name in _PARTY_NAME_RE.findall(subject)] if reserves else []
        if codes:
            reservations.append(ParsedReservation(kind="reservation", party_codes=codes, text=text))
    return reservations


def _propositions(paragraph: _Paragraph) -> dict[str, str]:
    """What a yes and a no meant, by the number of the vote ("" when the
    paragraph has a single, unnumbered vote)."""
    propositions: dict[str, str] = {}
    for line in paragraph.lines:
        if re.search(r"\bröstar (?:ja|nej)\b", line.text):
            round_match = _ROUND_RE.match(line.text)
            key = round_match.group(1) if round_match else ""
            text = re.sub(r"^.*?omröstningsordning\. ", "", line.text)
            propositions[key] = f"{propositions[key]} {text}" if key in propositions else text
    return propositions


def parse_votes(markdown: str) -> list[ParsedVote]:
    paragraphs, vote_lists = _split(markdown)
    parsed = []
    for paragraph in paragraphs:
        propositions = _propositions(paragraph)
        for line in paragraph.lines:
            for tally in _find_tallies(line.text):
                round_match = _ROUND_RE.match(line.text)
                vote_list = _take_vote_list(vote_lists, tally)
                vote = ParsedVote(
                    proposition=propositions.get(round_match.group(1) if round_match else "", ""),
                    outcome_text=line.text,
                    decision_text=_decided(line.text),
                    vote_type=_classify_vote("", line.text),
                    printed_agenda_number=paragraph.number,
                    printed_agenda_title=_title(paragraph),
                    tally_yes=tally["yes"],
                    tally_no=tally["no"],
                    tally_abstain=vote_list.abstain if vote_list else tally["abstain"],
                    records=_records(vote_list) if vote_list else [],
                    reservations=_reservations(paragraph),
                )
                vote.has_details = bool(vote.records)
                _finalize(vote)
                parsed.append(vote)
    return parsed
