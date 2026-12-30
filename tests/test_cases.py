"""Case building: dnr stitching and title pairing."""

from ingest import pipeline

JA_LIST = (
    "Ja-röst avger:\nErik Pelling (S), Eva Christiernin (S), Caitlin Mc Evoy (S), Therez Almerfors (M)."
)
NEJ_LIST = "Nej-röster avger:\nSofia Andersson (M) och Marta Obminska (M)."


def test_build_cases_links_documents_by_dnr(data):
    document, _ = data.add_document("arende", "Ärende 20", "Utredning enligt motion KSN-2024-03238, bilaga 1.")
    motion, _ = data.add_document(
        "motion", "5. Inlämnade motioner till kommunfullmäktige", "Motion KSN-2024-03238 om att utreda en breddning."
    )
    for _ in range(2):  # building again adds nothing, and keeps the case's id
        assert pipeline.build_cases(data.db) == {"cases": 1, "links": 2, "paired": 0}
        # The title mentions motioner, and comes from the motion.
        assert data.rows("SELECT * FROM core_case")[0][:5] == (
            1, data.authority, "KSN-2024-03238", "Inlämnade motioner till kommunfullmäktige", "motion"
        )
        assert set(data.rows("SELECT document_id FROM core_casedocument")) == {document, motion}

    # A dnr that is no longer printed anywhere leaves no case behind.
    data.db.execute("UPDATE core_documentversion SET markdown = 'KSN-2024-00001'")
    pipeline.build_cases(data.db)
    assert data.rows("SELECT dnr FROM core_case") == ["KSN-2024-00001"]


def test_build_cases_pairs_interpellation_by_title(data):
    data.add_document("protokoll", "Protokoll", _PROTOCOL_TEXT)
    pipeline.extract_decisions(data.db, run=data.run)
    assert data.one("SELECT printed_agenda_number FROM core_decision") == 12
    text = "Interpellation om Saturnus, ställd av Emil Eneblad."
    interpellation, _ = data.add_document("interpellation", "11. Interpellation om Saturnus", text)

    assert pipeline.build_cases(data.db)["paired"] == 1
    title, kind = data.one("SELECT title, kind FROM core_case WHERE dnr = 'KSN-2026-00999'")
    assert title.startswith("Svar på interpellation om Saturnus") and kind == "interpellation"
    assert data.rows("SELECT document_id FROM core_casedocument") == [interpellation]


_PROTOCOL_TEXT = (
    "§ 12 Svar på interpellation om Saturnus från Emil Eneblad (SD) KSN-2026-00999 Beslut "
    "Kommunfullmäktige beslutar 1. att besvara interpellationen med föredragningen. "
    "Ärendet Interpellationen gällde Saturnus. Beslutsgång Ordföranden finner att det finns "
    "ett förslag till beslut. Omröstning begärs och genomförs. "
    "Med 4 ja-röster mot 2 nej-röster beslutades bifall. "
    f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}"
)


def test_same_dnr_in_two_municipalities_is_two_cases(data):
    data.add_document("protokoll", "Protokoll", _PROTOCOL_TEXT)
    pipeline.extract_decisions(data.db, run=data.run)
    other = data.add("core_authority", slug="annan-kommun", name="Annan kommun", kind="municipality")
    body = data.add("core_body", authority_id=other, slug="kommunfullmaktige", name="Kommunfullmäktige")
    text = "Motion KSN-2026-00999 om cykelbanor."
    motion, _ = data.add_document("motion", "4. Motion om cykelbanor", text, meeting=data.add_meeting(body, "2026-02-02"))

    for _ in range(2):  # rebuilding keeps both
        assert pipeline.build_cases(data.db)["cases"] == 2
    titles = dict(data.rows("SELECT authority_id, title FROM core_case WHERE dnr = 'KSN-2026-00999'"))
    assert "Saturnus" in titles[data.authority] and "cykelbanor" in titles[other]
    links = data.rows("SELECT c.authority_id, l.document_id FROM core_casedocument l JOIN core_case c ON c.id = l.case_id")
    assert links == [(other, motion)]
