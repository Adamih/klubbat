"""The rows of the public site's database, table by table, sorted by key."""

from collections import defaultdict

from django.db import connection
from django.db.models import Count, Min
from django.template.loader import render_to_string

from core.models import Decision, Document, DocumentAssociation, DocumentPage, Vote
from core.textmatch import normalize_for_match
from website import views


def _meeting_text(references):
    """One line naming the meetings a search hit belongs to."""
    if len(references) > 2:
        return references[0] + f" +{len(references) - 1} möten"
    return " · ".join(references) or "okänd möteskoppling"


def _meetings_by_document(doc_ids):
    """Map document id -> human-readable meeting references, in meeting order."""
    info = defaultdict(list)
    associations = (
        DocumentAssociation.objects.filter(document_id__in=doc_ids)
        .select_related("meeting", "meeting__body", "meeting__body__authority")
        .order_by("meeting__date")
    )
    for association in associations:
        meeting = association.meeting
        info[association.document_id].append(
            f"{meeting.date.isoformat()} · {meeting.body.name} ({meeting.body.authority.name})"
        )
    return info


def doc_rows():
    documents = list(Document.objects.exclude(current_version=None).order_by("current_version_id"))
    meetings = _meetings_by_document([d.pk for d in documents])
    with_votes = set(Vote.objects.values_list("document_version_id", flat=True))
    for d in documents:
        yield (
            d.current_version_id,
            d.pk,
            d.title,
            d.doc_type,
            d.get_doc_type_display(),
            d.primary_source_url,
            _meeting_text(meetings.get(d.pk, [])),
            int(d.current_version_id in with_votes),
        )


def _sql_rows(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        yield from cursor.fetchall()


_DOC_MEETING_SQL = """
SELECT DISTINCT d.current_version_id, m.id, b.id, b.authority_id, m.date
FROM core_documentassociation a
JOIN core_document d ON d.id = a.document_id
JOIN core_meeting m ON m.id = a.meeting_id
JOIN core_body b ON b.id = m.body_id
WHERE d.current_version_id IS NOT NULL
ORDER BY 1, 2
"""

_DOC_TOPIC_SQL = """
SELECT d.current_version_id, t.topic_id
FROM core_tag t JOIN core_document d ON d.id = t.document_id
WHERE d.current_version_id IS NOT NULL
UNION
SELECT de.document_version_id, t.topic_id
FROM core_tag t
JOIN core_decision de ON de.id = t.decision_id
JOIN core_document d ON d.current_version_id = de.document_version_id
ORDER BY 1, 2
"""


def doc_meeting_rows():
    return _sql_rows(_DOC_MEETING_SQL)


def doc_topic_rows():
    return _sql_rows(_DOC_TOPIC_SQL)


def index_rows():
    """The searched texts: only current versions are indexed."""
    return (
        Document.objects.exclude(current_version=None)
        .exclude(current_version__markdown="")
        .order_by("current_version_id")
        .values_list("current_version_id", "title", "current_version__markdown")
        .iterator()
    )


def page_rows():
    current = Document.objects.exclude(current_version=None).values("current_version_id")
    pages = DocumentPage.objects.filter(document_version_id__in=current).order_by("document_version_id", "number")
    for version_id, number, text in pages.values_list("document_version_id", "number", "text").iterator():
        yield version_id, number, normalize_for_match(text)


def _first_meeting(document):
    association = next(iter(document.associations.all()), None)
    return association.meeting if association else None


def _authorities(document) -> str:
    """The document's municipalities as ",slug,slug,", to be matched with instr()."""
    slugs = {a.meeting.body.authority.slug for a in document.associations.all()}
    return f",{','.join(sorted(slugs))},"


def _html(template, context) -> str:
    return render_to_string(template, context).strip()


def vote_rows():
    votes = list(
        Vote.objects.filter(document_version_id__in=views.current_version_ids())
        .select_related("document_version__document")
        .prefetch_related("records", "reservations", "document_version__document__associations__meeting__body__authority")
        .annotate(meeting_date=Min("document_version__document__associations__meeting__date"))
        .annotate(record_count=Count("records", distinct=True))
        .order_by("pk")
    )
    for vote, row in zip(votes, views.shape_votes(votes)):
        row["document"] = vote.document_version.document
        row["meeting"] = _first_meeting(row["document"])
        parties = {record.party_code for record in vote.records.all()}
        yield (
            vote.pk,
            vote.meeting_date and vote.meeting_date.isoformat(),
            vote.document_version_id,
            vote.sequence,
            vote.vote_type,
            _authorities(row["document"]),
            f",{','.join(sorted(parties))},",
            vote.record_count,
            _html("website/_vote_row.html", {"item": row}),
        )


def decision_rows():
    decisions = list(
        Decision.objects.filter(document_version_id__in=views.current_version_ids())
        .select_related("document_version__document")
        .prefetch_related(
            "votes__document_version",
            "tags__topic",
            "document_version__document__associations__meeting__body__authority",
        )
        .annotate(meeting_date=Min("document_version__document__associations__meeting__date"))
        .order_by("pk")
    )
    cases = views.cases_by_decision(decisions)
    for decision in decisions:
        document = decision.document_version.document
        row = {
            "decision": decision,
            "document": document,
            "meeting": _first_meeting(document),
            "subject": decision.printed_agenda_title,
            "votes": decision.votes.all(),
            "case": cases.get(decision.pk),
        }
        yield (
            decision.pk,
            decision.meeting_date and decision.meeting_date.isoformat(),
            decision.document_version_id,
            decision.sequence,
            decision.outcome,
            _authorities(document),
            _html("website/_decision_row.html", {"row": row}),
        )
