"""Convert a database made by the Django version of this project. Used once.

    python -m ingest.convert

Writes a new file from schema/, copies every table with its ids, checks the
result, and puts it in place of data/db.sqlite3. The old file is kept in backups/.
"""

from __future__ import annotations

import datetime
import os
import sqlite3
import sys
from pathlib import Path

from . import config
from .db import SCHEMA_DIR
from .locking import IngestionLock


def convert(old: Path, new: Path) -> dict[str, int]:
    """Make new from old, which is only read. Returns the number of rows per table."""
    db = sqlite3.connect(new, autocommit=True, uri=True)
    try:
        # The first version: this is what the old database corresponds to.
        db.executescript((SCHEMA_DIR / "001_initial.sql").read_text(encoding="utf-8"))
        db.execute("ATTACH ? AS old", (f"{old.resolve().as_uri()}?mode=ro",))
        examples = db.execute("SELECT COUNT(*) FROM old.core_labelledexample").fetchone()[0]
        if examples:
            raise RuntimeError(f"Move the {examples} labelled examples to ingest/labels.json first")
        tables = [name for (name,) in db.execute("SELECT name FROM main.sqlite_master WHERE type = 'table' AND name LIKE 'core\\_%' ESCAPE '\\'")]
        rows = {}
        db.execute("BEGIN")
        for table in tables:
            columns = ", ".join(row[1] for row in db.execute(f"PRAGMA main.table_info({table})"))
            db.execute(f"INSERT INTO main.{table} ({columns}) SELECT {columns} FROM old.{table} ORDER BY id")
            different = db.execute(
                f"SELECT COUNT(*) FROM (SELECT {columns} FROM old.{table} EXCEPT SELECT {columns} FROM main.{table})"
            ).fetchone()[0]
            counts = [db.execute(f"SELECT COUNT(*) FROM {schema}.{table}").fetchone()[0] for schema in ("old", "main")]
            if different or counts[0] != counts[1]:
                raise RuntimeError(f"{table} was not copied correctly: {counts}, {different} rows differ")
            rows[table] = counts[1]
        # Ids of deleted rows must not be used again.
        db.execute("DELETE FROM main.sqlite_sequence")
        db.execute("INSERT INTO main.sqlite_sequence SELECT name, seq FROM old.sqlite_sequence WHERE name IN (SELECT name FROM main.sqlite_master)")
        db.execute("PRAGMA user_version = 1")
        db.execute("COMMIT")
        db.execute("DETACH old")
        if broken := db.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError(f"References that lead nowhere: {broken[:5]}")
        if (result := db.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
            raise RuntimeError(f"The new database is damaged: {result}")
        return rows
    finally:
        db.close()


def main() -> None:
    old = config.DATABASE
    if not old.exists():
        sys.exit(f"{old} does not exist.")
    with IngestionLock(config.LOCK_PATH) as acquired:
        if not acquired:
            sys.exit("Another ingestion run is active (data/ingestion.lock).")
        source = sqlite3.connect(old)
        if source.execute("PRAGMA user_version").fetchone()[0]:
            sys.exit(f"{old} is already converted.")
        # Taken with SQLite's own backup, which includes what is still in the -wal file.
        backups = config.BASE_DIR / "backups"
        backups.mkdir(exist_ok=True)
        backup = backups / f"db-before-ingest-{datetime.datetime.now():%Y%m%d-%H%M%S}.sqlite3"
        target = sqlite3.connect(backup)
        source.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")  # one file, without -wal and -shm
        target.close()
        new = old.with_name("db.new.sqlite3")
        new.unlink(missing_ok=True)
        rows = convert(backup, new)
        # Closing the last connection empties and removes the -wal file.
        source.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        source.close()
        if Path(f"{old}-wal").exists():
            new.unlink()
            sys.exit("The database is in use by another program. Close it and try again.")
        os.replace(new, old)
    for table, count in rows.items():
        print(f"{table}: {count} rows")
    print(f"Converted {old}. The old database is {backup}.")


if __name__ == "__main__":
    main()
