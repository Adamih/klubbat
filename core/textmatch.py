"""Text-to-page matching over DocumentPage rows.

Anchors (vote outcome sentences, decision texts, search snippets) are located
on their version's pages by normalized containment: markdown decoration is
stripped from both sides and whitespace is collapsed, since the whole-document
markdown and the per-page IR text format text runs slightly differently.
"""

from __future__ import annotations

import re

DECO_RE = re.compile(r"[*`#]+")
WS_RE = re.compile(r"\s+")

NEEDLE_CHARS = 80
PREFILTER_WORDS = 3
HEADING_TITLE_CHARS = 25


def normalize_for_match(text: str) -> str:
    return WS_RE.sub(" ", DECO_RE.sub(" ", text)).strip()


def find_heading_page(version_id: int, number: int | None, title: str) -> int | None:
    """The page where the "§ N <title>" heading is printed, or None.

    The last match counts: a table of contents prints the same line first.
    """
    from core.models import DocumentPage

    start = normalize_for_match(title)[:HEADING_TITLE_CHARS]
    if number is None or not start:
        return None
    heading = re.compile(rf"§\s*{number}\s+{re.escape(start)}")
    pages = DocumentPage.objects.filter(document_version_id=version_id, text__contains="§")
    for page in pages.order_by("-number"):
        if heading.search(normalize_for_match(page.text)):
            return page.number
    return None


def find_page(version_id: int, needle: str, first_page: int | None = None) -> int | None:
    """The page number whose text contains the needle, or None.

    Matches on the needle's leading characters; page order makes the first
    occurrence win, which is the page where the anchor starts. Text that recurs
    in a document needs first_page, the page to start looking from.
    """
    from core.models import DocumentPage

    target = normalize_for_match(needle)[:NEEDLE_CHARS]
    if len(target) < 20:
        return None
    pages = DocumentPage.objects.filter(document_version_id=version_id)
    if first_page is not None:
        pages = pages.filter(number__gte=first_page)
    # Normalizing every page of a long document is slow. A word of the target
    # is unbroken in the raw text too, so let the database skip other pages.
    for word in sorted(target.split(), key=len, reverse=True)[:PREFILTER_WORDS]:
        pages = pages.filter(text__contains=word)
    for page in pages.order_by("number"):
        if target in normalize_for_match(page.text):
            return page.number
    return None
