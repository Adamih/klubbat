"""The database file: schema, upgrades, conversion, and the commands' use of it."""

import re
import sqlite3

import pytest

from ingest import config, convert, db, pipeline
from ingest.__main__ import main


def test_stored_time():
    pattern = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6}"
    assert re.fullmatch(pattern, db.now())


def test_defaults_have_the_same_form(data):
    [(created,)] = data.db.execute("SELECT created_at FROM core_authority").fetchall()
    assert len(created) == len(db.now()) and created <= db.now()


def test_deleting_a_document_removes_what_belongs_to_it(data):
    document, version = data.add_document("protokoll", "Protokoll", "text", page=1)
    values = {"document_version_id": version, "sequence": 1, "parser_version": "1"}
    decision = data.add("core_decision", decision_text="Bifall", **values)
    vote = data.add("core_vote", decision_id=decision, **values)
    data.add("core_voterecord", vote_id=vote, position=1, member_name="Anna Ek", party_code="S", stance="ja")
    data.db.execute("DELETE FROM core_decision")
    assert data.one("SELECT decision_id FROM core_vote") is None  # the vote stays
    data.db.execute("DELETE FROM core_document")
    for table in ("documentversion", "documentassociation", "documentpage", "vote", "voterecord"):
        assert data.count(f"core_{table}") == 0, table
    assert data.count("core_meeting") == 1
    with pytest.raises(sqlite3.IntegrityError):
        data.add("core_documentversion", document_id=99, original_url="x")


def test_a_failed_transaction_leaves_nothing(data):
    with pytest.raises(ZeroDivisionError), db.transaction(data.db):
        data.add("core_topic", slug="a", label="A")
        1 / 0
    assert data.count("core_topic") == 0
    with db.transaction(data.db):
        data.add("core_topic", slug="a", label="A")
    assert data.count("core_topic") == 1


def test_later_schema_files_are_applied_once(data, monkeypatch, tmp_path):
    for file in db.SCHEMA_DIR.glob("*.sql"):
        (tmp_path / file.name).write_text(file.read_text())
    monkeypatch.setattr(db, "SCHEMA_DIR", tmp_path)
    (tmp_path / "002_extra.sql").write_text("ALTER TABLE core_topic ADD COLUMN colour TEXT;")
    for _ in range(2):
        database = db.connect()
        assert database.execute("PRAGMA user_version").fetchone()[0] == 2
        database.close()
    # One that fails changes nothing.
    (tmp_path / "003_broken.sql").write_text("CREATE TABLE extra (id INTEGER); CREATE TABLE core_topic (id INTEGER);")
    with pytest.raises(sqlite3.OperationalError):
        db.connect()
    assert data.one("SELECT COUNT(*) FROM sqlite_master WHERE name = 'extra'") == 0
    assert data.one("PRAGMA user_version") == 2


@pytest.fixture
def old_database():
    """As Django left it, as far as the conversion can tell: other column orders and tables."""
    config.DATA_DIR.mkdir()
    old = sqlite3.connect(config.DATABASE)
    schema = (db.SCHEMA_DIR / "001_initial.sql").read_text()
    old.executescript(schema.replace("ON DELETE CASCADE", "").replace("    slug TEXT NOT NULL UNIQUE,\n    label TEXT NOT NULL,", "    label TEXT NOT NULL,\n    slug TEXT NOT NULL UNIQUE,"))
    old.executescript("""
        CREATE TABLE core_labelledexample (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE auth_user (id INTEGER PRIMARY KEY AUTOINCREMENT);
        INSERT INTO auth_user DEFAULT VALUES;
        INSERT INTO core_topic (slug, label) VALUES ('skola', 'Skola'), ('trafik', 'Trafik');
        DELETE FROM core_topic WHERE slug = 'trafik';
    """)
    yield old
    old.close()


def test_conversion(old_database, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="ingest.convert"):
        db.connect()
    with pytest.raises(SystemExit, match="ingest.convert"):
        main(["build_cases"])
    old_database.close()
    convert.main()
    new = db.connect()
    assert [tuple(row) for row in new.execute("SELECT id, slug, label FROM core_topic")] == [(1, "skola", "Skola")]
    assert db.insert(new, "core_topic", slug="ny", label="Ny") == 3  # 2 has been used
    assert not new.execute("SELECT 1 FROM sqlite_master WHERE name IN ('auth_user', 'core_labelledexample')").fetchall()
    new.close()
    assert len(list((tmp_path / "backups").glob("*.sqlite3"))) == 1
    with pytest.raises(SystemExit, match="already converted"):
        convert.main()


def test_conversion_does_not_lose_labelled_examples(old_database, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    old_database.execute("INSERT INTO core_labelledexample (title) VALUES ('Skola')")
    old_database.commit()
    before = config.DATABASE.read_bytes()
    with pytest.raises(RuntimeError, match="1 labelled examples"):
        convert.main()
    assert config.DATABASE.read_bytes() == before


def test_a_command_records_its_failure_and_releases_the_lock(data, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("trasig")

    monkeypatch.setattr(pipeline, "extract_votes", fail)
    with pytest.raises(SystemExit, match="trasig"):
        main(["extract_votes"])
    last = "SELECT status, error_summary FROM core_ingestionrun ORDER BY id DESC LIMIT 1"
    assert data.one(last) == ("failed", "ValueError: trasig")
    assert not config.LOCK_PATH.exists()


def test_commands_wait_for_no_one(data, monkeypatch):
    config.LOCK_PATH.write_text("1")  # a process that is always running
    with pytest.raises(SystemExit, match="Another ingestion run"):
        main(["build_cases"])
    main(["seed_sources"])  # needs no lock
