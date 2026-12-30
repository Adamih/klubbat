"""Render the pages that need no Worker code to files, for the public site.

Members and parties have no table of their own, so pages are found by following
links: everything the known pages and list rows link to is rendered too. That
also shows links that lead nowhere.
"""

import html
import multiprocessing
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.db import connections
from django.http import Http404
from django.test import RequestFactory
from django.urls import Resolver404, resolve, reverse

from core.models import AgendaItem, Case, Document, Meeting

STATIC_VIEWS = {
    "website:meetings",
    "website:meeting-detail",
    "website:agenda-item",
    "website:case",
    "website:member",
    "website:party",
    "website:document-detail",
    "website:status",
    "website:settings",
}
_HREF = re.compile(r'href="(/[^"]*)"')


def known_paths() -> set[str]:
    paths = {reverse(f"website:{name}") for name in ("meetings", "status", "settings")}
    for name, model in (("meeting-detail", Meeting), ("agenda-item", AgendaItem), ("document-detail", Document)):
        paths.update(reverse(f"website:{name}", args=[pk]) for pk in model.objects.values_list("pk", flat=True))
    paths.update(case.get_absolute_url() for case in Case.objects.select_related("authority"))
    return {unquote(path) for path in paths}


def static_links(text: str) -> set[str]:
    """The static pages of this site that the HTML links to, as decoded paths."""
    found = set()
    for href in set(_HREF.findall(text)):
        path = unquote(urlsplit(html.unescape(href)).path)
        try:
            if resolve(path).view_name in STATIC_VIEWS:
                found.add(path)
        except Resolver404:
            continue  # a link inside a document's own text
    return found


def file_path(root: Path, path: str) -> Path:
    """Where a page is stored; "/moter/" is served from "moter/index.html"."""
    target = root / path.strip("/") / "index.html"
    if ".." in Path(path).parts or not path.endswith("/"):
        raise ValueError(f"Cannot store {path!r} as a file")
    return target


def write_if_changed(target: Path, content: bytes) -> bool:
    if target.is_file() and target.read_bytes() == content:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return True


def render_page(url: str) -> bytes | None:
    """A page as the public site shows it, or None if there is no such page."""
    match = resolve(urlsplit(url).path)
    request = RequestFactory().get("/", QUERY_STRING=urlsplit(url).query)
    request.published = True
    try:
        return match.func(request, *match.args, **match.kwargs).content
    except Http404:
        return None


def _render(job):
    root, path = job
    content = render_page(path)
    if content is None:
        return path, None, False
    return path, static_links(content.decode()), write_if_changed(file_path(root, path), content)


def render_site(root: Path, start: set[str], processes: int | None = None) -> dict:
    """Render the start pages and everything they link to, below root."""
    connections.close_all()  # SQLite connections must not be shared with child processes
    done: set[str] = set()
    missing: set[str] = set()
    changed = 0
    queue = set(start)
    workers = processes or min(8, os.cpu_count() or 1)
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        while queue:
            done |= queue
            linked = set()
            for path, links, was_changed in pool.imap_unordered(_render, [(root, p) for p in sorted(queue)], 16):
                if links is None:
                    missing.add(path)
                else:
                    linked |= links
                    changed += was_changed
            queue = linked - done
    return {"pages": done - missing, "missing": missing, "changed": changed}
