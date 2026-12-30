"""The command line: python -m ingest <command>. Lists the commands with --help."""

from __future__ import annotations

import argparse
import datetime
import logging
import random
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config, links, pipeline
from .adapters import ADAPTERS, select_adapters
from .db import connect
from .locking import IngestionLock
from .runs import Run

Options = argparse.Namespace


class CommandError(Exception):
    """Ends the command with a message and exit code 1."""


def _ingest(db: sqlite3.Connection, scope: str, work: Callable[[Run], dict | None]) -> dict | None:
    """Do the work as a logged run. Returns what the work returned."""
    run = pipeline.begin_run(db, scope)
    try:
        result = work(run)
    except Exception as exc:
        pipeline.finish_run(db, run, error=f"{type(exc).__name__}: {exc}")
        raise CommandError(f"{scope} failed: {exc}") from exc
    pipeline.finish_run(db, run)
    print(run)
    return result


def _adapters(source: str | None):
    try:
        return select_adapters(source)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _extract_all(db: sqlite3.Connection, run: Run) -> None:
    pipeline.process_versions(db, run=run)
    pipeline.extract_votes(db, run=run)
    pipeline.extract_decisions(db, run=run)
    pipeline.build_cases(db)
    pipeline.classify_content(db, run=run)


# --- Commands. The first line of each docstring is its help text. --------------


def seed_sources(db: sqlite3.Connection, options: Options) -> None:
    """Add the configured municipalities and bodies. Can be repeated."""
    for adapter in ADAPTERS:
        body_id = pipeline.ensure_source(db, adapter)
        print(f"Source ready: {adapter.source_key()} (id={body_id})")


def discover_meetings(db: sqlite3.Connection, options: Options) -> None:
    """Find meetings and documents in a period, and download new PDFs.

    Without a period: this year so far. Sources that have not changed add nothing."""
    today = datetime.date.today()
    start, end = datetime.date(today.year, 1, 1), today
    if options.year:
        start, end = datetime.date(options.year, 1, 1), datetime.date(options.year, 12, 31)
    elif options.start and options.end:
        start, end = options.start, options.end
    adapters = _adapters(options.source)

    def work(run: Run) -> None:
        for adapter in adapters:
            pipeline.run_discovery(
                db, adapter, start, end,
                download=not options.no_download, refresh=options.refresh, run=run, limit_meetings=options.limit_meetings,
            )

    _ingest(db, f"{options.source or 'all'} discover {start}..{end}{' refresh' if options.refresh else ''}", work)


def backfill(db: sqlite3.Connection, options: Options) -> None:
    """Collect a whole year: meetings, documents, texts, votes, decisions, cases and topics."""
    start, end = datetime.date(options.year, 1, 1), datetime.date(options.year, 12, 31)
    adapters = _adapters(options.source)

    def work(run: Run) -> None:
        for adapter in adapters:
            pipeline.run_discovery(db, adapter, start, end, run=run, limit_meetings=options.limit_meetings)
        _extract_all(db, run)

    _ingest(db, f"{options.source or 'all'} backfill {options.year}", work)


def ingest_recent(db: sqlite3.Connection, options: Options) -> None:
    """Visit the last days' meetings again, for new and corrected documents. For cron.

    Downloads their documents again, then extracts and parses what is new."""
    end = datetime.date.today()
    start = end - datetime.timedelta(days=options.days)
    adapters = _adapters(options.source)

    def work(run: Run) -> None:
        for adapter in adapters:
            pipeline.run_discovery(db, adapter, start, end, refresh=True, run=run)
        _extract_all(db, run)

    _ingest(db, f"{options.source or 'all'} recent {start}..{end} refresh", work)


def process_versions(db: sqlite3.Connection, options: Options) -> None:
    """Turn stored PDFs into text. Use --status processed to do it again."""

    def work(run: Run) -> None:
        pipeline.process_versions(
            db, run=run, version_ids=options.version_id, document_id=options.document_id,
            status=options.status, limit=options.limit, force=options.status == "processed",
        )

    _ingest(db, f"process status={options.status}", work)


def extract_votes(db: sqlite3.Connection, options: Options) -> None:
    """Parse votes from the protocols not yet read by the current parser."""

    def work(run: Run) -> dict:
        return pipeline.extract_votes(
            db, run=run, version_ids=options.version_id, document_id=options.document_id,
            limit=options.limit, force=options.force,
        )

    stats = _ingest(db, "extract votes", work)
    print("Röstningar: {versions} versioner, {votes} omröstningar, {records} namngivna röster, {failures} fel.".format(**stats))


def extract_decisions(db: sqlite3.Connection, options: Options) -> None:
    """Parse decisions from the protocols not yet read by the current parser."""

    def work(run: Run) -> dict:
        return pipeline.extract_decisions(
            db, run=run, version_ids=options.version_id, document_id=options.document_id,
            limit=options.limit, force=options.force,
        )

    stats = _ingest(db, "extract decisions", work)
    print("Beslut: {versions} versioner, {decisions} beslut, {failures} fel.".format(**stats))


def build_cases(db: sqlite3.Connection, options: Options) -> None:
    """Connect documents to cases by diarienummer, or by title. Rebuilds every link."""
    stats = pipeline.build_cases(db)
    print("Ärenden: {cases} ärenden, {links} dokumentlänkar, {paired} parade via titel.".format(**stats))


