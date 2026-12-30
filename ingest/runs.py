"""The log of ingestion runs, shown on the site's status page."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .db import insert, now


@dataclass
class Run:
    id: int
    status: str = "running"
    error_summary: str = ""
    meetings_seen: int = 0
    documents_seen: int = 0
    documents_created: int = 0
    versions_created: int = 0
    failures: int = 0

    def save(self, db: sqlite3.Connection) -> None:
        """Store the counts so far."""
        db.execute(
            """UPDATE core_ingestionrun SET meetings_seen = ?, documents_seen = ?, documents_created = ?,
                 versions_created = ?, failures = ? WHERE id = ?""",
            (self.meetings_seen, self.documents_seen, self.documents_created, self.versions_created, self.failures, self.id),
        )

    def __str__(self) -> str:
        return (
            f"Run {self.id} [{self.status}]: meetings={self.meetings_seen} docs seen={self.documents_seen} "
            f"created={self.documents_created} versions={self.versions_created} failures={self.failures}"
        )


def begin_run(db: sqlite3.Connection, scope: str) -> Run:
    # A run that died without closing is recorded as failed, never silently overwritten.
    db.execute(
        "UPDATE core_ingestionrun SET status = 'failed', error_summary = ?, finished_at = ? WHERE status = 'running'",
        ("Processen avslutades utan att stänga run (troligen krasch).", now()),
    )
    return Run(insert(db, "core_ingestionrun", scope=scope, started_at=now()))


def finish_run(db: sqlite3.Connection, run: Run, error: str | None = None) -> None:
    """error: why the run could not be completed. Single failures are counted in the run."""
    run.status = "failed" if error else "partial" if run.failures else "success"
    run.error_summary = (error or run.error_summary)[:2000]
    run.save(db)
    db.execute(
        "UPDATE core_ingestionrun SET status = ?, error_summary = ?, finished_at = ? WHERE id = ?",
        (run.status, run.error_summary, now(), run.id),
    )
