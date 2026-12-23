"""Swedish word-form expansion against the indexed vocabulary."""

import pytest
from django.urls import reverse

from ingestion import pipeline
from search import service
from search.forms import word_forms
from search.query import build_match_query

pytestmark = pytest.mark.django_db


@pytest.fixture
def index(stored_version):
    """Replace the stored document's text; triggers update the index."""
    _, version = stored_version

    def set_text(text):
        version.markdown = text
        version.save(update_fields=["markdown"])

    return set_text


@pytest.mark.parametrize(
    ("same_word", "other_words"),
    [
        ("detaljplan detaljplanen detaljplanerna", "detaljplaneprocess"),
        ("skola skolan skolans skolor skolorna", "skolgård"),
        ("bostad bostaden bostäder bostäderna", "bostadskö"),
        ("cykel cykeln cyklar cyklarna", "cykelbana"),
        ("lärare läraren lärarna lärarnas", "lära lärande"),
        ("bil bilen bilar bilarna", "bilaga"),
        ("trygghet tryggheten", "trygg trygga"),
        ("ärende ärendet ärenden ärendena", "ärendelista"),
        ("park parken parker parkerna", "parkering"),
    ],
)
def test_every_form_finds_the_others(index, same_word, other_words):
    index(f"{same_word} {other_words}")
    for form in same_word.split():
        assert set(word_forms(form)) == set(same_word.split())


def test_unindexed_words_and_numbers_are_kept(index):
    index("spårväg 2025 20251")
    assert word_forms("finnsinte") == ["finnsinte"]
    assert word_forms("2025") == ["2025"]


def test_expanded_query_combines_words():
    def expand(word):
        return {"skola": ["skola", "skolan"]}.get(word, [word])

    assert build_match_query("skola Gränby", expand) == '("skola" OR "skolan") AND Gränby'
    assert build_match_query('"skola" skola*', expand) == '"skola" AND skola*'


def test_search_page_finds_and_marks_inflected_form(index, client):
    index("Kommunfullmäktige antar detaljplanerna för Gränby.")
    html = client.get(reverse("website:search"), {"q": "detaljplanen Gränby"}).content.decode()
    assert "<mark>detaljplanerna</mark>" in html
    html = client.get(reverse("website:search"), {"q": '"detaljplanen"'}).content.decode()
    assert "<mark>" not in html


def test_vocabulary_follows_index_rebuild(index):
    index("skolorna")
    pipeline.rebuild_search_index()
    match = build_match_query("skola", word_forms)
    assert service.search(match)["total"] == 1
