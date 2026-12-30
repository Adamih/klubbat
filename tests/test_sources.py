"""Source selection for the ingestion commands."""

import pytest

from ingest import adapters, pipeline
from ingest.__main__ import main
from ingest.adapters.uppsala import UppsalaAdapter


class OtherAdapter(UppsalaAdapter):
    authority = {"slug": "annan-kommun", "name": "Annan kommun", "kind": "municipality"}


@pytest.fixture
def discovered(monkeypatch):
    """Source keys passed to discovery, with a second municipality configured."""
    monkeypatch.setattr(adapters, "ADAPTERS", (UppsalaAdapter, OtherAdapter))
    keys = []
    monkeypatch.setattr(
        pipeline, "run_discovery", lambda db, adapter_cls, *args, **kwargs: keys.append(adapter_cls.source_key())
    )
    monkeypatch.setattr(pipeline, "classify_content", lambda db, **kwargs: {})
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
    main([*command, *(["--source", source] if source else [])])
    assert discovered == expected


def test_unknown_source_is_rejected(discovered):
    with pytest.raises(SystemExit, match="Unknown source"):
        main(["backfill", "--source", "ingen-kommun"])
    assert discovered == []


def test_seeding_creates_every_source(data):
    for _ in range(2):
        main(["seed_sources"])
    assert data.count("core_body") == len(adapters.ADAPTERS)
