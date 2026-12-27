"""Stockholm: meeting pages, protocol parsing, and republished documents."""

import datetime

import pytest
from django.urls import reverse

from core.dnrs import clean_title, dnr_pattern, normalize_dnr
from core.models import (
    Authority, Body, Case, Decision, Document, DocumentAssociation, DocumentPage, DocumentVersion, Vote, VoteRecord,
)
from core.textmatch import find_heading_page
from ingestion import pipeline, stockholm
from ingestion.adapters.stockholm import StockholmAdapter, classify_document, classify_protocols

MEETING_URL = "https://meetingspublic.stockholm.se/committees/kommunfullmaktige/mote-{}"


def _file(url, name, size="94kb"):
    return (
        f'<li><span class="inner-list-item-name"><a href="{url}?downloadMode=open">{name}</a></span>'
        f'<span class="file-size">{size}</span></li>'
    )


def _page(prefix, files, protocols=""):
    rows = "".join(
        f'<li class="meeting-item-row"><span class="list-item-number">{number}</span>'
        f'<div class="list-item-name"><span class="item-title">{title}</span></div>'
        f'<div class="meeting-item-content"><ul>{"".join(_file(f"/{prefix}/{slug}", name) for slug, name in entries)}'
        f"<li>Skyddad på grund av sekretess</li></ul></div></li>"
        for number, title, entries in files
    )
    return (
        f'<div id="agendaTabContent"><ul>{rows}</ul></div><div id="protocolTabContent">{protocols}</div>'
    ).encode()


class _Fetcher:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        return type("Response", (), {"content": self.pages[url]})()


MOTION = (1, "Motion om bänkar", [("motion-om-bankarpdf", "Motion om bänkar (1234567).pdf")])
PLAN_A = (2, "Detaljplan för Yxan", [("bilaga-planpdf", "Bilaga - Planbeskrivning.pdf")])
PLAN_B = (2, "Detaljplan för Sågen", [("bilaga-planpdf", "Bilaga - Planbeskrivning.pdf")])


@pytest.fixture
def adapter():
    protocols = (
        '<div class="document-name-container"><a href="/m1/protocol/signerad-p1pdf?downloadMode=open">'
        "(Signerad) Protokoll KF 2026-03-09.pdf</a></div>"
        '<div class="document-name-container"><a href="/m1/protocol/p1-debattpdf?downloadMode=open">'
        "Protokoll KF 2026-03-09 med debatt.pdf</a></div>"
    )
    return StockholmAdapter(
        _Fetcher(
            {
                StockholmAdapter.body_source_url: b'<a href="/committees/kommunfullmaktige/mote-2026-03-09">a</a>'
                b'<a href="/committees/kommunfullmaktige/mote-2026-04-13">b</a>'
                b'<a href="/committees/kommunstyrelsen/mote-2026-03-10">c</a>',
                MEETING_URL.format("2026-03-09"): _page("m1", [MOTION, PLAN_A], protocols),
                MEETING_URL.format("2026-04-13"): _page("m2", [MOTION, PLAN_B]),
            }
        )
    )


