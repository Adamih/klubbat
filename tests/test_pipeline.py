"""The pipeline: extraction, downloads, versions and runs."""

import datetime
import sqlite3
from types import SimpleNamespace

import pytest

from ingest import config, pipeline
from ingest.adapters.base import AgendaItemRef, DocumentRef, MeetingSnapshot
from ingest.fetch import FetchError
from ingest.ir import IR_VERSION, _clean_markdown
from ingest.textmatch import find_page

VERSION = "SELECT processing_status, processing_error, markdown FROM core_documentversion WHERE id = ?"


def test_clean_markdown_strips_xberg_annotations():
    raw = (
        "Kommunfullmäktiges protokoll måndagen (xberg:internal:font-size-pt: 18.96)\n\n"
        "Plats och tid (xberg:internal:font-size-pt: 15)\nStadshuset, klockan 13:15."
    )
    clean = _clean_markdown(raw)
    assert "xberg:internal" not in clean
    assert "Kommunfullmäktiges protokoll måndagen" in clean
    assert "Plats och tid\nStadshuset, klockan 13:15." in clean


def test_extraction_stores_text_and_pages(data, stored):
    _, version = stored
    pipeline.process_versions(data.db, run=data.run)
    status, error, markdown = data.one(VERSION, version)
    assert (status, error) == ("processed", "")
    assert "Spårvägen" in markdown  # Swedish diacritics survive extraction
    assert data.one("SELECT ir_version FROM core_documentversion") == IR_VERSION
    [(number, text)] = data.rows("SELECT number, text FROM core_documentpage")
    assert number == 1 and "Spårvägen" in text

    assert find_page(data.db, version, "Spårvägen till Stenhagen och Gränby behandlades vid mötet") == 1
    assert find_page(data.db, version, "Någon mening som inte finns i dokumentet alls.") is None
    assert find_page(data.db, version, "kort") is None  # needle below the minimum length


def test_extracted_text_is_reused(data, stored, monkeypatch):
    _, version = stored
    pipeline.process_versions(data.db, run=data.run)
    before = data.one(VERSION, version)

    def extract(*_):
        raise AssertionError("extracted again")

    monkeypatch.setattr(pipeline.ir, "extract_ir", extract)
    # A version with the current stamp is left alone, unless forced.
    data.set("core_documentversion", version, markdown="orörd")
    pipeline.process_versions(data.db, run=data.run, status="processed")
    assert data.one(VERSION, version)[2] == "orörd"
    # When forced, the text comes from data/derived/.
    pipeline.process_versions(data.db, run=data.run, status="processed", force=True)
    assert data.one(VERSION, version) == before
    assert data.count("core_documentpage") == 1
    assert data.run.failures == 0


def test_extraction_failure_does_not_abort_run(data, stored, monkeypatch):
    document, bad = stored
    [(path, bad_sha)] = data.rows("SELECT stored_path, sha256 FROM core_documentversion")
    good = data.add("core_documentversion", document_id=document, sha256="b" * 64, original_url="https://a.se", stored_path=path)
    missing = data.add("core_documentversion", document_id=document, sha256="c" * 64, original_url="https://a.se", stored_path="x.pdf")

    def extract(_path, _derived_dir, sha):
        if sha == bad_sha:
            raise ValueError("corrupt PDF")
        return SimpleNamespace(markdown="Läsbar text", ocr_used=False, pages=[{"number": 1, "text": "Läsbar text"}])

    monkeypatch.setattr(pipeline.ir, "extract_ir", extract)
    pipeline.process_versions(data.db, run=data.run)
    pipeline.finish_run(data.db, data.run)
    assert data.one(VERSION, bad) == ("failed", "ValueError: corrupt PDF", "")
    assert data.one(VERSION, good) == ("processed", "", "Läsbar text")
    assert data.one(VERSION, missing) == ("failed", "stored file missing: x.pdf", "")
    assert data.one("SELECT status, failures FROM core_ingestionrun") == ("partial", 2)


class StubFetcher:
    """Answers with content; fails when there is none."""

    def __init__(self, content=None):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, url):
        if self.content is None:
            raise FetchError("borta")
        return self


def test_new_and_unchanged_files(data, stored, pdf_bytes):
    document, version = stored
    data.set("core_documentversion", version, processing_status="processed", ir_version=IR_VERSION, markdown="text")
    links = [(document, "https://uppsala.se/ny.pdf", "justerat")]

    def download(content, refresh=True):
        pipeline.download_documents(data.db, links, StubFetcher(content), refresh=refresh, run=data.run)
        return data.one("SELECT current_version_id FROM core_document")

    download(None, refresh=False)  # nothing to do: the file is stored
    assert data.run.failures == 0
    assert download(pdf_bytes) == version
    assert data.one(VERSION, version)[0] == "processed"
    assert data.run.versions_created == 0

    corrected = download(pdf_bytes + b"\n% corrected")
    assert corrected != version
    assert data.one(VERSION, corrected)[0] == "pending"
    row = data.one("SELECT source_revision_label, stored_path, size_bytes FROM core_documentversion WHERE id = ?", corrected)
    assert row[0] == "justerat" and (config.ORIGINALS_DIR / row[1]).stat().st_size == row[2]
    assert data.count("core_documentversion") == 2  # the old version is kept
    # If the first file comes back, it is current again.
    assert download(pdf_bytes) == version


