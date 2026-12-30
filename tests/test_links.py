"""Checking links to the municipalities' PDFs (ingest/links.py)."""

import httpx
import pytest

from ingest import config, links
from ingest.__main__ import main


def test_problems_are_reported(monkeypatch):
    monkeypatch.setattr(links, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(config, "RETRY_BACKOFF_SECONDS", 0)
    calls = []

    def answer(request):
        calls.append(request.url.path)
        assert request.method == "HEAD"
        pdf = {"content-type": "application/pdf", "content-length": "100"}
        if request.url.path == "/moved":
            return httpx.Response(301, headers={"location": "/start"})
        if request.url.path == "/start":
            return httpx.Response(200, headers={"content-type": "text/html"})
        if request.url.path == "/gone":
            return httpx.Response(404)
        if request.url.path == "/busy" and calls.count("/busy") == 1:
            return httpx.Response(503)
        if request.url.path == "/down":
            raise httpx.ConnectError("down")
        return httpx.Response(200, headers=pdf)

    urls = [("/ok", 100), ("/unknown-size", None), ("/busy", 100), ("/moved", 100), ("/gone", 100), ("/new", 90), ("/down", 1)]
    found = links.check_all([(f"https://a.se{path}", size) for path, size in urls], httpx.MockTransport(answer))
    assert {url.removeprefix("https://a.se"): problem.split(" ")[0] for url, problem in found} == {
        "/moved": "not",
        "/gone": "status",
        "/new": "changed:",
        "/down": "no",
    }


def test_nothing_to_check():
    assert links.check_all([]) == []


def test_command_checks_current_versions(data, monkeypatch, capsys):
    document, _ = data.add_document("protokoll", "Protokoll")
    new = data.add("core_documentversion", document_id=document, original_url="https://a.se/new", size_bytes=2)
    data.set("core_document", document, current_version_id=new)
    checked = []
    monkeypatch.setattr(links, "check_all", lambda found: checked.extend(found) or [])
    main(["check_links"])
    assert checked == [("https://a.se/new", 2)]
    assert "All 1 links work" in capsys.readouterr().out

    monkeypatch.setattr(links, "check_all", lambda found: [("https://a.se/new", "status 404")])
    with pytest.raises(SystemExit, match="1 of 1"):
        main(["check_links", "--sample", "5"])
