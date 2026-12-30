"""Export of the public site's shells and database (publishing/export.py)."""

import sqlite3

import pytest
from django.test import RequestFactory

from core.models import Document, DocumentVersion, Meeting, Topic, Vote, VoteRecord
from publishing import export, rows, static_pages
from website import views


def test_split_text_keeps_the_text_and_the_limit():
    text = "Åtgärd 'a' … " * 500
    parts = export.split_text(text, limit=1000)
    assert "".join(parts) == text
    assert all(len(export.quote(part).encode()) <= 1002 for part in parts)


def test_insert_statements_stay_within_the_limit_and_round_trip():
    rows = [(i, "o'clock; \n" * 900, None) for i in range(40)]
    statements = list(export.insert_statements("t", rows))
    assert len(statements) > 1
    assert all(len(s.encode()) <= export.MAX_STATEMENT_BYTES for s in statements)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t(a, b, c)")
    for statement in statements:
        db.execute(statement)
    assert db.execute("SELECT * FROM t").fetchall() == rows


def test_long_documents_become_one_index_row():
    db = sqlite3.connect(":memory:")
    db.executescript(export.SCHEMA)
    text = "detaljplan för 'Gränby' " * 20_000
    statements = list(export.index_statements([(7, "Titel", text)]))
    assert all(len(s.encode()) <= 100_000 for s in statements)
    for statement in statements:
        db.execute(statement)
    assert db.execute("SELECT rowid, title, text FROM fts").fetchall() == [(7, "Titel", text)]
    assert db.execute("SELECT COUNT(*) FROM chunk").fetchone() == (0,)


def test_documents_too_large_for_d1_are_refused():
    with pytest.raises(ValueError, match="version 7 is too large"):
        list(export.index_statements([(7, "Titel", "x" * 2_000_000)]))


def _run(db, statements):
    for statement in statements:
        db.execute(statement)


@pytest.mark.parametrize("table, columns", [("fts", "rowid, title, text"), ("page", "version_id, number, text")])
def test_updates_send_only_changes_and_end_up_like_a_full_upload(table, columns):
    key = "rowid" if table == "fts" else "version_id"
    long = "lång text om 'budget' " * 9000
    before = [(1, "a", "skolan"), (2, "b", "budget"), (3, "c", long), (4, "d", "trafik")]
    after = [(1, "a", "skolan"), (2, "b", "budgeten ändrad"), (3, "c", long + "slut"), (5, "e", "ny motion")]
    if table == "page":
        before, after = ([(k, 1, t) for k, _, t in rows if t is not None and len(t) < 90_000] for rows in (before, after))
    updated, fresh = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    for db in (updated, fresh):
        db.executescript(export.SCHEMA)
    first, state, _ = export.table_changes(table, key, before, {})
    _run(updated, first)
    changes, new_state, _ = export.table_changes(table, key, after, state)
    _run(updated, changes)
    full, full_state, _ = export.table_changes(table, key, after, {})
    _run(fresh, full)

    rows = f"SELECT {columns} FROM {table} ORDER BY 1"
    assert updated.execute(rows).fetchall() == fresh.execute(rows).fetchall() == after
    assert new_state == full_state
    assert not any("skolan" in statement for statement in changes)
    assert export.table_changes(table, key, after, new_state)[0] == []
    if table == "fts":
        for word in ("skolan", "budget", "budgeten", "trafik", "motion", "slut"):
            ranked = f"SELECT rowid, round(bm25(fts, 5.0, 1.0), 9) FROM fts WHERE fts MATCH '{word}' ORDER BY 1"
            assert updated.execute(ranked).fetchall() == fresh.execute(ranked).fetchall()
        terms = "SELECT term, doc FROM vocab ORDER BY term"
        assert updated.execute(terms).fetchall() == fresh.execute(terms).fetchall()


def test_rows_must_be_sorted_by_key():
    with pytest.raises(ValueError, match="not sorted"):
        export.table_changes("page", "version_id", [(1, 1, "a"), (2, 1, "b"), (1, 2, "c")], {})


def test_links_to_follow():
    html = (
        '<a href="/parti/uppsala-kommun/S/">S</a> <a href="/arenden/uppsala-kommun/KS%202018/1049/">x</a>'
        '<a href="/dokument/7/#page-3">y</a> <a href="/dokument/version/7/fil/">pdf</a> <a href="/?amne=skola">z</a>'
        '<a href="/finns/inte">text i ett dokument</a> <a href="https://example.com/moter/">ut</a>'
    )
    assert static_pages.static_links(html) == {
        "/parti/uppsala-kommun/S/",
        "/arenden/uppsala-kommun/KS 2018/1049/",
        "/dokument/7/",
    }


