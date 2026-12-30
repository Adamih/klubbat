"""Diarienummer and titles, as printed. site/src/format.ts has normalize_dnr too."""

from __future__ import annotations

import re

# Uppsala: "KSN-2024-03238", a 2-6 letter board prefix, the year, and a
# running number.
DNR_RE = re.compile(r"\b[A-ZÅÄÖ]{2,6}-\d{4}-\d{3,6}\b")

# Other municipalities print their own forms. Stockholm: "KS 2025/1122",
# sometimes followed by a document number ("-1.4") that is not part of the case.
_DNR_RES = {
    "stockholms-stad": re.compile(r"\bKS\s?\d{4}/\d{1,6}\b"),
}

# Agenda-style title prefixes ("18. Svar på motion …", "27.1. Svar på
# interpellation …") that are not part of the case's own title.
TITLE_NUMBER_PREFIX_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+")
# Stockholm's reports are named after the department: "R1 Utl Budget för 2027",
# "R1+R5 - Utl - …".
REPORT_PREFIX_RE = re.compile(r"^\s*(?:R\s?[IVX\d]+\W+)+Utl(?:åtande)?\W+", re.IGNORECASE)


def dnr_pattern(authority_slug: str) -> re.Pattern[str]:
    """The printed form of an authority's diarienummer."""
    return _DNR_RES.get(authority_slug, DNR_RE)


def normalize_dnr(raw: str) -> str:
    """Canonical form of a diarienummer: uppercase, no whitespace except one
    space between a board's letters and the year ("KS 2025/1122")."""
    compact = re.sub(r"\s+", "", raw).upper()
    return re.sub(r"^([A-ZÅÄÖ]+)(?=\d)", r"\1 ", compact)


def clean_title(title: str) -> str:
    """Drop the agenda-number or report prefix from a printed title."""
    return TITLE_NUMBER_PREFIX_RE.sub("", REPORT_PREFIX_RE.sub("", title)).strip()
