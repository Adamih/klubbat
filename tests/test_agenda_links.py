"""Linking decisions and votes to the meeting's agenda items."""

import pytest
from django.urls import reverse

from core.models import AgendaItem, Decision, Vote
from ingestion import pipeline
from ingestion.agenda_links import link_agenda_items, match_titles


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
def parsed_protocol(source_tree, stored_version):
    """A protocol whose § 62 is the meeting's agenda item 10, not item 62."""
    _, _, meeting = source_tree
    document, version = stored_version
    right = AgendaItem.objects.create(meeting=meeting, agenda_number=10, title="Svar på motion om badhus")
    wrong = AgendaItem.objects.create(meeting=meeting, agenda_number=62, title="Landsbygdsprogram")
    document.doc_type = "protokoll"
    document.save(update_fields=["doc_type"])
    version.processing_status = "processed"
    version.markdown = PROTOCOL
    version.save(update_fields=["processing_status", "markdown"])
    pipeline.extract_votes(run=pipeline.begin_run("test"))
    pipeline.extract_decisions(run=pipeline.begin_run("test"))
    return meeting, right, wrong


@pytest.mark.django_db
def test_pages_follow_the_title_not_the_paragraph_number(client, parsed_protocol):
    meeting, right, wrong = parsed_protocol
    decision, vote = Decision.objects.get(), Vote.objects.get()
    assert decision.agenda_item == right
    assert (vote.agenda_item, vote.decision) == (right, decision)

    text = "bifalla kommunstyrelsens förslag"
    page = client.get(reverse("website:agenda-item", args=[right.pk])).content.decode()
    assert text in page and f'id="vote-{vote.pk}"' in page and "Protokollet §62" in page
    assert text not in client.get(reverse("website:agenda-item", args=[wrong.pk])).content.decode()
    page = client.get(reverse("website:meeting-detail", args=[meeting.pk])).content.decode()
    assert page.index("Svar på motion om badhus") < page.index(text) < page.index("Landsbygdsprogram")
    page = client.get(reverse("website:decisions")).content.decode()
    assert reverse("website:agenda-item", args=[right.pk]) in page


@pytest.mark.django_db
def test_links_survive_reparsing_and_follow_agenda_changes(parsed_protocol):
    _, right, _ = parsed_protocol
    pipeline.extract_decisions(run=pipeline.begin_run("test"), force=True)
    assert Vote.objects.get().decision == Decision.objects.get()
    assert Decision.objects.get().agenda_item == right

    right.title = "Något helt annat"
    right.save(update_fields=["title"])
    link_agenda_items()
    assert Decision.objects.get().agenda_item is None
    assert Vote.objects.get().agenda_item is None