def test_meetings_are_discovered_by_date(adapter):
    urls = adapter.discover_meeting_urls(datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
    assert urls == [MEETING_URL.format("2026-03-09")]


def test_meeting_page(adapter):
    snapshot = adapter.fetch_meeting(MEETING_URL.format("2026-03-09"))
    assert (snapshot.date, snapshot.title) == (datetime.date(2026, 3, 9), "Kommunfullmäktige 9 mars 2026")
    assert [(item.agenda_number, item.title) for item in snapshot.agenda_items] == [
        (1, "Motion om bänkar"), (2, "Detaljplan för Yxan"),
    ]
    assert [(doc.title, doc.doc_type, doc.agenda_number) for doc in snapshot.documents] == [
        ("(Signerad) Protokoll KF 2026-03-09", "protokoll", None),
        ("Protokoll KF 2026-03-09 med debatt", "debattprotokoll", None),
        ("Motion om bänkar", "motion", 1),
        ("Bilaga - Planbeskrivning", "bilaga", 2),
    ]


@pytest.mark.parametrize("title, doc_type", [
    ("R1 Utl Budget för 2027", "arende"),
    ("Svar på interpellation av Nike Örbrink (KD)", "arende"),
    ("Interpellation av Nike Örbrink (KD)", "interpellation"),
    ("Motion om bänkar", "motion"),
    ("Bilaga - Plankarta", "bilaga"),
])
def test_document_types(title, doc_type):
    assert classify_document(title) == doc_type


def test_unsigned_protocol_counts_when_none_is_signed():
    assert classify_protocols(["Protokoll KF", "Protokoll KF med debatt"]) == ["protokoll", "debattprotokoll"]
    assert classify_protocols(["(Signerad) Protokoll § 15", "(Signerad) Protokoll", "Protokoll"]) == [
        "protokoll", "protokoll", "debattprotokoll",
    ]


def test_republished_file_is_one_document(db, adapter):
    body = pipeline.ensure_source(StockholmAdapter)
    assert body.seat_count == 101
    run = pipeline.begin_run("test")
    for date in ("2026-03-09", "2026-04-13"):
        pipeline._persist_meeting(body, adapter.fetch_meeting(MEETING_URL.format(date)), run)
    motion = Document.objects.get(doc_type="motion")
    assert [str(a.meeting.date) for a in motion.associations.all()] == ["2026-03-09", "2026-04-13"]
    # The same file name and size on another case is another document.
    assert Document.objects.filter(doc_type="bilaga").count() == 2


NAMES_YES = "Anna Ek (S), Bo Al (V), Cia Bok (5)"
PROTOCOL = f"""
§1 Mötet öppnas 1
§2 Taxa för avfall 2

## § 1 Mötet öppnas

## § 2 Taxa för avfall Hemställan från kommunstyrelsen

KS 2025/1122-1.4

**Beslut**

- 1\\. Taxan godkänns.

Sida 3 (9) 2026-03-09

- 2\\. Vakanser bordläggs inte.

**Reservationer**

Samtliga ledamöter för Moderaterna och Liberalerna reserverar sig mot beslutet.

**Ärendet**

Texten nämner
§ 40 i en annan lag.

**Omröstning**

Omröstning 1, den som vill bifalla förslaget röstar ja. Den som vill avslå det röstar nej.

**Omröstningsresultat**

Omröstning 1, med 3 ja-röster och 1 nej-röster beslutar kommunfullmäktige enligt kommunstyrelsens förslag, bilaga 2.

Omröstning 2, med 1 ja-röster och 2 nej-röster beslutar kommunfullmäktige enligt Moderaternas förslag, bilaga 3.

**§ 3 Bordlagda motioner**

Motionerna med nummer 42-43 i kungörelsen bordläggs.

**§ 4 Motion om bänkar Motion av Dan Dal och Gun Gran (båda M)**

KS 2024/9

## Beslut

Motionen besvaras med hänvisning till vad som sägs i utlåtandet.

**Bilaga 2 - Voteringsbilaga**

**Ärende:** Taxa för avfall

Antal Ja: **3** Antal Nej: **1** Antal Avstår: **0** Antal Frånvarande: **1** Antal Kvittade: **1**

Voteringsbeskrivning: Tid: 16:36 Ärende 9 votering 1 Röstat JA

{NAMES_YES}

Röstat NEJ

Dan Dal (M)

Röstat Avstår

Frånvarande

Eva El (C)

Kvittade

Fia Fur (KD)

# Bilaga 3.

**Ärende:** Taxa för avfall, förslag av Gun Gran (SD)

Antal Ja: **1** Antal Nej: **2** Antal Avstår: **1** Antal Frånvarande: **0** Antal Kvittade: **0**

| 56 | (S) | Anna Ek | Ledamot | Ja |
| --- | --- | --- | --- | --- |
| 57 | (M) | Dan Dal | Ledamot | Nej |
| 58 | (V) | Bo Al | 1:e v Ordf | Nej |

Sida 8 (9)

| 59 | (C) | Eva El | Ersättare | Avstår |
"""


def test_decisions():
    parsed = [
        (d.printed_agenda_number, d.printed_agenda_title, d.printed_dnr, d.decision_text, d.outcome)
        for d in stockholm.parse_decisions(PROTOCOL)
    ]
    assert parsed == [
        (2, "Taxa för avfall", "KS 2025/1122", "1. Taxan godkänns. 2. Vakanser bordläggs inte.", "bordlaggning"),
        (3, "Bordlagda motioner", "", "Motionerna med nummer 42-43 i kungörelsen bordläggs.", "bordlaggning"),
        (
            4, "Motion om bänkar", "KS 2024/9",
            "Motionen besvaras med hänvisning till vad som sägs i utlåtandet.", "besvarad",
        ),
    ]


@pytest.mark.parametrize("text, outcome", [
    ("Interpellationen är besvarad.", "besvarad"),
    ("Motionen avslås med hänvisning till utlåtandet.", "avslag"),
    ("Ärendet återremitteras.", "ateremittera"),
    ("1. Avsägelser godkänns. 2. Val förrättas enligt förslag. 3. Vakanser bordläggs.", "val"),
    ("1. Interpellationen får ställas. 2. Interpellationen bordläggs.", "bordlaggning"),
    ("Exploateringsnämnden medges rätt att genomföra projektet.", "bifall"),
    ("Följande ärenden anmäls till kommunfullmäktige: Motionen avslås", "annat"),
])
def test_outcomes(text, outcome):
    assert stockholm._outcome(text) == outcome


def test_votes():
    first, second = stockholm.parse_votes(PROTOCOL)
    assert first.printed_agenda_number == second.printed_agenda_number == 2
    assert first.proposition.startswith("Omröstning 1, den som vill bifalla förslaget röstar ja.")
    assert first.decision_text == "enligt kommunstyrelsens förslag"
    assert [(r.member_name, r.party_code, r.stance) for r in first.records] == [
        ("Anna Ek", "S", "ja"), ("Bo Al", "V", "ja"), ("Cia Bok", "S", "ja"),
        ("Dan Dal", "M", "nej"), ("Eva El", "C", "franvarande"), ("Fia Fur", "KD", "franvarande"),
    ]
    assert first.records_match_tally and second.records_match_tally
    assert [r.party_codes for r in first.reservations] == [["M", "L"]]
    # The second appendix is a table instead of comma-separated lists.
    assert [(r.member_name, r.stance) for r in second.records] == [
        ("Anna Ek", "ja"), ("Dan Dal", "nej"), ("Bo Al", "nej"), ("Eva El", "avstar"),
    ]


def test_diarienummer():
    [printed] = dnr_pattern("stockholms-stad").findall("dnr KS 2025/1122-1.4, SBN 2024/5")
    assert printed == "KS 2025/1122"
    assert normalize_dnr(printed) == normalize_dnr("ks2025/1122") == "KS 2025/1122"
    assert normalize_dnr("ksn-2024-03238") == "KSN-2024-03238"


@pytest.fixture
def stockholm_protocol(db):
    authority = Authority.objects.create(slug="stockholms-stad", name="Stockholms stad", kind="municipality")
    body = Body.objects.create(authority=authority, slug="kommunfullmaktige", name="Kommunfullmäktige")
    meeting = body.meetings.create(date="2026-03-09", title="Möte", source_url="https://example.test/m")
    document = Document.objects.create(
        title="Protokoll Stockholm", doc_type="protokoll", primary_source_url="https://example.test/p"
    )
    DocumentAssociation.objects.create(document=document, meeting=meeting)
    version = DocumentVersion.objects.create(
        document=document, sha256="a" * 64, original_url="https://example.test/p",
        processing_status="processed", markdown=PROTOCOL,
    )
    document.current_version = version
    document.save()
    return version


def test_motion_without_dnr_joins_the_case_of_its_agenda_item(stockholm_protocol):
    meeting = stockholm_protocol.document.associations.get().meeting
    texts = {
        "R1 Utl Motion om bänkar": ("arende", "Dnr KS 2025/10. Se även KS 2020/99."),
        "Motion om bänkar": ("motion", "Fler bänkar behövs."),
    }
    item = meeting.agenda_items.create(agenda_number=1, title="Motion om bänkar")
    for title, (doc_type, text) in texts.items():
        url = f"https://example.test/{doc_type}"
        document = Document.objects.create(title=title, doc_type=doc_type, primary_source_url=url)
        document.current_version = DocumentVersion.objects.create(
            document=document, sha256=doc_type.ljust(64, "0"), original_url=url,
            processing_status="processed", markdown=text,
        )
        document.save()
        DocumentAssociation.objects.create(document=document, meeting=meeting, agenda_item=item)

    pipeline.build_cases()
    case = Case.objects.get(dnr="KS 2025/10")
    assert (case.title, case.kind) == ("Motion om bänkar", "motion")
    assert {link.document.doc_type for link in case.case_documents.all()} == {"arende", "motion"}
    motion = Document.objects.get(doc_type="motion")
    assert [link.case for link in motion.case_links.all()] == [case]


@pytest.mark.parametrize("title", ["R1 Utl Motion om bänkar", "R1+R5 - Utl - Motion om bänkar", "18. Motion om bänkar"])
def test_clean_title(title):
    assert clean_title(title) == "Motion om bänkar"


def test_each_municipality_uses_its_own_parser(stockholm_protocol):
    run = pipeline.begin_run("test")
    assert pipeline.extract_decisions(run=run)["decisions"] == 3
    assert pipeline.extract_votes(run=run)["votes"] == 2
    stockholm_protocol.refresh_from_db()
    assert stockholm_protocol.decision_parser_version == stockholm.DECISION_PARSER_VERSION
    assert stockholm_protocol.vote_parser_version == stockholm.VOTE_PARSER_VERSION
    assert set(Decision.objects.values_list("parser_version", flat=True)) == {stockholm.DECISION_PARSER_VERSION}
    assert pipeline.extract_votes(run=run)["versions"] == 0


def test_heading_page_is_not_the_table_of_contents(stockholm_protocol):
    for number, text in ((1, "§2 Taxa för avfall 2"), (2, "§ 2 Taxa för avfall\nKS 2025/1122")):
        DocumentPage.objects.create(document_version=stockholm_protocol, number=number, text=text)
    assert find_heading_page(stockholm_protocol.pk, 2, "Taxa för avfall") == 2


def test_namesakes_in_two_municipalities_have_separate_pages(client, stockholm_protocol, stored_version):
    pipeline.extract_votes(run=pipeline.begin_run("test"))
    _, uppsala_version = stored_version
    other = Vote.objects.create(document_version=uppsala_version, sequence=1, agenda_title="Uppsalas ärende")
    uppsala_version.document.current_version = uppsala_version
    uppsala_version.document.save()
    VoteRecord.objects.create(vote=other, position=1, member_name="Anna Ek", party_code="S", stance="nej")

    pages = {
        slug: client.get(reverse("website:member", args=[slug, "anna-ek"])).content.decode()
        for slug in ("uppsala-kommun", "stockholms-stad")
    }
    assert "Uppsalas ärende" in pages["uppsala-kommun"] and "Taxa för avfall" not in pages["uppsala-kommun"]
    assert "Taxa för avfall" in pages["stockholms-stad"] and "Uppsalas ärende" not in pages["stockholms-stad"]

    party = client.get(reverse("website:party", args=["stockholms-stad", "s"])).content.decode()
    assert "Uppsalas ärende" not in party
    assert reverse("website:member", args=["stockholms-stad", "anna-ek"]) in party
    assert client.get(reverse("website:party", args=["uppsala-kommun", "m"])).status_code == 404

    votes = client.get(reverse("website:votes"), {"kommun": "stockholms-stad"}).content.decode()
    assert "Taxa för avfall" in votes and "Uppsalas ärende" not in votes
    everything = client.get(reverse("website:votes")).content.decode()
    assert "Taxa för avfall" in everything and "Uppsalas ärende" in everything