def classify_content(db: sqlite3.Connection, options: Options) -> None:
    """Give decisions, motions, interpellations and questions a topic.

    Examples in ingest/labels.json guide the choice; changed examples give new topics."""
    stats = _ingest(db, "classify content", lambda run: pipeline.classify_content(db, run=run, force=options.force))
    print("Ämnestaggar: {topics} ämnen, {tagged} taggade, {skipped} redan aktuella, {failures} fel.".format(**stats))


def retry_failed(db: sqlite3.Connection, options: Options) -> None:
    """Try failed downloads and failed text extraction again."""

    def work(run: Run) -> dict:
        return pipeline.retry_failed(db, run=run, document_id=options.document_id, process=not options.no_process)

    stats = _ingest(db, "retry-failed", work)
    print("{redownloaded} downloads tried again, {requeued} extractions queued again.".format(**stats))


def check_links(db: sqlite3.Connection, options: Options) -> None:
    """Check that the links to the municipalities' PDFs work, and that no file has changed size."""
    found = [
        (row["original_url"], row["size_bytes"])
        for row in db.execute(
            """SELECT v.original_url, v.size_bytes FROM core_document d
               JOIN core_documentversion v ON v.id = d.current_version_id ORDER BY d.id"""
        )
    ]
    if options.sample:
        found = random.sample(found, min(options.sample, len(found)))
    problems = links.check_all(found)
    for url, problem in problems:
        print(f"{problem}: {url}")
    if problems:
        raise CommandError(f"{len(problems)} of {len(found)} links need attention.")
    print(f"All {len(found)} links work.")


def backup_database(db: sqlite3.Connection, options: Options) -> None:
    """Copy the database, while it is in use, and the extracted texts (data/derived/)."""
    result = pipeline.backup_database(options.dest, include_originals=options.originals, include_derived=not options.no_derived)
    for what, path in result.items():
        if path:
            print(f"{what.capitalize()} backup: {path}")


# --- Arguments -----------------------------------------------------------------

# These only read, or do too little to be in the way of a run.
WITHOUT_LOCK = {seed_sources, check_links, backup_database}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ingest", description="Collects and parses the municipalities' documents.")
    commands = parser.add_subparsers(metavar="command", required=True)

    def command(function: Callable[[sqlite3.Connection, Options], None]) -> argparse.ArgumentParser:
        sub = commands.add_parser(function.__name__, help=function.__doc__.splitlines()[0], description=function.__doc__)
        sub.set_defaults(function=function)
        return sub

    def source(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--source", help="Municipality or municipality/body, such as uppsala-kommun/kommunfullmaktige (default: all).")

    def selection(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--limit", type=int, help="At most this many versions.")
        sub.add_argument("--document-id", type=int)
        sub.add_argument("--version-id", type=int, nargs="+")

    date = datetime.date.fromisoformat
    command(seed_sources)

    sub = command(discover_meetings)
    sub.add_argument("--year", type=int, help="A calendar year, instead of --start and --end.")
    sub.add_argument("--start", type=date, metavar="YYYY-MM-DD")
    sub.add_argument("--end", type=date, metavar="YYYY-MM-DD")
    sub.add_argument("--no-download", action="store_true", help="Only read the pages, do not download PDFs.")
    sub.add_argument("--refresh", action="store_true", help="Download known documents again, to find corrections.")
    sub.add_argument("--limit-meetings", type=int)
    source(sub)

    sub = command(backfill)
    sub.add_argument("--year", type=int, default=config.BACKFILL_YEAR, help="Default: %(default)s.")
    sub.add_argument("--limit-meetings", type=int)
    source(sub)

    sub = command(ingest_recent)
    sub.add_argument("--days", type=int, default=config.RECENT_WINDOW_DAYS, help="Default: %(default)s.")
    source(sub)

    sub = command(process_versions)
    selection(sub)
    sub.add_argument("--status", default="pending", choices=["pending", "processed", "failed"], help="Which versions (default: %(default)s).")

    for function in (extract_votes, extract_decisions):
        sub = command(function)
        selection(sub)
        sub.add_argument("--force", action="store_true", help="Also versions already read by the current parser.")

    command(build_cases)
    command(classify_content).add_argument("--force", action="store_true", help="Also what already has a topic.")

    sub = command(retry_failed)
    sub.add_argument("--document-id", type=int)
    sub.add_argument("--no-process", action="store_true", help="Only queue the extractions, do not run them now.")

    command(check_links).add_argument("--sample", type=int, help="Check this many links, picked at random, instead of all.")

    sub = command(backup_database)
    sub.add_argument("--dest", type=Path, default=config.BASE_DIR / "backups")
    sub.add_argument("--originals", action="store_true", help="Also copy the original PDFs.")
    sub.add_argument("--no-derived", action="store_true", help="Leave out the extracted texts.")
    return parser


def _set_up_logging() -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    file = RotatingFileHandler(config.LOG_DIR / "app.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO, format="{asctime} {levelname} {name}: {message}", style="{", handlers=[logging.StreamHandler(), file]
    )
    logging.getLogger("ingest").setLevel(logging.DEBUG)


def main(arguments: list[str] | None = None) -> None:
    options = _parser().parse_args(arguments)
    _set_up_logging()
    try:
        if options.function in WITHOUT_LOCK:
            with closing(connect()) as db:
                options.function(db, options)
            return
        with IngestionLock(config.LOCK_PATH) as acquired:
            if not acquired:
                raise CommandError(f"Another ingestion run is active ({config.LOCK_PATH}).")
            with closing(connect()) as db:
                options.function(db, options)
    except (CommandError, RuntimeError) as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
