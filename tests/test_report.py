"""跨视频报告回归：计数、A1/A2/A3/A4、脱敏展示与输出。"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from bili_radar.report_analysis import build_stats, render_markdown, write_outputs
from bili_radar.run import Run
from bili_radar.cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]


def _video(bvid: str, rank: int) -> dict:
    return {"bvid": bvid, "rank": rank, "title": f"视频{rank}", "author": "up",
            "pubdate_iso": "2026-11-01", "duration_s": 300,
            "play": 1000 * (5 - rank), "like": 100}


def _analysis(bvid: str, *, with_comment: bool) -> dict:
    title = f"视频{bvid[-1]}"
    highlights = [{
        "claim_type": "title_claim", "evidence_source": "title", "verification": "verified",
        "evidence_id": "E0", "quote": title, "type": "insight",
        "strength": 2, "why": "标题包含该结构", "match": "exact",
    }]
    if with_comment:
        highlights.insert(0, {
            "claim_type": "audience_reaction", "evidence_source": "comment", "verification": "verified",
            "evidence_id": "E1", "quote": "合作请联系 @老王说AI 获取模板", "type": "insight",
            "strength": 3, "why": "有观众这样说", "match": "exact",
        })
    return {
        "bvid": bvid,
        "meta": {"title": title, "author": "up", "duration_s": 300,
                 "tags": ["@老王说AI", "https://example.com/tag"],
                 "partition": "软件应用 https://example.com/part"},
        "evidence_level": "comments" if with_comment else "metadata_only",
        "transcript": {"source": "none", "chars": 0, "coverage": 0},
        "hook": None,
        "structure": [],
        "highlights": highlights,
        "virality": {"status": "hypothesis", "title_formula": "否定式断言",
                     "emotion": ["curiosity"], "audience": "效率工具用户", "share_reason": "推测"},
        "scores": {"hook": None, "structure": None,
                   "evidence": 5 if with_comment else 4,
                   "emotion": 6 if with_comment else 5},
    }


def _enrich(play: int, *, comments: int, danmaku: int) -> dict:
    return {
        "stat": {"view": play, "like": 100, "coin": 170, "favorite": 4149,
                 "share": 95, "reply": 262, "danmaku": 219},
        "comments": [{"message": "评论"} for _ in range(comments)],
        "danmaku": {"total": danmaku, "peaks": [], "top_tokens": []},
        "sources": {"comments": "ok" if comments else "empty", "danmaku": "ok" if danmaku else "empty"},
    }


def make_run(root: Path) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    videos = [_video(f"BV100000000{index}", index) for index in (1, 2, 3, 4)]
    run.write_json("videos.json", {
        "query": {"keyword": "AI工具", "window_begin_iso": "2026-10-28 00:00", "window_end_iso": "2026-11-27 00:00"},
        "coverage": {"value": "partial", "stop_reason": "limit_reached",
                     "platform_truncated": True, "ordering_anomaly": False},
        "videos": videos,
    })
    for index in (1, 2, 3):
        run.write_text(f"analysis/jobs/BV100000000{index}.final.md", "job")
    run.write_json("enrich/BV1000000001.json", _enrich(4000, comments=25, danmaku=60))
    run.write_json("enrich/BV1000000002.json", _enrich(3000, comments=3, danmaku=0))
    run.write_json("evidence/BV1000000001.json", {"items": [
        {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
         "original_span": [0, 3], "redactions": []},
        {"id": "E1", "source": "comment", "sent_text": "合作请联系 @用户1 获取模板",
         "original_text": "合作请联系 @老王说AI 获取模板", "original_span": [0, 18],
         "redactions": [{"original": "@老王说AI", "sent": "@用户1"}]},
    ]})
    run.write_json("evidence/BV1000000002.json", {"items": [
        {"id": "E0", "source": "title", "sent_text": "视频2", "original_text": "视频2",
         "original_span": [0, 3], "redactions": []},
    ]})
    run.write_json("transcripts/BV1000000001.json", {"source": "none", "chars": 0, "coverage": 0})
    run.write_json("analysis/BV1000000001.json", _analysis("BV1000000001", with_comment=True))
    run.write_json("analysis/BV1000000002.json", _analysis("BV1000000002", with_comment=False))
    return run


def test_counts_and_title_a4_split():
    root = ROOT / "data" / "_test_report"
    run = make_run(root)
    try:
        stats = build_stats(run)
        counts = stats["counts"]
        assert counts["videos"] == 4
        assert counts["attempted"] == 3
        assert counts["accepted"] == 2
        assert counts["insufficient"] == 1
        assert counts["unattempted"] == 1
        assert counts["a1"] == 2
        assert counts["a2"] == 1
        assert counts["a3_valid"] == 2
        assert counts["a3_total"] == 2
        assert counts["a4"] == 1
        assert counts["title_claims_videos"] == 2
        assert stats["means"]["evidence"] == {"mean": 4.5, "n": 2}
        assert stats["means"]["hook"] == {"mean": None, "n": 0}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_outputs_are_written_and_redacted():
    root = ROOT / "data" / "_test_report_out"
    run = make_run(root)
    try:
        result = write_outputs(run)
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "已取候选中的前 4" in report
        assert "A1 元数据完整：**2/4**" in report
        assert "A2 增强信号：**1/4（未达标，目标 80% = 4/4）**" in report
        assert "A3 结构校验：**2/2**" in report
        assert "A4 非标题证据：**1/4**" in report
        assert "标题统计：**2**" in report
        assert "@用户1" in report
        assert "老王说AI" not in report

        lines = (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        assert "老王说AI" not in "\n".join(lines)
        assert "example.com" not in "\n".join(lines)
        assert "@用户1" in "\n".join(lines)
        assert '"author"' not in "\n".join(lines)
        exported = json.loads(lines[0])
        assert exported["meta"]["tags"] == ["@用户1", "[链接]"]
        assert "example.com" not in exported["meta"]["partition"]
        assert "[链接]" in exported["meta"]["partition"]

        with (run.path / "summary.csv").open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 2
        assert "author" not in rows[0]
        assert rows[0]["title_claims"] == "1"

        with (run.path / "acceptance.csv").open(encoding="utf-8-sig", newline="") as fh:
            audit = list(csv.DictReader(fh))
        assert len(audit) == 4
        first = {row["bvid"]: row for row in audit}
        assert first["BV1000000001"]["nine_complete"] == "True"
        assert first["BV1000000001"]["comments"] == "25"
        assert first["BV1000000001"]["schema_valid"] == "True"
        assert first["BV1000000003"]["nine_complete"] == "False"
        assert first["BV1000000003"]["comments_status"] == "未采集"
        assert "comment_sub_status" in first["BV1000000001"]
        assert set(result["outputs"]) == {"md", "csv", "jsonl", "acceptance"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_format_subset():
    root = ROOT / "data" / "_test_report_md"
    run = make_run(root)
    try:
        result = write_outputs(run, formats={"md"})
        assert set(result["outputs"]) == {"md"}
        assert (run.path / "report.md").exists()
        assert not (run.path / "summary.csv").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _a2_run(root: Path, total: int, pass_count: int) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    videos = [{"bvid": f"BV10000000{index:02d}", "rank": index, "title": f"视频{index}",
               "author": "up", "pubdate_iso": "2026-11-01", "duration_s": 300,
               "play": 1000, "like": 100} for index in range(1, total + 1)]
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "coverage": {"value": "partial"},
                                   "videos": videos})
    for index, video in enumerate(videos, start=1):
        if index <= pass_count:
            comments = [{"message": "有正文的评论"} for _ in range(20)]
            danmaku = 0
        else:
            comments = [{"message": "有正文的评论"} for _ in range(3)]
            danmaku = 0
        run.write_json(f"enrich/{video['bvid']}.json", {
            "stat": {"view": 1000, "like": 100, "coin": 1, "favorite": 2,
                     "share": 3, "reply": 4, "danmaku": 5},
            "comments": comments,
            "danmaku": {"total": danmaku, "peaks": [], "top_tokens": []},
            "sources": {"comments": "ok", "danmaku": "empty"},
        })
    return run


def test_a2_threshold_is_generic_for_all_runs():
    cases = [(10, 7), (10, 7), (10, 8), (20, 8)]
    for index, (total, pass_count) in enumerate(cases):
        root = ROOT / "data" / f"_test_a2_{index}"
        run = _a2_run(root, total, pass_count)
        try:
            report = render_markdown(build_stats(run))
            needed = (total * 4 + 4) // 5
            expected = "达标" if pass_count >= needed else "未达标"
            assert f"A2 增强信号：**{pass_count}/{total}（{expected}，目标 80% = {needed}/{total}）**" in report
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_empty_list_report_says_a2_undetermined():
    root = ROOT / "data" / "_test_report_empty"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": [],
                                   "coverage": {"value": "empty", "stop_reason": "natural_end"}})
    try:
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A2 增强信号：**无样本，无法判定**" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)
