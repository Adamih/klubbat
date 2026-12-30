"""Export the public site's data for the Cloudflare Worker (see worker/).

The Worker only filters, pages and searches. Everything it shows is rendered
here by the same templates as the local site:

- shells: the search, vote and decision pages with their dynamic parts, the
  <!--slot:name--> sections, left empty for the Worker to fill in;
- D1 tables: the search index, page texts, and one ready-made HTML row per vote
  and decision.
"""

import json
import re
import shutil
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.models import Count
from django.template.loader import render_to_string
from django.test import RequestFactory

from core.models import Authority, Decision, Document, DocumentPage, DocumentVersion, Topic, Vote
from core.textmatch import normalize_for_match

from . import views

# D1 accepts statements up to 100 KB and rows up to 2 MB.
MAX_STATEMENT_BYTES = 90_000
MAX_ROW_BYTES = 1_950_000

SCHEMA = """
DROP TABLE IF EXISTS vocab;
DROP TABLE IF EXISTS fts;
DROP TABLE IF EXISTS chunk;
DROP TABLE IF EXISTS doc;
DROP TABLE IF EXISTS doc_meeting;
DROP TABLE IF EXISTS doc_topic;
DROP TABLE IF EXISTS page;
DROP TABLE IF EXISTS file;
DROP TABLE IF EXISTS vote_row;
DROP TABLE IF EXISTS decision_row;
CREATE VIRTUAL TABLE fts USING fts5(title, text, tokenize='unicode61 remove_diacritics 0');
CREATE VIRTUAL TABLE vocab USING fts5vocab('fts', 'row');
CREATE TABLE chunk(version_id INTEGER, seq INTEGER, text TEXT, PRIMARY KEY(version_id, seq)) WITHOUT ROWID;
CREATE TABLE doc(version_id INTEGER PRIMARY KEY, id INTEGER, title TEXT, doc_type TEXT, type_label TEXT, source_url TEXT, meeting_text TEXT, has_votes INTEGER);
CREATE TABLE doc_meeting(version_id INTEGER, meeting_id INTEGER, body_id INTEGER, authority_id INTEGER, date TEXT, PRIMARY KEY(version_id, meeting_id)) WITHOUT ROWID;
CREATE TABLE doc_topic(version_id INTEGER, topic_id INTEGER, PRIMARY KEY(version_id, topic_id)) WITHOUT ROWID;
CREATE TABLE page(version_id INTEGER, number INTEGER, text TEXT, PRIMARY KEY(version_id, number)) WITHOUT ROWID;
CREATE TABLE file(version_id INTEGER PRIMARY KEY, document_id INTEGER, key TEXT);
CREATE TABLE vote_row(id INTEGER PRIMARY KEY, date TEXT, version_id INTEGER, sequence INTEGER, type TEXT, authorities TEXT, parties TEXT, records INTEGER, html TEXT);
CREATE TABLE decision_row(id INTEGER PRIMARY KEY, date TEXT, version_id INTEGER, sequence INTEGER, type TEXT, authorities TEXT, html TEXT);
"""

_SLOT = re.compile(r"<!--slot:(\w+)-->.*?<!--/slot:\1-->", re.DOTALL)


# --- Page shells -----------------------------------------------------------


def _shell(view, params=None) -> str:
    request = RequestFactory().get("/", params or {})
    request.published = True
    return _SLOT.sub(r"<!--slot:\1--><!--/slot:\1-->", view(request).content.decode())


