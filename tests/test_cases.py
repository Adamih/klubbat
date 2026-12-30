"""Case building: dnr stitching, title pairing, and the case page UI."""

import pytest

from core.models import (
    AgendaItem,
    Authority,
    Body,
    Case,
    CaseDocument,
    Decision,
    Document,
    DocumentAssociation,
    DocumentVersion,
    Meeting,
)
from ingestion import pipeline

pytestmark = pytest.mark.django_db

JA_LIST = (
    "Ja-röst avger:\nErik Pelling (S), Eva Christiernin (S), Caitlin Mc Evoy (S), Therez Almerfors (M)."
)
NEJ_LIST = "Nej-röster avger:\nSofia Andersson (M) och Marta Obminska (M)."

URL_COUNTER = {"n": 0}


def _seed_markdown(document, version, text):
    version.processing_status = DocumentVersion.Status.PROCESSED
    version.markdown = text
    version.save(update_fields=["processing_status", "markdown"])


def _make_document(title, doc_type, meeting=None):
    URL_COUNTER["n"] += 1
    document = Document.objects.create(
        title=title,
        doc_type=doc_type,
        primary_source_url=f"https://uppsala.se/test/{URL_COUNTER['n']}",
    )
    version = DocumentVersion.objects.create(
        document=document,
        original_url=document.primary_source_url,
        processing_status=DocumentVersion.Status.PROCESSED,
    )
    document.current_version = version
    document.save(update_fields=["current_version"])
    DocumentAssociation.objects.create(document=document, meeting=meeting or Meeting.objects.get())
    return document, version


def test_build_cases_links_documents_by_dnr(stored_version):
    document, version = stored_version
    _seed_markdown(document, version, "Utredning enligt motion KSN-2024-03238, bilaga 1.")
    motion, motion_version = _make_document("5. Inlämnade motioner till kommunfullmäktige", "motion")
    _seed_markdown(motion, motion_version, "Motion KSN-2024-03238 om att utreda en breddning.")

    stats = pipeline.build_cases()
    assert stats["cases"] == 1
    case = Case.objects.get()
    assert case.dnr == "KSN-2024-03238"
    assert case.kind == "motion"  # title mentions motioner; motion doc linked
    assert case.title.endswith("Inlämnade motioner till kommunfullmäktige")
    assert set(CaseDocument.objects.values_list("document__pk", flat=True)) == {document.pk, motion.pk}

    # Re-running rebuilds links without duplicating.
    pipeline.build_cases()
    assert Case.objects.count() == 1 and CaseDocument.objects.count() == 2


def test_build_cases_pairs_interpellation_by_title(source_tree, stored_version):
    _, _, meeting = source_tree
    document, version = stored_version
    document.doc_type = "protokoll"
    document.save(update_fields=["doc_type"])
    AgendaItem.objects.create(
        meeting=meeting,
        agenda_number=12,
        title="Svar på interpellation om Saturnus från Emil Eneblad (SD)",
    )
    _seed_markdown(
        document,
        version,
        "§ 12 Svar på interpellation om Saturnus från Emil Eneblad (SD) KSN-2026-00999 Beslut "
        "Kommunfullmäktige beslutar 1. att besvara interpellationen med föredragningen. "
        "Ärendet Interpellationen gällde Saturnus. Beslutsgång Ordföranden finner att det "
        "finns ett förslag till beslut.",
    )
    pipeline.extract_decisions(run=pipeline.begin_run("test"), version_ids=[version.id])
    assert Decision.objects.get().printed_agenda_number == 12

    interp, interp_version = _make_document("11. Interpellation om Saturnus", "interpellation")
    _seed_markdown(interp, interp_version, "Interpellation om Saturnus, ställd av Emil Eneblad.")

    stats = pipeline.build_cases()
    assert stats["paired"] == 1
    case = Case.objects.get(dnr="KSN-2026-00999")
    assert case.title.startswith("Svar på interpellation om Saturnus")
    assert case.kind == "interpellation"
    assert list(CaseDocument.objects.values_list("document__pk", flat=True)) == [interp.pk]


_PROTOCOL_TEXT = (
    "§ 12 Svar på interpellation om Saturnus från Emil Eneblad (SD) KSN-2026-00999 Beslut "
    "Kommunfullmäktige beslutar 1. att besvara interpellationen med föredragningen. "
    "Ärendet Interpellationen gällde Saturnus. Beslutsgång Ordföranden finner att det finns "
    "ett förslag till beslut. Omröstning begärs och genomförs. "
    "Med 4 ja-röster mot 2 nej-röster beslutades bifall. "
    f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}"
)


def test_same_dnr_in_two_municipalities_is_two_cases(source_tree, stored_version):
    document, version = stored_version
    document.doc_type = "protokoll"
    document.save(update_fields=["doc_type"])
    _seed_markdown(document, version, _PROTOCOL_TEXT)
    other = Authority.objects.create(slug="annan-kommun", name="Annan kommun", kind="municipality")
    body = Body.objects.create(authority=other, slug="kommunfullmaktige", name="Kommunfullmäktige")
    meeting = Meeting.objects.create(body=body, date="2026-02-02", title="Möte", source_url="https://example.se/1")
    motion, motion_version = _make_document("4. Motion om cykelbanor", "motion", meeting)
    _seed_markdown(motion, motion_version, "Motion KSN-2026-00999 om cykelbanor.")
    pipeline.extract_decisions(run=pipeline.begin_run("test"), version_ids=[version.id])

    for _ in range(2):  # rebuilding keeps both
        assert pipeline.build_cases()["cases"] == 2
    ours = Case.objects.get(authority__slug="uppsala-kommun", dnr="KSN-2026-00999")
    theirs = Case.objects.get(authority=other, dnr="KSN-2026-00999")
    assert "Saturnus" in ours.title and "cykelbanor" in theirs.title
    assert not ours.case_documents.exists()
