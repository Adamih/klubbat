"""Ingestion orchestration: discovery, downloading, IR extraction, parsing.

Rules enforced here:
- Extraction and OCR never run inside database write transactions.
- Write transactions are short (one meeting / one version / one document at a time).
- Re-running on unchanged sources creates nothing new (idempotent).
- A hash identifies file content, never the logical document.
- A disappeared link never deletes previously collected material.

Stage A renders each stored PDF into structured markdown with xberg (cached in
a sidecar keyed on sha256 and stamped with IR_VERSION). Stage C parses votes
and decisions from the markdown, then stitches cases by diarienummer. Parsed
rows reference the document version only — page/part-level association is
deferred; the IR sidecar keeps per-page text so it can be reintroduced later
without re-paying extraction.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import agenda_links, classify, config, decisions, ir, protocols, votes
from .adapters.base import DocumentRef, MeetingSnapshot, SourceAdapter
from .cases import build_cases
from .db import insert, now, transaction
from .fetch import Fetcher, FetchError, looks_like_pdf
from .runs import Run, begin_run, finish_run

log = logging.getLogger(__name__)

classify_content = classify.classify_content


# --- Meetings and documents ---------------------------------------------------


def ensure_source(db: sqlite3.Connection, adapter: type[SourceAdapter]) -> int:
    """The id of the adapter's body, which is added if it is new."""
    authority = adapter.authority
    db.execute(
        "INSERT INTO core_authority (slug, name, kind) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
        (authority["slug"], authority["name"], authority["kind"]),
    )
    db.execute(
        """INSERT INTO core_body (authority_id, slug, name, source_url, seat_count)
           SELECT id, ?, ?, ?, ? FROM core_authority WHERE slug = ? ON CONFLICT DO NOTHING""",
        (adapter.slug, adapter.body_name, getattr(adapter, "body_source_url", ""), adapter.seat_count, authority["slug"]),
    )
    sql = "SELECT b.id FROM core_body b JOIN core_authority a ON a.id = b.authority_id WHERE a.slug = ? AND b.slug = ?"
    return db.execute(sql, (authority["slug"], adapter.slug)).fetchone()["id"]


def _resolve_item(items: list[sqlite3.Row], number: int | None) -> int | None:
    """The item with this number, else the range ("7-12.") that it is in."""
    if number is None:
        return None
    numbered = [item for item in items if item["agenda_number"] is not None]
    for item in numbered:
        if item["agenda_number"] == number:
            return item["id"]
    for item in numbered:
        if item["agenda_number_end"] is not None and item["agenda_number"] <= number <= item["agenda_number_end"]:
            return item["id"]
    return None


def _find_document(db: sqlite3.Connection, body_id: int, ref: DocumentRef) -> int | None:
    """The document behind a published link: by URL, else by content key."""
    row = db.execute("SELECT id FROM core_document WHERE primary_source_url = ?", (ref.url,)).fetchone()
    if row is None and ref.content_key:
        row = db.execute(
            """SELECT d.id FROM core_document d JOIN core_documentassociation a ON a.document_id = d.id
               JOIN core_meeting m ON m.id = a.meeting_id
               WHERE d.content_key = ? AND m.body_id = ? ORDER BY d.id LIMIT 1""",
            (ref.content_key, body_id),
        ).fetchone()
    return row and row["id"]