def export_assets(out: Path) -> int:
    """Write the shells, the Worker's lookup data and the static files."""
    shells = {
        "search": _shell(views.search_view),
        "decisions": _shell(views.decisions_view),
        "votes": _shell(views.votes_view),
    }
    # The party filter lists the parties of the selected municipality.
    for authority in Authority.objects.all():
        shells[f"votes-{authority.slug}"] = _shell(views.votes_view, {"kommun": authority.slug})
    target = out / "_shell"
    target.mkdir(parents=True, exist_ok=True)
    for name, html in shells.items():
        (target / f"{name}.txt").write_text(html, encoding="utf-8")
    lookup = {
        "authorities": list(Authority.objects.order_by("pk").values_list("slug", flat=True)),
        "topics": dict(Topic.objects.values_list("slug", "pk")),
    }
    (target / "lookup.json").write_text(json.dumps(lookup, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(settings.BASE_DIR / "static", out / "static", dirs_exist_ok=True)
    # Every search costs database reads from a daily allowance.
    (out / "robots.txt").write_text("User-agent: *\nDisallow: /*?\n", encoding="utf-8")
    return len(shells)


# --- D1 rows ---------------------------------------------------------------


def _doc_rows():
    documents = list(Document.objects.exclude(current_version=None).order_by("current_version_id"))
    meetings = views.meeting_info_for_documents([d.pk for d in documents])
    with_votes = set(Vote.objects.values_list("document_version_id", flat=True))
    for d in documents:
        yield (
            d.current_version_id,
            d.pk,
            d.title,
            d.doc_type,
            d.get_doc_type_display(),
            d.primary_source_url,
            views.meeting_text(meetings.get(d.pk, [])),
            int(d.current_version_id in with_votes),
        )


def _sql_rows(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        yield from cursor.fetchall()


_DOC_MEETING_SQL = """
SELECT DISTINCT d.current_version_id, m.id, b.id, b.authority_id, m.date
FROM core_documentassociation a
JOIN core_document d ON d.id = a.document_id
JOIN core_meeting m ON m.id = a.meeting_id
JOIN core_body b ON b.id = m.body_id
WHERE d.current_version_id IS NOT NULL
"""

_DOC_TOPIC_SQL = """
SELECT d.current_version_id, t.topic_id
FROM core_tag t JOIN core_document d ON d.id = t.document_id
WHERE d.current_version_id IS NOT NULL
UNION
SELECT de.document_version_id, t.topic_id
FROM core_tag t
JOIN core_decision de ON de.id = t.decision_id
JOIN core_document d ON d.current_version_id = de.document_version_id
"""


def _page_rows():
    current = Document.objects.exclude(current_version=None).values("current_version_id")
    pages = DocumentPage.objects.filter(document_version_id__in=current).order_by("document_version_id", "number")
    for version_id, number, text in pages.values_list("document_version_id", "number", "text").iterator():
        yield version_id, number, normalize_for_match(text)


def _authorities(document) -> str:
    """The document's municipalities as ",slug,slug,", to be matched with instr()."""
    slugs = {a.meeting.body.authority.slug for a in document.associations.all()}
    return f",{','.join(sorted(slugs))},"


def _html(template, context) -> str:
    return render_to_string(template, context).strip()


def _vote_rows():
    votes = views.votes_in_order(Vote.objects.filter(document_version_id__in=views._current_version_ids()))
    votes = list(votes.annotate(record_count=Count("records", distinct=True)))
    for vote, row in zip(votes, views.vote_rows(votes)):
        parties = {record.party_code for record in vote.records.all()}
        yield (
            vote.pk,
            vote.meeting_date and vote.meeting_date.isoformat(),
            vote.document_version_id,
            vote.sequence,
            vote.vote_type,
            _authorities(row["document"]),
            f",{','.join(sorted(parties))},",
            vote.record_count,
            _html("website/_vote_row.html", {"item": row}),
        )


def _decision_rows():
    decisions = list(
        views.decisions_in_order(Decision.objects.filter(document_version_id__in=views._current_version_ids()))
    )
    for decision, row in zip(decisions, views.decision_rows(decisions)):
        yield (
            decision.pk,
            decision.meeting_date and decision.meeting_date.isoformat(),
            decision.document_version_id,
            decision.sequence,
            decision.outcome,
            _authorities(row["document"]),
            _html("website/_decision_row.html", {"row": row}),
        )


# --- SQL statements --------------------------------------------------------


def quote(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(int(value))
    text = value if isinstance(value, str) else value.isoformat()
    if "\0" in text:
        raise ValueError("NUL character in text cannot be written as an SQL literal")
    return "'" + text.replace("'", "''") + "'"


def split_text(text: str, limit: int = MAX_STATEMENT_BYTES) -> list[str]:
    """Split text into pieces of at most limit bytes when quoted as SQL."""

    def size(part):
        return len(part.encode()) + part.count("'")

    if size(text) <= limit:
        return [text]
    middle = len(text) // 2
    return split_text(text[:middle], limit) + split_text(text[middle:], limit)


def insert_statements(table: str, rows):
    """Multi-row INSERTs, each within the statement limit."""
    head = f"INSERT INTO {table} VALUES "
    values, size = [], 0
    for row in rows:
        value = "(" + ",".join(quote(v) for v in row) + ")"
        length = len(value.encode()) + 1
        if length > MAX_STATEMENT_BYTES:
            raise ValueError(f"{table} row {row[0]} is too long for one D1 statement ({length} bytes)")
        if values and size + length > MAX_STATEMENT_BYTES:
            yield head + ",".join(values)
            values, size = [], 0
        values.append(value)
        size += length
    if values:
        yield head + ",".join(values)


def index_statements(rows):
    """Fill the search index. Long documents travel in pieces but become one row,
    so ranking is the same as in the local index."""
    for version_id, title, text in rows:
        size = len(title.encode()) + len(text.encode())
        if size > MAX_ROW_BYTES:
            raise ValueError(f"version {version_id} is too large for a D1 row ({size} bytes)")
        parts = split_text(text)
        if len(parts) == 1:
            yield f"INSERT INTO fts(rowid, title, text) VALUES ({version_id},{quote(title)},{quote(text)})"
            continue
        for seq, part in enumerate(parts):
            yield f"INSERT INTO chunk VALUES ({version_id},{seq},{quote(part)})"
        yield (
            f"INSERT INTO fts(rowid, title, text) SELECT {version_id},{quote(title)},"
            f"group_concat(text, '' ORDER BY seq) FROM chunk WHERE version_id = {version_id}"
        )
        yield f"DELETE FROM chunk WHERE version_id = {version_id}"


def database_statements():
    yield from (statement.strip() for statement in SCHEMA.split(";\n") if statement.strip())
    yield from insert_statements("doc", _doc_rows())
    yield from insert_statements("doc_meeting", _sql_rows(_DOC_MEETING_SQL))
    yield from insert_statements("doc_topic", _sql_rows(_DOC_TOPIC_SQL))
    files = DocumentVersion.objects.exclude(stored_path="").order_by("pk")
    yield from insert_statements("file", files.values_list("pk", "document_id", "stored_path"))
    yield from insert_statements("vote_row", _vote_rows())
    yield from insert_statements("decision_row", _decision_rows())
    # Only current versions are searched.
    yield from index_statements(
        _sql_rows(
            "SELECT f.rowid, f.title, f.text FROM search_documentfts f "
            "JOIN core_document d ON d.current_version_id = f.rowid ORDER BY f.rowid"
        )
    )
    yield from insert_statements("page", _page_rows())


def export_database(path: Path) -> int:
    count = 0
    with path.open("w", encoding="utf-8") as out:
        for statement in database_statements():
            out.write(statement + ";\n")
            count += 1
    return count
