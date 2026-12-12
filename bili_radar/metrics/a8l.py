"""A8-L：语言型样本的 A8 覆盖率。"""

from __future__ import annotations

from collections import Counter

from ..reviews import ReviewStore
from ..run import Run
from .a8 import evaluate

CLASSIFICATIONS = ("L", "N", "M", "U")
TARGET = 0.7
MINIMUM_N = 5


def compute(run: Run, store: ReviewStore, videos: list[dict]) -> dict:
    payload = run.read_json("videos.json", {}) or {}
    query = payload.get("query") or {}
    mode = "ranking" if query.get("source") == "ranking" else "keyword"
    raw_rid = query.get("rid")
    rid = int(raw_rid) if (mode == "ranking" and raw_rid not in (None, "")) else None
    applicable = mode == "ranking" and rid == 0
    manifest = run.read_json("manifest.json", {}) or {}
    asr = (manifest.get("params") or {}).get("asr_fingerprint") or {}
    min_chars = int(asr.get("min_chars") or 200)
    min_coverage = float(asr.get("min_coverage") or 0.5)

    rows = []
    counts = Counter()
    language_seen = 0
    unreviewed = 0
    stale = False
    for video in videos:
        bvid = str(video.get("bvid") or "")
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
        a8 = evaluate(transcript, min_chars=min_chars, min_coverage=min_coverage)
        language = store.latest(run.uid if hasattr(run, "uid") else run.path.name,
                                "language", bvid) if bvid else None
        quality = store.latest(run.path.name, "transcript", bvid) if bvid else None
        language_stale = bool(language and store._is_stale(run.path, language))
        quality_stale = bool(quality and store._is_stale(run.path, quality))
        classification = str((language or {}).get("classification") or "U")
        if language:
            language_seen += 1
        else:
            unreviewed += 1
        counts[classification] += 1
        quality_applies = bool(
            quality
            and str(quality.get("classification") or "") == classification
            and language
            and int(quality.get("page") or 1) == int(language.get("page") or 1)
            and int(quality.get("language_revision") or 0) == int(language.get("revision") or 0)
        )
        quality_status = str((quality or {}).get("status") or "pending") if quality_applies else "pending"
        if not quality_applies:
            quality_stale = False
        is_stale = language_stale or quality_stale
        # N/U 不进入分母；它们的复核过期不应让 A8-L 整体变为 stale。
        if is_stale and classification in {"L", "M"}:
            stale = True
        in_denominator = applicable and classification in {"L", "M"}
        quality_ok = quality_status == "pass" and not is_stale
        in_numerator = bool(in_denominator and a8["a8"] and quality_ok)
        reason = ""
        if classification in {"N", "U"}:
            reason = "not_language" if classification == "N" else "unreviewed"
        elif not a8["a8"]:
            reason = "a8_not_met"
        elif not quality_ok:
            reason = "quality_stale" if is_stale else f"quality_{quality_status}"
        row = {
            "rank": video.get("rank"), "bvid": bvid,
            "classification": classification, "a8": bool(a8["a8"]),
            "chars": a8["chars"], "coverage": a8["coverage"],
            "quality": quality_status, "quality_stale": quality_stale,
            "language_stale": language_stale,
            "in_denominator": in_denominator, "in_numerator": in_numerator,
            "reason": reason,
        }
        rows.append(row)

    denominator = sum(1 for row in rows if row["in_denominator"])
    numerator = sum(1 for row in rows if row["in_numerator"])
    ratio = (numerator / denominator) if denominator else 0.0
    if not applicable:
        status = "not_applicable"
    elif language_seen == 0:
        status = "unreviewed"
    elif counts.get("U"):
        status = "in_progress"
    elif stale:
        status = "stale"
    elif denominator == 0:
        status = "no_language_samples"
    elif denominator < MINIMUM_N:
        status = "sample_insufficient"
    elif ratio >= TARGET:
        status = "pass"
    else:
        status = "fail"
    reasons = []
    if status == "in_progress":
        reasons.append(f"仍有 {counts.get('U', 0)} 条待分类")
    if status == "sample_insufficient":
        reasons.append(f"语言样本 {denominator} 条，最低要求 {MINIMUM_N} 条")
    if status == "stale":
        reasons.append("存在文稿/音频指纹已变化的复核记录")
    if denominator and numerator < denominator:
        reasons.append(f"缺 {denominator - numerator} 条达标")
    return {
        "applicable": applicable,
        "status": status,
        "numerator": numerator, "denominator": denominator,
        "ratio": round(ratio, 4),
        "target": TARGET, "minimum_n": MINIMUM_N,
        "counts": {key: counts.get(key, 0) for key in CLASSIFICATIONS},
        "included": [row for row in rows if row["in_numerator"]],
        "excluded": [row for row in rows if not row["in_numerator"]],
        "denominator_detail": [row for row in rows if row["in_denominator"]],
        "numerator_detail": [row for row in rows if row["in_numerator"]],
        "excluded_detail": [row for row in rows if not row["in_numerator"]],
        "rows": rows,
        "reasons": reasons,
        "unreviewed": unreviewed,
    }
