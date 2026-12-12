"""M4 归档导入 W2 review overlay（一次性迁移，不修改冻结运行）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .reviews import ReviewStore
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
        {"label": "中段", "start_s": round(duration * 0.4, 2), "end_s": round(min(duration, duration * 0.6), 2)},
        {"label": "结尾", "start_s": max(0.0, duration - 30.0), "end_s": duration},
    ]


def import_m4(run: Run, store: ReviewStore,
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
    # 先校验原始质量结论与派生汇总不冲突，再写入任何 revision。
    for record in a8l.get("records") or []:
        if record.get("classification") not in {"L", "M"}:
            continue
        review_record = review_by_bvid.get(str(record.get("bvid") or ""), {})
        explicit = review_record.get("quality_review") or record.get("quality_review")
        if explicit is not None and str(explicit) not in {"pass", "fail", "pending"}:
            raise ValueError(f"未知质量结论：{explicit}")
        if explicit and record.get("in_A8_L_numerator") and str(explicit) != "pass":
            raise ValueError(f"原始质量结论 {explicit} 与派生汇总不一致")

    imported = {"language": 0, "quality": 0, "skipped": 0}
    for record in a8l.get("records") or []:
        bvid = str(record.get("bvid") or "")
        if not bvid:
            continue
        video = video_by_bvid.get(bvid, {})
        review_record = review_by_bvid.get(bvid, {})
        if store.latest(run.path.name, "language", bvid):
            imported["skipped"] += 1
        else:
            classification = str(record.get("classification") or "U")
            fingerprints = {}
            if review_record.get("sha256"):
                fingerprints["audio_sha256"] = str(review_record["sha256"])
            transcript_hash = (review_record.get("transcript_sha256")
                               or record.get("transcript_sha256"))
            if transcript_hash:
                fingerprints["transcript_sha256"] = str(transcript_hash)
            store.append(run.path.name, run.path, "language", bvid, {
                "classification": classification,
                "page": 1,
                "windows": _windows(review_record, float(video.get("duration_s") or 0)),
                "language_span": review_record.get("language_span"),
                "basis": review_record.get("note") or record.get("language_classification_source") or "M4 归档",
                "reviewer": str(review.get("reviewer") or "M4-archive"),
            }, fingerprints=fingerprints or None)
            imported["language"] += 1
        if record.get("classification") in {"L", "M"}:
            if store.latest(run.path.name, "transcript", bvid):
                imported["skipped"] += 1
                continue
            explicit_quality = review_record.get("quality_review") or record.get("quality_review")
            if explicit_quality:
                quality_status = str(explicit_quality)
            elif "frozen_run_and_quality_rules" in str(record.get("quality_review_source") or ""):
                quality_status = "pass"
            else:
                quality_status = "pending"
            clips = []
            for item in review_record.get("clip_reviews") or []:
                try:
                    clips.append({
                        "id": str(item.get("id") or ""),
                        "page": int(item.get("page") or 1),
                        "start_s": float(item.get("start_s")),
                        "end_s": float(item.get("end_s")),
                        "result": str(item.get("result") or ""),
                        "note": str(item.get("note") or ""),
                        "segment_numbers": list(item.get("segment_numbers") or []),
                    })
                except (TypeError, ValueError):
                    raise ValueError("归档抽听片段格式错误") from None
            corrections = []
            for item in a8l.get("corrections") or []:
                if str(item.get("bvid") or "") != bvid and int(item.get("rank") or 0) != int(record.get("rank") or 0):
                    continue
                note = str(item.get("reviewer_note") or "")
                match = re.search(r"(?:其实是|原话是)[“\"]([^”\"]+)[”\"]", note)
                corrected = match.group(1) if match else note
                corrections.append({
                    "start_s": float(item.get("segment_start_s") or 0),
                    "end_s": float(item.get("segment_end_s") or 0),
                    "asr": str(item.get("asr_segment") or ""),
                    "corrected": corrected,
                    "basis": note,
                })
            quality_fingerprints = {}
            if review_record.get("transcript_sha256") or record.get("transcript_sha256"):
                quality_fingerprints["transcript_sha256"] = str(
                    review_record.get("transcript_sha256") or record.get("transcript_sha256"))
            store.append(run.path.name, run.path, "transcript", bvid, {
                "classification": record.get("classification"),
                "status": quality_status,
                "clips": clips,
                "corrections": corrections,
                "basis": review_record.get("note") or str(record.get("quality_review_source") or "M4 归档"),
                "reviewer": str(review.get("reviewer") or "M4-archive"),
            }, fingerprints=quality_fingerprints or None)
            imported["quality"] += 1
    return imported
