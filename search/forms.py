"""Swedish word forms: expand a search word to the inflections in the index.

The index keeps the exact words, so snippets, phrases and page references are
unaffected. At query time a word is replaced by every indexed term that shares
a stem with it (detaljplan -> detaljplanen, detaljplaner, ...). Compounds
(detaljplaneprocess) are different words; users reach them with a trailing *.

Snowball does the stemming, with corrections for where it joins too much
(lärare/lära, trygghet/trygg) or too little (skola/skolan, bostad/bostäder).
"""

import re

import snowballstemmer
from django.db import connection

MIN_STEM_CHARS = 3

_SINGULAR = "(?:|s|n|ns|en|ens)"
_PLURAL = "(?:ar|ars|arna|arnas|er|ers|erna|ernas)"

# Nouns whose stem itself changes in the plural. Matched at the end of the
# word, so compounds follow along (innerstad/innerstäder).
_CHANGING_STEMS = [
    (singular, plural, re.compile(f"(.*)(?:{singular}{_SINGULAR}|{plural}{_PLURAL})"))
    for singular, plural in (
        ("stad", "städ"),
        ("strand", "stränd"),
        ("bok", "böck"),
        ("cykel", "cykl"),
        ("regel", "regl"),
    )
]

# Endings Snowball cuts too deep (trygghet -> trygg, lärare -> lär) or treats
# differently from form to form (ärende/ärendet).
_DERIVED = re.compile(
    r"(.{2,}het)(?:s|en|ens|er|ers|erna|ernas)?"
    r"|(.{2,}[ae]nd)(?:e|es|et|ets|en|ens|ena|enas)"
    r"|(.{2,}are)(?:s|n|ns)?"
)
_AGENT_PLURAL = re.compile(r"(.{2,}ar)nas?")
_DEFINITE_AN = re.compile(r"(.{2,}a)ns?")

_stemmer = snowballstemmer.stemmer("swedish")


def _stem(word: str, is_indexed) -> str:
    """The stem shared by all forms of a word."""
    for singular, _plural, pattern in _CHANGING_STEMS:
        if match := pattern.fullmatch(word):
            return match.group(1) + singular
    if match := _DERIVED.fullmatch(word):
        return next(group for group in match.groups() if group)
    if (match := _DEFINITE_AN.fullmatch(word)) and is_indexed(match.group(1)):
        # skolan is a form of skola, but detaljplan is not a form of "detaljpla".
        return _stemmer.stemWord(match.group(1))
    if (match := _AGENT_PLURAL.fullmatch(word)) and is_indexed(match.group(1) + "e"):
        # lärarna belongs to lärare; bilarna has no "bilare" and stays with bil.
        return match.group(1) + "e"
    return _stemmer.stemWord(word)


def _scan_prefixes(stem: str) -> set[str]:
    """Prefixes that together cover every form of the stem."""
    prefixes = {stem.removesuffix("e") if stem.endswith("are") else stem}
    for singular, plural, _pattern in _CHANGING_STEMS:
        if stem.endswith(singular):
            prefixes.add(stem[: -len(singular)] + plural)
    return prefixes


def word_forms(word: str) -> list[str]:
    """The word itself followed by its other indexed forms."""
    word = word.lower()
    if not word.isalpha():
        return [word]
    forms: set[str] = set()
    with connection.cursor() as cursor:

        def is_indexed(term: str) -> bool:
            cursor.execute("SELECT 1 FROM search_documentvocab WHERE term = %s", [term])
            return cursor.fetchone() is not None

        stem = _stem(word, is_indexed)
        if len(stem) < MIN_STEM_CHARS:
            return [word]
        for prefix in _scan_prefixes(stem):
            # Stemming only strips endings, so a range scan finds all forms.
            cursor.execute(
                "SELECT term FROM search_documentvocab WHERE term >= %s AND term < %s",
                [prefix, prefix + "\U0010ffff"],
            )
            candidates = [term for (term,) in cursor.fetchall()]
            forms.update(term for term in candidates if _stem(term, is_indexed) == stem)
    forms.discard(word)
    return [word, *sorted(forms)]
