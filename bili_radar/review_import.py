"""M4 归档导入 W2 review overlay（一次性迁移，不修改冻结运行）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .reviews import ReviewStore, parse_page
from .run import Run

ROOT = Path(__file__).resolve().parents[1]
M4_ARCHIVE = ROOT / "data" / "private-acceptance" / "M4-20261205"


def _windows(record: dict, duration: float = 0.0) -> list[dict]:
    raw = record.get("windows") or []
    result = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            result.append({"label": str(item[0]), "start_s": float(item[1]), "end_s": float(item[2])})
        elif isinstance(item, dict):
            result.append({"label": str(item.get("label") or "抽听"), "start_s": float(item["start_s"]),
                           "end_s": float(item["end_s"])})
    if result:
        return result
    duration = max(float(duration or 0), 1.0)
    return [
        {"label": "开头", "start_s": 0.0, "end_s": min(30.0, duration)},
        {"label": "中段", "start_s": round(duration * 0.4, 2),
         "end_s": round(min(duration, duration * 0.6), 2)},
        {"label": "结尾", "start_s": max(0.0, duration - 30.0), "end_s": duration},
    ]


def _quality_status(record: dict, review_record: dict) -> str:
    explicit = review_record.get("quality_review") or record.get("quality_review")
    if explicit is not None:
        status = str(explicit)
        if status not in {"pass", "fail", "pending"}:
            raise ValueError(f"未知质量结论：{status}")
        return status
    if "frozen_run_and_quality_rules" in str(record.get("quality_review_source") or ""):
        return "pass"
    return "pending"


def _check_consistency(record: dict, review_record: dict) -> None:
    classification = str(record.get("classification") or "")
    original_class = review_record.get("classification")
    if original_class and str(original_class) != classification:
        raise ValueError(f"原始分类 {original_class} 与派生分类 {classification} 不一致")
    expected_denominator = classification in {"L", "M"}
    if record.get("in_A8_L_denominator") is not None and bool(record["in_A8_L_denominator"]) != expected_denominator:
        raise ValueError("分类与分母归属不一致")
    status = _quality_status(record, review_record)
    formal_a8 = bool(record.get("formal_A8"))
    expected_numerator = expected_denominator and formal_a8 and status == "pass"
    if record.get("in_A8_L_numerator") is not None and bool(record["in_A8_L_numerator"]) != expected_numerator:
        raise ValueError("质量结论与分子归属不一致")
    if status == "pass" and formal_a8 and not expected_denominator:
        raise ValueError("非语言样本不应有分子归属")


def _quality_payload(record: dict, review_record: dict, corrections_source: list[dict]) -> dict:
    status = _quality_status(record, review_record)
    clips = []
    for item in review_record.get("clip_reviews") or []:
        try:
            clips.append({
                "id": str(item.get("id") or ""),
                "page": parse_page(item.get("page"), 1),
                "start_s": float(item.get("start_s")),
                "end_s": float(item.get("end_s")),
                "result": str(item.get("result") or ""),
                "note": str(item.get("note") or ""),
                "segment_numbers": list(item.get("segment_numbers") or []),
            })
        except (TypeError, ValueError):
            raise ValueError("归档抽听片段格式错误") from None
    corrections = []
    for item in corrections_source:
        note = str(item.get("reviewer_note") or "")
        match = re.search(r"(?:其实是|原话是)[“\"]([^”\"]+)[”\"]", note)
        corrected = match.group(1) if match else note
        corrections.append({
            "page": parse_page(item.get("page"), 1),
            "start_s": float(item.get("segment_start_s") or 0),
            "end_s": float(item.get("segment_end_s") or 0),
            "asr": str(item.get("asr_segment") or ""),
            "corrected": corrected,
            "basis": note,
        })
    return {
        "classification": record.get("classification"),
        "status": status,
        "page": 1,
        "clips": clips,
        "corrections": corrections,
        "basis": review_record.get("note") or str(record.get("quality_review_source") or "M4 归档"),
    }


def import_m4(run: Run, store: ReviewStore,
              review_path: Path | None = None,
              a8l_path: Path | None = None) -> dict:
    with store.run_lock(run.path.name):
        return _import_m4(run, store, review_path, a8l_path)


def _import_m4(run: Run, store: ReviewStore,
               review_path: Path | None = None,
               a8l_path: Path | None = None) -> dict:
    review_path = Path(review_path) if review_path else M4_ARCHIVE / "M4-P1-review.json"
    a8l_path = Path(a8l_path) if a8l_path else M4_ARCHIVE / "M4-A8-L-recalculation.json"
    if not review_path.is_file() or not a8l_path.is_file():
        raise FileNotFoundError("本机缺少 M4 复核原件，请检查 data/private-acceptance/M4-20261205")
    review = json.loads(review_path.read_text(encoding="utf-8"))
    a8l = json.loads(a8l_path.read_text(encoding="utf-8"))
    if str(review.get("run_id")) != run.path.name or str(a8l.get("run_id")) != run.path.name:
        raise ValueError("归档 run_id 与当前运行不一致")
    review_by_bvid = {str(item.get("bvid")): item for item in review.get("records") or []}
    video_by_bvid = {str(item.get("bvid")): item for item in
                     (run.read_json("videos.json", {}) or {}).get("videos") or []}
    # 全量预校验：任何冲突/非法片段都在写入前失败，避免部分导入。
    plan = []
    for record in a8l.get("records") or []:
        bvid = str(record.get("bvid") or "")
        if not bvid:
            continue
        video = video_by_bvid.get(bvid, {})
        review_record = review_by_bvid.get(bvid, {})
        _check_consistency(record, review_record)
        existing_language = store.latest(run.path.name, "language", bvid)
        language_revision = int(existing_language.get("revision") or 0) if existing_language else 1
        if not existing_language:
            classification = str(record.get("classification") or "U")
            fingerprints = {}
            if review_record.get("sha256"):
                fingerprints["audio_sha256"] = str(review_record["sha256"])
            transcript_hash = (review_record.get("transcript_sha256")
                               or record.get("transcript_sha256"))
            if transcript_hash:
                fingerprints["transcript_sha256"] = str(transcript_hash)
            payload = {
                "classification": classification,
                "page": 1,
                "windows": _windows(review_record, float(video.get("duration_s") or 0)),
                "language_span": review_record.get("language_span"),
                "basis": review_record.get("note") or record.get("language_classification_source") or "M4 归档",
                "reviewer": str(review.get("reviewer") or "M4-archive"),
            }
            store.validate_payload("language", payload, run.path, bvid)
            plan.append(("language", bvid, payload, fingerprints or None))
        if record.get("classification") in {"L", "M"} and not store.latest(run.path.name, "transcript", bvid):
            corrections_source = [item for item in a8l.get("corrections") or []
                                  if str(item.get("bvid") or "") == bvid
                                  or int(item.get("rank") or 0) == int(record.get("rank") or 0)]
            payload = _quality_payload(record, review_record, corrections_source)
            payload["language_revision"] = language_revision
            quality_fingerprints = {}
            if review_record.get("transcript_sha256") or record.get("transcript_sha256"):
                quality_fingerprints["transcript_sha256"] = str(
                    review_record.get("transcript_sha256") or record.get("transcript_sha256"))
            store.validate_payload("transcript", payload, run.path, bvid)
            plan.append(("transcript", bvid, payload, quality_fingerprints or None))

    targets = [store.review_path(run.path.name, kind, bvid) for kind, bvid, _, _ in plan]
    events_path = store.events_path(run.path.name)
    backups = {path: (path.read_bytes() if path.exists() else None)
               for path in [*targets, events_path]}
    imported = {"language": 0, "quality": 0, "skipped": 0}
    try:
        for kind, bvid, payload, fingerprints in plan:
            store.append(run.path.name, run.path, kind, bvid, payload, fingerprints=fingerprints)
            imported["language" if kind == "language" else "quality"] += 1
    except Exception:
        for path, content in backups.items():
            if content is None:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        raise
    language_total = len(a8l.get("records") or [])
    quality_total = sum(1 for record in a8l.get("records") or []
                        if record.get("classification") in {"L", "M"})
    imported["skipped"] = max(0, language_total - imported["language"]) + \
                          max(0, quality_total - imported["quality"])
    return imported
