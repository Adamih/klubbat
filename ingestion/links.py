"""Check that the municipalities' PDFs are still where we link to them.

The public site links to the originals, not to the preserved copies, so moved
files leave dead links. Only headers are requested, not the files themselves.
"""

import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx
from django.conf import settings

PAUSE_SECONDS = 0.1


def check(client: httpx.Client, url: str, size: int | None) -> str | None:
    """What is wrong with the link, or None."""
    try:
        response = client.head(url)
        if response.status_code in (429, 500, 502, 503, 504):
            time.sleep(settings.RETRY_BACKOFF_SECONDS)
            response = client.head(url)
    except httpx.HTTPError as error:
        return f"no answer ({type(error).__name__})"
    if response.status_code != 200:
        return f"status {response.status_code}"
    # A site may answer with a normal page where the file used to be.
    content_type = response.headers.get("content-type", "")
    if "pdf" not in content_type and "octet-stream" not in content_type:
        return f"not a PDF ({content_type or 'unknown type'})"
    length = response.headers.get("content-length", "")
    if size and length.isdigit() and int(length) != size:
        return f"changed: {int(length):,} bytes, saved copy has {size:,}"
    return None


def check_all(links: list[tuple[str, int | None]], transport=None) -> list[tuple[str, str]]:
    """(url, problem) for each link that has one. One request at a time per site."""
    by_host = defaultdict(list)
    for url, size in links:
        by_host[urlsplit(url).netloc].append((url, size))

    def check_host(host_links):
        problems = []
        headers = {"User-Agent": settings.SOURCE_USER_AGENT}
        with httpx.Client(headers=headers, timeout=30, follow_redirects=True, transport=transport) as client:
            for url, size in host_links:
                if problem := check(client, url, size):
                    problems.append((url, problem))
                time.sleep(PAUSE_SECONDS)
        return problems

    if not by_host:
        return []
    with ThreadPoolExecutor(len(by_host)) as pool:
        return [problem for problems in pool.map(check_host, by_host.values()) for problem in problems]