def test_pages_stay_inside_the_output_directory(tmp_path):
    assert static_pages.file_path(tmp_path, "/moter/3/") == tmp_path / "moter" / "3" / "index.html"
    with pytest.raises(ValueError):
        static_pages.file_path(tmp_path, "/arenden/a/../../../x/")


@pytest.mark.django_db
def test_shells_have_what_the_worker_fills_in(tmp_path, source_tree):
    """The Worker finds these by their exact spelling (worker/src/html.ts), and its
    own tests use the same (worker/test/site.ts)."""
    authority, body, _ = source_tree
    Topic.objects.create(slug="skola", label="Skola")
    (tmp_path / "moter").mkdir()
    (tmp_path / "moter" / "old.html").write_text("no longer part of the site")
    result = export.export_assets(tmp_path, processes=1)
    assert result["missing"] == []
    assert not (tmp_path / "moter" / "old.html").exists()
    assert (tmp_path / "static" / "css" / "site.css").exists()

    listing = ["<!--slot:total-->", "<!--slot:rows-->", "<!--slot:pagination-->"]
    listing += ['<select name="kommun">', '<option value="uppsala-kommun">', '<select name="typ">', '<option value="bifall">']
    listing += ['<select name="ar">', '<option value="2025">']
    search = ["<!--slot:results-->", 'name="q" value=""', 'name="fran" value=""', 'name="till" value=""']
    search += ['name="rostning" value="1">', '<select name="typ">', '<option value="motion">', '<select name="amne">']
    search += ['<option value="skola">', '<select name="myndighet">', f'<option value="{authority.pk}">']
    search += ['<select name="organ">', f'<option value="{body.pk}">']
    votes = [*listing, "<!--slot:records-->", '<select name="parti">']
    shells = {"search": search, "decisions": listing, "votes": votes, "votes-uppsala-kommun": votes}
    for name, parts in shells.items():
        shell = (tmp_path / "_shell" / f"{name}.txt").read_text()
        for part in parts:
            assert part in shell, (name, part)
        assert "/admin/" not in shell and "manage.py" not in shell


@pytest.mark.django_db
def test_local_pages_keep_the_admin_link_and_say_where_the_lists_are():
    page = views.votes_view(RequestFactory().get("/")).content.decode()
    assert 'href="/admin/"' in page and "manage.py preview" in page


def test_only_current_versions_with_text_are_searchable(stored_version):
    document, old = stored_version
    current = DocumentVersion.objects.create(
        document=document, sha256="b" * 64, original_url=document.primary_source_url, markdown="Ny text"
    )
    old.markdown = "Gammal text"
    old.save()
    document.current_version = current
    document.save()
    empty = Document.objects.create(title="Utan text", primary_source_url="https://example.se/x.pdf")
    empty.current_version = DocumentVersion.objects.create(document=empty, sha256="c" * 64, original_url="https://example.se/x.pdf")
    empty.save()
    assert list(rows.index_rows()) == [(current.pk, document.title, "Ny text")]


def test_hits_name_their_meetings(stored_version, source_tree):
    document, version = stored_version
    _, body, meeting = source_tree
    [row] = rows.doc_rows()
    assert row[6] == "2025-01-27 · Kommunfullmäktige (Uppsala kommun)"
    for day in ("2025-02-01", "2025-03-01"):
        document.associations.create(meeting=Meeting.objects.create(body=body, date=day, title="Möte", source_url=f"https://example.se/{day}"))
    [row] = rows.doc_rows()
    assert row[6] == "2025-01-27 · Kommunfullmäktige (Uppsala kommun) +2 möten"
    assert [date.isoformat() for *_, date in rows.doc_meeting_rows()] == ["2025-01-27", "2025-02-01", "2025-03-01"]


def test_each_party_is_listed_once(client, stored_version):
    _, version = stored_version
    vote = Vote.objects.create(document_version=version, sequence=1)
    for position, party in enumerate(["S", "M", "S", "S"]):
        VoteRecord.objects.create(vote=vote, position=position, member_name=f"Ledamot {position}", party_code=party, stance="ja")
    page = client.get("/rostningar/?kommun=uppsala-kommun").content.decode()
    assert page.count('<option value="S">') == page.count('<option value="M">') == 1
