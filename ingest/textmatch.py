"""Text-to-page matching over the core_documentpage rows.

Anchors (vote outcome sentences, decision texts, search snippets) are located
on their version's pages by normalized containment: markdown decoration is
stripped from both sides and whitespace is collapsed, since the whole-document
markdown and the per-page IR text format text runs slightly differently.
"""

from __future__ import annotations

import re
import sqlite3

DECO_RE = re.compile(r"[*`#]+")
WS_RE = re.compile(r"\s+")

NEEDLE_CHARS = 80
PREFILTER_WORDS = 3
HEADING_TITLE_CHARS = 25


def normalize_for_match(text: str) -> str:
    return WS_RE.sub(" ", DECO_RE.sub(" ", text)).strip()


def find_heading_page(db: sqlite3.Connection, version_id: int, number: int | None, title: str) -> int | None:
    """The page where the "§ N <title>" heading is printed, or None.

    The last match counts: a table of contents prints the same line first.
    """
    start = normalize_for_match(title)[:HEADING_TITLE_CHARS]
    if number is None or not start:
        return None
    heading = re.compile(rf"§\s*{number}\s+{re.escape(start)}")
    pages = db.execute(
        """SELECT number, text FROM core_documentpage
           WHERE document_version_id = ? AND instr(text, '§') ORDER BY number DESC""",
        (version_id,),
    )
    for page in pages:
        if heading.search(normalize_for_match(page["text"])):
            return page["number"]
    return None


def find_page(db: sqlite3.Connection, version_id: int, needle: str, first_page: int | None = None) -> int | None:
    """The page number whose text contains the needle, or None.

    Matches on the needle's leading characters; page order makes the first
    occurrence win, which is the page where the anchor starts. Text that recurs
    in a document needs first_page, the page to start looking from.
    """
    target = normalize_for_match(needle)[:NEEDLE_CHARS]
    if len(target) < 20:
        return None
    # Normalizing every page of a long document is slow. A word of the target
    # is unbroken in the raw text too, so let the database skip other pages.
    words = sorted(target.split(), key=len, reverse=True)[:PREFILTER_WORDS]
    pages = db.execute(
        f"""SELECT number, text FROM core_documentpage
            WHERE document_version_id = ? AND number >= ? {"AND instr(text, ?) " * len(words)}ORDER BY number""",
        (version_id, first_page or 0, *words),
    )
    for page in pages:
        if target in normalize_for_match(page["text"]):
            return page["number"]
    return None
