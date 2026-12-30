"""Decision extraction (stage C): the parser, and storing what it finds."""

import pytest

from ingest import decisions, pipeline


def test_parse_decision_blocks():
    text = (
        "§ 1 Val av justerare samt justeringsdag Beslut Kommunfullmäktige beslutar 1. att utse "
        "Hilde Klasson (S) till justerare. Beslutsgång Ordföranden finner att det finns ett förslag. "
        "§ 2 Interpellation om Sommarteatern Beslut Kommunfullmäktige beslutar 1. att bordlägga ärendet. "
        "§ 3 Svar på motion om utredning KSN-2026-00123 Beslut Kommunfullmäktige beslutar 1. att besvara "
        "motionen med föredragningen i ärendet. Ärendet Motionen yrkar om utredning. Beslutsgång "
        "Ordföranden finner att det finns ett förslag till beslut."
    )
    parsed = decisions.parse_markdown(text)
    assert len(parsed) == 3
    first, second, third = parsed
    assert first.printed_agenda_number == 1
    assert first.decision_text.startswith("Kommunfullmäktige beslutar 1. att utse")
    assert first.decision_text.endswith("till justerare.")  # cut at Beslutsgång
    assert first.outcome == "annat"
    assert second.outcome == "bordlaggning"
    assert third.printed_dnr == "KSN-2026-00123"
    assert third.outcome == "besvarad"  # "besvara motionen med föredragningen"
    assert third.decision_text.endswith("i ärendet.")  # cut at Ärendet


def test_parse_markdown_headings():
    """xberg markdown: § items arrive as headings; the parser flattens them."""
    text = (
        "# § 5\n# Svar på motion om utredning\n### Beslut\nKommunfullmäktige beslutar 1. att "
        "besvara motionen med föredragningen i ärendet.\n### Ärendet\nMotionen yrkar.\n"
    )
    parsed = decisions.parse_markdown(text)
    assert len(parsed) == 1
    decision = parsed[0]
    assert decision.printed_agenda_number == 5
    assert decision.decision_text.startswith("Kommunfullmäktige beslutar")
    assert decision.decision_text.endswith("i ärendet.")
    assert decision.outcome == "besvarad"


@pytest.mark.parametrize("text, outcome", [
    ("att avslå motionen.", "avslag"),
    ("att bifalla motionen.", "bifall"),
    ("att besvara motionen med föredragning i ärendet.", "besvarad"),
    ("att motionen anses besvarad.", "besvarad"),
    ("att bifalla motionens första att-sats, samt 2. att avslå motionens andra att-sats.", "bifall"),
    ("att besvara motionens första att-sats, samt 2. att avslå motionens andra att-sats.", "besvarad"),
    ("att återremittera motionen för besvarande.", "ateremittera"),
    ("att inlämnade motioner överlämnas till kommunstyrelsen för beredning.", "annat"),
    ("att inlämnade interpellationer får ställas och besvaras.", "annat"),
    ("att avslå förslaget.", "avslag"),
])
def test_decision_outcomes(text, outcome):
    parsed = decisions.parse_markdown(f"§ 3 Ett ärende Beslut Kommunfullmäktige beslutar 1. {text}")
    assert [d.outcome for d in parsed] == [outcome]


def test_paragraph_signs_in_titles():
    text = (
        "§ 116 Val av nämndemän Inga ärenden har inkommit. "
        "§ 117 Revidering av § 15 i lokala ordningsföreskrifter KSN-2024-01379 Beslut Kommunfullmäktige "
        "beslutar 1. att anta revideringen. Beslutsgång Klart. "
        "§ 118 Revisionsrapport i enlighet med 7§ Lag om insyn Beslut Kommunfullmäktige beslutar 1. att godkänna."
    )
    parsed = decisions.parse_markdown(text)
    assert [(d.printed_agenda_number, d.printed_agenda_title) for d in parsed] == [
        (117, "Revidering av § 15 i lokala ordningsföreskrifter"),
        (118, "Revisionsrapport i enlighet med 7§ Lag om insyn"),
    ]


def test_repeated_wording_gets_its_own_page(data):
    body = "Beslut Kommunfullmäktige beslutar 1. att avslå motionen."
    pages = {
        4: f"§ 7 Svar på motion om bänkar {body}",
        6: f"§ 8 Svar på motion om träd {body}",
        9: "§ 9 Svar på motion om stigar",
        10: body,
        12: f"§ 10 Svar på motion om broar {body}",
    }
    _, version = data.add_document("protokoll", "Protokoll", " ".join(pages.values()))
    for number, text in pages.items():
        data.add("core_documentpage", document_version_id=version, number=number, text=text)
    pipeline.extract_decisions(data.db, run=data.run)
    found = dict(data.rows("SELECT printed_agenda_number, page FROM core_decision"))
    assert found == {7: 4, 8: 6, 9: 10, 10: 12}


def test_parse_markdown_without_headings():
    assert decisions.parse_markdown("Inga beslut här.") == []


def test_extract_decisions_pipeline_and_idempotency(data):
    text = (
        "§ 3 Svar på motion om utredning KSN-2026-00123 Beslut Kommunfullmäktige beslutar "
        "1. att besvara motionen med föredragningen i ärendet. Ärendet Motionen yrkar. "
        "Beslutsgång Ordföranden finner att det finns ett förslag till beslut."
    )
    data.add_document("protokoll", "Protokoll", text, page=12)
    stats = pipeline.extract_decisions(data.db, run=data.run)
    assert stats == {"versions": 1, "decisions": 1, "failures": 0}
    found = data.one("SELECT printed_agenda_number, printed_dnr, outcome, page FROM core_decision")
    assert found == (3, "KSN-2026-00123", "besvarad", 12)
    assert data.one("SELECT decision_parser_version FROM core_documentversion") == decisions.DECISION_PARSER_VERSION

    assert pipeline.extract_decisions(data.db, run=data.run)["versions"] == 0
    assert pipeline.extract_decisions(data.db, run=data.run, force=True)["decisions"] == 1
    assert data.count("core_decision") == 1


def test_one_unreadable_protocol_does_not_stop_the_others(data, monkeypatch):
    versions = [data.add_document("protokoll", f"Protokoll {n}", f"text {n}")[1] for n in (1, 2)]
    parser = pipeline.protocols.ProtocolParser(lambda text: 1 / 0 if text == "text 1" else [], "ny", lambda text: [], "ny")
    monkeypatch.setattr(pipeline.protocols, "parser_for", lambda slug: parser)
    assert pipeline.extract_decisions(data.db, run=data.run) == {"versions": 1, "decisions": 0, "failures": 1}
    assert data.run.failures == 1
    assert data.rows("SELECT id, decision_parser_version FROM core_documentversion") == [(versions[0], None), (versions[1], "ny")]


def test_extract_decisions_skips_non_protocol_documents(data):
    """Committee reports print the same §-headings, but as proposals — the
    decision pipeline covers protocols only."""
    text = (
        "§ 3 Förslag till beslut Beslut Kommunstyrelsen föreslår kommunfullmäktige besluta "
        "1. att besvara motionen med föredragningen. Beslutsgång Ordföranden finner att det "
        "finns ett förslag till beslut."
    )
    data.add_document("arende", "Ärende", text)
    assert pipeline.extract_decisions(data.db, run=data.run, force=True)["versions"] == 0
    assert data.count("core_decision") == 0