def _persist_meeting(db: sqlite3.Connection, body_id: int, snapshot: MeetingSnapshot, run: Run) -> dict[int, DocumentRef]:
    """Add or update one meeting. Returns its documents: id -> the link to download."""
    links: dict[int, DocumentRef] = {}
    with transaction(db):
        meeting_id = db.execute(
            """INSERT INTO core_meeting (body_id, source_url, date, title, first_seen_at, last_seen_at)
               VALUES (?1, ?2, ?3, ?4, ?5, ?5)
               ON CONFLICT (body_id, source_url) DO UPDATE
               SET date = excluded.date, title = excluded.title, last_seen_at = excluded.last_seen_at
               RETURNING id""",
            (body_id, snapshot.source_url, snapshot.date.isoformat(), snapshot.title, now()),
        ).fetchone()["id"]

        items = []
        for ref in snapshot.agenda_items:
            # Known by its number, or by its title when it has none.
            sql = """SELECT id, agenda_number, agenda_number_end FROM core_agendaitem
                     WHERE meeting_id = ?1 AND agenda_number IS ?2 AND (?2 IS NOT NULL OR title = ?3) ORDER BY id"""
            known = (meeting_id, ref.agenda_number, ref.title)
            if db.execute(sql, known).fetchone() is None:
                end = ref.agenda_number_end if ref.agenda_number is not None else None
                insert(
                    db, "core_agendaitem",
                    meeting_id=meeting_id, agenda_number=ref.agenda_number, agenda_number_end=end, title=ref.title,
                )
            items.append(db.execute(sql, known).fetchone())

        for ref in snapshot.documents:
            document_id = _find_document(db, body_id, ref)
            if document_id is None:
                document_id = insert(
                    db, "core_document",
                    primary_source_url=ref.url, title=ref.title, doc_type=ref.doc_type, content_key=ref.content_key,
                )
                run.documents_created += 1
            run.documents_seen += 1
            db.execute(
                """INSERT INTO core_documentassociation (document_id, meeting_id, agenda_item_id, source_context)
                   SELECT ?1, ?2, ?3, ?4 WHERE NOT EXISTS (
                     SELECT 1 FROM core_documentassociation
                     WHERE document_id = ?1 AND meeting_id = ?2 AND agenda_item_id IS ?3)""",
                (document_id, meeting_id, _resolve_item(items, ref.agenda_number), ref.source_context),
            )
            # One link per document is enough to download it.
            links.setdefault(document_id, ref)
        run.meetings_seen += 1
        run.save(db)

    # Snapshot files are written outside the transaction; nothing is deleted on re-crawl.
    _write_snapshot(meeting_id, snapshot)
    return links


