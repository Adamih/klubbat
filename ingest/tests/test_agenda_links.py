"""Linking decisions and votes to the meeting's agenda items."""

import pytest

from ingest import pipeline
from ingest.agenda_links import link_agenda_items, match_titles


def _match(decisions, items):
    """match_titles with titles instead of ids."""
    links = match_titles(list(enumerate(decisions)), list(enumerate(items)))
    return {decisions[d]: items[i] for d, i in links.items()}


@pytest.mark.parametrize(
    ("decision", "item"),
    [
        ("Svar på motion om jourskola från Alexander von Uckermann (SD)", "Svar på motion om jourskola"),
        (
            "Interpellation om att fler ska gå från bidrag till egen försörjning från Ehsan Nasari (C)",
            "23. Interpellation om att fler ska gå från bidrag till egen försörjning",
        ),
        (
            "Antagande av detaljplan för kollektivtrafik, delsträcka C- Munkgatan",
            "Detaljplan för kollektivtrafik, delsträcka C - Munkgatan, antagande",
        ),
        (
            "Inlämnade frågor till kommunfullmäktige 16 juni 2025",  # stale date in the protocol
            "Inlämnade frågor till kommunfullmäktige 8 september 2025",
        ),
        (
            "Svar på motion om att införa ett civilkuragepris i Uppsala från Mattias Jansson (SD)",
            "Svar på motion om att införa ett civilkuragepris",
        ),
        (
            "Svar på motion om att inrätta en särskilt avhopparverksamhet",
            "Svar på motion om att inrätta en särskild avhopparverksamhet",
        ),
    ],
)
def test_printed_variants_match(decision, item):
    other = "Svar på motion om krav på förskoleplats"
    assert _match([decision], [other, item]) == {decision: item}


def test_elections_share_the_grouped_item():
    elections = [
        "Avsägelser vid kommunfullmäktige 24 februari 2025",
        "Fyllnadsval vid kommunfullmäktige 24 februari 2025",
        "Val av nämndemän till Uppsala tingsrätt",
    ]
    assert _match(elections, ["Valärenden", "Inlämnade frågor till kommunfullmäktige"]) == dict.fromkeys(
        elections, "Valärenden"
    )


@pytest.mark.parametrize(
    ("decisions", "items"),
    [
        (["Val av justerare samt justeringsdag"], ["Valärenden"]),
        (["Fastställande av föredragningslista"], ["Interpellation om befolkningsutvecklingen"]),
        # Same wording, different property.
        (["Detaljplan för kvarteret Valsätra 1:9"], ["Detaljplan för kvarteret Valsätra 1:4"]),
        # Two items could both be meant.
        (["Interpellation om badhus"], ["Interpellation om badhus", "11. Interpellation om badhus"]),
        # Two decisions want the same item.
        (
            ["Svar på motion om fler badhus i Gottsunda", "Svar på motion om fler badhus i Stenhagen"],
            ["Svar på motion om fler badhus"],
        ),
    ],
)
def test_unclear_titles_stay_unlinked(decisions, items):
    assert _match(decisions, items) == {}


PROTOCOL = (
    "§ 62 Svar på motion om badhus från Kent Kumpula (SD) KSN-2025-00123 Beslut Kommunfullmäktige "
    "beslutar 1. att bifalla kommunstyrelsens förslag. Beslutsgång Omröstning begärs och genomförs. "
    "Med 4 ja-röster mot 2 nej-röster beslutades bifall. Omröstningsdetaljer\n"
    "Ja-röst avger:\nErik Pelling (S), Eva Christiernin (S), Caitlin Mc Evoy (S), Therez Almerfors (M).\n"
    "Nej-röster avger:\nSofia Andersson (M) och Marta Obminska (M)."
)


@pytest.fixture
def parsed_protocol(data):
    """A protocol whose § 62 is the meeting's agenda item 10, not item 62."""
    right = data.add_item(10, "Svar på motion om badhus")
    data.add_item(62, "Landsbygdsprogram")
    data.add_document("protokoll", "Protokoll", PROTOCOL)
    pipeline.extract_votes(data.db, run=data.run)
    pipeline.extract_decisions(data.db, run=data.run)
    return right


def test_links_follow_the_title_and_survive_reparsing(data, parsed_protocol):
    links = "SELECT d.agenda_item_id, v.agenda_item_id, v.decision_id = d.id FROM core_decision d, core_vote v"
    assert data.one(links) == (parsed_protocol, parsed_protocol, 1)
    pipeline.extract_decisions(data.db, run=data.run, force=True)
    assert data.one(links) == (parsed_protocol, parsed_protocol, 1)

    data.set("core_agendaitem", parsed_protocol, title="Något helt annat")
    link_agenda_items(data.db)
    assert data.one(links) == (None, None, 1)
