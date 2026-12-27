"""Which protocol parser reads which municipality's protocols."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import decisions, stockholm, votes


@dataclass(frozen=True)
class ProtocolParser:
    parse_decisions: Callable[[str], list[decisions.ParsedDecision]]
    decision_version: str
    parse_votes: Callable[[str], list[votes.ParsedVote]]
    vote_version: str


UPPSALA = ProtocolParser(
    decisions.parse_markdown, decisions.DECISION_PARSER_VERSION, votes.parse_markdown, votes.VOTE_PARSER_VERSION
)
STOCKHOLM = ProtocolParser(
    stockholm.parse_decisions,
    stockholm.DECISION_PARSER_VERSION,
    stockholm.parse_votes,
    stockholm.VOTE_PARSER_VERSION,
)
_BY_AUTHORITY = {"stockholms-stad": STOCKHOLM}


def parser_for(authority_slug: str | None) -> ProtocolParser:
    return _BY_AUTHORITY.get(authority_slug, UPPSALA)