def test_failed_downloads_are_retried(data, pdf_bytes, monkeypatch):
    url = "https://uppsala.se/a.pdf"
    document = data.add("core_document", title="Protokoll", doc_type="protokoll", primary_source_url=url)
    for content in (None, None, b"<html>"):
        pipeline.download_documents(data.db, [(document, url, None)], StubFetcher(content), refresh=False, run=data.run)
    [(version, *found)] = data.rows("SELECT id, processing_status, processing_error, sha256 FROM core_documentversion")
    assert found == ["failed", "content is not a valid PDF", None]
    assert data.run.failures == 3

    monkeypatch.setattr(pipeline, "Fetcher", lambda: StubFetcher(pdf_bytes))
    assert pipeline.retry_failed(data.db, run=data.run) == {"redownloaded": 1, "requeued": 0}
    pipeline.process_versions(data.db, run=data.run)
    assert data.one(VERSION, version)[:2] == ("processed", "")
    assert data.one("SELECT current_version_id FROM core_document") == version

    data.set("core_documentversion", version, processing_status="failed", ir_version=None)
    assert pipeline.retry_failed(data.db, run=data.run) == {"redownloaded": 0, "requeued": 1}
    assert data.one(VERSION, version)[0] == "processed"


def _snapshot(items, documents, title="Möte"):
    return MeetingSnapshot(
        source_url="https://uppsala.se/mote/",
        date=datetime.date(2025, 2, 24),
        title=title,
        html=b"<html>",
        agenda_items=[AgendaItemRef(*item) for item in items],
        documents=[DocumentRef(f"https://uppsala.se/{name}.pdf", name, "arende", "sidan", number) for name, number in documents],
    )


def test_visiting_a_meeting_again_adds_only_what_is_new(data):
    items = [(1, None, "Öppnande"), (7, 12, "Val"), (None, None, "Frågestund")]
    first = _snapshot(items, [("a", 1), ("b", 9), ("c", None), ("d", 40)])
    associations = """SELECT d.title, i.title FROM core_documentassociation a JOIN core_document d ON d.id = a.document_id
                      LEFT JOIN core_agendaitem i ON i.id = a.agenda_item_id ORDER BY a.id"""
    for _ in range(2):
        links = pipeline._persist_meeting(data.db, data.body, first, data.run)
        assert [ref.title for ref in links.values()] == ["a", "b", "c", "d"]
        # Number 9 is in the range 7–12.
        assert data.rows(associations) == [("a", "Öppnande"), ("b", "Val"), ("c", None), ("d", None)]
        assert data.count("core_agendaitem") == 3
    assert (data.run.documents_seen, data.run.documents_created, data.run.meetings_seen) == (8, 4, 2)

    # What has disappeared from the page is kept.
    pipeline._persist_meeting(data.db, data.body, _snapshot(items[1:], [("e", 1)], title="Nytt namn"), data.run)
    assert data.count("core_agendaitem") == 3 and data.count("core_document") == 5
    assert data.rows(associations)[-1] == ("e", None)
    [(meeting, title, first_seen, last_seen)] = data.rows(
        "SELECT id, title, first_seen_at, last_seen_at FROM core_meeting WHERE source_url = 'https://uppsala.se/mote/'"
    )
    assert title == "Nytt namn" and first_seen < last_seen
    assert list((config.SNAPSHOTS_DIR / str(meeting)).glob("*.html"))


def test_runs(data):
    data.run.failures += 1  # some stages only count in memory
    pipeline.finish_run(data.db, data.run)
    crashed = pipeline.begin_run(data.db, "kraschade")
    run = pipeline.begin_run(data.db, "nästa")
    pipeline.finish_run(data.db, run)
    stopped = pipeline.begin_run(data.db, "avbruten")
    pipeline.finish_run(data.db, stopped, error="ValueError: x")
    rows = data.rows("SELECT id, status, failures, error_summary <> '', finished_at IS NOT NULL FROM core_ingestionrun")
    assert rows == [
        (data.run.id, "partial", 1, 0, 1), (crashed.id, "failed", 0, 1, 1), (run.id, "success", 0, 0, 1), (stopped.id, "failed", 0, 1, 1)
    ]
    assert "[success]: meetings=0" in str(run)


def test_backup(data, stored, tmp_path):
    result = pipeline.backup_database(tmp_path / "backups", include_originals=True, include_derived=False)
    copy = sqlite3.connect(result["database"])
    assert copy.execute("SELECT title FROM core_document").fetchall() == [("Ärende 20: Detaljplan för kollektivtrafik",)]
    copy.close()
    assert len(list(result["originals"].rglob("*.pdf"))) == 1
    assert result["derived"] is None
