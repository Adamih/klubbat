"""Check that the Worker answers exactly like the local Django site.

Needs an exported and loaded database (see README) and a running Worker:

    npx wrangler dev --port 8787            # in worker/
    .venv/bin/python worker/test/parity.py [http://localhost:8787]

Compares whole pages, so filters, order, snippets, page references, form state
and pagination are all covered, and the word stems of every indexed word.
"""

import difflib
import json
import logging
import os
import random
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

import httpx
from django.db import connection
from django.test import Client

from core.models import Authority, Body, Decision, Topic, Vote
from search import forms
from website import static_pages

logging.getLogger("httpx").setLevel(logging.WARNING)
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8787"
WORDS = """detaljplan kollektivtrafik skola förskola motion Fyrishov badhus cykelbana Gränby Stenhagen
Sommarteatern budget bibliotek äldreboende lärare träd bostad avgift park simhall interpellation reservation
trygghet hyresrätt cykel nämnd gata företag barn strand elev ärende Solem Nasari väg lokal kostnad förening buss
skog ungdom verksamhet klass nyhet resa skatt plats lägenhet avtal bidrag medborgare politiker bro regel bok
innerstad lärarna skolan detaljplanen cyklar""".split()
QUERIES = WORDS + [
    "detaljplan Gränby", "budget skola 2026", '"kommunal skatt"', '"mål och budget"', "detaljplan*", "KS*",
    "cykel* bana", "och", "i", "2025", "Stockholm Uppsala", "zzzfinnsinte", "AND or NOT", "o'connor", "!!!", "  skola  ",
    '"', '"budget" budget', "<b>skola</b>", "100 %", "skola&budget", "a+b", "KSN-2024-00123", "ÄLDRE", "§ 12", "e-post",
    "x" * 300, "näringsliv arbetsmarknad integration", '"i enlighet med" förslag', "~tilde *stjärna",
]


def search_urls():
    yield "/"
    for q in QUERIES:
        yield "/?" + urlencode({"q": q})
    uppsala, stockholm = Authority.objects.order_by("pk")
    body = Body.objects.first()
    filters = [
        {"myndighet": uppsala.pk}, {"myndighet": stockholm.pk, "fran": "2026-01-01"}, {"organ": body.pk, "typ": "protokoll"},
        {"fran": "2025-03-01", "till": "2025-06-30"}, {"typ": "motion"}, {"rostning": 1}, {"rostning": 1, "sida": 2},
        {"sida": 2}, {"sida": 9999}, {"sida": "x"}, {"sida": -3}, {"typ": "finnsinte"}, {"myndighet": 0},
        {"fran": "2025-13-45"}, {"amne": "finnsinte"},
        {"typ": "", "myndighet": "", "organ": "", "fran": "", "till": "", "amne": ""},
        *({"amne": slug} for slug in Topic.objects.values_list("slug", flat=True)),
    ]
    for q in ("skola", "budget", '"kommunal skatt"'):
        for f in filters:
            yield "/?" + urlencode({"q": q, **f})
    yield "/?typ=motion"
    with connection.cursor() as cursor:
        cursor.execute("SELECT term FROM search_documentvocab WHERE doc > 1")
        terms = [term for (term,) in cursor.fetchall()]
    rng = random.Random(1)
    for _ in range(120):
        yield "/?" + urlencode({"q": " ".join(rng.sample(terms, rng.choice((1, 1, 2))))})


def list_urls():
    slugs = [""] + list(Authority.objects.values_list("slug", flat=True)) + ["finnsinte"]
    for path, types in (("/rostningar/", Vote.VoteType.values), ("/beslut/", Decision.Outcome.values)):
        yield path
        for page in (2, 3, 25, 9999):
            yield f"{path}?sida={page}"
        for slug in slugs:
            for year in ("", 2025, 2026, 1999):
                yield f"{path}?" + urlencode({"kommun": slug, "typ": "", "ar": year})
        for value in [*types, "finnsinte"]:
            yield f"{path}?" + urlencode({"typ": value})
    for party in ("S", "m", "SD", "finnsinte"):
        yield f"/rostningar/?parti={party}"
        yield f"/rostningar/?kommun=uppsala-kommun&parti={party}&sida=2"


def static_paths(sample: int = 40) -> list[str]:
    """Some pages of every kind, and all with characters that need encoding."""
    root = ROOT / "worker" / "build" / "public"
    kinds: dict[str, list[str]] = {}
    for file in root.rglob("index.html"):
        path = f"/{file.parent.relative_to(root)}/"
        kinds.setdefault(path.split("/")[1], []).append(path)
    rng = random.Random(1)
    chosen = {path for paths in kinds.values() for path in rng.sample(sorted(paths), min(sample, len(paths)))}
    unusual = sorted(path for paths in kinds.values() for path in paths if quote(path) != path)
    return sorted(chosen | set(rng.sample(unusual, min(sample, len(unusual)))))


def check_static() -> int:
    paths = static_paths()
    with httpx.Client(base_url=BASE, timeout=60) as client:
        wrong = []
        for path in paths:
            response = client.get(quote(path))
            if response.status_code != 200 or response.content != static_pages.render_page(path):
                wrong.append((path, response.status_code))
    print(f"static pages: {len(paths)} compared, {len(wrong)} differ {wrong[:10]}")
    return len(wrong)


def normalize(html: str) -> list[str]:
    html = re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)
    html = html.replace('<a href="/admin/">Admin</a>', "")
    html = re.sub(r"\s+", " ", html)
    html = re.sub(r"\s*(<[^>]*?)\s*>\s*", r"\n\1>\n", html)
    return [line.strip() for line in html.split("\n") if line.strip()]


def check_stems() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT term FROM search_documentvocab")
        words = [term for (term,) in cursor.fetchall()]
    indexed = set(words)
    script = Path(__file__).with_name("stems.ts")
    result = subprocess.run(["node", script], input=json.dumps(words), capture_output=True, text=True, check=True)
    expected = ([forms._stemmer.stemWord(w), forms._stem(w, indexed.__contains__)] for w in words)
    wrong = [w for w, want, got in zip(words, expected, json.loads(result.stdout)) if want != got]
    print(f"stems: {len(words)} words, {len(wrong)} differ {wrong[:10]}")
    return len(wrong)


def check_pages() -> int:
    local = threading.local()
    django_client = Client(HTTP_HOST="localhost")
    one_at_a_time = threading.Lock()  # search/forms.py shares one stemmer, which is not thread-safe

    def compare(url):
        if not hasattr(local, "http"):
            local.http = httpx.Client(base_url=BASE, timeout=60)
        got = local.http.get(url)
        with one_at_a_time:
            want = normalize(django_client.get(url).content.decode())
        if got.status_code != 200:
            return url, [f"status {got.status_code}"]
        return url, list(difflib.unified_diff(want, normalize(got.text), "django", "worker", lineterm="", n=1))

    urls = list(dict.fromkeys([*search_urls(), *list_urls()]))
    with ThreadPoolExecutor(6) as pool:
        wrong = [(url, diff) for url, diff in pool.map(compare, urls) if diff]
    for url, diff in wrong[:12]:
        print(url[:120], *diff[:14], sep="\n    ")
    print(f"pages: {len(urls)} compared, {len(wrong)} differ")
    return len(wrong)


if __name__ == "__main__":
    raise SystemExit(1 if check_stems() + check_static() + check_pages() else 0)
