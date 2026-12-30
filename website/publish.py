"""Export the public site's data for the Cloudflare Worker (see worker/).

The Worker only filters, pages and searches. Everything it shows is rendered
here by the same templates as the local site:

- shells: the search, vote and decision pages with their dynamic parts, the
  <!--slot:name--> sections, left empty for the Worker to fill in;
- D1 tables: the search index, page texts, and one ready-made HTML row per vote
  and decision;
- all other pages, as static files (static_pages.py).

Rows are compared with what was last published, by a hash per document, vote or
decision, so that an update only sends what changed: D1's free plan allows
100,000 written rows a day, and a full upload takes about 61,000.
"""

import hashlib
import json
import re
from itertools import groupby
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.models import Count
from django.template.loader import render_to_string
from django.test import RequestFactory

from core.models import Authority, Decision, Document, DocumentPage, DocumentVersion, Topic, Vote
from core.textmatch import normalize_for_match

from . import static_pages, views

# D1 accepts statements up to 100 KB and rows up to 2 MB.
MAX_STATEMENT_BYTES = 90_000
MAX_ROW_BYTES = 1_950_000

SCHEMA = """
DROP TABLE IF EXISTS meta;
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
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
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


def _shells() -> dict[str, str]:
    shells = {
        "search": _shell(views.search_view),
        "decisions": _shell(views.decisions_view),
        "votes": _shell(views.votes_view),
    }
    # The party filter lists the parties of the selected municipality.
    for authority in Authority.objects.all():
        shells[f"votes-{authority.slug}"] = _shell(views.votes_view, {"kommun": authority.slug})
    return shells


_HEADERS = """/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: same-origin
/_shell/*
  X-Robots-Tag: noindex
"""


def export_assets(out: Path, processes: int | None = None) -> dict:
    """Write the static files of the site to out, and remove any others there."""
    lookup = {
        "authorities": list(Authority.objects.order_by("pk").values_list("slug", flat=True)),
        "topics": dict(Topic.objects.values_list("slug", "pk")),
    }
    files = {f"_shell/{name}.txt": html.encode() for name, html in _shells().items()}
    files["_shell/lookup.json"] = json.dumps(lookup, ensure_ascii=False).encode()
    files["_headers"] = _HEADERS.encode()
    # Every search costs database reads from a daily allowance.
    files["robots.txt"] = b"User-agent: *\nDisallow: /*?\n"
    static = settings.BASE_DIR / "static"
    files |= {f"static/{f.relative_to(static)}": f.read_bytes() for f in static.rglob("*") if f.is_file()}
    changed = sum([static_pages.write_if_changed(out / name, content) for name, content in files.items()])

    start = static_pages.known_paths()
    for rows in (_vote_rows(), _decision_rows()):
        for row in rows:
            start |= static_pages.static_links(row[-1])
    site = static_pages.render_site(out, start, processes)

    # The publish command writes build.txt.
    keep = {out / name for name in files} | {static_pages.file_path(out, path) for path in site["pages"]}
    stale = [f for f in out.rglob("*") if f.is_file() and f not in keep and f.name != "build.txt"]
    for file in stale:
        file.unlink()
    sizes = [file.stat().st_size for file in keep]
    return {
        "files": len(keep),
        "largest": max(sizes),
        "changed": changed + site["changed"],
        "removed": len(stale),
        "missing": sorted(site["missing"]),
    }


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
ORDER BY 1, 2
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
ORDER BY 1, 2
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


def _document_file_rows():
    files = DocumentVersion.objects.exclude(stored_path="").order_by("pk")
    return files.values_list("pk", "document_id", "stored_path")


def _index_rows():
    # Only current versions are searched.
    return _sql_rows(
        "SELECT f.rowid, f.title, f.text FROM search_documentfts f "
        "JOIN core_document d ON d.current_version_id = f.rowid ORDER BY f.rowid"
    )


# Table, its key column (the first in each row), and its rows sorted by key.
TABLES = (
    ("doc", "version_id", _doc_rows),
    ("doc_meeting", "version_id", lambda: _sql_rows(_DOC_MEETING_SQL)),
    ("doc_topic", "version_id", lambda: _sql_rows(_DOC_TOPIC_SQL)),
    ("file", "version_id", _document_file_rows),
    ("vote_row", "id", lambda: sorted(_vote_rows())),
    ("decision_row", "id", lambda: sorted(_decision_rows())),
    ("fts", "rowid", _index_rows),
    ("page", "version_id", _page_rows),
)


def _digest(rows) -> str:
    return hashlib.sha256(repr(rows).encode()).hexdigest()[:20]


def schema_version() -> str:
    return _digest(SCHEMA)


def table_changes(table: str, key: str, rows, published: dict[int, str]):
    """The statements that bring one table up to date, its new hashes by key, and
    how many rows are written. published holds the hashes of what is there now."""
    current: dict[int, str] = {}
    deletes, changed_rows = [], []
    for value, group in groupby(rows, key=lambda row: row[0]):
        group = [tuple(row) for row in group]
        if value in current:
            raise ValueError(f"{table} rows are not sorted by {key}")
        current[value] = _digest(group)
        if published.get(value) != current[value]:
            if value in published:
                deletes.append(value)
            changed_rows += group
    deletes += [value for value in published if value not in current]
    statements = [
        f"DELETE FROM {table} WHERE {key} IN ({','.join(map(str, deletes[i : i + 500]))})"
        for i in range(0, len(deletes), 500)
    ]
    insert = index_statements(changed_rows) if table == "fts" else insert_statements(table, changed_rows)
    statements += insert
    return statements, current, len(changed_rows) + len(deletes)


def export_database(path: Path, published: dict | None = None) -> dict:
    """Write the SQL that updates D1 from the published state, or that builds it
    from nothing. Returns the new state, to be saved once the SQL has been run."""
    state, count, written = {}, 0, 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as out:
        if published is None:
            for statement in SCHEMA.split(";\n"):
                if statement.strip():
                    out.write(statement.strip() + ";\n")
        for table, key, rows in TABLES:
            before = (published or {}).get("tables", {}).get(table, {})
            before = {int(value): digest for value, digest in before.items()}
            statements, state[table], rows_written = table_changes(table, key, rows(), before)
            out.writelines(statement + ";\n" for statement in statements)
            count += len(statements)
            written += rows_written
        revision = _digest(state)
        out.write(f"INSERT OR REPLACE INTO meta VALUES ('revision', {quote(revision)});\n")
    return {
        "state": {"revision": revision, "schema": schema_version(), "tables": state},
        "statements": count,
        "rows": written,
        "bytes": path.stat().st_size,
    }
