"""Configured sources: one adapter per decision-making body."""

from __future__ import annotations

from .base import SourceAdapter
from .stockholm import StockholmAdapter
from .uppsala import UppsalaAdapter

ADAPTERS: tuple[type[SourceAdapter], ...] = (UppsalaAdapter, StockholmAdapter)


def select_adapters(source: str | None = None) -> list[type[SourceAdapter]]:
    """Adapters for a source key ("uppsala-kommun/kommunfullmaktige"), for a
    whole authority ("uppsala-kommun"), or all of them."""
    if not source:
        return list(ADAPTERS)
    selected = [cls for cls in ADAPTERS if source in (cls.source_key(), cls.authority["slug"])]
    if not selected:
        available = ", ".join(cls.source_key() for cls in ADAPTERS)
        raise ValueError(f"Unknown source: {source!r}. Available: {available}")
    return selected
