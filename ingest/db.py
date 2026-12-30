"""The database: one SQLite file, made and upgraded from schema/*.sql."""

from __future__ import annotations

import datetime
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA_DIR = Path(__file__).parent / "schema"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database, creating or upgrading it first if needed.

    Each statement is its own transaction, unless inside transaction().
    """
    path = path or config.DATABASE
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, autocommit=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 10000")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = NORMAL")
    try:
        _upgrade(db)
    except BaseException:
        db.close()
        raise
    return db


def _upgrade(db: sqlite3.Connection) -> None:
    """Apply the schema files that this database has not had yet."""
    applied = db.execute("PRAGMA user_version").fetchone()[0]
    if applied == 0 and db.execute("SELECT 1 FROM sqlite_master WHERE name = 'core_document'").fetchone():
        raise RuntimeError("The database is from before ingest/. Convert it first: python -m ingest.convert")
    for file in sorted(SCHEMA_DIR.glob("*.sql")):
        number = int(file.name.split("_")[0])
        if number > applied:
            try:
                db.executescript(f"BEGIN;\n{file.read_text(encoding='utf-8')}\nPRAGMA user_version = {number};\nCOMMIT;")
            except sqlite3.Error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise


@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[None]:
    """All or nothing. Keep it short: others cannot write meanwhile."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def insert(db: sqlite3.Connection, table: str, **values) -> int:
    """Add a row; returns its id."""
    sql = f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})"
    return db.execute(sql, tuple(values.values())).lastrowid


def now() -> str:
    """The time as it is stored: UTC, such as 2026-10-14 21:15:34.194115."""
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
