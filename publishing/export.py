"""Export the public site's data for the Cloudflare Worker (see worker/).

The Worker filters, pages and searches. What it shows, except the search results,
is rendered here by Django's templates:

- shells: the search, vote and decision pages, with a <!--slot:name--> where the
  Worker puts each dynamic part;
- D1 tables: the search index, page texts, and one ready-made HTML row per vote
  and decision;
- all other pages, as static files (static_pages.py).

Rows are compared with what was last published, by a hash per document, vote or
decision, so that an update only sends what changed: D1's free plan allows
100,000 written rows a day, and a full upload takes about 61,000.
"""

import hashlib
import json
from itertools import groupby
from pathlib import Path

from django.conf import settings
from django.test import RequestFactory

from core.models import Authority, Topic
from website import views

from . import rows as site_rows
from . import static_pages

# D1 accepts statements up to 100 KB and rows up to 2 MB.
MAX_STATEMENT_BYTES = 90_000
MAX_ROW_BYTES = 1_950_000

SCHEMA = (settings.BASE_DIR / "worker" / "schema.sql").read_text()


# --- Page shells -----------------------------------------------------------


def _shell(view, params=None) -> str:
    request = RequestFactory().get("/", params or {})
    request.published = True
    return view(request).content.decode()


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
    for table in (site_rows.vote_rows(), site_rows.decision_rows()):
        for row in table:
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
    so that ranking sees whole documents."""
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


# Table, its key column (the first in each row), and its rows sorted by key.
TABLES = (
    ("doc", "version_id", site_rows.doc_rows),
    ("doc_meeting", "version_id", site_rows.doc_meeting_rows),
    ("doc_topic", "version_id", site_rows.doc_topic_rows),
    ("vote_row", "id", site_rows.vote_rows),
    ("decision_row", "id", site_rows.decision_rows),
    ("fts", "rowid", site_rows.index_rows),
    ("page", "version_id", site_rows.page_rows),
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
        for table, key, table_rows in TABLES:
            before = (published or {}).get("tables", {}).get(table, {})
            before = {int(value): digest for value, digest in before.items()}
            statements, state[table], rows_written = table_changes(table, key, table_rows(), before)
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
