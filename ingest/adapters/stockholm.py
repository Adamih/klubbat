"""Adapter for Stockholm's meeting portal (MeetingPlus at meetingspublic.stockholm.se).

Structure (verified 2026-12 against the live site):
- Body page /committees/kommunfullmaktige links every meeting since 2018 as
  /committees/kommunfullmaktige/mote-YYYY-MM-DD.
- Meeting page: #agendaTabContent holds one li.meeting-item-row per agenda item
  (number, title, attached files with name and size) and #protocolTabContent
  links the protocols. Files under secrecy are listed without a link.
- A meeting usually has a signed protocol, a copy with the debate appended, and
  sometimes a separate signed protocol for paragraphs approved immediately,
  which the main protocol then leaves out.
- Postponed interpellations and motions are published again, under a new URL,
  at every meeting until they are dealt with.
"""

from __future__ import annotations

import datetime
import hashlib
import re
from urllib.parse import urljoin, urlsplit

from selectolax.parser import HTMLParser

from .base import AgendaItemRef, DocumentRef, MeetingSnapshot, SourceAdapter

BASE_URL = "https://meetingspublic.stockholm.se"
BODY_PATH = "/committees/kommunfullmaktige"
MEETING_PATH_RE = re.compile(r"^/committees/kommunfullmaktige/mote-(\d{4}-\d{2}-\d{2})(?:-\d+)?/?$")
MONTHS = (
    "januari", "februari", "mars", "april", "maj", "juni",
    "juli", "augusti", "september", "oktober", "november", "december",
)
MAX_TITLE_CHARS = 500

# "R1 Utl …", "R1+R5 - Utl - …": the board's report on a case, by department.
_REPORT_RE = re.compile(r"^(?:r\s?[ivx\d]+\W*)*(?:utl|utlåtande)\b", re.IGNORECASE)


def _text(node) -> str:
    return " ".join(node.text(deep=True, separator=" ").split()) if node else ""


def _document_title(raw: str) -> str:
    """The file name without its extension and archive number."""
    title = re.sub(r"\.pdf$", "", raw.strip(), flags=re.IGNORECASE)
    return re.sub(r"\s*\(\d{6,}\)$", "", title)[:MAX_TITLE_CHARS]


def _content_key(file_name: str, size: str, item_title: str) -> str:
    """Identity of a file that is published again at later meetings.

    The item's title is needed too: different cases have attachments with the
    same name and size ("Bilaga - Planbeskrivning", "2MB").
    """
    if not size:
        return ""
    item = re.sub(r"[\W_]+", "", item_title).lower()
    return hashlib.sha256(f"{file_name}|{size}|{item}".encode()).hexdigest()


def classify_document(title: str) -> str:
    """Map an agenda file's name to a Document.DocType value."""
    t = title.lower()
    if t.startswith("bilaga"):
        return "bilaga"
    if _REPORT_RE.match(t) or t.startswith("svar på"):
        return "arende"
    for prefix, doc_type in (("interpellation", "interpellation"), ("motion", "motion"), ("fråga", "fraga")):
        if t.startswith(prefix):
            return doc_type
    return "arende"


def classify_protocols(titles: list[str]) -> list[str]:
    """The protocols to parse, and the copies that append the debate."""
    signed = ["(signerad)" in title.lower() for title in titles]
    return [
        "protokoll" if is_signed or (not any(signed) and "debatt" not in title.lower()) else "debattprotokoll"
        for title, is_signed in zip(titles, signed)
    ]


