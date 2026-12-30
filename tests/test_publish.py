"""Export of the public site's shells and database (website/publish.py)."""

import sqlite3

import pytest
from django.test import RequestFactory

from core.models import Authority
from website import publish, views


def test_split_text_keeps_the_text_and_the_limit():
    text = "Åtgärd 'a' … " * 500
    parts = publish.split_text(text, limit=1000)
    assert "".join(parts) == text
    assert all(len(publish.quote(part).encode()) <= 1002 for part in parts)


def test_insert_statements_stay_within_the_limit_and_round_trip():
    rows = [(i, "o'clock; \n" * 900, None) for i in range(40)]
    statements = list(publish.insert_statements("t", rows))
    assert len(statements) > 1
    assert all(len(s.encode()) <= publish.MAX_STATEMENT_BYTES for s in statements)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t(a, b, c)")
    for statement in statements:
        db.execute(statement)
    assert db.execute("SELECT * FROM t").fetchall() == rows


def test_long_documents_become_one_index_row():
    db = sqlite3.connect(":memory:")
    db.executescript(publish.SCHEMA)
    text = "detaljplan för 'Gränby' " * 20_000
    statements = list(publish.index_statements([(7, "Titel", text)]))
    assert all(len(s.encode()) <= 100_000 for s in statements)
    for statement in statements:
        db.execute(statement)
    assert db.execute("SELECT rowid, title, text FROM fts").fetchall() == [(7, "Titel", text)]
    assert db.execute("SELECT COUNT(*) FROM chunk").fetchone() == (0,)


def test_documents_too_large_for_d1_are_refused():
    with pytest.raises(ValueError, match="version 7 is too large"):
        list(publish.index_statements([(7, "Titel", "x" * 2_000_000)]))


@pytest.mark.django_db
def test_shells_have_empty_slots_and_no_admin_link(tmp_path):
    Authority.objects.create(name="Uppsala kommun", slug="uppsala-kommun")
    assert publish.export_assets(tmp_path) == 4
    shell = (tmp_path / "_shell" / "votes-uppsala-kommun.txt").read_text()
    for name in ("total", "records", "rows", "pagination"):
        assert f"<!--slot:{name}--><!--/slot:{name}-->" in shell
    assert "/admin/" not in shell
    assert (tmp_path / "static" / "css" / "site.css").exists()


@pytest.mark.django_db
def test_local_pages_keep_the_admin_link():
    assert b'href="/admin/"' in views.votes_view(RequestFactory().get("/")).content
