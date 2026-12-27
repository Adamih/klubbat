"""Source selection for the ingestion commands."""

import pytest
from django.core.management import CommandError, call_command

from core.models import Body
from ingestion import adapters, pipeline
from ingestion.adapters.uppsala import UppsalaAdapter


class OtherAdapter(UppsalaAdapter):
    authority = {"slug": "annan-kommun", "name": "Annan kommun", "kind": "municipality"}


@pytest.fixture
def discovered(db, monkeypatch):
    """Source keys passed to discovery, with a second municipality configured."""
    monkeypatch.setattr(adapters, "ADAPTERS", (UppsalaAdapter, OtherAdapter))
    keys = []
    monkeypatch.setattr(
        pipeline, "run_discovery", lambda adapter_cls, *args, **kwargs: keys.append(adapter_cls.source_key())
    )
    monkeypatch.setattr(pipeline, "classify_content", lambda **kwargs: {})
    return keys


@pytest.mark.parametrize("command", [
    ["discover_meetings", "--year", "2026"], ["backfill", "--year", "2026"], ["ingest_recent"],
])
@pytest.mark.parametrize("source, expected", [
    (None, ["uppsala-kommun/kommunfullmaktige", "annan-kommun/kommunfullmaktige"]),
    ("annan-kommun", ["annan-kommun/kommunfullmaktige"]),
    ("uppsala-kommun/kommunfullmaktige", ["uppsala-kommun/kommunfullmaktige"]),
])
def test_commands_cover_selected_sources(discovered, command, source, expected):
    call_command(*command, *(["--source", source] if source else []))
    assert discovered == expected


def test_unknown_source_is_rejected(discovered):
    with pytest.raises(CommandError, match="Unknown source"):
        call_command("backfill", "--source", "ingen-kommun")
    assert discovered == []


def test_seeding_creates_every_source(db):
    call_command("seed_sources")
    call_command("seed_sources")
    assert Body.objects.count() == len(adapters.ADAPTERS)