class StockholmAdapter(SourceAdapter):
    slug = "kommunfullmaktige"
    body_name = "Kommunfullmäktige"
    authority = {"slug": "stockholms-stad", "name": "Stockholms stad", "kind": "municipality"}
    body_source_url = BASE_URL + BODY_PATH
    seat_count = 101

    def discover_meeting_urls(self, start: datetime.date, end: datetime.date) -> list[str]:
        response = self.fetcher.get(self.body_source_url)
        tree = HTMLParser(response.content.decode("utf-8", errors="replace"))
        urls = set()
        for anchor in tree.css("a[href]"):
            path = urlsplit(urljoin(BASE_URL, anchor.attributes.get("href") or "")).path
            match = MEETING_PATH_RE.match(path)
            if match and start <= datetime.date.fromisoformat(match.group(1)) <= end:
                urls.add(BASE_URL + path.rstrip("/"))
        return sorted(urls)

    def fetch_meeting(self, url: str) -> MeetingSnapshot:
        response = self.fetcher.get(url)
        tree = HTMLParser(response.content.decode("utf-8", errors="replace"))
        match = MEETING_PATH_RE.match(urlsplit(url).path)
        date = datetime.date.fromisoformat(match.group(1)) if match else None
        title = f"Kommunfullmäktige {date.day} {MONTHS[date.month - 1]} {date.year}" if date else "Möte"

        documents: dict[str, DocumentRef] = {}
        self._add_summons(tree, documents)
        self._add_protocols(tree, documents)
        agenda_items = self._add_agenda(tree, documents)
        return MeetingSnapshot(
            source_url=url,
            date=date,
            title=title,
            html=response.content,
            agenda_items=agenda_items,
            documents=list(documents.values()),
        )

    @staticmethod
    def _add_summons(tree, documents: dict[str, DocumentRef]) -> None:
        link = tree.css_first("#openAgenda")
        href = (link.attributes.get("href") or "") if link else ""
        if "downloadMode=open" in href:
            file_url = urljoin(BASE_URL, href)
            documents[file_url] = DocumentRef(
                url=file_url, title="Föredragningslista", doc_type="foredragningslista", source_context="kallelse"
            )

    @staticmethod
    def _add_protocols(tree, documents: dict[str, DocumentRef]) -> None:
        links = []
        for link in tree.css("#protocolTabContent a[href]"):
            href = link.attributes.get("href") or ""
            if "/protocol/" not in href or "downloadMode=open" not in href:
                continue
            title = _document_title(_text(link))
            if link.attributes.get("id") == "openProtocol":
                # A lone protocol is linked by a button without the file's name.
                slug = urlsplit(href).path.rsplit("/", 1)[1].removesuffix("pdf").strip("-")
                title = slug.replace("signerad-", "(Signerad) ").replace("protokoll-kf-", "Protokoll KF ")
            links.append((urljoin(BASE_URL, href), title))
        for (file_url, title), doc_type in zip(links, classify_protocols([title for _, title in links])):
            documents[file_url] = DocumentRef(
                url=file_url,
                title=title,
                doc_type=doc_type,
                source_context="protokoll",
                revision_label="signerat" if "(signerad)" in title.lower() else None,
            )

    @staticmethod
    def _add_agenda(tree, documents: dict[str, DocumentRef]) -> list[AgendaItemRef]:
        items = []
        for row in tree.css("#agendaTabContent li.meeting-item-row"):
            number_text = _text(row.css_first(".list-item-number"))
            number = int(number_text) if number_text.isdigit() else None
            title = _text(row.css_first(".list-item-name .item-title"))[:MAX_TITLE_CHARS]
            if title:
                items.append(AgendaItemRef(number, None, title))
            for entry in row.css(".meeting-item-content li"):
                link = entry.css_first(".inner-list-item-name a[href]")
                href = (link.attributes.get("href") or "") if link else ""
                if "downloadMode=open" not in href:
                    continue
                file_url = urljoin(BASE_URL, href)
                file_name = urlsplit(file_url).path.rsplit("/", 1)[1]
                size = _text(entry.css_first(".file-size")).replace(" ", "")
                doc_title = _document_title(_text(link))
                documents.setdefault(
                    file_url,
                    DocumentRef(
                        url=file_url,
                        title=doc_title,
                        doc_type=classify_document(doc_title),
                        source_context="kallelse: ärenden",
                        agenda_number=number,
                        content_key=_content_key(file_name, size, title),
                    ),
                )
        return items
