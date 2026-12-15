"""v0.1 复审四项 P1 与两项 P2 的 CLI 级回归。"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import bili_radar.transcribe as transcribe_module
from bili_radar.cli import main as cli_main
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]


class FakeLimits:
    def snapshot(self) -> dict:
        return {"date": "2026-11-29", "used": 2, "daily_limit": 300, "remaining": 298,
                "stopped": False, "stop_reason": None, "stopped_at": None}


class FakeClient:
    def __init__(self) -> None:
        self.stats = {"requests": 2, "retries": 0, "cache_hits": 0, "blocked": 0,
                      "errors": 0, "bytes": 0}
        self.limits = FakeLimits()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _video(bvid: str, rank: int = 1, duration: int = 300) -> dict:
    return {"bvid": bvid, "aid": rank, "rank": rank, "title": f"视频{rank}",
            "author": "up", "pubdate_iso": "2026-11-01", "duration_s": duration,
            "play": 10000, "like": 500, "tags": ["AI工具"], "partition": "科技"}


def _transcript(bvid: str, segments: list[dict], *, duration: float = 300.0,
                chars: int | None = None, coverage: float | None = None) -> dict:
    total = sum(len(segment["text"]) for segment in segments)
    speech = sum(segment["end"] - segment["start"] for segment in segments)
    return {
        "bvid": bvid, "aid": 1, "source": "asr", "status": "ok", "detail": "本地 ASR",
        "segments": segments,
        "chars": total if chars is None else chars,
        "coverage": round(speech / duration, 4) if coverage is None else coverage,
        "warnings": [],
        "pages": [{"page": 1, "cid": 1, "source": "asr", "duration_s": duration,
                   "segments": len(segments), "chars": total, "coverage": 1.0}],
    }


def _evidence(bvid: str, items: list[dict]) -> dict:
    return {"bvid": bvid, "keyword": "AI工具", "items": items}


def _independent_reconstructs(job_text: str, full: str, min_len: int = 3) -> bool:
    """独立核对：只按 N 字公共片段判断，不复用生产代码的覆盖算法。

    对完整任务书判断（含输出契约、Schema 与固定规则）。
    """

    business = job_text
    covered: set[int] = set()
    for index in range(max(0, len(full) - min_len + 1)):
        chunk = full[index:index + min_len]
        if chunk in business:
            covered.update(range(index, index + min_len))
    return all(index in covered for index, char in enumerate(full) if not char.isspace())


def _job_text(items: list[dict]) -> str:
    lines = ["## 证据片段（引用时必须逐字取自对应片段）"]
    for item in items:
        anchor = ""
        if item.get("source") == "danmaku":
            anchor = f" | 时间：{item.get('time_s')}s"
        elif item.get("source") == "transcript":
            anchor = f" | P{item.get('page')} {item.get('start_s')}–{item.get('end_s')}s"
        lines.append(f"- [{item['id']}] source={item['source']}{anchor} | {item['sent_text']}")
    return "\n".join(lines)


def _transcript_item(item_id: str, start: float, end: float, text: str) -> dict:
    return {"id": item_id, "source": "transcript", "sent_text": text, "original_text": text,
            "original_span": [0, len(text)], "redactions": [],
            "page": 1, "start_s": start, "end_s": end}


def _analysis(bvid: str, *, title: str, highlights: list[dict], structure: list[dict] | None = None,
              hook: dict | None = None) -> dict:
    return {
        "bvid": bvid,
        "meta": {"title": title, "author": "UP", "duration_s": 300},
        "evidence_level": "transcript",
        "structure": structure or [],
        "hook": hook,
        "highlights": highlights,
        "virality": {"status": "hypothesis", "title_formula": "对比式标题",
                     "emotion": ["curiosity"], "audience": "工具用户", "share_reason": "推测"},
        "scores": {"hook": None, "structure": None, "evidence": 5, "emotion": 5},
    }


def _claim(item_id: str, quote: str, start: float, end: float, why: str = "可回查") -> dict:
    return {"claim_type": "transcript_observation", "evidence_source": "transcript",
            "verification": "verified", "evidence_id": item_id, "quote": quote,
            "time_anchor": {"page": 1, "start_s": start, "end_s": end},
            "type": "insight", "strength": 3, "why": why}


def _hook(item_id: str, quote: str, start: float, end: float, why: str = "开头") -> dict:
    return {"claim_type": "transcript_observation", "evidence_source": "transcript",
            "verification": "verified", "evidence_id": item_id, "quote": quote,
            "time_anchor": {"page": 1, "start_s": start, "end_s": end},
            "type": ["question"], "why": why}


def _make_run(root: Path, videos: list[dict]) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {
        "query": {"keyword": "AI工具", "window_begin_iso": "2026-10-28", "window_end_iso": "2026-11-27"},
        "coverage": {"value": "partial", "stop_reason": "limit_reached"},
        "videos": videos,
    })
    return run


# ---------------------------------------------------------------- P1-1 A8
def test_a8_requires_real_segments_via_report_cli():
    root = ROOT / "data" / "_test_v01_a8"
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    try:
        for video in videos:
            segments = [{"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
                         "text": f"第{index}段正文" + "字" * 24} for index in range(10)]
            transcript = _transcript(video["bvid"], segments)
            if video["rank"] > 6:
                # 4 份文稿清空文段、保留旧字数与覆盖率
                transcript = {**transcript, "segments": [], "chars": 2000, "coverage": 0.99}
            run.write_json(f"transcripts/{video['bvid']}.json", transcript)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,csv"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**6/10（未达标" in report
        acceptance = (run.path / "acceptance.csv").read_text(encoding="utf-8-sig")
        assert acceptance.count("metadata_only") == 4
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- P1-1 复审：分 P 与并集
def test_a8_ignores_undeclared_pages_via_report_cli():
    root = ROOT / "data" / "_test_v01_a8_pages"
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    try:
        for video in videos:
            if video["rank"] <= 4:
                # 有效 P1 只有 2 字；再给未声明的 P2 塞 220 字
                transcript = _transcript(video["bvid"], [
                    {"page": 1, "start": 0.0, "end": 300.0, "text": "两字"}], duration=300.0)
                transcript["segments"].append(
                    {"page": 2, "start": 0.0, "end": 220.0, "text": "假" * 220})
                transcript["chars"] = 222
                transcript["coverage"] = 1.0
            else:
                transcript = _transcript(video["bvid"], [
                    {"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
                     "text": chr(0xA000 + index) * 30} for index in range(10)], duration=300.0)
            run.write_json(f"transcripts/{video['bvid']}.json", transcript)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**6/10（未达标" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a8_coverage_uses_interval_union_via_report_cli():
    root = ROOT / "data" / "_test_v01_a8_union"
    run = _make_run(root, [_video("BV1000000001", 1)])
    try:
        # 三段各 60s、相互重叠 30s：时长之和 180/300=60%，实际并集只有 120/300=40%
        segments = [{"page": 1, "start": 0.0, "end": 60.0, "text": "甲" * 100},
                    {"page": 1, "start": 30.0, "end": 90.0, "text": "乙" * 100},
                    {"page": 1, "start": 60.0, "end": 120.0, "text": "丙" * 100}]
        transcript = _transcript("BV1000000001", segments, duration=300.0)
        transcript["coverage"] = 0.6
        run.write_json("transcripts/BV1000000001.json", transcript)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**0/1（未达标" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a8_total_chars_recomputed_from_segments_via_report_cli():
    root = ROOT / "data" / "_test_v01_a8_chars"
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    expected = 0
    try:
        for video in videos:
            segments = [{"page": 1, "start": index * 10.0, "end": index * 10.0 + 10.0,
                         "text": "文" * (20 + video["rank"])} for index in range(10)]
            transcript = _transcript(video["bvid"], segments, duration=100.0)
            if video["rank"] <= 4:
                # 文段清空但保留旧 chars/coverage
                transcript = {**transcript, "segments": [], "chars": 2000, "coverage": 0.99}
            else:
                expected += sum(len(segment["text"]) for segment in segments)
            run.write_json(f"transcripts/{video['bvid']}.json", transcript)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,csv"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**6/10（未达标" in report
        assert f"有文稿字符合计 **{expected}**" in report
        acceptance = (run.path / "acceptance.csv").read_text(encoding="utf-8-sig")
        assert "metadata_only" in acceptance
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a8_drops_segments_starting_after_page_end_via_report_cli():
    root = ROOT / "data" / "_test_v01_a8_after_end"
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    try:
        for video in videos:
            if video["rank"] <= 4:
                # 有效 P1 只有 2 字；另一段 220 字从 P 结束后 0.5 秒才开始
                transcript = _transcript(video["bvid"], [
                    {"page": 1, "start": 0.0, "end": 300.0, "text": "两字"},
                    {"page": 1, "start": 300.5, "end": 320.0, "text": "尾" * 220},
                ], duration=300.0)
                transcript["chars"] = 222
                transcript["coverage"] = 1.0
            else:
                transcript = _transcript(video["bvid"], [
                    {"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
                     "text": chr(0xA000 + index) * 30} for index in range(10)], duration=300.0)
            run.write_json(f"transcripts/{video['bvid']}.json", transcript)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**6/10（未达标" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_table_and_csv_use_recomputed_transcript_metrics():
    root = ROOT / "data" / "_test_v01_a8_table"
    first, second = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(first, 1), _video(second, 2)])
    try:
        run.write_json(f"transcripts/{first}.json",
                       {**_transcript(first, []), "segments": [], "chars": 2150, "coverage": 0.99})
        run.write_json(f"transcripts/{second}.json", _transcript(second, [
            {"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0, "text": chr(0xA000 + index) * 30}
            for index in range(10)], duration=300.0))
        for bvid, rank in ((first, 1), (second, 2)):
            analysis = _analysis(bvid, title=f"视频{rank}",
                                 highlights=[_claim("E0", f"视频{rank}", 0.0, 1.0)])
            analysis["transcript"] = {"source": "asr", "chars": 2150, "coverage": 0.99}
            run.write_json(f"analysis/{bvid}.json", analysis)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,csv"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "2150" not in report
        assert "有文稿字符合计 **300**" in report

        import csv

        with (run.path / "summary.csv").open(encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        assert rows[0]["transcript_chars"] == "0"
        assert rows[0]["transcript_state"] == "metadata_only"
        assert rows[1]["transcript_chars"] == "300"
        with (run.path / "acceptance.csv").open(encoding="utf-8-sig") as handle:
            audit = {row["bvid"]: row for row in csv.DictReader(handle)}
        assert audit[first]["transcript_chars"] == "0"
        assert audit[first]["transcript_coverage"] == "0.0"
        assert audit[second]["transcript_chars"] == "300"
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- P1-2 collect 复核
def test_collect_rejects_stale_evidence_and_drops_unsupported_structure():
    root = ROOT / "data" / "_test_v01_collect"
    stale_bvid, structure_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(stale_bvid, 1), _video(structure_bvid, 2)])
    try:
        # 视频 1：文稿被替换，旧证据不应再通过
        run.write_json(f"transcripts/{stale_bvid}.json", _transcript(
            stale_bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "这是旧的正文内容"}]))
        stale_items = [
            {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
             "original_span": [0, 3], "redactions": []},
            _transcript_item("E1", 0.0, 4.0, "这是旧的正文内容"),
        ]
        run.write_json(f"evidence/{stale_bvid}.json", _evidence(stale_bvid, stale_items))
        run.write_text(f"analysis/jobs/{stale_bvid}.final.md", _job_text(stale_items))
        run.write_json(f"analysis/out/{stale_bvid}.json", _analysis(
            stale_bvid, title="视频1",
            highlights=[_claim("E1", "这是旧的正文内容", 0.0, 4.0)],
            hook=_hook("E1", "这是旧的正文内容", 0.0, 4.0)))

        # 视频 2：结构块 8.32–17.8 没有发送过的片段
        run.write_json(f"transcripts/{structure_bvid}.json", _transcript(
            structure_bvid, [{"page": 1, "start": 0.0, "end": 8.32, "text": "开场白讲了三件事"}]))
        structure_items = [
            {"id": "E0", "source": "title", "sent_text": "视频2", "original_text": "视频2",
             "original_span": [0, 3], "redactions": []},
            _transcript_item("E1", 0.0, 8.32, "开场白讲了三件事"),
        ]
        run.write_json(f"evidence/{structure_bvid}.json", _evidence(structure_bvid, structure_items))
        run.write_text(f"analysis/jobs/{structure_bvid}.final.md", _job_text(structure_items))
        run.write_json(f"analysis/out/{structure_bvid}.json", _analysis(
            structure_bvid, title="视频2",
            highlights=[_claim("E1", "开场白讲了三件事", 0.0, 8.32)],
            structure=[
                {"page": 1, "start_s": 0.0, "end_s": 8.32, "role": "hook", "summary": "有片段支撑"},
                {"page": 1, "start_s": 8.32, "end_s": 17.8, "role": "context", "summary": "没有发送过"},
            ]))

        # 替换文稿正文：只改 segments，旧证据里的 sent_text 已不在当前文稿
        run.write_json(f"transcripts/{stale_bvid}.json", _transcript(
            stale_bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "这是全新的正文内容"}]))

        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        rejected = json.loads((run.path / "rejected" / f"{stale_bvid}.json").read_text(encoding="utf-8"))
        assert rejected["layer"] == "L2"
        assert any(issue["path"] == "$.evidence" for issue in rejected["issues"])
        assert not (run.path / "analysis" / f"{stale_bvid}.json").exists()

        accepted = json.loads((run.path / "analysis" / f"{structure_bvid}.json").read_text(encoding="utf-8"))
        assert [block["summary"] for block in accepted["structure"]] == ["有片段支撑"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_claims_when_local_transcript_gone():
    root = ROOT / "data" / "_test_v01_collect_gone"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        items = [
            {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
             "original_span": [0, 3], "redactions": []},
            _transcript_item("E1", 0.0, 4.0, "这是旧的正文内容"),
        ]
        run.write_json(f"evidence/{bvid}.json", _evidence(bvid, items))
        run.write_text(f"analysis/jobs/{bvid}.final.md", _job_text(items))
        analysis = _analysis(bvid, title="视频1",
                             highlights=[_claim("E1", "这是旧的正文内容", 0.0, 4.0)])
        analysis["evidence_level"] = "metadata_only"
        analysis["scores"] = {"hook": None, "structure": None, "evidence": 5, "emotion": 5}
        analysis["transcript"] = {"source": "none", "chars": 0, "coverage": 0}
        run.write_json(f"analysis/out/{bvid}.json", analysis)
        # 文稿被清空：本地已没有这句原话
        run.write_json(f"transcripts/{bvid}.json", {"source": "none", "status": "metadata_only",
                                                    "segments": [], "chars": 0, "coverage": 0,
                                                    "pages": []})
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        rejected = json.loads((run.path / "rejected" / f"{bvid}.json").read_text(encoding="utf-8"))
        assert any(issue["path"] == "$.evidence" for issue in rejected["issues"])
        assert not (run.path / "analysis" / f"{bvid}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_missing_evidence_and_ids_never_sent():
    root = ROOT / "data" / "_test_v01_collect_missing"
    gone_bvid, extra_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(gone_bvid, 1), _video(extra_bvid, 2)])
    try:
        job_items = [
            {"id": "E0", "source": "title", "sent_text": "视频", "original_text": "视频",
             "original_span": [0, 2], "redactions": []},
            _transcript_item("E1", 0.0, 4.0, "开场一句话"),
        ]
        run.write_json(f"transcripts/{gone_bvid}.json", _transcript(
            gone_bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "开场一句话"}]))
        run.write_json(f"transcripts/{extra_bvid}.json", _transcript(
            extra_bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "开场一句话"}]))

        # 路径 1：证据映射被删除，不能靠重建放行
        run.write_text(f"analysis/jobs/{gone_bvid}.final.md", _job_text(job_items))
        run.write_json(f"analysis/out/{gone_bvid}.json", _analysis(
            gone_bvid, title="视频", highlights=[_claim("E1", "开场一句话", 0.0, 4.0)]))

        # 路径 2：证据里多出 E2，但任务书从未发送过 E2
        tampered = job_items + [_transcript_item("E2", 0.0, 4.0, "开场一句话")]
        run.write_json(f"evidence/{extra_bvid}.json", _evidence(extra_bvid, tampered))
        run.write_text(f"analysis/jobs/{extra_bvid}.final.md", _job_text(job_items))
        run.write_json(f"analysis/out/{extra_bvid}.json", _analysis(
            extra_bvid, title="视频", highlights=[_claim("E2", "开场一句话", 0.0, 4.0)]))

        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        for bvid in (gone_bvid, extra_bvid):
            rejected = json.loads((run.path / "rejected" / f"{bvid}.json").read_text(encoding="utf-8"))
            assert any(issue["path"] == "$.evidence" for issue in rejected["issues"]), bvid
            assert not (run.path / "analysis" / f"{bvid}.json").exists()
        assert not (run.path / "analysis.jsonl").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_requires_local_original_after_redaction():
    root = ROOT / "data" / "_test_v01_redaction"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        run.write_json(f"transcripts/{bvid}.json", _transcript(
            bvid, [{"page": 1, "start": 0.0, "end": 5.0, "text": "请联系 @蓝队 取模板"}]))
        items = [
            {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
             "original_span": [0, 3], "redactions": []},
            {"id": "E1", "source": "transcript", "sent_text": "请联系 @用户1 取模板",
             "original_text": "请联系 @蓝队 取模板", "original_span": [0, 11],
             "redactions": [{"original": "@蓝队", "sent": "@用户1"}],
             "page": 1, "start_s": 0.0, "end_s": 5.0},
        ]
        run.write_json(f"evidence/{bvid}.json", _evidence(bvid, items))
        run.write_text(f"analysis/jobs/{bvid}.final.md", _job_text(items))
        run.write_json(f"analysis/out/{bvid}.json", _analysis(
            bvid, title="视频1",
            highlights=[_claim("E1", "请联系 @用户1 取模板", 0.0, 5.0)]))
        # 同一时段原句里的昵称从 @蓝队 换成 @红队：脱敏后文本相同，但本地原句已变
        run.write_json(f"transcripts/{bvid}.json", _transcript(
            bvid, [{"page": 1, "start": 0.0, "end": 5.0, "text": "请联系 @红队 取模板"}]))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        rejected = json.loads((run.path / "rejected" / f"{bvid}.json").read_text(encoding="utf-8"))
        assert any(issue["path"] == "$.evidence" for issue in rejected["issues"])
        assert not (run.path / "analysis" / f"{bvid}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_requires_job_anchor_match():
    root = ROOT / "data" / "_test_v01_anchor"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        sentence = "同一句话在视频里出现了两次"
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, [
            {"page": 1, "start": 3.2, "end": 5.44, "text": sentence},
            {"page": 1, "start": 80.08, "end": 81.68, "text": sentence},
        ], duration=300.0))
        items = [
            {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
             "original_span": [0, 3], "redactions": []},
            _transcript_item("E1", 3.2, 5.44, sentence),
        ]
        run.write_json(f"evidence/{bvid}.json", _evidence(bvid, items))
        run.write_text(f"analysis/jobs/{bvid}.final.md", _job_text(items))
        # 证据映射与结论一起改到第二次出现的 80.08–81.68s，但任务书发送的是 3.20–5.44s
        tampered = [items[0], _transcript_item("E1", 80.08, 81.68, sentence)]
        run.write_json(f"evidence/{bvid}.json", _evidence(bvid, tampered))
        run.write_json(f"analysis/out/{bvid}.json", _analysis(
            bvid, title="视频1", highlights=[_claim("E1", sentence, 80.08, 81.68)]))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        rejected = json.loads((run.path / "rejected" / f"{bvid}.json").read_text(encoding="utf-8"))
        assert any(issue["path"] == "$.evidence" for issue in rejected["issues"])
        assert not (run.path / "analysis" / f"{bvid}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- P1-3 防还原
def test_emit_jobs_collapses_reconstructable_transcript():
    root = ROOT / "data" / "_test_v01_q13"
    long_bvid, short_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(long_bvid, 1), _video(short_bvid, 2)])
    try:
        # 用互不相同的字，避免“重复字符”本身就能拼回全文，干扰该用例要验证的“三段即全文”
        long_text = "".join(chr(0x4E00 + index) for index in range(228))
        run.write_json(f"transcripts/{long_bvid}.json", _transcript(
            long_bvid, [{"page": 1, "start": float(index * 76), "end": float(index * 76 + 76),
                         "text": long_text[index * 76:(index + 1) * 76]} for index in range(3)],
            duration=228.0))
        short_text = "短" * 30
        run.write_json(f"transcripts/{short_bvid}.json", _transcript(
            short_bvid, [{"page": 1, "start": 0.0, "end": 30.0, "text": short_text}], duration=30.0))
        run.write_json(f"enrich/{long_bvid}.json", {"status": "ok", "comments": [], "danmaku": {"total": 0}})
        run.write_json(f"enrich/{short_bvid}.json", {"status": "ok", "comments": [], "danmaku": {"total": 0}})

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{long_bvid}.final.md").read_text(encoding="utf-8")
        assert long_text not in job
        assert long_text[:40] in job  # 收敛为一个 40 字窗口
        long_evidence = json.loads((run.path / "evidence" / f"{long_bvid}.json").read_text(encoding="utf-8"))
        items = [item for item in long_evidence["items"] if item["source"] == "transcript"]
        assert len(items) == 1 and len(items[0]["sent_text"]) <= 40
        assert long_evidence["stats"]["skipped_reconstructable"] == 0

        short_job = (run.path / "analysis" / "jobs" / f"{short_bvid}.final.md").read_text(encoding="utf-8")
        assert short_text not in short_job
        short_evidence = json.loads((run.path / "evidence" / f"{short_bvid}.json").read_text(encoding="utf-8"))
        assert not [item for item in short_evidence["items"] if item["source"] == "transcript"]
        assert short_evidence["stats"]["skipped_reconstructable"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_source_cannot_rebuild_full_transcript():
    root = ROOT / "data" / "_test_v01_q13_cross"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 245)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(7)]
        segments = [{"page": 1, "start": float(index * 35), "end": float(index * 35 + 35),
                     "text": texts[index]} for index in range(7)]
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=245.0))
        # 第 7 段没有进入文稿摘录，但被弹幕逐字引用
        run.write_json(f"enrich/{bvid}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 10, "peaks": [
                {"start_s": 0, "end_s": 30, "count": 10,
                 "samples": [{"t": 0.5, "text": texts[6]}]}]},
        })
        full = "".join(texts)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        assert full not in job
        assert "".join(texts[:6]) not in job
        evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert len(transcript_items) <= 1
        assert all(len(item["sent_text"]) <= 40 for item in transcript_items)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_prefixed_cross_source_cannot_rebuild_full_transcript():
    root = ROOT / "data" / "_test_v01_q13_prefix"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 245)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(7)]
        segments = [{"page": 1, "start": float(index * 35), "end": float(index * 35 + 35),
                     "text": texts[index]} for index in range(7)]
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=245.0))
        # 弹幕带前缀引用第 7 段：前 6 段已作为文稿摘录发送，合起来就是全文
        run.write_json(f"enrich/{bvid}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 10, "peaks": [
                {"start_s": 0, "end_s": 30, "count": 10,
                 "samples": [{"t": 0.5, "text": "我最喜欢的这句：" + texts[6]}]}]},
        })
        full = "".join(texts)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        assert full not in job
        assert "".join(texts[:6]) not in job
        from bili_radar.evidence import reconstructs_transcript

        assert reconstructs_transcript(job, run.read_json(f"transcripts/{bvid}.json")) is False
        evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert len(transcript_items) <= 1
        assert all(len(item["sent_text"]) <= 40 for item in transcript_items)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_tag_cannot_complete_last_transcript_segment():
    root = ROOT / "data" / "_test_v01_q13_tag"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 216)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
        texts.append("先保存再发布")
        segments = []
        cursor = 0.0
        for text in texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=210.0))
        # 最后 6 字只出现在标签里；标签在摘录之后才写入任务书
        video = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        video["videos"][0]["tags"] = ["AI工具", "先保存再发布"]
        run.write_json("videos.json", video)
        full = "".join(texts)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        assert full not in job
        from bili_radar.evidence import reconstructs_transcript

        assert reconstructs_transcript(job, run.read_json(f"transcripts/{bvid}.json")) is False
        evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert len(transcript_items) == 1 and len(transcript_items[0]["sent_text"]) <= 40
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_split_danmaku_halves_cannot_complete_last_segment():
    root = ROOT / "data" / "_test_v01_q13_split"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 245)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(7)]
        segments = [{"page": 1, "start": float(index * 35), "end": float(index * 35 + 35),
                     "text": texts[index]} for index in range(7)]
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=245.0))
        last = texts[6]
        # 同一条弹幕用“前半句……后半句”引用最后一段
        split_text = last[:18] + "……" + last[18:]
        run.write_json(f"enrich/{bvid}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 10, "peaks": [
                {"start_s": 0, "end_s": 30, "count": 10,
                 "samples": [{"t": 0.5, "text": split_text}]}]},
        })
        full = "".join(texts)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        assert full not in job
        assert last not in job
        from bili_radar.evidence import reconstructs_transcript

        assert reconstructs_transcript(job, run.read_json(f"transcripts/{bvid}.json")) is False
        evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert len(transcript_items) <= 1
        assert all(len(item["sent_text"]) <= 40 for item in transcript_items)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_title_with_field_separator_survives_emit_and_collect():
    root = ROOT / "data" / "_test_v01_title_sep"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        title = "测试标题 | 实测"
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = title
        run.write_json("videos.json", payload)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        from bili_radar.analyze import job_sent_items

        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        assert job_sent_items(job)["E0"]["text"] == title

        analysis = _analysis(bvid, title=title, highlights=[{
            "claim_type": "title_claim", "evidence_source": "title",
            "verification": "verified", "evidence_id": "E0", "quote": title,
            "type": "insight", "strength": 2, "why": "标题包含分隔符"}])
        analysis["evidence_level"] = "metadata_only"
        analysis["scores"] = {"hook": None, "structure": None, "evidence": 4, "emotion": 4}
        run.write_json(f"analysis/out/{bvid}.json", analysis)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        accepted = json.loads((run.path / "analysis" / f"{bvid}.json").read_text(encoding="utf-8"))
        assert accepted["highlights"][0]["quote"] == title
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_five_char_tag_and_short_script_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_five"
    tag_bvid, short_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(tag_bvid, 1, 215), _video(short_bvid, 2, 4)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
        texts.append("保存后发布")  # 末段只有 5 字，仍出现在标签里
        segments, cursor = [], 0.0
        for text in texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{tag_bvid}.json", _transcript(tag_bvid, segments, duration=210.0))
        full = "".join(texts)

        run.write_json(f"transcripts/{short_bvid}.json", _transcript(
            short_bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "本期结束"}], duration=4.0))

        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["tags"] = ["AI工具", "保存后发布"]
        payload["videos"][1]["tags"] = ["AI工具", "本期结束"]
        run.write_json("videos.json", payload)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{tag_bvid}.final.md").read_text(encoding="utf-8")
        assert full not in job
        assert _independent_reconstructs(job, full) is False
        evidence = json.loads((run.path / "evidence" / f"{tag_bvid}.json").read_text(encoding="utf-8"))
        transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
        assert len(transcript_items) == 1 and len(transcript_items[0]["sent_text"]) <= 40

        short_job = (run.path / "analysis" / "jobs" / f"{short_bvid}.final.md").read_text(encoding="utf-8")
        assert "本期结束" not in short_job
        assert _independent_reconstructs(short_job, "本期结束") is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_job_not_written_when_title_itself_is_the_transcript():
    root = ROOT / "data" / "_test_v01_q13_title"
    bvid = "BV1000000001"
    text = "先保存草稿再点击发布"
    run = _make_run(root, [_video(bvid, 1, 12)])
    try:
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = text
        run.write_json("videos.json", payload)
        run.write_json(f"transcripts/{bvid}.json", _transcript(
            bvid, [{"page": 1, "start": 0.0, "end": 12.0, "text": text}], duration=12.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert not (run.path / "analysis" / "jobs" / f"{bvid}.final.md").exists()
        assert not (run.path / "analysis" / "jobs" / f"{bvid}.md").exists()
        skipped = json.loads((run.path / "analysis" / "q13-skipped.json").read_text(encoding="utf-8"))
        assert skipped and skipped[0]["bvid"] == bvid
        assert "完整文稿" in skipped[0]["reason"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_repeated_tail_and_three_char_tag_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_repeat"
    repeat_bvid, three_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(repeat_bvid, 1, 215), _video(three_bvid, 2, 213)])
    try:
        # 用例 A：第一段也说了末段的五个字，位置无关的检查会漏掉末段
        repeat_texts = [f"第0段" + "文" * (35 - 3 - 5) + "保存后发布"]
        repeat_texts += [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段"))
                         for index in range(1, 6)]
        repeat_texts.append("保存后发布")
        segments, cursor = [], 0.0
        for text in repeat_texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{repeat_bvid}.json", _transcript(repeat_bvid, segments, duration=210.0))

        # 用例 B：只有三个字的标签补齐全文
        three_texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
        three_texts.append("点发布")
        segments, cursor = [], 0.0
        for text in three_texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{three_bvid}.json", _transcript(three_bvid, segments, duration=210.0))

        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["tags"] = ["AI工具", "保存后发布"]
        payload["videos"][1]["tags"] = ["AI工具", "点发布"]
        run.write_json("videos.json", payload)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        for bvid, full in ((repeat_bvid, "".join(repeat_texts)), (three_bvid, "".join(three_texts))):
            job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
            assert full not in job
            assert _independent_reconstructs(job, full) is False, bvid
            evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
            transcript_items = [item for item in evidence["items"] if item["source"] == "transcript"]
            assert len(transcript_items) <= 1
            assert all(len(item["sent_text"]) <= 40 for item in transcript_items)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_uses_current_batch_after_q13_skip_and_restore():
    root = ROOT / "data" / "_test_v01_q13_batch"
    videos = [_video(f"BV1000000{index:03d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    try:
        for video in videos:
            segments = [{"page": 1, "start": index * 10.0, "end": index * 10.0 + 10.0,
                         "text": chr(0xA000 + index) * 30} for index in range(10)]
            run.write_json(f"transcripts/{video['bvid']}.json",
                           _transcript(video["bvid"], segments, duration=100.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        for video in videos:
            bvid = video["bvid"]
            analysis = _analysis(bvid, title=video["title"], highlights=[{
                "claim_type": "title_claim", "evidence_source": "title",
                "verification": "verified", "evidence_id": "E0", "quote": video["title"],
                "type": "insight", "strength": 2, "why": "标题"}])
            run.write_json(f"analysis/{bvid}.json", analysis)

        first = videos[0]["bvid"]
        text = "先保存草稿再点击发布"
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = text
        run.write_json("videos.json", payload)
        run.write_json(f"transcripts/{first}.json", _transcript(
            first, [{"page": 1, "start": 0.0, "end": 12.0, "text": text}], duration=12.0))

        # 第一次：标题即全文，任务书应被跳过
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert not (run.path / "analysis" / "jobs" / f"{first}.final.md").exists()
        assert (run.path / "analysis" / "q13-skipped.json").exists()
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "任务书 9 份；通过 9 份" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert len(lines) == 9
        assert first not in (run.path / "analysis.jsonl").read_text(encoding="utf-8")

        # 第二次：恢复标题与文稿，任务书恢复，旧跳过记录清除
        payload["videos"][0]["title"] = videos[0]["title"]
        run.write_json("videos.json", payload)
        run.write_json(f"transcripts/{first}.json", _transcript(first, [
            {"page": 1, "start": index * 10.0, "end": index * 10.0 + 10.0, "text": chr(0xA000 + index) * 30}
            for index in range(10)], duration=100.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert not (run.path / "analysis" / "q13-skipped.json").exists()
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "任务书 10 份；通过 10 份" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert len(lines) == 10
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _visible_excerpts(job: str) -> list[str]:
    """从成品任务书里按出现顺序取回 transcript 摘录文本。"""

    texts = []
    for line in job.splitlines():
        match = re.match(r"^- \[E\d+\] source=transcript \| .* \| (.*)$", line)
        if match:
            texts.append(match.group(1))
    return texts


def _visible_tags(job: str) -> list[str]:
    for line in job.splitlines():
        if "标签：" in line:
            return [tag.strip() for tag in line.split("标签：", 1)[1].split(",") if tag.strip()]
    return []


def test_one_and_two_char_tails_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_tiny"
    cases = [(212, "发布"), (211, "好"), (213, "点发布")]
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 4)]
    run = _make_run(root, videos)
    try:
        for video, (total, tail) in zip(videos, cases):
            body = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
            texts = body + [tail]
            assert sum(len(text) for text in texts) == total
            segments, cursor = [], 0.0
            for text in texts:
                segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
                cursor += 30.0
            run.write_json(f"transcripts/{video['bvid']}.json",
                           _transcript(video["bvid"], segments, duration=210.0))
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        for index, (_, tail) in enumerate(cases):
            payload["videos"][index]["tags"] = ["AI工具", tail]
        run.write_json("videos.json", payload)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        for video, (total, tail) in zip(videos, cases):
            bvid = video["bvid"]
            job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
            full = "".join(segment["text"]
                           for segment in run.read_json(f"transcripts/{bvid}.json")["segments"])
            assert len(full) == total
            excerpts = _visible_excerpts(job)
            tags = _visible_tags(job)
            assert tail in tags and tail in job
            # 按原顺序拼接“可见摘录 + 可见标签”，与已知原稿逐字比较
            assert "".join(excerpts) + tail != full, bvid
            assert full not in job
            assert _independent_reconstructs(job, full) is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_zero_job_batch_reports_nothing_from_history():
    root = ROOT / "data" / "_test_v01_zero_batch"
    videos = [_video(f"BV1000000{index:03d}", rank=index) for index in range(1, 11)]
    run = _make_run(root, videos)
    try:
        for video in videos:
            text = f"视频{video['rank']}的完整口播"
            run.write_json(f"transcripts/{video['bvid']}.json", _transcript(
                video["bvid"], [{"page": 1, "start": 0.0, "end": 10.0, "text": text}], duration=10.0))
            analysis = _analysis(video["bvid"], title=video["title"], highlights=[{
                "claim_type": "title_claim", "evidence_source": "title",
                "verification": "verified", "evidence_id": "E0", "quote": video["title"],
                "type": "insight", "strength": 2, "why": "标题"}])
            run.write_json(f"analysis/{video['bvid']}.json", analysis)
            # 上一轮遗留的拒收 / 素材不足 / 引文失败计数，空批次时不得计入
            run.write_json(f"rejected/{video['bvid']}.json", {
                "bvid": video["bvid"], "layer": "L2",
                "issues": [{"path": "$.evidence", "message": "旧拒收"}]})
            run.write_json(f"insufficient/{video['bvid']}.json", {
                "bvid": video["bvid"], "status": "insufficient_material", "failed_claims": 3})
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0

        # 场景 1：--limit 1 只处理第 1 名，而它被 Q13 跳过 → 本轮 0 份任务书
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = "视频1的完整口播"
        run.write_json("videos.json", payload)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs", "--limit", "1"]) == 0
        assert not list((run.path / "analysis" / "jobs").glob("*.final.md"))
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "任务书 0 份；通过 0 份" in report
        assert "整份拒绝 0；素材不足 0；单条引文失败 0" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []
        assert (run.path / "analysis" / f"{videos[0]['bvid']}.json").exists()

        # 场景 2：10 条全部跳过 → 仍是空批次
        for video in videos:
            payload["videos"][video["rank"] - 1]["title"] = f"视频{video['rank']}的完整口播"
        run.write_json("videos.json", payload)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert not list((run.path / "analysis" / "jobs").glob("*.final.md"))
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "任务书 0 份；通过 0 份" in report
        assert "整份拒绝 0；素材不足 0；单条引文失败 0" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _visible_danmaku(job: str) -> list[str]:
    texts = []
    for line in job.splitlines():
        match = re.match(r"^- \[E\d+\] source=danmaku \| .* \| (.*)$", line)
        if match:
            texts.append(match.group(1))
    return texts


def test_truncated_segment_plus_tag_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_truncate"
    cases = [(212, "发布"), (211, "好")]
    videos = [_video(f"BV10000000{index:02d}", rank=index) for index in range(1, 3)]
    run = _make_run(root, videos)
    try:
        for video, (total, tail) in zip(videos, cases):
            first = "".join(chr(0x4E00 + index) for index in range(45))
            second = "".join(chr(0x5000 + index) for index in range(45))
            third_len = total - 90
            third = "".join(chr(0x6000 + index) for index in range(third_len - len(tail))) + tail
            segments, cursor = [], 0.0
            for text in (first, second, third):
                segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
                cursor += 30.0
            run.write_json(f"transcripts/{video['bvid']}.json",
                           _transcript(video["bvid"], segments, duration=90.0))
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        for index, (_, tail) in enumerate(cases):
            payload["videos"][index]["tags"] = ["AI工具", tail]
        run.write_json("videos.json", payload)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        for video, (total, tail) in zip(videos, cases):
            bvid = video["bvid"]
            job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
            transcript = run.read_json(f"transcripts/{bvid}.json")
            full = "".join(segment["text"] for segment in transcript["segments"])
            assert len(full) == total
            excerpts = _visible_excerpts(job)
            tags = _visible_tags(job)
            assert tail in tags and tail in job
            assert "".join(excerpts) + tail != full, bvid
            assert full not in job
            assert _independent_reconstructs(job, full) is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_danmaku_plus_tag_cannot_complete_last_segment():
    root = ROOT / "data" / "_test_v01_q13_danmaku_tag"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 216)])
    try:
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
        texts.append("先保存再发布")
        segments, cursor = [], 0.0
        for text in texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=210.0))
        run.write_json(f"enrich/{bvid}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 10, "peaks": [
                {"start_s": 0, "end_s": 30, "count": 10,
                 "samples": [{"t": 0.5, "text": "先保存再"}]}]},
        })
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["tags"] = ["AI工具", "发布"]
        run.write_json("videos.json", payload)

        full = "".join(texts)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        excerpts = _visible_excerpts(job)
        danmaku = _visible_danmaku(job)
        tags = _visible_tags(job)
        assert "发布" in tags
        assert "".join(excerpts + danmaku) + "发布" != full
        assert full not in job
        assert _independent_reconstructs(job, full) is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _missing_chars(job_text: str, full: str) -> set[str]:
    """独立核对：完整任务书里缺少原稿的哪些非空白字符（缺一个即可证明无法还原）。"""

    return {char for char in full if not char.isspace()} - {
        char for char in job_text if not char.isspace()}


def test_three_piece_tag_and_comma_danmaku_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_multi"
    tag_bvid, comma_bvid = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(tag_bvid, 1, 214), _video(comma_bvid, 2, 216)])
    try:
        # 用例 A：214 字，45/45/124 分段，末四字由两个标签“草稿”“发布”合起来补齐
        first = "".join(chr(0x4E00 + index) for index in range(45))
        second = "".join(chr(0x5000 + index) for index in range(45))
        third = "".join(chr(0x6000 + index) for index in range(120)) + "草稿发布"
        segments, cursor = [], 0.0
        for text in (first, second, third):
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{tag_bvid}.json", _transcript(tag_bvid, segments, duration=90.0))
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["tags"] = ["AI工具", "草稿", "发布"]

        # 用例 B：216 字，弹幕“先保存，再”、标签“发布”补齐末段
        texts = [f"第{index}段" + chr(0xA000 + index) * (35 - len(f"第{index}段")) for index in range(6)]
        texts.append("先保存再发布")
        segments, cursor = [], 0.0
        for text in texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{comma_bvid}.json", _transcript(comma_bvid, segments, duration=210.0))
        run.write_json(f"enrich/{comma_bvid}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 10, "peaks": [
                {"start_s": 0, "end_s": 30, "count": 10,
                 "samples": [{"t": 0.5, "text": "先保存，再"}]}]},
        })
        payload["videos"][1]["tags"] = ["AI工具", "发布"]
        run.write_json("videos.json", payload)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        for bvid, total in ((tag_bvid, 214), (comma_bvid, 216)):
            job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
            transcript = run.read_json(f"transcripts/{bvid}.json")
            full = "".join(segment["text"] for segment in transcript["segments"])
            assert len(full) == total
            assert full not in job
            missing = _missing_chars(job, full)
            assert missing, f"{bvid} 未缺少任何字符，无法证明不可还原"
            assert _independent_reconstructs(job, full) is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_record_controls_reject_count_not_history():
    root = ROOT / "data" / "_test_v01_reject_count"
    bvid, outside = "BV1000000001", "BV9999999999"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        good = _analysis(bvid, title="视频1", highlights=[{
            "claim_type": "title_claim", "evidence_source": "title",
            "verification": "verified", "evidence_id": "E0", "quote": "视频1",
            "type": "insight", "strength": 2, "why": "标题"}])
        good["evidence_level"] = "metadata_only"
        good["scores"] = {"hook": None, "structure": None, "evidence": 4, "emotion": 4}
        run.write_json(f"analysis/out/{bvid}.json", good)
        bad = json.loads(json.dumps(good))
        bad["bvid"] = outside
        run.write_json(f"analysis/out/{outside}.json", bad)

        # 第一轮：榜单内 1 条通过、榜单外 1 条拒收
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 1 份" in report and "整份拒绝 1" in report

        # 第二轮：移走榜单外输出后重收，拒收应为 0，历史拒收文件保留
        (run.path / "analysis" / "out" / f"{outside}.json").unlink()
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 1 份" in report and "整份拒绝 0" in report
        assert (run.path / "rejected" / f"{outside}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_complete_final_job_including_rules_cannot_complete_transcript():
    root = ROOT / "data" / "_test_v01_q13_fulljob"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 213)])
    try:
        texts = [chr(0xA000 + index) * 35 for index in range(6)] + ["代码块"]
        segments, cursor = [], 0.0
        for text in texts:
            segments.append({"page": 1, "start": cursor, "end": cursor + 30.0, "text": text})
            cursor += 30.0
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=210.0))
        full = "".join(texts)
        assert len(full) == 213
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
        # “代码块”只出现在输出契约之后的固定规则里，必须纳入终检
        assert "代码块" in job
        assert full not in job
        assert _missing_chars(job, full), "完整任务书未缺少任何原稿字符，无法证明不可还原"
        assert _independent_reconstructs(job, full) is False
        from bili_radar.evidence import reconstructs_transcript

        assert reconstructs_transcript(job, run.read_json(f"transcripts/{bvid}.json")) is False
        assert len(_visible_excerpts(job)) <= 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_ignores_collect_record_from_previous_batch():
    root = ROOT / "data" / "_test_v01_batch_id"
    bvid, outside = "BV1000000001", "BV9999999999"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        good = _analysis(bvid, title="视频1", highlights=[{
            "claim_type": "title_claim", "evidence_source": "title",
            "verification": "verified", "evidence_id": "E0", "quote": "视频1",
            "type": "insight", "strength": 2, "why": "标题"}])
        good["evidence_level"] = "metadata_only"
        good["scores"] = {"hook": None, "structure": None, "evidence": 4, "emotion": 4}
        run.write_json(f"analysis/out/{bvid}.json", good)
        bad = json.loads(json.dumps(good))
        bad["bvid"] = outside
        run.write_json(f"analysis/out/{outside}.json", bad)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0

        # 模拟上一批收集记录里还有 1 份拒收、1 份素材不足、3 条引文失败
        manifest = run.read_json("manifest.json")
        manifest["stages"]["analyze_collect"].update(
            {"rejected": 1, "insufficient": 1, "failed_claims": 3})
        run.write_json("manifest.json", manifest)
        run.write_json(f"insufficient/{outside}.json",
                       {"bvid": outside, "status": "insufficient_material", "failed_claims": 3})

        # 新批次任务书已生成、尚未收集：不得沿用上一批的三项计数
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "整份拒绝 0；素材不足 0；单条引文失败 0" in report
        assert (run.path / "rejected" / f"{outside}.json").exists()
        assert (run.path / "insufficient" / f"{outside}.json").exists()

        # 本批收集：移走榜单外旧输出后重收，仍为 0
        (run.path / "analysis" / "out" / f"{outside}.json").unlink()
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "整份拒绝 0；素材不足 0；单条引文失败 0" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_before_recollect_hides_stale_analysis():
    root = ROOT / "data" / "_test_v01_stale_report"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 20)])
    try:
        first_text, second_text = chr(0xA000) * 30, chr(0xA001) * 30
        base_segments = [{"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
                          "text": chr(0xA000 + index) * 30} for index in range(10)]
        run.write_json(f"transcripts/{bvid}.json",
                       _transcript(bvid, base_segments, duration=300.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        analysis = _analysis(bvid, title="视频1", highlights=[
            _claim("E1", first_text, 0.0, 30.0),
            _claim("E2", second_text, 30.0, 60.0),
        ])
        analysis["scores"] = {"hook": None, "structure": None, "evidence": 5, "emotion": 5}
        run.write_json(f"analysis/out/{bvid}.json", analysis)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 1 份" in report

        # 换稿并重新出任务书，但本批尚未收集
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, [
            {"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
             "text": chr(0xB000 + index) * 30} for index in range(10)], duration=300.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 0 份" in report and "待处理 1" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []

        # 本批收集后旧引文被移除，失败计数更新
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 0 份" in report and "素材不足 1" in report and "单条引文失败 2" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _metadata_analysis(bvid: str) -> dict:
    analysis = _analysis(bvid, title="视频1", highlights=[{
        "claim_type": "title_claim", "evidence_source": "title",
        "verification": "verified", "evidence_id": "E0", "quote": "视频1",
        "type": "insight", "strength": 2, "why": "标题"}])
    analysis["evidence_level"] = "metadata_only"
    analysis["scores"] = {"hook": None, "structure": None, "evidence": 4, "emotion": 4}
    return analysis


def test_partial_collect_reports_pending_and_exports_only_collected():
    root = ROOT / "data" / "_test_v01_partial_collect"
    first, second = "BV1000000001", "BV1000000002"
    run = _make_run(root, [_video(first, 1), _video(second, 2)])
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        # 第二条保留上一轮的分析文件，但本轮没有收集它
        run.write_json(f"analysis/{second}.json", _metadata_analysis(second))
        run.write_json(f"analysis/out/{first}.json", _metadata_analysis(first))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 1 份" in report and "待处理 1" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert len(lines) == 1
        assert first in lines[0] and second not in lines[0]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_legacy_run_without_batch_id_keeps_collected_result():
    root = ROOT / "data" / "_test_v01_legacy_batch"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        run.write_json(f"analysis/{bvid}.json", _metadata_analysis(bvid))
        # 旧格式：有 analyze_jobs 执行记录，但收集阶段没有 jobs_batch
        run.record_execution("analyze_jobs", 0.1, success=True, count=1)
        run.record_stage("analyze_collect", accepted=1, rejected=0, insufficient=0,
                         failed_claims=0)
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 1 份" in report and "待处理 0" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert len(lines) == 1

        # 旧格式换稿：重新生成任务书后、本批收集前，旧分析必须转为待处理
        import time as _time

        _time.sleep(1.1)  # 旧格式只有秒级时间戳，跨一秒才能稳定区分先后
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = "换过的标题"
        run.write_json("videos.json", payload)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 0 份" in report and "待处理 1" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_legacy_same_second_batch_uses_execution_order():
    root = ROOT / "data" / "_test_v01_same_second"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1)])
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        run.write_json(f"analysis/{bvid}.json", _metadata_analysis(bvid))
        # 模拟旧格式：收集执行记录没有 batch，阶段摘要也没有 jobs_batch
        run.record_execution("analyze_collect", 0.01, success=True, accepted=1, count=1)
        run.record_stage("analyze_collect", accepted=1, rejected=0, insufficient=0,
                         failed_claims=0)

        # 同一秒内换稿并重出任务书
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["title"] = "换过的标题"
        run.write_json("videos.json", payload)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0

        # 把所有时间戳压到同一秒，确认判定不依赖秒级时间
        manifest = run.read_json("manifest.json")
        fixed = "2026-12-01T12:00:00+0800"
        for entry in manifest.get("executions") or []:
            entry["started_at"] = fixed
            entry["ended_at"] = fixed
        manifest["stages"]["analyze_collect"].pop("updated_ts", None)
        manifest["stages"]["analyze_collect"]["updated_at"] = fixed
        run.write_json("manifest.json", manifest)

        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 0 份" in report and "待处理 1" in report
        lines = [line for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert lines == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_verify_picks_requires_target_bv_rows():
    sys.path.insert(0, str(ROOT / "tools"))
    import verify_picks

    root = ROOT / "data" / "_test_v01_picks"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "transcripts").mkdir(parents=True)
        (root / "analysis").mkdir(parents=True)
        (root / "transcripts" / "BV1.json").write_text(json.dumps({
            "segments": [{"page": 1, "start": 0.0, "end": 1.0, "text": "目标原句"}]},
            ensure_ascii=False), encoding="utf-8")
        hook = {"claim_type": "transcript_observation", "evidence_source": "transcript",
                "verification": "verified", "evidence_id": "E1", "quote": "目标原句",
                "time_anchor": {"page": 1, "start_s": 0.0, "end_s": 1.0},
                "type": ["story"], "why": "开头"}
        (root / "analysis" / "BV1.json").write_text(json.dumps(
            {"bvid": "BV1", "hook": hook, "highlights": []}, ensure_ascii=False), encoding="utf-8")
        other = {"bvid": "BV2", "hook": hook, "highlights": []}
        (root / "analysis.jsonl").write_text(json.dumps(other, ensure_ascii=False) + "\n",
                                             encoding="utf-8")
        (root / "report.md").write_text(
            "| BV2 | E1 | hook | transcript | P1 0.0–1.0s | 目标原句 | exact |\n"
            "- 备注：目标原句\n", encoding="utf-8")
        issues = verify_picks.check_pick(root, "BV1:1:0.0:1.0:目标原句")
        assert any("报告证据行" in issue for issue in issues)
        assert any("JSONL" in issue for issue in issues)

        (root / "report.md").write_text(
            "| BV1 | E1 | hook | transcript | P1 0.0–1.0s | 目标原句 | exact |\n",
            encoding="utf-8")
        (root / "analysis.jsonl").write_text(
            json.dumps({"bvid": "BV1", "hook": hook, "highlights": []}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        assert verify_picks.check_pick(root, "BV1:1:0.0:1.0:目标原句") == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_audit_reports_wrong_hook_quote(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT / "tools"))
    import audit_analysis_inputs

    root = ROOT / "data" / "_test_v01_audit"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "analysis" / "jobs").mkdir(parents=True)
        (root / "analysis" / "regen").mkdir(parents=True)
        job = ("- [E0] source=title | 视频1\n"
               "- [E1] source=transcript | P1 0.0–1.0s | 正确原句\n")
        (root / "analysis" / "jobs" / "BV1.final.md").write_text(job, encoding="utf-8")
        analysis = {
            "bvid": "BV1", "evidence_level": "transcript",
            "structure": [], "highlights": [],
            "hook": {"claim_type": "transcript_observation", "evidence_source": "transcript",
                     "verification": "verified", "evidence_id": "E1", "quote": "错误引句",
                     "time_anchor": {"page": 1, "start_s": 0.0, "end_s": 1.0},
                     "type": ["story"], "why": "开头"},
        }
        (root / "analysis" / "regen" / "BV1.json").write_text(
            json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        out = root / "analysis" / "audit.json"
        monkeypatch.setattr(sys, "argv", ["audit", str(root),
                                          "--analysis-dir", str(root / "analysis" / "regen"),
                                          "--out", str(out)])
        assert audit_analysis_inputs.main() == 1
        result = json.loads(out.read_text(encoding="utf-8"))
        assert result["counts"]["hook_claims"] == 1
        assert result["counts"]["hooks_in_sent_range"] == 0
        assert any(issue["type"] == "quote_not_in_sent" for issue in result["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_coverage_strategy_spreads_across_pages():
    from bili_radar.evidence import select_transcript_segments

    segments = []
    for page in (1, 2, 3):
        for index in range(5):
            segments.append({"page": page, "start": index * 20.0,
                             "end": index * 20.0 + 20.0,
                             "text": f"P{page}第{index}段" + chr(0xA000 + page * 10 + index) * 10})
    chosen = select_transcript_segments({"segments": segments}, "AI", 3, strategy="coverage")
    pages = [int(item["page"]) for item in chosen]
    assert sorted(pages) == [1, 2, 3]
    local = {int(item["page"]): float(item["start"]) for item in chosen}
    assert local[1] < 30.0 and 30.0 <= local[2] <= 70.0 and local[3] >= 50.0


def test_coverage_strategy_uses_page_durations_with_silent_tails():
    from bili_radar.evidence import select_transcript_segments

    segments = [{"page": 1, "start": 0.0, "end": 10.0, "text": "P1" + chr(0xA000) * 10},
                {"page": 2, "start": 45.0, "end": 55.0, "text": "P2" + chr(0xA001) * 10}]
    for index in range(10):
        segments.append({"page": 3, "start": index * 10.0, "end": index * 10.0 + 10.0,
                         "text": f"P3第{index}段" + chr(0xA002 + index) * 10})
    transcript = {"segments": segments, "pages": [
        {"page": 1, "duration_s": 100.0}, {"page": 2, "duration_s": 100.0},
        {"page": 3, "duration_s": 100.0}]}
    chosen = select_transcript_segments(transcript, "AI", 3, strategy="coverage")
    assert [int(item["page"]) for item in chosen] == [1, 2, 3]
    second = [item for item in chosen if int(item["page"]) == 2][0]
    assert float(second["start"]) == 45.0


def test_coverage_keeps_offset_for_page_without_transcript():
    from bili_radar.evidence import select_transcript_segments

    segments = [{"page": 2, "start": 45.0, "end": 55.0, "text": "P2" + chr(0xA001) * 10},
                {"page": 2, "start": 90.0, "end": 100.0, "text": "P2尾" + chr(0xA003) * 10}]
    for index in range(10):
        segments.append({"page": 3, "start": index * 10.0, "end": index * 10.0 + 10.0,
                         "text": f"P3第{index}段" + chr(0xA002 + index) * 10})
    transcript = {"segments": segments, "pages": [
        {"page": 1, "duration_s": 100.0}, {"page": 2, "duration_s": 100.0},
        {"page": 3, "duration_s": 100.0}]}
    chosen = select_transcript_segments(transcript, "AI", 3, strategy="coverage")
    assert all(int(item["page"]) != 1 for item in chosen)
    second = [item for item in chosen if int(item["page"]) == 2]
    assert len(second) == 1 and float(second[0]["start"]) == 45.0

    # 漏计 P1 的 100 秒时（无 pages 时长），P2 的 90–100 秒会被选中，本断言可检出
    legacy = select_transcript_segments({"segments": segments}, "AI", 3, strategy="coverage")
    legacy_starts = [float(item["start"]) for item in legacy if int(item["page"]) == 2]
    assert 90.0 in legacy_starts


def test_default_emit_jobs_uses_hybrid():
    root = ROOT / "data" / "_test_v01_default_hybrid"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 300)])
    try:
        segments = [{"page": 1, "start": index * 15.0, "end": index * 15.0 + 15.0,
                     "text": chr(0xA000 + index) * 10} for index in range(20)]
        run.write_json(f"transcripts/{bvid}.json", _transcript(bvid, segments, duration=300.0))
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        evidence = json.loads((run.path / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
        first = next(item for item in evidence["items"] if item["source"] == "transcript")
        # 默认 hybrid：开头锚点带相邻一句上下文，合并为 0–30 秒
        assert first["start_s"] == 0.0 and first["end_s"] == 30.0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_hybrid_strategy_keeps_start_mid_end_with_context():
    from bili_radar.evidence import select_transcript_segments

    segments = []
    for index in range(10):
        segments.append({"page": 1, "start": index * 10.0, "end": index * 10.0 + 10.0,
                         "text": f"第{index}段" + chr(0xA000 + index) * 10})
    transcript = {"segments": segments, "pages": [{"page": 1, "duration_s": 100.0}]}
    chosen = select_transcript_segments(transcript, "AI", 3, strategy="hybrid")
    starts = [float(item["start"]) for item in chosen]
    assert len(chosen) == 3
    assert starts[0] == 0.0
    assert starts[-1] >= 70.0
    # 开头锚点会带上下一句作为上下文
    assert chr(0xA001) in chosen[0]["text"]
    assert len(chosen[0]["text"]) <= 120


def test_coverage_strategy_spreads_segments():
    from bili_radar.evidence import select_transcript_segments

    transcript = {"segments": [
        {"page": 1, "start": index * 30.0, "end": index * 30.0 + 30.0,
         "text": f"第{index}段" + chr(0xA000 + index) * 20} for index in range(10)]}
    chosen = select_transcript_segments(transcript, "AI", 3, strategy="coverage")
    starts = [float(item["start"]) for item in chosen]
    assert len(starts) == 3
    assert min(starts) < 60.0
    assert any(90.0 <= start <= 210.0 for start in starts)
    assert max(starts) > 240.0


def test_audit_rejects_reversed_and_missing_anchor(monkeypatch):
    sys.path.insert(0, str(ROOT / "tools"))
    import audit_analysis_inputs

    root = ROOT / "data" / "_test_v01_audit_anchor"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "analysis" / "jobs").mkdir(parents=True)
        (root / "analysis" / "regen").mkdir(parents=True)
        (root / "analysis" / "jobs" / "BV1.final.md").write_text(
            "- [E0] source=title | 视频1\n"
            "- [E1] source=transcript | P1 0.0–5.0s | 原句\n", encoding="utf-8")
        analysis = {
            "bvid": "BV1", "evidence_level": "transcript", "structure": [], "hook": None,
            "highlights": [{
                "claim_type": "transcript_observation", "evidence_source": "transcript",
                "verification": "verified", "evidence_id": "E1", "quote": "原句",
                "time_anchor": {"page": 1, "start_s": 2.8, "end_s": 0.2}, "type": "insight",
                "why": "倒置"}],
        }
        (root / "analysis" / "regen" / "BV1.json").write_text(
            json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        out = root / "analysis" / "audit.json"
        monkeypatch.setattr(sys, "argv", ["audit", str(root),
                                          "--analysis-dir", str(root / "analysis" / "regen"),
                                          "--out", str(out)])
        assert audit_analysis_inputs.main() == 1
        assert any(issue["type"] == "anchor_reversed"
                   for issue in json.loads(out.read_text(encoding="utf-8"))["issues"])

        # 弹幕结论缺少时间锚点：收集器会移除，审计必须报错
        (root / "analysis" / "jobs" / "BV1.final.md").write_text(
            "- [E0] source=title | 视频1\n"
            "- [E1] source=danmaku | 时间：1.0s | 弹幕原句\n", encoding="utf-8")
        danmaku = {
            "bvid": "BV1", "evidence_level": "comments", "structure": [], "hook": None,
            "highlights": [{
                "claim_type": "audience_reaction", "evidence_source": "danmaku",
                "verification": "verified", "evidence_id": "E1", "quote": "弹幕原句",
                "type": "insight", "why": "弹幕"}],
        }
        (root / "analysis" / "regen" / "BV1.json").write_text(
            json.dumps(danmaku, ensure_ascii=False), encoding="utf-8")
        assert audit_analysis_inputs.main() == 1
        assert any(issue["type"] == "missing_anchor"
                   for issue in json.loads(out.read_text(encoding="utf-8"))["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_audit_rejects_reversed_structure(monkeypatch):
    sys.path.insert(0, str(ROOT / "tools"))
    import audit_analysis_inputs

    root = ROOT / "data" / "_test_v01_audit_structure"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "analysis" / "jobs").mkdir(parents=True)
        (root / "analysis" / "regen").mkdir(parents=True)
        (root / "analysis" / "jobs" / "BV1.final.md").write_text(
            "- [E0] source=title | 视频1\n"
            "- [E1] source=transcript | P1 0.0–5.0s | 原句\n", encoding="utf-8")
        analysis = {
            "bvid": "BV1", "evidence_level": "transcript", "hook": None, "highlights": [],
            "structure": [{"page": 1, "start_s": 2.8, "end_s": 0.2,
                           "role": "hook", "summary": "倒置"}],
        }
        (root / "analysis" / "regen" / "BV1.json").write_text(
            json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        out = root / "analysis" / "audit.json"
        monkeypatch.setattr(sys, "argv", ["audit", str(root),
                                          "--analysis-dir", str(root / "analysis" / "regen"),
                                          "--out", str(out)])
        assert audit_analysis_inputs.main() == 1
        result = json.loads(out.read_text(encoding="utf-8"))
        assert any(issue["type"] == "structure_reversed" for issue in result["issues"])
        assert result["counts"]["structure_covered"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _checklist_fixture(root: Path) -> Path:
    """构造最小有效榜单 + 清单；不依赖真实 data/runs。"""

    root.mkdir(parents=True)
    videos = [{"rank": index, "bvid": f"BV{index:010d}", "title": f"视频{index}"}
              for index in range(1, 12)]
    (root / "videos.json").write_text(
        json.dumps({"videos": videos}, ensure_ascii=False), encoding="utf-8")

    def row(label: str, number: int, bvid: str, span: str = "0.0–3.4s") -> str:
        return f"| {label}{number} | 角度{number} | {bvid} | P1 | {span} | 原句 | ☐ |"

    numbers = [1, 2, 3, 5, 6, 7, 8, 9, 10]
    lines = ["# 清单", "## A 组：现状", "| 编号 | 角度 | BV | 分 P | 起止 | 原句 | 采用 |"]
    lines += [row("A", number, f"BV{number:010d}") for number in numbers]
    lines += ["## B 组：覆盖", "| 编号 | 角度 | BV | 分 P | 起止 | 原句 | 采用 |"]
    lines += [row("B", number, f"BV{number:010d}") for number in numbers]
    path = root / "list.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _run_checklist(monkeypatch, root: Path, path: Path, check_checklist) -> int:
    monkeypatch.setattr(sys, "argv", ["check", str(path), "--a-run", str(root),
                                      "--b-run", str(root)])
    return check_checklist.main()


def test_checklist_defaults_use_frozen_analysis(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import check_checklist

    frozen = Path("data/private-acceptance/ab-default")
    seen = []

    def record_group(run, spec):
        seen.append(run)
        return []

    with TemporaryDirectory(prefix="checklist-") as tmp, monkeypatch.context() as patch:
        patch.chdir(tmp)
        path = _checklist_fixture(frozen)
        patch.setattr(sys, "argv", ["check", str(path)])
        patch.setattr(check_checklist.verify_picks, "check_pick", record_group)
        assert check_checklist.main() == 0
    assert seen == [frozen] * 9 + [Path("data/_probe/ab_coverage")] * 9


def test_checklist_script_rejects_missing_rows_and_bad_span(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT / "tools"))
    import check_checklist

    root = ROOT / "data" / "_test_v01_checklist"
    shutil.rmtree(root, ignore_errors=True)
    try:
        path = _checklist_fixture(root)
        lines = path.read_text(encoding="utf-8").splitlines()
        missing = [line for line in lines if not line.startswith("| A10 |")]
        path.write_text("\n".join(missing), encoding="utf-8")
        assert _run_checklist(monkeypatch, root, path, check_checklist) == 2
        assert "应解析 9 条" in capsys.readouterr().out

        bad_span = [line.replace("0.0–3.4s", "0.0-3.4s", 1) if line.startswith("| A1 |")
                    else line for line in lines]
        path.write_text("\n".join(bad_span), encoding="utf-8")
        assert _run_checklist(monkeypatch, root, path, check_checklist) == 2
        assert "无法解析分 P 或时间范围" in capsys.readouterr().out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_checklist_script_rejects_duplicate_and_wrong_prefix(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT / "tools"))
    import check_checklist

    root = ROOT / "data" / "_test_v01_checklist_unique"
    shutil.rmtree(root, ignore_errors=True)
    try:
        path = _checklist_fixture(root)
        lines = path.read_text(encoding="utf-8").splitlines()
        a1 = next(line for line in lines if line.startswith("| A1 |"))
        b9 = next(line for line in lines if line.startswith("| B9 |"))
        a10 = next(line for line in lines if line.startswith("| A10 |"))

        def check(mutated: list[str], reason: str) -> None:
            path.write_text("\n".join(mutated), encoding="utf-8")
            assert _run_checklist(monkeypatch, root, path, check_checklist) == 2
            assert reason in capsys.readouterr().out

        check([a1 if line.startswith("| A2 |") else line for line in lines], "编号重复")
        check([a10 if line.startswith("| B10 |") else line for line in lines], "编号前缀错误")
        b9_bvid = b9.split("|")[3].strip()
        check([line.replace("BV0000000010", b9_bvid) if line.startswith("| B10 |") else line
               for line in lines], "BV 重复")
        check([line.replace("BV0000000003", "BV0000000011") if line.startswith("| A3 |") else line
               for line in lines], "编号与冻结排名不一致")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_merged_transcript_evidence_is_supported():
    from bili_radar.analyze import _stale_transcript_items, _verify_local_quote

    transcript = {"segments": [
        {"page": 1, "start": 0.0, "end": 1.0, "text": "前半句"},
        {"page": 1, "start": 1.0, "end": 2.0, "text": "后半句"},
    ]}
    item = {"source": "transcript", "page": 1, "start_s": 0.0, "end_s": 2.0,
            "sent_text": "前半句 后半句", "original_text": "前半句 后半句"}
    claim = {"quote": "前半句 后半句"}
    assert _verify_local_quote(claim, item, transcript) == (True, "")
    assert _stale_transcript_items({"E1": item}, transcript) == []


# ---------------------------------------------------------------- P1-4 停止信号
def _transcribe_pipeline(monkeypatch, *, stop_with: Exception | None = None):
    calls = {"playurl": 0}
    state = {"raised": False}

    def fake_playurl(client, bvid, cid, **kwargs):
        calls["playurl"] += 1
        if stop_with is not None and not state["raised"]:
            state["raised"] = True
            raise stop_with
        return {"dash": {"audio": [{"id": 30280, "baseUrl": "https://cdn/a.m4a",
                                    "backupUrl": [], "bandwidth": 190000}]}}

    def fake_download(client, urls, bvid, **kwargs):
        return b"x" * 4096, urls[0]

    def fake_to_wav(src, dst, **kwargs):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(b"wav")

    def fake_asr(wav, options, *, job_path, out_path):
        return {"ok": True, "device": "cuda", "compute_type": "int8_float16", "language": "zh",
                "segments": [{"start": index * 5.0, "end": index * 5.0 + 4.9,
                              "text": f"第{index}段：这里在讲 AI 工具的具体用法和踩坑经验",
                              "avg_logprob": -0.2, "no_speech_prob": 0.01} for index in range(14)]}

    monkeypatch.setattr(transcribe_module, "playurl", fake_playurl)
    monkeypatch.setattr(transcribe_module, "download_audio", fake_download)
    monkeypatch.setattr(transcribe_module, "to_wav", fake_to_wav)
    monkeypatch.setattr(transcribe_module, "transcribe_wav", fake_asr)
    monkeypatch.setenv("BILI_RADAR_ASR_PYTHON", sys.executable)
    return calls


def _stop_run(root: Path, monkeypatch, error: Exception, expected_code: int, expected_reason: str):
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 90)]
    source = _make_run(root / "src", videos)
    for video in videos:
        source.write_json(f"enrich/{video['bvid']}.json", {
            "status": "ok", "comments": [], "danmaku": {"total": 0},
            "pages": [{"page": 1, "cid": 1000 + video["rank"], "duration": video["duration_s"]}],
        })
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
    calls = _transcribe_pipeline(monkeypatch, stop_with=error)
    try:
        code = cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0"])
        assert code == expected_code
        assert calls["playurl"] == 1, "停止后不应再尝试第 2 条视频"
        run = Run(max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime))
        assert not (run.path / "transcripts" / "BV1000000002.json").exists()
        manifest = json.loads((run.path / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["stages"]["transcribe"]["stopped"] == expected_reason
        assert manifest["executions"][-1]["success"] is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_aborts_batch_on_blocked(monkeypatch):
    from bili_radar.http import BlockedStop

    _stop_run(ROOT / "data" / "_test_v01_blocked", monkeypatch, BlockedStop(), 3, "blocked")


def test_transcribe_aborts_batch_on_budget(monkeypatch):
    from bili_radar.http import BudgetExceeded

    _stop_run(ROOT / "data" / "_test_v01_budget", monkeypatch, BudgetExceeded("预算耗尽"), 2,
              "budget_exhausted")


# ---------------------------------------------------------------- P2
def test_resume_with_more_pages_backfills_p2(monkeypatch):
    root = ROOT / "data" / "_test_v01_pages"
    videos = [_video("BV1000000001", 1, 60)]
    source = _make_run(root / "src", videos)
    source.write_json("enrich/BV1000000001.json", {
        "status": "ok", "comments": [], "danmaku": {"total": 0},
        "pages": [{"page": 1, "cid": 11, "duration": 60},
                  {"page": 2, "cid": 12, "duration": 40}],
    })
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
    calls = _transcribe_pipeline(monkeypatch)
    try:
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0", "--max-pages", "1"]) == 0
        run = Run(max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime))
        first = json.loads((run.path / "transcripts" / "BV1000000001.json").read_text(encoding="utf-8"))
        assert [page["page"] for page in first["pages"]] == [1]
        chars_before = first["chars"]
        assert calls["playurl"] == 1

        monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
        assert cli_main(["transcribe", "--run-dir", str(run.path), "--min-interval", "0",
                         "--max-pages", "2"]) == 0
        merged = json.loads((run.path / "transcripts" / "BV1000000001.json").read_text(encoding="utf-8"))
        assert [page["page"] for page in merged["pages"]] == [1, 2]
        assert merged["chars"] > chars_before
        assert calls["playurl"] == 2, "只应补 P2"
        assert {segment["page"] for segment in merged["segments"]} == {1, 2}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_appendix_includes_verified_hook():
    root = ROOT / "data" / "_test_v01_hook"
    bvid = "BV1000000001"
    run = _make_run(root, [_video(bvid, 1, 60)])
    try:
        run.write_json(f"transcripts/{bvid}.json", _transcript(
            bvid, [{"page": 1, "start": 0.0, "end": 4.0, "text": "开头一句话"}], duration=4.0))
        run.write_json(f"evidence/{bvid}.json", _evidence(bvid, [
            {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
             "original_span": [0, 3], "redactions": []},
            _transcript_item("E1", 0.0, 4.0, "开头一句话"),
        ]))
        analysis = _analysis(bvid, title="视频1",
                             highlights=[_claim("E1", "开头一句话", 0.0, 4.0)],
                             hook=_hook("E1", "开头一句话", 0.0, 4.0, "开头直接点题"))
        run.write_json(f"analysis/{bvid}.json", analysis)
        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        appendix = report.split("## 5. 证据附录")[1].split("## 6.")[0]
        assert "| hook |" in appendix
        assert "开头一句话" in appendix
    finally:
        shutil.rmtree(root, ignore_errors=True)



