"""Topical classification (stage D): policy-area tags for decisions and
initiative documents.

The classifier is a nearest-centroid over Swedish sentence embeddings — no
gradient training. Each topic's centroid is anchored on its label, description
and seed phrases (below), then refined by independent labelled examples.
Assignments are stamped with CLASSIFIER_VERSION and the example-set fingerprint:
unchanged assignments are skipped, while example edits re-tag all targets on
the next run. The diarienummer
prefix (e.g. PBN = plan-och-byggnadsnämnden) is used as a small prior.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path

from .db import insert, transaction
from .runs import Run

log = logging.getLogger(__name__)

CLASSIFIER_VERSION = "topic-centroid-v3"

# Examples with the right topic, which move the topics' centroids.
LABELS_PATH = Path(__file__).parent / "labels.json"

# KBLab's Swedish sentence-BERT (National Library of Sweden).
EMBEDDING_MODEL = "KBLab/sentence-bert-swedish-cased"

# Confidence boost for items whose diarienummer prefix names the originating
# nämnd; extended as prefixes are confirmed against real data.
DNR_TOPIC_PRIOR = {"PBN": "stadsbyggnad"}
DNR_PREFIX_RE = re.compile(r"\b([A-ZÅÄÖ]{2,4})-\d{4}-")

# The fixed taxonomy. Seeds are representative decision-title phrases that
# anchor each centroid; descriptions carry the label's meaning.
TOPIC_LABEL_SET: list[dict] = [
    {
        "slug": "skola",
        "label": "Skola och förskola",
        "description": "Skolverksamhet, förskola, utbildning och skolresultat.",
        "seeds": [
            "Svar på motion om skolpersonal",
            "Förskoleplatser och barnomsorg",
            "Rektorsindelning och skolans organisation",
            "Skolresultat och kunskapskrav",
            "Entreprenörskap i undervisningen och skolans kontakt med näringslivet",
        ],
    },
    {
        "slug": "omsorg",
        "label": "Socialtjänst och äldreomsorg",
        "description": "Socialtjänst, äldreboenden, familjeinsatser och funktionsnödsinsatser.",
        "seeds": [
            "Socialtjänstens organisation",
            "Äldreboende och trygghetsboende",
            "LSS-insatser och funktionsnöd",
            "Familjehem och barn och unga",
        ],
    },
    {
        "slug": "trafik",
        "label": "Trafik och kollektivtrafik",
        "description": "Vägar, gator, cykelvägar, spårväg och kollektivtrafik.",
        "seeds": [
            "Cykelvägar och gångbanor",
            "Väghållning och gaturum",
            "Spårväg i Uppsala",
            "Busslinjer och kollektivtrafik",
        ],
    },
    {
        "slug": "miljo",
        "label": "Miljö och klimat",
        "description": "Klimatmål, naturvård, avfall, vatten och miljöskydd.",
        "seeds": [
            "Klimatmål och utsläppsminskning",
            "Naturvård och gröna ytor",
            "Avfallshantering och kretslopp",
            "Miljö- och hälsoskydd",
        ],
    },
    {
        "slug": "stadsbyggnad",
        "label": "Detaljplaner och stadsutveckling",
        "description": "Detaljplaner, markanvisning, exploatering och översiktsplan.",
        "seeds": [
            "Antagande av detaljplan",
            "Markanvisning och exploatering",
            "Översiktsplan för Uppsala kommun",
        ],
    },
    {
        "slug": "boende",
        "label": "Bostäder",
        "description": "Bostadsbyggande, hyror och bostadsförsörjning.",
        "seeds": [
            "Bostadsbyggande och hyror",
            "Allmännyttiga bostäder",
            "Bostadsförsörjning och bostadsbrist",
        ],
    },
    {
        "slug": "kultur",
        "label": "Kultur och fritid",
        "description": "Kulturskola, bibliotek, idrott, fritid, föreningsliv och kulturanläggningar.",
        "seeds": [
            "Kulturskolan och bibliotek",
            "Fritidsgårdar och idrottsanläggningar",
            "Föreningsstöd och evenemang",
            "Badhus och simhallar",
            "Teater, scenkonst och stadsteatern",
            "Kulturarv och stadsbildens historia",
        ],
    },
    {
        "slug": "naringsliv",
        "label": "Näringsliv och arbetsmarknad",
        "description": "Företagande, besöksnäring och arbetsmarknadsåtgärder.",
        "seeds": [
            "Näringslivsutveckling och företagande",
            "Besöksnäring och evenemang",
            "Arbetsmarknadsåtgärder",
        ],
    },
    {
        "slug": "ekonomi",
        "label": "Kommunekonomi och budget",
        "description": "Mål och budget, taxor, avgifter, bidrag och kommunekonomi.",
        "seeds": [
            "Mål och budget",
            "Taxor och avgifter",
            "Kommunbidrag per verksamhet",
            "Fastighetsavgifter och skatter",
        ],
    },
    {
        "slug": "raddning",
        "label": "Räddningstjänst och trygghet",
        "description": "Räddningstjänst, kriminalförebyggande arbete och trygghet.",
        "seeds": [
            "Räddningstjänstens organisation",
            "Kriminalförebyggande arbete",
            "Trygghet och säkerhet i stadsdelen",
        ],
    },
    {
        "slug": "organisation",
        "label": "Organisation och procedur",
        "description": "Kommunorganisation, protokoll, val och procedurfrågor på sammanträdet.",
        "seeds": [
            "Val av justerare samt justeringsdag",
            "Fastställande av föredragningslista",
            "Anmälningsärenden till kommunfullmäktige",
            "Sammansättning av nämnder och utskott",
            "Politikernas arvoden och ersättningar",
        ],
    },
]

TEXT_CAP = 1200  # characters of decision/document text fed to the classifier

# Compilations of several initiatives ("Inlämnade motioner/interpellationer
# till kommunfullmäktige <datum>") span many topics: no single tag is honest.
LIST_DOCUMENT_RE = re.compile(
    r"Inlämnade (?:motioner|interpellationer|frågor) till kommunfullmäktige", re.IGNORECASE
)

_model = None


def _device() -> str:
    """CUDA only when this torch build ships kernels for the GPU's architecture.

    torch.cuda.is_available() is true even for GPUs older than the build's
    minimum arch (e.g. an sm_61 laptop GPU on a cu130 wheel), which then
    fails at the first kernel launch.
    """
    import torch

    if not torch.cuda.is_available():
        return "cpu"
    major, minor = torch.cuda.get_device_capability(0)
    if f"sm_{major}{minor}" not in torch.cuda.get_arch_list():
        log.info("GPU sm_%d%d unsupported by this torch build; embedding on CPU", major, minor)
        return "cpu"
    return "cuda"


def embed_texts(texts: list[str]) -> "list[list[float]]":
    """Embed texts with the Swedish sentence-BERT model (lazy-loaded)."""
    global _model
    if not texts:
        return []
    if _model is None:
        from sentence_transformers import SentenceTransformer

        log.info("Loading embedding model %s (first run downloads it)", EMBEDDING_MODEL)
        _model = SentenceTransformer(EMBEDDING_MODEL, device=_device())
    vectors = _model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _ensure_topics(db: sqlite3.Connection) -> dict[str, int]:
    """Add the topics that are missing; returns slug -> id."""
    db.executemany(
        "INSERT INTO core_topic (slug, label, description) VALUES (:slug, :label, :description) ON CONFLICT DO NOTHING",
        [{key: topic[key] for key in ("slug", "label", "description")} for topic in TOPIC_LABEL_SET],
    )
    ids = {row["slug"]: row["id"] for row in db.execute("SELECT slug, id FROM core_topic")}
    return {topic["slug"]: ids[topic["slug"]] for topic in TOPIC_LABEL_SET}


def _example_texts() -> dict[str, list[str]]:
    """The labelled examples (labels.json) per topic."""
    slugs = {topic["slug"] for topic in TOPIC_LABEL_SET}
    texts: dict[str, list[str]] = {}
    for example in json.loads(LABELS_PATH.read_text(encoding="utf-8")):
        if example["topic"] not in slugs:
            raise ValueError(f"{LABELS_PATH.name}: unknown topic {example['topic']!r}. Known: {', '.join(sorted(slugs))}")
        texts.setdefault(example["topic"], []).append(f"{example['title']}\n{example['text']}"[:TEXT_CAP])
    return texts


def _classification_version(example_texts: dict[str, list[str]]) -> str:
    payload = json.dumps(example_texts, sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"{CLASSIFIER_VERSION}:{fingerprint}"


def _build_centroids(example_texts: dict[str, list[str]]) -> dict[str, list[float]]:
    """Normalized centroid per topic: label + description + seeds + examples."""
    texts: list[str] = []
    owners: list[str] = []
    for topic in TOPIC_LABEL_SET:
        for phrase in [topic["label"], topic["description"], *topic["seeds"]]:
            texts.append(phrase)
            owners.append(topic["slug"])
    for slug, items in example_texts.items():
        for item in items:
            texts.append(item)
            owners.append(slug)

    vectors = embed_texts(texts)
    centroids: dict[str, list[float]] = {}
    for slug in dict.fromkeys(owners):
        own = [vectors[i] for i, o in enumerate(owners) if o == slug]
        dim = len(own[0])
        mean = [sum(v[i] for v in own) / len(own) for i in range(dim)]
        norm = sum(x * x for x in mean) ** 0.5 or 1.0
        centroids[slug] = [x / norm for x in mean]
    return centroids


def _targets(db: sqlite3.Connection) -> list[dict]:
    """Decisions of current versions + initiative documents with text.

    column is the core_tag column that points out the target."""
    targets = [
        {"column": "decision_id", "id": row["id"], "dnr": row["printed_dnr"],
         "text": f"{row['printed_agenda_title']}\n{row['decision_text']}"[:TEXT_CAP]}
        for row in db.execute(
            """SELECT id, printed_dnr, printed_agenda_title, decision_text FROM core_decision
               WHERE document_version_id IN (SELECT current_version_id FROM core_document)
               ORDER BY document_version_id, sequence"""
        )
    ]
    for row in db.execute(
        """SELECT d.id, d.title, v.markdown FROM core_document d JOIN core_documentversion v ON v.id = d.current_version_id
           WHERE d.doc_type IN ('motion', 'interpellation', 'fraga') AND v.markdown <> '' ORDER BY d.title, d.id"""
    ):
        if not LIST_DOCUMENT_RE.search(row["title"]):
            text = f"{row['title']}\n{row['markdown']}"[:TEXT_CAP]
            targets.append({"column": "document_id", "id": row["id"], "dnr": "", "text": text})
    return targets


def classify_content(db: sqlite3.Connection, *, run: Run, force: bool = False) -> dict:
    """Tag untagged decisions/initiatives with their top policy area.

    Labelled examples seed the centroids. Targets already carrying the
    current classifier/example-set stamp are skipped unless force=True.
    Embedding is one batch, outside the transaction that writes the tags.
    """
    topics = _ensure_topics(db)
    stats = {"topics": len(topics), "tagged": 0, "skipped": 0, "failures": 0}
    try:
        example_texts = _example_texts()
        classifier_version = _classification_version(example_texts)
        centroids = _build_centroids(example_texts)
    except Exception as exc:  # noqa: BLE001 - a failed model load must not abort the run
        log.error("Classifier setup failed: %s", exc)
        run.failures += 1
        stats["failures"] += 1
        return stats

    targets = _targets(db)
    # Targets that are no longer classified (e.g. multi-topic initiative
    # lists) must not keep their old tags.
    stats["stale_removed"] = 0
    for column in ("decision_id", "document_id"):
        ids = json.dumps([target["id"] for target in targets if target["column"] == column])
        stats["stale_removed"] += db.execute(
            f"DELETE FROM core_tag WHERE {column} IS NOT NULL AND {column} NOT IN (SELECT value FROM json_each(?))", (ids,)
        ).rowcount

    current = {
        (row["decision_id"], row["document_id"])
        for row in db.execute(
            """SELECT decision_id, document_id FROM core_tag
               WHERE classifier_version = ? AND topic_id IN (SELECT value FROM json_each(?))""",
            (classifier_version, json.dumps(list(topics.values()))),
        )
    }
    pending = []
    for target in targets:
        key = (target["id"], None) if target["column"] == "decision_id" else (None, target["id"])
        if key in current and not force:
            stats["skipped"] += 1
        else:
            pending.append(target)

    found = []
    for target, vector in zip(pending, embed_texts([target["text"] for target in pending])):
        scores = {slug: _dot(vector, centroid) for slug, centroid in centroids.items()}
        prefix_match = DNR_PREFIX_RE.search(target["dnr"])
        if prefix_match and prefix_match.group(1) in DNR_TOPIC_PRIOR:
            scores[DNR_TOPIC_PRIOR[prefix_match.group(1)]] += 0.1
        top_slug = max(scores, key=scores.get)
        found.append((target["column"], target["id"], topics[top_slug], min(1.0, max(0.0, scores[top_slug]))))
    with transaction(db):
        for column, target_id, topic_id, confidence in found:
            db.execute(f"DELETE FROM core_tag WHERE {column} = ?", (target_id,))
            tag = {column: target_id, "topic_id": topic_id, "confidence": confidence}
            insert(db, "core_tag", **tag, classifier_version=classifier_version)
    stats["tagged"] = len(found)
    log.info("Classified %d targets (%d skipped)", stats["tagged"], stats["skipped"])
    return stats
