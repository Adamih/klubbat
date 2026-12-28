"""Paging of the decision and vote lists."""

import pytest
from django.urls import reverse

from core.models import Decision, Vote
from website import views

pytestmark = pytest.mark.django_db


@pytest.fixture
def five_rows(stored_version, monkeypatch):
    """Five decisions and five votes, listed two per page."""
    _, version = stored_version
    monkeypatch.setattr(views, "DECISIONS_PER_PAGE", 2)
    monkeypatch.setattr(views, "VOTES_PER_PAGE", 2)
    for n in range(1, 6):
        outcome = "bifall" if n <= 3 else "avslag"
        Decision.objects.create(
            document_version=version, sequence=n, printed_agenda_title=f"Ärende {n}", outcome=outcome
        )
        Vote.objects.create(
            document_version=version, sequence=n, agenda_title=f"Ärende {n}", vote_type=outcome
        )


def _rows(response):
    context = response.context
    if "rows" in context:
        return [row["decision"].sequence for row in context["rows"]]
    return [row["vote"].sequence for row in context["votes"]]


@pytest.mark.parametrize("name", ["decisions", "votes"])
def test_every_row_is_on_exactly_one_page(client, five_rows, name):
    pages = [_rows(client.get(reverse(f"website:{name}"), {"sida": n})) for n in (1, 2, 3)]
    assert pages == [[1, 2], [3, 4], [5]]


@pytest.mark.parametrize("name", ["decisions", "votes"])
def test_page_links_keep_the_filters(client, five_rows, name):
    url = reverse(f"website:{name}")
    first = client.get(url, {"typ": "bifall", "ar": "2025"})
    content = first.content.decode()
    assert first.context["total"] == 3
    assert "Sida 1 av 2" in content
    assert 'href="?typ=bifall&amp;ar=2025&amp;sida=2"' in content
    assert "Föregående" not in content

    last = client.get(url, {"typ": "bifall", "ar": "2025", "sida": "2"})
    content = last.content.decode()
    assert _rows(last) == [3]
    assert 'href="?typ=bifall&amp;ar=2025&amp;sida=1"' in content
    assert "Nästa" not in content


@pytest.mark.parametrize("name", ["decisions", "votes"])
@pytest.mark.parametrize(
    "asked, shown", [("", 1), ("abc", 1), ("0", 1), ("-3", 1), ("99", 3)]
)
def test_unusable_page_numbers_show_the_nearest_page(client, five_rows, name, asked, shown):
    response = client.get(reverse(f"website:{name}"), {"sida": asked})
    assert response.status_code == 200
    assert response.context["page"] == shown


@pytest.mark.parametrize("name", ["decisions", "votes"])
def test_no_page_links_when_everything_fits(client, five_rows, name):
    content = client.get(reverse(f"website:{name}"), {"typ": "avslag"}).content.decode()
    assert 'class="pagination"' not in content