def _write_snapshot(meeting_id: int, snapshot: MeetingSnapshot) -> None:
    directory = config.SNAPSHOTS_DIR / str(meeting_id)
    directory.mkdir(parents=True, exist_ok=True)
    fetched = datetime.datetime.now(datetime.UTC)
    stamp = fetched.strftime("%Y%m%dT%H%M%S")
    (directory / f"{stamp}.html").write_bytes(snapshot.html)
    meta = {
        "url": snapshot.source_url,
        "fetched_at": fetched.isoformat(),
        "title": snapshot.title,
        "date": snapshot.date.isoformat(),
        "documents_found": len(snapshot.documents),
    }
    (directory / f"{stamp}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


# --- Downloads -----------------------------------------------------------------


def _download_one(url: str, fetcher: Fetcher) -> dict:
    """Worker: download + validate + hash + content-addressed store. No DB access."""
    try:
        result = fetcher.get(url)
        if len(result.content) > config.MAX_DOWNLOAD_BYTES:
            return {"ok": False, "url": url, "error": f"file exceeds MAX_DOWNLOAD_BYTES ({len(result.content)} bytes)"}
        if not looks_like_pdf(result.content):
            return {"ok": False, "url": url, "error": "content is not a valid PDF"}
        sha = hashlib.sha256(result.content).hexdigest()
        stored_path = f"{sha[:2]}/{sha}.pdf"
        destination = config.ORIGINALS_DIR / stored_path
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            tmp = destination.with_suffix(".part")
            tmp.write_bytes(result.content)
            os.replace(tmp, destination)
        return {"ok": True, "url": url, "sha256": sha, "stored_path": stored_path, "size": len(result.content)}
    except FetchError as exc:
        return {"ok": False, "url": url, "error": str(exc)[:300]}
    except OSError as exc:
        return {"ok": False, "url": url, "error": f"storage error: {exc!r}"[:300]}


def download_documents(
    db: sqlite3.Connection, links: list[tuple[int, str, str | None]], fetcher: Fetcher, *, refresh: bool, run: Run
) -> None:
    """Download (document id, URL, revision label) links concurrently. Documents
    whose file is already stored are only downloaded again with refresh."""
    if not refresh:
        stored = {row["document_id"] for row in db.execute("SELECT document_id FROM core_documentversion WHERE sha256 IS NOT NULL")}
        links = [link for link in links if link[0] not in stored]
    if not links:
        return
    with ThreadPoolExecutor(max_workers=config.DOWNLOAD_CONCURRENCY) as pool:
        futures = {pool.submit(_download_one, link[1], fetcher): link for link in links}
        for future in as_completed(futures):
            document_id, url, label = futures[future]
            outcome = future.result()
            with transaction(db):
                if outcome["ok"]:
                    _store_version(db, document_id, url, label, outcome, run)
                else:
                    _store_failed_download(db, document_id, url, outcome["error"])
                    run.failures += 1
                    log.error("Download failed: %s: %s", url, outcome["error"])
                run.save(db)


def _failed_download(db: sqlite3.Connection, document_id: int, url: str) -> int | None:
    """The version that an earlier failed download of the URL left behind."""
    sql = "SELECT id FROM core_documentversion WHERE document_id = ? AND original_url = ? AND sha256 IS NULL ORDER BY id LIMIT 1"
    row = db.execute(sql, (document_id, url)).fetchone()
    return row and row["id"]


def _store_failed_download(db: sqlite3.Connection, document_id: int, url: str, error: str) -> None:
    version_id = _failed_download(db, document_id, url) or insert(
        db, "core_documentversion", document_id=document_id, original_url=url
    )
    sql = "UPDATE core_documentversion SET processing_status = 'failed', processing_error = ? WHERE id = ?"
    db.execute(sql, (error, version_id))


def _store_version(db: sqlite3.Connection, document_id: int, url: str, label: str | None, file: dict, run: Run) -> None:
    """Record a downloaded file as the document's current version."""
    row = db.execute(
        "SELECT id FROM core_documentversion WHERE document_id = ? AND sha256 = ?", (document_id, file["sha256"])
    ).fetchone()
    if row:
        version_id = row["id"]
    else:
        version_id = _failed_download(db, document_id, url) or insert(
            db, "core_documentversion", document_id=document_id, original_url=url
        )
        run.versions_created += 1
    # Unchanged bytes that are already extracted stay processed.
    db.execute(
        """UPDATE core_documentversion SET original_url = ?, sha256 = ?, stored_path = ?, size_bytes = ?, retrieved_at = ?,
             source_revision_label = ?, processing_status = iif(processing_status = 'processed', 'processed', 'pending')
           WHERE id = ?""",
        (url, file["sha256"], file["stored_path"], file["size"], retrieved := now(), label, version_id),
    )
    db.execute(
        """UPDATE core_document SET current_version_id = ?1, last_seen_at = ?2 WHERE id = ?3 AND NOT EXISTS (
             SELECT 1 FROM core_documentversion v
             WHERE v.id = current_version_id AND coalesce(v.retrieved_at, v.created_at) > ?2)""",
        (version_id, retrieved, document_id),
    )


def run_discovery(
    db: sqlite3.Connection,
    adapter_cls: type[SourceAdapter],
    start: datetime.date,
    end: datetime.date,
    *,
    download: bool = True,
    refresh: bool = False,
    run: Run,
    limit_meetings: int | None = None,
) -> None:
    body_id = ensure_source(db, adapter_cls)
    with Fetcher() as fetcher:
        adapter = adapter_cls(fetcher)
        try:
            urls = adapter.discover_meeting_urls(start, end)
        except FetchError as exc:
            log.error("Meeting discovery failed: %s", exc)
            run.failures += 1
            run.error_summary = f"discovery failed: {exc!r}"
            return
        log.info("Discovered %d meetings in %s..%s", len(urls), start, end)
        for url in urls[: limit_meetings or None]:
            try:
                snapshot = adapter.fetch_meeting(url)
            except FetchError as exc:
                log.error("Meeting page fetch failed (%s): %s", url, exc)
                run.failures += 1
                continue
            if snapshot.date is None:
                log.error("Could not parse meeting date from %s; skipping", url)
                run.failures += 1
                continue
            try:
                links = _persist_meeting(db, body_id, snapshot, run)
            except Exception:
                log.exception("Persisting meeting failed: %s", url)
                run.failures += 1
                continue
            if download:
                found = [(document_id, ref.url, ref.revision_label) for document_id, ref in links.items()]
                download_documents(db, found, fetcher, refresh=refresh, run=run)


# --- Text (stage A) ------------------------------------------------------------


def _chosen(version_ids: list[int] | None, document_id: int | None) -> tuple[str, list]:
    """Condition on core_documentversion v for the command line's selection."""
    sql, values = "", []
    if version_ids:
        sql += " AND v.id IN (SELECT value FROM json_each(?))"
        values.append(json.dumps(version_ids))
    if document_id:
        sql += " AND v.document_id = ?"
        values.append(document_id)
    return sql, values


def process_versions(
    db: sqlite3.Connection,
    *,
    run: Run,
    version_ids: list[int] | None = None,
    document_id: int | None = None,
    status: str = "pending",
    limit: int | None = None,
    force: bool = False,
) -> None:
    """Stage A: render stored versions into IR markdown (xberg).

    Selection is by processing status; a version already stamped with the
    current IR version is skipped unless force=True. One failure is recorded
    and does not abort the run.
    """
    chosen, values = _chosen(version_ids, document_id)
    versions = db.execute(
        f"""SELECT v.id, v.sha256, v.stored_path FROM core_documentversion v
            WHERE v.processing_status = ? AND v.stored_path <> '' AND (? OR v.ir_version IS NOT ?){chosen}
            ORDER BY v.id LIMIT ?""",
        (status, force, ir.IR_VERSION, *values, limit or -1),
    ).fetchall()
    for version in versions:
        source_path = config.ORIGINALS_DIR / version["stored_path"]
        if not source_path.exists():
            _mark_failed(db, version["id"], f"stored file missing: {version['stored_path']}", run)
            continue
        try:
            result = ir.cached_ir(version["sha256"])
            if result is not None:
                log.info("Version %s: reusing cached IR %s", version["id"], (version["sha256"] or "")[:12])
            else:
                result = ir.extract_ir(source_path, config.DERIVED_DIR, version["sha256"] or "unknown")
        except Exception as exc:  # noqa: BLE001 - recorded per version, run continues
            _mark_failed(db, version["id"], f"{type(exc).__name__}: {exc}", run)
            continue
        with transaction(db):
            db.execute(
                """UPDATE core_documentversion SET markdown = ?, ir_version = ?, ocr_used = ?, processing_status = 'processed',
                     processing_error = '', extracted_at = ? WHERE id = ?""",
                (result.markdown, ir.IR_VERSION, result.ocr_used, now(), version["id"]),
            )
            # The sidecars hold the page texts too; here they can be queried.
            db.execute("DELETE FROM core_documentpage WHERE document_version_id = ?", (version["id"],))
            db.executemany(
                "INSERT INTO core_documentpage (document_version_id, number, text) VALUES (?, ?, ?)",
                [(version["id"], page["number"], page["text"]) for page in result.pages],
            )


def _mark_failed(db: sqlite3.Connection, version_id: int, error: str, run: Run) -> None:
    sql = "UPDATE core_documentversion SET processing_status = 'failed', processing_error = ? WHERE id = ?"
    db.execute(sql, (error[:1000], version_id))
    run.failures += 1
    run.save(db)
    log.error("Version %s failed: %s", version_id, error)


# --- Votes and decisions (stage C) -----------------------------------------------


def _protocols_to_parse(
    db: sqlite3.Connection,
    stamp_column: str,
    current_stamp: Callable[[protocols.ProtocolParser], str],
    *,
    version_ids: list[int] | None,
    document_id: int | None,
    limit: int | None,
    force: bool,
) -> Iterator[tuple[int, str, protocols.ProtocolParser]]:
    """(version id, markdown, parser) for protocol versions not yet parsed by
    their municipality's current parser."""
    chosen, values = _chosen(version_ids, document_id)
    rows = db.execute(
        f"""SELECT v.id, v.{stamp_column} AS stamp, (
              SELECT a.slug FROM core_documentassociation l JOIN core_meeting m ON m.id = l.meeting_id
              JOIN core_body b ON b.id = m.body_id JOIN core_authority a ON a.id = b.authority_id
              WHERE l.document_id = v.document_id ORDER BY m.date, l.id LIMIT 1) AS authority
            FROM core_documentversion v JOIN core_document d ON d.id = v.document_id
            WHERE v.processing_status = 'processed' AND v.markdown <> '' AND d.doc_type = 'protokoll'{chosen}
            ORDER BY v.id""",
        values,
    )
    selected = []
    for row in rows:
        parser = protocols.parser_for(row["authority"])
        if force or row["stamp"] != current_stamp(parser):
            selected.append((row["id"], parser))
    for version_id, parser in selected[: limit or None]:
        row = db.execute("SELECT markdown FROM core_documentversion WHERE id = ?", (version_id,)).fetchone()
        yield version_id, row["markdown"], parser


def extract_votes(
    db: sqlite3.Connection,
    *,
    run: Run,
    version_ids: list[int] | None = None,
    document_id: int | None = None,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    """Stage C: parse recorded votes from IR markdown (protocols only).

    Versions stamped with the current vote-parser version are skipped unless
    force=True. One version's failure is recorded and does not abort the run.
    Other documents quote committee votes and earlier protocols, which are not
    votes of this meeting.
    """
    db.execute(
        """DELETE FROM core_vote WHERE document_version_id IN (
             SELECT v.id FROM core_documentversion v JOIN core_document d ON d.id = v.document_id
             WHERE d.doc_type <> 'protokoll')"""
    )
    stats = {"versions": 0, "votes": 0, "records": 0, "failures": 0}
    for version_id, markdown, parser in _protocols_to_parse(
        db, "vote_parser_version", lambda parser: parser.vote_version,
        version_ids=version_ids, document_id=document_id, limit=limit, force=force,
    ):
        try:
            parsed = parser.parse_votes(markdown)
        except Exception as exc:  # noqa: BLE001 - recorded per version, run continues
            log.error("Vote extraction failed for version %s: %s", version_id, exc)
            run.failures += 1
            stats["failures"] += 1
            continue
        with transaction(db):
            vote_count, record_count = votes.store(db, version_id, parsed, parser.vote_version)
            sql = "UPDATE core_documentversion SET vote_parser_version = ? WHERE id = ?"
            db.execute(sql, (parser.vote_version, version_id))
        stats["versions"] += 1
        stats["votes"] += vote_count
        stats["records"] += record_count
    run.save(db)
    # Re-parsed rows are new rows, and the agenda may have changed since.
    agenda_links.link_agenda_items(db)
    return stats


def extract_decisions(
    db: sqlite3.Connection,
    *,
    run: Run,
    version_ids: list[int] | None = None,
    document_id: int | None = None,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    """Stage C: parse agenda-item decision blocks from IR markdown (protocols only).

    Mirrors extract_votes: versions stamped with the current decision-parser
    version are skipped unless force=True; one failure never aborts the run.
    """
    stats = {"versions": 0, "decisions": 0, "failures": 0}
    for version_id, markdown, parser in _protocols_to_parse(
        db, "decision_parser_version", lambda parser: parser.decision_version,
        version_ids=version_ids, document_id=document_id, limit=limit, force=force,
    ):
        try:
            parsed = parser.parse_decisions(markdown)
        except Exception as exc:  # noqa: BLE001 - recorded per version, run continues
            log.error("Decision extraction failed for version %s: %s", version_id, exc)
            run.failures += 1
            stats["failures"] += 1
            continue
        with transaction(db):
            stats["decisions"] += decisions.store(db, version_id, parsed, parser.decision_version)
            sql = "UPDATE core_documentversion SET decision_parser_version = ? WHERE id = ?"
            db.execute(sql, (parser.decision_version, version_id))
        stats["versions"] += 1
    run.save(db)
    agenda_links.link_agenda_items(db)
    return stats


# --- Retries and backups -----------------------------------------------------------


def retry_failed(db: sqlite3.Connection, *, run: Run, document_id: int | None = None, process: bool = True) -> dict:
    """Re-attempt failed downloads (null hash) and requeue failed extractions."""
    chosen, values = _chosen(None, document_id)
    links = [
        (row["document_id"], row["original_url"], row["source_revision_label"])
        for row in db.execute(
            f"""SELECT v.document_id, v.original_url, v.source_revision_label FROM core_documentversion v
                WHERE v.processing_status = 'failed' AND v.sha256 IS NULL{chosen} ORDER BY v.id""",
            values,
        )
    ]
    if links:
        with Fetcher() as fetcher:
            download_documents(db, links, fetcher, refresh=False, run=run)
    requeued = db.execute(
        f"""UPDATE core_documentversion AS v SET processing_status = 'pending', processing_error = ''
            WHERE v.processing_status = 'failed' AND v.sha256 IS NOT NULL{chosen}""",
        values,
    ).rowcount
    if process and requeued:
        process_versions(db, run=run, document_id=document_id)
    return {"redownloaded": len(links), "requeued": requeued}


def backup_database(dest_dir: Path, include_originals: bool = False, include_derived: bool = True) -> dict:
    """SQLite online backup (WAL-safe) plus copies of the original documents and
    the derived extraction cache (IR sidecars: expensive to regenerate)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d-%H%M%S")
    result = {"database": dest_dir / f"db-{stamp}.sqlite3", "originals": None, "derived": None}
    source = sqlite3.connect(f"{config.DATABASE.resolve().as_uri()}?mode=ro", uri=True)
    target = sqlite3.connect(result["database"])
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    for name, folder, included in (
        ("originals", config.ORIGINALS_DIR, include_originals),
        ("derived", config.DERIVED_DIR, include_derived),
    ):
        if included:
            result[name] = dest_dir / f"{name}-{stamp}"
            shutil.copytree(folder, result[name], dirs_exist_ok=True)
    return result
