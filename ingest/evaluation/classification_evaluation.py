"""Classifier evaluation: measure topic-tag precision against manual review.

Two steps:

1.  .venv/bin/python -m ingest.evaluation.classification_evaluation sample
    Picks a stratified, reproducible sample of tagged targets (per topic: the
    lowest-confidence items plus random ones) and writes
    ingest/evaluation/classification_sample.json for review.

2.  .venv/bin/python -m ingest.evaluation.classification_evaluation report
    Reads ingest/evaluation/classification_review.json (verdicts: correct/wrong/uncertain,
    with the suggested topic for wrong ones) and writes
    ingest/evaluation/classification_evaluation.md with overall and per-topic precision,
    confusion pairs, and confidence calibration.
"""

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from ingest.db import connect

FOLDER = Path(__file__).resolve().parent
SAMPLE_PATH = FOLDER / "classification_sample.json"
REVIEW_PATH = FOLDER / "classification_review.json"

TEXT_CAP = 400
PER_TOPIC = 5  # 2 lowest-confidence + 3 random
SEED = 2026


TAGGED = f"""
    SELECT t.confidence, p.slug AS topic, iif(t.decision_id, 'decision', 'document') AS kind,
      coalesce(t.decision_id, t.document_id) AS id, coalesce(e.printed_agenda_title, d.title) AS title,
      substr(coalesce(e.decision_text, v.markdown, ''), 1, {TEXT_CAP}) AS text
    FROM core_tag t JOIN core_topic p ON p.id = t.topic_id
    LEFT JOIN core_decision e ON e.id = t.decision_id
    LEFT JOIN core_document d ON d.id = t.document_id
    LEFT JOIN core_documentversion v ON v.id = d.current_version_id
    ORDER BY t.id"""


def sample() -> None:
    targets = [
        {
            "key": f"{row['kind']}:{row['id']}",
            "kind": row["kind"],
            "topic": row["topic"],
            "confidence": round(row["confidence"], 2),
            "title": row["title"],
            "text": row["text"],
        }
        for row in connect().execute(TAGGED)
    ]
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for target in targets:
        by_topic[target["topic"]].append(target)

    rng = random.Random(SEED)
    chosen = []
    for topic in sorted(by_topic):
        items = sorted(by_topic[topic], key=lambda t: t["confidence"])
        low = items[:2]
        rest = items[2:]
        picked = low + rng.sample(rest, min(3, len(rest)))
        for item in picked:
            item["stratum"] = "low" if item in low else "random"
        chosen.extend(picked)

    SAMPLE_PATH.write_text(
        json.dumps({"seed": SEED, "sample_size": len(chosen), "targets": chosen}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"wrote {len(chosen)} sampled targets to {SAMPLE_PATH.name} "
          f"({Counter(t['topic'] for t in chosen)})")


def report() -> None:
    review = json.loads(REVIEW_PATH.read_text(encoding="utf-8"))
    sample = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    by_key = {t["key"]: t for t in sample["targets"]}

    judged = []
    missing = []
    for key, entry in review.items():
        target = by_key.get(key)
        if target is None:
            continue
        judged.append({**target, **entry})
    for key in by_key:
        if key not in review:
            missing.append(key)

    correct = [t for t in judged if t["verdict"] == "correct"]
    wrong = [t for t in judged if t["verdict"] == "wrong"]
    uncertain = [t for t in judged if t["verdict"] == "uncertain"]
    n_scored = len(correct) + len(wrong)
    precision = len(correct) / n_scored if n_scored else 0.0

    lines = [
        "# Klassificeringsutvärdering (stage D)",
        "",
        f"Grund: {len(judged)} manuell granskade taggar av 520 (urval: per ämne de "
        "2 sämsta konfidenserna + 3 slumpmässiga, seed 2026). "
        f"Bedömning per post: rätt/fel/osäkert med förslag på rätt ämne vid fel.",
        "",
        f"- Total precision: **{precision:.0%}** ({len(correct)}/{n_scored} rätt, "
        f"{len(uncertain)} osäkra)",
        "",
        "## Precision per ämne",
        "",
        "| Ämne | Rätt | Fel | Precision |",
        "|---|---|---|---|",
    ]
    by_topic = defaultdict(lambda: {"correct": 0, "wrong": 0})
    for t in judged:
        if t["verdict"] in ("correct", "wrong"):
            by_topic[t["topic"]][t["verdict"]] += 1
    for topic in sorted(by_topic, key=lambda s: -by_topic[s]["correct"] - by_topic[s]["wrong"]):
        c, w = by_topic[topic]["correct"], by_topic[topic]["wrong"]
        total = c + w
        lines.append(f"| {topic} | {c} | {w} | {c / total:.0%} |" if total else f"| {topic} | 0 | 0 | – |")

    if wrong:
        lines += ["", "## Förväxlingar (tilldelat → föreslaget)", ""]
        confusions = Counter((t["topic"], t.get("suggested") or "?") for t in wrong)
        for (assigned, suggested), n in confusions.most_common():
            lines.append(f"- {assigned} → **{suggested}** ({n})")

    buckets = [("<0.45", [t for t in judged if t["confidence"] < 0.45]),
               (">=0.45", [t for t in judged if t["confidence"] >= 0.45])]
    lines += ["", "## Konfidenskalibrering", "", "| Konfidens | Rätt | Fel | Precision |", "|---|---|---|---|"]
    for label, items in buckets:
        c = sum(1 for t in items if t["verdict"] == "correct")
        w = sum(1 for t in items if t["verdict"] == "wrong")
        total = c + w
        lines.append(f"| {label} | {c} | {w} | {c / total:.0%} |" if total else f"| {label} | 0 | 0 | – |")

    if wrong:
        lines += ["", "## Felbedömda poster", ""]
        for t in wrong:
            lines.append(f"- **{t['topic']} → {t.get('suggested')}** ({t['confidence']:.2f}) {t['title'][:80]} — {t.get('note', '')}")

    if uncertain:
        lines += ["", "## Osäkra bedömningar (räknas ej i precisionen)", ""]
        for t in uncertain:
            lines.append(f"- {t['topic']} ({t['confidence']:.2f}) {t['title'][:80]}")

    if missing:
        lines += ["", f"*(ej granskade: {len(missing)})*"]

    out = FOLDER / "classification_evaluation.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.name}: precision={precision:.0%} ({len(correct)}/{n_scored}), "
          f"wrong={len(wrong)}, uncertain={len(uncertain)}, unreviewed={len(missing)}")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sample"
    if mode == "sample":
        sample()
    elif mode == "report":
        report()
    else:
        print("usage: classification_evaluation.py sample|report")
        sys.exit(1)
