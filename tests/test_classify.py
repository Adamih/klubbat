"""Topic classification (stage D): labelled examples and generated topics."""

import json

import pytest

from ingest import classify, decisions, pipeline

# Fake embedding space: one dimension per topic, lit by topic keywords. Centroids
# built from the label set's own seeds land almost diagonal, so classification
# behaves like keyword matching but exercises the real centroid machinery.
KEYWORDS = {
    "skola": ["skol", "förskola", "utbildning"],
    "omsorg": ["socialtjänst", "äldre", "lss", "familjehem"],
    "trafik": ["cykelväg", "spårväg", "busslinje", "gaturum", "väghållning", "kollektivtrafik"],
    "miljo": ["klimat", "naturvård", "avfall", "miljö-"],
    "stadsbyggnad": ["detaljplan", "markanvisning", "exploatering", "översiktsplan"],
    "boende": ["bostads", "hyror"],
    "kultur": ["kulturskolan", "bibliotek", "fritid", "idrott", "förenings", "badhus", "simhall", "teater", "kulturarv"],
    "naringsliv": ["näringsliv", "besöksnäring", "arbetsmarknad"],
    "ekonomi": ["budget", "taxor", "avgifter", "bidrag", "skatter"],
    "raddning": ["räddningstjänst", "kriminal", "trygghet"],
    "organisation": ["justerare", "föredragningslista", "anmälningsärenden", "sammansättning", "protokoll"],
}


def fake_embed(texts):
    slugs = list(KEYWORDS)
    out = []
    for text in texts:
        tl = text.lower()
        vec = [1.0 if any(k in tl for k in KEYWORDS[slug]) else 0.0 for slug in slugs]
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        out.append([v / norm for v in vec])
    return out


@pytest.fixture
def labels(monkeypatch, tmp_path):
    """Replaces the model, and sets the labelled examples."""
    monkeypatch.setattr(classify, "embed_texts", fake_embed)
    monkeypatch.setattr(classify, "LABELS_PATH", tmp_path / "labels.json")

    def write(*examples):
        named = [dict(zip(("topic", "title", "text"), example), source_url="") for example in examples]
        classify.LABELS_PATH.write_text(json.dumps(named), encoding="utf-8")

    write()
    return write


def _add_decision(data, title, text, dnr=""):
    """In a protocol without topic words."""
    _, version = data.add_document("protokoll", "Protokoll", "Text")
    return data.add(
        "core_decision", document_version_id=version, sequence=1, printed_agenda_number=1,
        printed_agenda_title=title, printed_dnr=dnr, decision_text=text, parser_version="test",
    )


TAGS = "SELECT t.decision_id, t.document_id, p.slug FROM core_tag t JOIN core_topic p ON p.id = t.topic_id ORDER BY t.id"


def test_topics_seeded_from_label_set(data, labels):
    for _ in range(2):
        assert pipeline.classify_content(data.db, run=data.run)["topics"] == len(classify.TOPIC_LABEL_SET)
    assert data.rows("SELECT slug FROM core_topic ORDER BY id") == [topic["slug"] for topic in classify.TOPIC_LABEL_SET]


def test_classifies_decisions_and_documents(data, labels):
    decision = _add_decision(
        data,
        "Svar på motion om skolpersonal från Erik Pelling (S)",
        "Kommunfullmäktige beslutar att anta utredningen om skolresultat och rektorsindelning.",
    )
    motion, _ = data.add_document("motion", "Motion om bostäder", "Bostäder och hyror i kommunen behöver öka.")
    assert pipeline.classify_content(data.db, run=data.run)["tagged"] == 2
    assert data.rows(TAGS) == [(decision, None, "skola"), (None, motion, "boende")]
    assert set(data.rows("SELECT classifier_version FROM core_tag")) == {classify._classification_version({})}

    # Stamped targets are skipped on re-run.
    stats = pipeline.classify_content(data.db, run=data.run)
    assert stats["tagged"] == 0 and stats["skipped"] == 2


