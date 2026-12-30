"""Shared fixtures: a database with one meeting, and a small real PDF."""

import hashlib

import pytest

from ingest import config, pipeline
from ingest.db import connect, insert


@pytest.fixture(autouse=True)
def _isolated_data(monkeypatch, tmp_path):
    """Point every storage path at a per-test directory, never the real data/."""
    data = tmp_path / "data"
    for name, path in {
        "DATA_DIR": data,
        "DATABASE": data / "db.sqlite3",
        "ORIGINALS_DIR": data / "originals",
        "SNAPSHOTS_DIR": data / "snapshots",
        "DERIVED_DIR": data / "derived",
        "LOG_DIR": data / "logs",
        "LOCK_PATH": data / "ingestion.lock",
    }.items():
        monkeypatch.setattr(config, name, path)


def _make_pdf_bytes() -> bytes:
    """Minimal but valid single-page PDF with extractable Swedish text."""
    # Written as a raw PDF so the test suite has no PDF-generation dependency.
    # Text must exceed the "usable text" threshold so no OCR is triggered.
    # WinAnsiEncoding maps bytes 0xE5 -> å, 0xE4 -> ä and 0xF6 -> ö.
    stream = (
        b"BT /F1 14 Tf 72 720 Td "
        b"(Sp\\345rv\\344gen till Stenhagen och Gr\\344nby behandlades vid m\\366tet) Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, xref_pos)
    )
    return bytes(out)


@pytest.fixture
def pdf_bytes():
    return _make_pdf_bytes()


class Data:
    """The test's database, with a meeting of Uppsala's council."""

    def __init__(self):
        self.db = connect()
        self.authority = self.add("core_authority", slug="uppsala-kommun", name="Uppsala kommun", kind="municipality")
        self.body = self.add("core_body", authority_id=self.authority, slug="kommunfullmaktige", name="Kommunfullmäktige")
        self.meeting = self.add_meeting(self.body, "2025-01-27")
        self.run = pipeline.begin_run(self.db, "test")

    def add(self, table, **values):
        return insert(self.db, table, **values)

    def rows(self, sql, *values):
        """Rows as tuples; just the values when there is one column."""
        rows = [tuple(row) for row in self.db.execute(sql, values)]
        return [row[0] for row in rows] if rows and len(rows[0]) == 1 else rows

    def one(self, sql, *values):
        [row] = self.rows(sql, *values)
        return row

    def count(self, table):
        return self.one(f"SELECT COUNT(*) FROM {table}")

    def set(self, table, row_id, **values):
        changes = ", ".join(f"{name} = ?" for name in values)
        self.db.execute(f"UPDATE {table} SET {changes} WHERE id = ?", (*values.values(), row_id))

    def add_meeting(self, body, date):
        url = f"https://uppsala.se/moten/{body}/{date}/"
        return self.add("core_meeting", body_id=body, date=date, title=f"Möte {date}", source_url=url)

    def add_item(self, number, title, meeting=None):
        return self.add("core_agendaitem", meeting_id=meeting or self.meeting, agenda_number=number, title=title)

    def add_document(self, doc_type, title, text="", *, page=None, meeting=None, item=None):
        """A document whose text is extracted, and printed on one page. Returns (document, version)."""
        url = f"https://uppsala.se/contentassets/{self.count('core_document')}.pdf"
        document = self.add("core_document", title=title, doc_type=doc_type, primary_source_url=url)
        version = self.add(
            "core_documentversion", document_id=document, original_url=url, processing_status="processed", markdown=text
        )
        self.set("core_document", document, current_version_id=version)
        self.add("core_documentassociation", document_id=document, meeting_id=meeting or self.meeting, agenda_item_id=item)
        if page:
            self.add("core_documentpage", document_version_id=version, number=page, text=text)
        return document, version


@pytest.fixture
def data():
    data = Data()
    yield data
    data.db.close()


@pytest.fixture
def stored(data, pdf_bytes):
    """A document with a stored PDF that waits to be processed: (document, version)."""
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    path = f"{sha[:2]}/{sha}.pdf"
    file = config.ORIGINALS_DIR / path
    file.parent.mkdir(parents=True)
    file.write_bytes(pdf_bytes)
    document, version = data.add_document("arende", "Ärende 20: Detaljplan för kollektivtrafik")
    data.set("core_documentversion", version, sha256=sha, stored_path=path, size_bytes=len(pdf_bytes), processing_status="pending")
    return document, version
