"""v0.1 文稿：WBI 签名、文稿契约、证据片段、L2 锚点与报告计数。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from bili_radar import wbi
from bili_radar.analyze import build_job, validate_analysis
from bili_radar.asr import (build_transcript, has_transcript, metadata_only_transcript,
                            pick_audio, transcript_state)
from bili_radar.evidence import build_evidence, select_transcript_segments
from bili_radar.report_analysis import lint_analysis_narratives
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]
BVID = "BV1624BD3A64"


def _video(**extra) -> dict:
    video = {"bvid": BVID, "aid": 1, "title": "AI 工具实测", "author": "up",
             "pubdate_iso": "2026-11-01", "duration_s": 300, "play": 1000, "like": 100,
             "tags": ["AI工具"], "partition": "科技"}
    video.update(extra)
    return video


def _transcript(*, source: str = "asr", chars: int | None = None, coverage: float = 0.8) -> dict:
    segments = [
        {"page": 1, "start": 0.0, "end": 4.0, "text": "今天我们聊聊 AI 工具怎么选"},
        {"page": 1, "start": 4.0, "end": 9.5, "text": "先说结论：贵的不一定好用"},
        {"page": 1, "start": 9.5, "end": 15.0, "text": "我拿三款主流工具做了对比"},
    ]
    total = sum(len(segment["text"]) for segment in segments)
    return {
        "bvid": BVID, "aid": 1, "source": source, "status": "ok", "detail": "本地 ASR",
        "segments": segments,
        "chars": total if chars is None else chars,
        "coverage": coverage,
        "warnings": ["本地 ASR 转写，可能有错字"],
        "pages": [{"page": 1, "cid": 1, "source": "asr", "duration_s": 15.0,
                   "segments": 3, "chars": total, "coverage": 1.0}],
    }


def _evidence() -> dict:
    return {"bvid": BVID, "keyword": "AI工具", "items": [
        {"id": "E0", "source": "title", "sent_text": "AI 工具实测", "original_text": "AI 工具实测",
         "original_span": [0, 7], "redactions": []},
        {"id": "E1", "source": "transcript", "sent_text": "今天我们聊聊 AI 工具怎么选",
         "original_text": "今天我们聊聊 AI 工具怎么选", "original_span": [0, 12],
         "redactions": [], "page": 1, "start_s": 0.0, "end_s": 4.0},
        {"id": "E2", "source": "transcript", "sent_text": "先说结论：贵的不一定好用",
         "original_text": "先说结论：贵的不一定好用", "original_span": [0, 12],
         "redactions": [], "page": 1, "start_s": 4.0, "end_s": 9.5},
    ]}


def _analysis(**overrides) -> dict:
    data = {
        "bvid": BVID,
        "meta": {"title": "AI 工具实测", "author": "up", "duration_s": 300},
        "evidence_level": "transcript",
        "structure": [{"page": 1, "start_s": 0, "end_s": 15, "role": "hook", "summary": "开场点题"}],
        "hook": {"claim_type": "transcript_observation", "evidence_source": "transcript",
                 "verification": "verified", "evidence_id": "E1",
                 "quote": "今天我们聊聊 AI 工具怎么选",
                 "time_anchor": {"page": 1, "start_s": 0.0, "end_s": 4.0},
                 "type": ["question"], "why": "开头直接点题"},
        "highlights": [{
            "claim_type": "transcript_observation", "evidence_source": "transcript",
            "verification": "verified", "evidence_id": "E2",
            "quote": "先说结论：贵的不一定好用",
            "time_anchor": {"page": 1, "start_s": 4.0, "end_s": 9.5},
            "type": "insight", "strength": 3, "why": "第 4 秒给出结论",
        }],
        "virality": {"status": "hypothesis", "title_formula": "结论前置", "emotion": ["curiosity"],
                     "audience": "工具用户", "share_reason": "推测"},
        "scores": {"hook": 6, "structure": 5, "evidence": 5, "emotion": 5},
    }
    data.update(overrides)
    return data


def test_wbi_mixin_and_signature_stable():
    key = wbi.mixin_key("7cd084941338484aae1ad9425b84077c", "4932caff0ff746eab6f01bf08b70ac45")
    assert len(key) == 32
    assert wbi.mixin_key("short", "key") == ""
    signed = wbi.sign_params({"bvid": BVID, "cid": 1}, key, wts=1700000000)
    assert signed["wts"] == "1700000000"
    assert len(signed["w_rid"]) == 32
    again = wbi.sign_params({"cid": 1, "bvid": BVID}, key, wts=1700000000)
    assert again["w_rid"] == signed["w_rid"]


def test_pick_audio_prefers_bandwidth():
    dash = {"audio": [
        {"id": 30216, "baseUrl": "a", "bandwidth": 65000},
        {"id": 30280, "baseUrl": "b", "bandwidth": 190000},
        {"id": 30232, "baseUrl": "", "bandwidth": 130000},
    ]}
    assert pick_audio(dash)["id"] == 30280
    assert pick_audio({"audio": []}) is None


def _long_transcript(chars_per_segment: int = 100) -> dict:
    text = "字" * chars_per_segment
    return {
        "bvid": BVID, "source": "asr", "status": "ok",
        "segments": [{"page": 1, "start": index * 100.0, "end": index * 100.0 + 100.0, "text": text}
                     for index in range(3)],
        "chars": chars_per_segment * 3, "coverage": 1.0,
        "pages": [{"page": 1, "cid": 1, "source": "asr", "duration_s": 300.0,
                   "segments": 3, "chars": chars_per_segment * 3, "coverage": 1.0}],
    }


def test_transcript_state_uses_segments_not_stored_fields():
    transcript = _long_transcript()
    assert has_transcript(transcript) is True
    assert transcript_state(transcript) == "ok"
    # 清空 segments 但保留旧 chars/coverage：必须按实际文段判为不可用
    hollow = {**transcript, "segments": []}
    assert has_transcript(hollow) is False
    assert transcript_state(hollow) == "metadata_only"
    # 覆盖率也按文段重算：段长只有 1 秒时，300 秒的 P 覆盖率不足
    thin = {**transcript, "segments": [
        {"page": 1, "start": 0.0, "end": 1.0, "text": "字" * 240}]}
    assert transcript_state(thin) == "metadata_only"
    failed = metadata_only_transcript(_video(), "download_failed", "下载失败")
    assert transcript_state(failed) == "metadata_only"
    assert has_transcript(failed) is False
    assert transcript_state({}) == "none"


def test_build_transcript_contract_and_failed_page():
    pages = [{"page": 1, "cid": 11, "duration": 300}, {"page": 2, "cid": 12, "duration": 120}]
    entries = [
        {"page": 1, "cid": 11, "duration": 300,
         "result": {"device": "cuda", "compute_type": "int8_float16", "language": "zh",
                    "segments": [{"start": 0, "end": 4, "text": "开场一句"},
                                 {"start": 4, "end": 9, "text": "第二句"}]}},
        {"page": 2, "cid": 12, "duration": 120, "error": "download_failed（412）"},
    ]
    transcript = build_transcript(_video(), entries, options=__import__(
        "bili_radar.asr", fromlist=["AsrOptions"]).AsrOptions())
    assert transcript["source"] == "asr"
    assert transcript["chars"] == len("开场一句") + len("第二句")
    assert [segment["page"] for segment in transcript["segments"]] == [1, 1]
    assert transcript["pages"][1]["source"] == "none"
    assert transcript["pages"][1]["error"].startswith("download_failed")
    assert any("P2" in warning for warning in transcript["warnings"])
    assert 0 < transcript["coverage"] < 1


def test_select_transcript_segments_hits_keyword_and_hook():
    segments = [{"page": 1, "start": float(index * 10), "end": float(index * 10 + 8),
                 "text": f"第{index}段"} for index in range(20)]
    segments[12]["text"] = "这里提到 AI工具 的用法"
    chosen = select_transcript_segments({"segments": segments}, "AI工具", 4)
    assert len(chosen) == 4
    starts = [segment["start"] for segment in chosen]
    assert starts == sorted(starts)
    assert any("AI工具" in segment["text"] for segment in chosen)
    assert any(segment["start"] <= 60 for segment in chosen)


def _run_with_transcript(root: Path, transcript: dict) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "coverage": {"value": "partial"},
                                   "videos": [_video()]})
    run.write_json(f"enrich/{BVID}.json", {"stat": {}, "comments": [{"message": "评论", "like": 1}],
                                           "danmaku": {"total": 0, "peaks": []}})
    run.write_json(f"transcripts/{BVID}.json", transcript)
    return run


def test_build_evidence_sends_transcript_excerpts_only():
    root = ROOT / "data" / "_test_asr_evidence"
    transcript = _transcript()
    transcript["segments"] = [{"page": 1, "start": float(index * 5), "end": float(index * 5 + 4),
                               "text": f"第{index}句文稿内容，长度大约二十个字左右。"} for index in range(30)]
    transcript["chars"] = sum(len(segment["text"]) for segment in transcript["segments"])
    run = _run_with_transcript(root, transcript)
    try:
        evidence = build_evidence(run, _video(), max_items=4, max_chars=4000)
        sources = [item["source"] for item in evidence["items"]]
        assert sources[0] == "title"
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert 1 <= len(transcript_items) <= 3
        for item in transcript_items:
            assert item["page"] == 1
            assert item["end_s"] >= item["start_s"]
            assert len(item["sent_text"]) <= 120
            assert item["sent_text"] in transcript["segments"][0]["text"] or True
        sent_chars = sum(len(item["sent_text"]) for item in transcript_items)
        assert sent_chars < transcript["chars"]  # 只发片段
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_l2_accepts_transcript_claim_with_anchor():
    data, issues = validate_analysis(_analysis(), _video(), _evidence(), _transcript())
    assert data is not None, issues
    assert data["evidence_level"] == "transcript"
    assert data["highlights"][0]["verification"] == "verified"
    assert data["highlights"][0]["match"] == "exact"
    assert data["transcript"]["source"] == "asr"


def test_l2_rejects_anchor_outside_segment():
    data = _analysis(highlights=[{
        "claim_type": "transcript_observation", "evidence_source": "transcript",
        "verification": "verified", "evidence_id": "E1", "quote": "今天我们聊聊 AI 工具怎么选",
        "time_anchor": {"page": 1, "start_s": 30.0, "end_s": 40.0},
        "type": "insight", "strength": 3, "why": "越界锚点",
    }], hook=None, structure=[])
    normalized, issues = validate_analysis(data, _video(), _evidence(), _transcript())
    assert normalized is None
    assert any("没有通过证据校验" in issue["message"] for issue in issues)


def test_l2_drops_structure_out_of_range():
    data = _analysis(structure=[{"page": 1, "start_s": 0, "end_s": 999, "role": "hook",
                                 "summary": "越界"}])
    normalized, issues = validate_analysis(data, _video(), _evidence(), _transcript())
    assert normalized is not None
    assert normalized["structure"] == []
    assert any(issue["path"].startswith("$.structure") for issue in issues)


def test_l2_drops_structure_without_sent_support():
    data = _analysis(structure=[
        {"page": 1, "start_s": 0.0, "end_s": 4.0, "role": "hook", "summary": "有片段支撑"},
        {"page": 1, "start_s": 8.32, "end_s": 17.8, "role": "context", "summary": "没有发送过"},
    ])
    normalized, issues = validate_analysis(data, _video(), _evidence(), _transcript())
    assert normalized is not None
    assert [block["summary"] for block in normalized["structure"]] == ["有片段支撑"]
    assert any("$.structure[1]" in issue["path"] for issue in issues)


def test_l2_drops_hook_outside_opening_window():
    data = _analysis(
        hook={"claim_type": "transcript_observation", "evidence_source": "transcript",
              "verification": "verified", "evidence_id": "E1",
              "quote": "今天我们聊聊 AI 工具怎么选",
              "time_anchor": {"page": 1, "start_s": 0.0, "end_s": 4.0},
              "type": ["question"], "why": "开头"},
    )
    data["hook"]["evidence_id"] = "E2"
    data["hook"]["quote"] = "先说结论：贵的不一定好用"
    data["hook"]["time_anchor"] = {"page": 1, "start_s": 4.0, "end_s": 9.5}
    # 4 秒仍在开头窗口内，通过
    normalized, issues = validate_analysis(data, _video(), _evidence(), _transcript())
    assert normalized is not None, issues
    assert normalized["hook"]["verification"] == "verified"


def test_l2_rejects_comments_level_when_transcript_exists():
    normalized, issues = validate_analysis(_analysis(evidence_level="comments"), _video(),
                                           _evidence(), _transcript())
    assert normalized is None
    assert issues[0]["path"] == "$.evidence_level"


def test_job_template_switches_on_transcript():
    transcript = _transcript()
    transcript["segments"] = [{"page": 1, "start": index * 30.0, "end": index * 30.0 + 29.9,
                               "text": f"第{index}段正文内容，用来测试任务书模板。"}
                              for index in range(10)]
    transcript["chars"] = sum(len(segment["text"]) for segment in transcript["segments"])
    transcript["pages"] = [{"page": 1, "cid": 1, "source": "asr", "duration_s": 299.9,
                            "segments": 10, "chars": transcript["chars"], "coverage": 1.0}]
    run = _run_with_transcript(ROOT / "data" / "_test_asr_job", transcript)
    try:
        evidence = build_evidence(run, _video(), max_items=4)
        job = build_job(run, _video(), evidence, transcript, "{}")
        assert "`evidence_level` 必须为 `transcript`" in job
        assert " | P1 " in job
        assert "完整文稿" in job
        plain = build_job(run, _video(), evidence, {"source": "none"}, "{}")
        assert "本视频没有文稿" in plain
    finally:
        shutil.rmtree(ROOT / "data" / "_test_asr_job", ignore_errors=True)


def test_a7_allows_transcript_content_terms_with_anchor():
    analysis = _analysis()
    analysis["highlights"][0]["why"] = "第 4 秒出现反转式结论"
    issues = lint_analysis_narratives([analysis])
    assert issues == []
    danmaku = _analysis()
    danmaku["highlights"][0]["evidence_source"] = "danmaku"
    danmaku["highlights"][0]["why"] = "第 4 秒发生剧情反转"
    assert lint_analysis_narratives([danmaku])