def test_examples_guide_centroids_without_overriding_source(data, labels):
    example = (
        "Svar på motion om skolpersonal från Erik Pelling (S)",
        "Kommunfullmäktige beslutar att anta utredningen om skolresultat.",
    )
    decision = _add_decision(data, *example)
    labels(("ekonomi", *example))
    before = classify._build_centroids({})["ekonomi"]
    after = classify._build_centroids(classify._example_texts())["ekonomi"]
    school_dimension = list(KEYWORDS).index("skola")
    assert after[school_dimension] > before[school_dimension]

    for force in (False, True):
        assert pipeline.classify_content(data.db, run=data.run, force=force)["tagged"] == 1
        assert data.rows(TAGS) == [(decision, None, "skola")]


def test_example_changes_trigger_reclassification(data, labels):
    _add_decision(data, "Skolpersonal", "Kommunfullmäktige beslutar om skolresultat.")
    stamp = "SELECT classifier_version FROM core_tag"
    pipeline.classify_content(data.db, run=data.run)
    first = data.one(stamp)
    labels(("skola", "Skolpersonal", "Skolresultat"))
    assert pipeline.classify_content(data.db, run=data.run)["tagged"] == 1
    assert data.one(stamp) != first
    assert pipeline.classify_content(data.db, run=data.run)["skipped"] == 1
    for examples in ([("ekonomi", "Skolpersonal", "Skolresultat")], [("ekonomi", "Skolpersonal", "Nya avgifter")], []):
        labels(*examples)
        assert pipeline.classify_content(data.db, run=data.run)["tagged"] == 1
    assert data.one(stamp) == first


def test_mistakes_in_the_examples_are_reported(data, labels):
    labels(("skolan", "Skolpersonal", "Skolresultat"))
    assert pipeline.classify_content(data.db, run=data.run)["failures"] == 1
    assert data.run.failures == 1


def test_no_examples_gives_the_stamp_of_the_published_topics():
    assert classify._classification_version(classify._example_texts()) == "topic-centroid-v3:44136fa355b3678a"


def test_reparsing_removes_the_topics_of_old_decisions(data, labels):
    decision = _add_decision(data, "Skolpersonal", "Kommunfullmäktige beslutar om skolresultat.")
    pipeline.classify_content(data.db, run=data.run)
    version = data.one("SELECT document_version_id FROM core_decision")
    parsed = decisions.ParsedDecision(1, "Skolpersonal", decision_text="Kommunfullmäktige beslutar om nya skolresultat.")
    decisions.store(data.db, version, [parsed], "test")
    assert data.one("SELECT id FROM core_decision") != decision
    assert data.count("core_tag") == 0
    assert pipeline.classify_content(data.db, run=data.run)["tagged"] == 1


def test_list_documents_skipped_and_stale_tags_removed(data, labels):
    title = "Inlämnade motioner till kommunfullmäktige 27 januari 2025"
    motions, _ = data.add_document("motion", title, "Bostäder och hyror behöver öka.")
    # A tag left by a previous version of the classifier must go away.
    topic = data.add("core_topic", slug="boende", label="Boende")
    data.add("core_tag", document_id=motions, topic_id=topic, confidence=0.5, classifier_version="topic-centroid-v1")
    stats = pipeline.classify_content(data.db, run=data.run)
    assert (stats["stale_removed"], stats["tagged"]) == (1, 0)
    assert data.count("core_tag") == 0


def test_dnr_prior_breaks_ties(data, labels):
    decision = _add_decision(data, "Rubrik utan nyckelord", "Inga sökord här alls.", dnr="PBN-2026-00123")
    pipeline.classify_content(data.db, run=data.run)
    # All similarities are 0; the PBN prior lifts stadsbyggnad to the top.
    assert data.rows(TAGS) == [(decision, None, "stadsbyggnad")]


@pytest.mark.parametrize(
    ("available", "capability", "expected"),
    [
        (False, None, "cpu"),
        (True, (6, 1), "cpu"),  # visible GPU, but no kernels for it in this build
        (True, (8, 6), "cuda"),
    ],
)
def test_device_requires_supported_gpu(monkeypatch, available, capability, expected):
    import torch

    monkeypatch.setattr(torch.cuda, "is_available", lambda: available)
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda _index: capability)
    monkeypatch.setattr(torch.cuda, "get_arch_list", lambda: ["sm_75", "sm_86"])
    assert classify._device() == expected
