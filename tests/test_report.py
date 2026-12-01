"""跨视频报告回归：计数、A1/A2/A3/A4、脱敏展示与输出。"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from bili_radar.report_analysis import (build_stats, lint_analysis_narratives,
                                        lint_report, render_markdown, write_outputs)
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


def job_text(items: list[dict]) -> str:
    lines = ["## 证据片段（引用时必须逐字取自对应片段）"]
    for item in items:
        anchor = ""
        if item.get("source") == "danmaku":
            anchor = f" | 时间：{item.get('time_s')}s"
        elif item.get("source") == "transcript":
            anchor = f" | P{item.get('page')} {item.get('start_s')}–{item.get('end_s')}s"
        lines.append(f"- [{item['id']}] source={item['source']}{anchor} | {item['sent_text']}")
    return "\n".join(lines)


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
    run.write_json("enrich/BV1000000001.json", _enrich(4000, comments=25, danmaku=60))
    run.write_json("enrich/BV1000000002.json", _enrich(3000, comments=3, danmaku=0))
    evidence_one = {"items": [
        {"id": "E0", "source": "title", "sent_text": "视频1", "original_text": "视频1",
         "original_span": [0, 3], "redactions": []},
        {"id": "E1", "source": "comment", "sent_text": "合作请联系 @用户1 获取模板",
         "original_text": "合作请联系 @老王说AI 获取模板", "original_span": [0, 18],
         "redactions": [{"original": "@老王说AI", "sent": "@用户1"}]},
    ]}
    evidence_two = {"items": [
        {"id": "E0", "source": "title", "sent_text": "视频2", "original_text": "视频2",
         "original_span": [0, 3], "redactions": []},
    ]}
    run.write_json("evidence/BV1000000001.json", evidence_one)
    run.write_json("evidence/BV1000000002.json", evidence_two)
    run.write_text("analysis/jobs/BV1000000001.final.md", job_text(evidence_one["items"]))
    run.write_text("analysis/jobs/BV1000000002.final.md", job_text(evidence_two["items"]))
    run.write_text("analysis/jobs/BV1000000003.final.md", "job")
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
        assert counts["rejected"] == 0
        assert counts["insufficient"] == 0
        assert counts["pending"] == 1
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


def _old_fetch_cli_run(root: Path, fetch_entries: list[dict], *, updated_at: str) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    executions = [
        {"stage": "discover", "started_at": "2026-11-28T15:35:00+0800",
         "ended_at": "2026-11-28T15:35:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0},
        *fetch_entries,
        {"stage": "analyze_jobs", "started_at": "2026-11-28T15:35:40+0800",
         "ended_at": "2026-11-28T15:35:42+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "old-batch"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T15:35:42+0800",
         "ended_at": "2026-11-28T15:35:43+0800", "duration_s": 1,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "old-batch"},
        {"stage": "report", "started_at": "2026-11-28T15:35:43+0800",
         "ended_at": "2026-11-28T15:35:45+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    manifest["executions"] = executions
    manifest["stages"] = {"fetch": {"status": {"ok": 1}, "updated_at": updated_at}}
    run.write_json("manifest.json", manifest)
    return run


def test_cli_old_fetch_detail_before_latest_start_is_undetermined():
    run = _old_fetch_cli_run(
        ROOT / "data" / "_test_cli_old_fetch_early",
        [
            {"stage": "fetch", "started_at": "2026-11-28T15:35:30+0800",
             "ended_at": "2026-11-28T15:35:34+0800", "duration_s": 4,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
            {"stage": "fetch", "started_at": "2026-11-28T15:35:35+0800",
             "ended_at": "2026-11-28T15:35:35+0800", "duration_s": 0,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
        ],
        updated_at="2026-11-28T15:35:34+0800",
    )
    try:
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定（采集状态明细不属于本次执行）" in report
    finally:
        shutil.rmtree(run.path, ignore_errors=True)


def test_cli_old_fetch_same_second_is_ambiguous_undetermined():
    run = _old_fetch_cli_run(
        ROOT / "data" / "_test_cli_old_fetch_same_second",
        [
            {"stage": "fetch", "started_at": "2026-11-28T15:35:30+0800",
             "ended_at": "2026-11-28T15:35:34+0800", "duration_s": 4,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
            {"stage": "fetch", "started_at": "2026-11-28T15:35:34+0800",
             "ended_at": "2026-11-28T15:35:34+0800", "duration_s": 0,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
        ],
        updated_at="2026-11-28T15:35:34+0800",
    )
    try:
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定（采集状态明细无法唯一归属最新一次执行）" in report
    finally:
        shutil.rmtree(run.path, ignore_errors=True)


def test_a6_old_fetch_format_uses_stage_status():
    def make(status: dict) -> Run:
        root = ROOT / "data" / f"_test_a6_old_fetch_{next(iter(status))}"
        shutil.rmtree(root, ignore_errors=True)
        run = Run.create(root, "AI工具", {"days": 30})
        manifest = run.read_json("manifest.json")
        manifest["executions"] = [
            {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
             "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
             "model_calls": 0, "cost_cny": 0},
            {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
             "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 5,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
            {"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:10+0800",
             "ended_at": "2026-11-28T10:00:12+0800", "duration_s": 2,
             "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "old-batch"},
            {"stage": "analyze_collect", "started_at": "2026-11-28T10:00:12+0800",
             "ended_at": "2026-11-28T10:00:13+0800", "duration_s": 1,
             "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "old-batch"},
            {"stage": "report", "started_at": "2026-11-28T10:00:13+0800",
             "ended_at": "2026-11-28T10:00:15+0800", "duration_s": 2,
             "model_calls": 0, "cost_cny": 0},
        ]
        manifest["stages"] = {"fetch": {"status": status,
                                        "updated_at": "2026-11-28T10:00:10+0800"}}
        run.write_json("manifest.json", manifest)
        return run

    failed_run = make({"failed": 1})
    ok_run = make({"ok": 1})
    try:
        assert build_stats(failed_run)["a6"]["status"] == "undetermined"
        assert build_stats(ok_run)["a6"]["status"] == "pass"
    finally:
        shutil.rmtree(failed_run.path, ignore_errors=True)
        shutil.rmtree(ok_run.path, ignore_errors=True)


def test_a6_old_fetch_missing_or_stale_detail_is_undetermined():
    def make(status: dict, *, two_fetch: bool = False) -> Run:
        root = ROOT / "data" / f"_test_a6_old_fetch_stale_{len(status)}_{two_fetch}"
        shutil.rmtree(root, ignore_errors=True)
        run = Run.create(root, "AI工具", {"days": 30})
        manifest = run.read_json("manifest.json")
        executions = [
            {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
             "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
             "model_calls": 0, "cost_cny": 0},
            {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
             "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 5,
             "model_calls": 0, "cost_cny": 0, "count": 1, "success": True},
        ]
        if two_fetch:
            executions.append({"stage": "fetch", "started_at": "2026-11-28T10:00:15+0800",
                               "ended_at": "2026-11-28T10:00:20+0800", "duration_s": 5,
                               "model_calls": 0, "cost_cny": 0, "count": 1, "success": True})
        executions.extend([
            {"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:20+0800",
             "ended_at": "2026-11-28T10:00:22+0800", "duration_s": 2,
             "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "old-batch"},
            {"stage": "analyze_collect", "started_at": "2026-11-28T10:00:22+0800",
             "ended_at": "2026-11-28T10:00:23+0800", "duration_s": 1,
             "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "old-batch"},
            {"stage": "report", "started_at": "2026-11-28T10:00:23+0800",
             "ended_at": "2026-11-28T10:00:25+0800", "duration_s": 2,
             "model_calls": 0, "cost_cny": 0},
        ])
        manifest["executions"] = executions
        manifest["stages"] = {"fetch": {"status": status,
                                        "updated_at": "2026-11-28T10:00:10+0800"}}
        run.write_json("manifest.json", manifest)
        return run

    missing = make({})
    stale = make({"ok": 1}, two_fetch=True)
    try:
        assert build_stats(missing)["a6"]["status"] == "undetermined"
        assert "缺少同次采集状态明细" in build_stats(missing)["a6"]["reason"]
        assert build_stats(stale)["a6"]["status"] == "undetermined"
        assert "不属于本次执行" in build_stats(stale)["a6"]["reason"]
    finally:
        shutil.rmtree(missing.path, ignore_errors=True)
        shutil.rmtree(stale.path, ignore_errors=True)


def test_a6_metrics_and_a7_lint():
    root = ROOT / "data" / "_test_report_a6"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:02:05+0800", "duration_s": 120,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "agent_wait", "started_at": "2026-11-28T10:02:05+0800",
         "ended_at": "2026-11-28T10:02:15+0800", "duration_s": 10,
         "model_calls": 0, "cost_cny": 0},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:02:05+0800",
         "ended_at": "2026-11-28T10:02:05+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "b"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T10:02:05+0800",
         "ended_at": "2026-11-28T10:02:05+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "b"},
        {"stage": "report", "started_at": "2026-11-28T10:02:15+0800",
         "ended_at": "2026-11-28T10:02:17+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "pass"
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] == 127.0
        assert stats["a6"]["agent_wait_s"] == 10.0
        assert stats["a6"]["pass"] is True
        report = render_markdown(stats)
        assert "A6 运行：扣除 Agent 等待 2.1 分钟（目标 ≤300 秒，通过）" in report
        assert "A7：通过（未命中分析叙述禁用表述）" in report
        assert "多数观众" in lint_report("多数观众认为剧情反转")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_missing_records_is_undetermined():
    root = ROOT / "data" / "_test_report_a6_missing"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "undetermined"
        assert stats["a6"]["pass"] is False
        assert "无法判定" in render_markdown(stats)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _a6_run(root: Path, fetch_durations: list[float]) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    executions = [{"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
                   "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
                   "model_calls": 0, "cost_cny": 0}]
    executions.append({"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:05+0800",
                       "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 0,
                       "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "b"})
    clock = 5.0
    for duration in fetch_durations:
        start = f"2026-11-28T10:{int(clock // 60):02d}:{int(clock % 60):02d}+0800"
        clock += duration
        end = f"2026-11-28T10:{int(clock // 60):02d}:{int(clock % 60):02d}+0800"
        executions.append({"stage": "fetch", "started_at": start,
                           "ended_at": end, "duration_s": duration,
                           "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1})
    executions.append({"stage": "analyze_collect", "started_at": "2026-11-28T10:20:00+0800",
                       "ended_at": "2026-11-28T10:20:00+0800", "duration_s": 0,
                       "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "b"})
    executions.append({"stage": "report", "started_at": "2026-11-28T10:20:00+0800",
                       "ended_at": "2026-11-28T10:20:02+0800", "duration_s": 2,
                       "model_calls": 0, "cost_cny": 0})
    manifest["executions"] = executions
    run.write_json("manifest.json", manifest)
    return run


def test_a6_duplicate_fetch_and_over_300_fail():
    root = ROOT / "data" / "_test_report_a6_fail"
    run = _a6_run(root, [300.0, 300.0])
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "fail"
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] > 300
        assert stats["a6"]["pass"] is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_unrecorded_gap_is_not_deducted():
    root = ROOT / "data" / "_test_report_a6_gap"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "fetch", "started_at": "2026-11-28T10:10:05+0800",
         "ended_at": "2026-11-28T10:10:10+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:10:10+0800",
         "ended_at": "2026-11-28T10:10:10+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "gap-batch"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T10:10:10+0800",
         "ended_at": "2026-11-28T10:10:10+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "gap-batch"},
        {"stage": "report", "started_at": "2026-11-28T10:10:10+0800",
         "ended_at": "2026-11-28T10:10:12+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "fail"
        assert stats["a6"]["agent_wait_s"] == 0
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] > 300
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_model_calls_and_cost_are_summed():
    root = ROOT / "data" / "_test_report_a6_cost"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 5,
         "model_calls": 1, "cost_cny": 2, "count": 1, "material_count": 1},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "cost-batch"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "cost-batch"},
        {"stage": "report", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:00:12+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "fail"
        assert stats["a6"]["cli_model_api_calls"] == 1
        assert stats["a6"]["external_api_cost_cny"] == 2
        assert "CLI 模型调用 1 次" in render_markdown(stats)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_missing_calls_basis_is_undetermined():
    root = ROOT / "data" / "_test_report_a6_nocost"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5},
        {"stage": "report", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:00:07+0800", "duration_s": 2},
    ]
    run.write_json("manifest.json", manifest)
    try:
        assert build_stats(run)["a6"]["status"] == "undetermined"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_only_discover_and_report_is_undetermined():
    root = ROOT / "data" / "_test_report_a6_boundary"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "report", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:00:07+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "undetermined"
        assert "缺少当前批次必要执行记录" in stats["a6"]["reason"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_agent_wait_same_batch_is_counted_once():
    root = ROOT / "data" / "_test_report_a6_wait_once"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:05:05+0800", "duration_s": 300,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:05:05+0800",
         "ended_at": "2026-11-28T10:05:05+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "batch-1"},
        {"stage": "agent_wait", "started_at": "2026-11-28T10:05:05+0800",
         "ended_at": "2026-11-28T10:10:55+0800", "duration_s": 350,
         "model_calls": 0, "cost_cny": 0, "batch": "batch-1"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T10:10:55+0800",
         "ended_at": "2026-11-28T10:10:55+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "batch-1"},
        {"stage": "report", "started_at": "2026-11-28T10:10:55+0800",
         "ended_at": "2026-11-28T10:10:57+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        run.record_agent_wait(350, started_at="2026-11-28T10:05:05+0800",
                              ended_at="2026-11-28T10:10:55+0800", batch="batch-1")
        executions = run.read_json("manifest.json")["executions"]
        assert sum(1 for entry in executions if entry["stage"] == "agent_wait") == 1
        stats = build_stats(run)
        assert stats["a6"]["status"] == "fail"
        assert stats["a6"]["agent_wait_s"] == 350.0
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] == 307.0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_wait_overlapping_cli_time_not_deducted():
    root = ROOT / "data" / "_test_report_a6_overlap"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "batch": "batch-overlap"},
        {"stage": "fetch", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:06:51+0800", "duration_s": 401,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "agent_wait", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:06:51+0800", "duration_s": 401,
         "model_calls": 0, "cost_cny": 0, "batch": "batch-overlap"},
        {"stage": "analyze_collect", "started_at": "2026-11-28T10:06:51+0800",
         "ended_at": "2026-11-28T10:06:51+0800", "duration_s": 0,
         "model_calls": 0, "cost_cny": 0, "accepted": 1, "batch": "batch-overlap"},
        {"stage": "report", "started_at": "2026-11-28T10:06:51+0800",
         "ended_at": "2026-11-28T10:06:53+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "fail"
        assert stats["a6"]["agent_wait_recorded_s"] == 401.0
        assert stats["a6"]["agent_wait_s"] == 0.0
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] == 413.0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_failed_collect_stage_is_undetermined():
    root = ROOT / "data" / "_test_report_a6_nocollect"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    manifest = run.read_json("manifest.json")
    manifest["executions"] = [
        {"stage": "discover", "started_at": "2026-11-28T10:00:00+0800",
         "ended_at": "2026-11-28T10:00:05+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0, "count": 1, "material_count": 1},
        {"stage": "fetch", "started_at": "2026-11-28T10:00:05+0800",
         "ended_at": "2026-11-28T10:00:10+0800", "duration_s": 5,
         "model_calls": 0, "cost_cny": 0},
        {"stage": "analyze_jobs", "started_at": "2026-11-28T10:00:10+0800",
         "ended_at": "2026-11-28T10:00:12+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
        {"stage": "report", "started_at": "2026-11-28T10:00:12+0800",
         "ended_at": "2026-11-28T10:00:14+0800", "duration_s": 2,
         "model_calls": 0, "cost_cny": 0},
    ]
    manifest["stages"] = {
        "discover": {"coverage": "partial"},
        "fetch": {"count": 10},
        "analyze_jobs": {"count": 10},
    }
    run.write_json("manifest.json", manifest)
    try:
        stats = build_stats(run)
        assert stats["a6"]["status"] == "undetermined"
        assert "缺少当前批次必要执行记录" in stats["a6"]["reason"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a6_single_run_over_300_fails():
    root = ROOT / "data" / "_test_report_a6_301"
    run = _a6_run(root, [301.0])
    try:
        assert build_stats(run)["a6"]["status"] == "fail"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _claim(kind: str, *, source: str, verified: bool = True, anchor: bool = False) -> dict:
    claim = {
        "claim_type": "title_claim" if kind == "title" else "audience_reaction",
        "evidence_source": source,
        "verification": "verified" if verified else "unverifiable",
        "evidence_id": "E0" if kind == "title" else "E1",
        "quote": "引文增长" if kind == "title" else "第 8 秒出现该反应",
        "type": "insight",
        "strength": 3,
        "why": "有观众表达了对成本的关注" if kind != "title" else "标题给出价值判断",
        "match": "exact",
    }
    if anchor:
        claim["time_anchor"] = {"page": 1, "start_s": 8.0, "end_s": 8.0}
    return claim


def _make_analysis(bvid: str, highlights: list[dict], *, formula: str = "公式A") -> dict:
    return {
        "bvid": bvid,
        "meta": {"title": f"视频{bvid[-1]}", "author": "up", "duration_s": 300},
        "evidence_level": "comments",
        "transcript": {"source": "none", "chars": 0, "coverage": 0},
        "structure": [],
        "hook": None,
        "highlights": highlights,
        "virality": {"status": "hypothesis", "title_formula": formula,
                     "emotion": ["curiosity"], "audience": "用户", "share_reason": "假设"},
        "scores": {"hook": None, "structure": None, "evidence": 3, "emotion": 3},
    }


def test_only_verified_claims_count_for_a4_and_title_formula():
    root = ROOT / "data" / "_test_report_verified"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": "BV1000000501", "rank": 1, "title": "视频1",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100}]})
    run.write_json("analysis/BV1000000501.json", _make_analysis("BV1000000501", [
        _claim("title", source="title", verified=False),
        _claim("audience", source="comment", verified=False),
    ]))
    try:
        stats = build_stats(run)
        assert stats["counts"]["a4"] == 0
        assert stats["counts"]["claims"] == 0
        assert stats["title_formulas"] == []
        assert stats["appendix"] == []
        assert len(stats["hypotheses"]) == 1
        assert stats["rows"][0]["claims"] == 0
        assert stats["means"]["evidence"]["n"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_danmaku_only_does_not_enter_title_formula():
    root = ROOT / "data" / "_test_report_danmaku"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": "BV1000000502", "rank": 1, "title": "视频2",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100}]})
    run.write_json("analysis/BV1000000502.json", _make_analysis("BV1000000502", [
        _claim("audience", source="danmaku", anchor=True),
    ]))
    try:
        stats = build_stats(run)
        assert stats["counts"]["a4"] == 1
        assert stats["counts"]["title_claims_videos"] == 0
        assert stats["title_formulas"] == []
        assert len(stats["hypotheses"]) == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a7_narrative_boundary_and_legal_quote():
    danmaku_analysis = _make_analysis("BV1000000503", [
        {**_claim("audience", source="danmaku", anchor=True),
         "why": "第 8 秒发生剧情反转"},
    ])
    issues = lint_analysis_narratives([danmaku_analysis])
    assert len(issues) == 1
    assert any("剧情反转" in hit for hit in issues[0]["hits"])

    legal_quote = _make_analysis("BV1000000504", [
        {**_claim("title", source="title"), "quote": "增长",
         "why": "标题用具体收益吸引点击"},
    ])
    assert lint_analysis_narratives([legal_quote]) == []

    anchored_reaction = _make_analysis("BV1000000507", [
        {**_claim("audience", source="danmaku", anchor=True),
         "why": "第 8.5 秒出现了这条反应"},
    ])
    anchored_reaction["highlights"][0]["time_anchor"] = {"page": 1, "start_s": 8.5, "end_s": 8.5}
    assert lint_analysis_narratives([anchored_reaction]) == []

    wrong_second = _make_analysis("BV1000000509", [
        {**_claim("audience", source="danmaku", anchor=True),
         "why": "第 80.8 秒出现了这条反应"},
    ])
    assert any("时间秒数与锚点不一致" in hit
               for issue in lint_analysis_narratives([wrong_second]) for hit in issue["hits"])


def test_a7_checks_title_formula_and_emotion():
    root = ROOT / "data" / "_test_report_a7_fields"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": "BV1000000505", "rank": 1, "title": "视频5",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100}]})
    analysis = _make_analysis("BV1000000505", [_claim("title", source="title")])
    analysis["virality"]["title_formula"] = "第 8 秒发生剧情反转"
    analysis["virality"]["emotion"] = ["多数观众认为剧情反转"]
    run.write_json("analysis/BV1000000505.json", analysis)
    try:
        stats = build_stats(run)
        fields = {issue["field"] for issue in stats["a7"]["issues"]}
        assert "virality.title_formula" in fields
        assert "virality.emotion" in fields
        assert "A7：命中" in render_markdown(stats)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_title_formula_requires_matching_title_evidence():
    root = ROOT / "data" / "_test_report_formula_support"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": "BV1000000508", "rank": 1, "title": "春天来了",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100}]})
    analysis = _make_analysis("BV1000000508", [
        {**_claim("title", source="title"), "quote": "春天来了"},
    ], formula="以问号结尾的问句")
    run.write_json("analysis/BV1000000508.json", analysis)
    try:
        stats = build_stats(run)
        assert stats["title_formulas"] == []
        assert any("标题并非问句" in hit
                   for issue in stats["a7"]["issues"] for hit in issue["hits"])
        assert "A7：命中" in render_markdown(stats)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_recollect_supports_title_and_decimal_anchor():
    root = ROOT / "data" / "_test_cli_title_decimal"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    bvid = "BV1000000601"
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": bvid, "rank": 1, "title": "春天来了",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100}]})
    evidence_items = [
        {"id": "E0", "source": "title", "sent_text": "春天来了", "original_text": "春天来了",
         "original_span": [0, 5], "redactions": []},
        {"id": "E1", "source": "danmaku", "sent_text": "第 8.5 秒出现了这条反应",
         "original_text": "第 8.5 秒出现了这条反应", "original_span": [0, 16],
         "redactions": [], "time_s": 8.5, "page": 1},
    ]
    run.write_json(f"evidence/{bvid}.json", {"bvid": bvid, "items": evidence_items})
    run.write_json(f"transcripts/{bvid}.json", {"source": "none", "chars": 0, "coverage": 0})
    analysis = _make_analysis(bvid, [
        {**_claim("title", source="title"), "quote": "春天来了"},
        {**_claim("audience", source="danmaku", anchor=True),
         "quote": "第 8.5 秒出现了这条反应",
         "why": "第 8.5 秒出现了这条反应"},
    ], formula="零成本")
    analysis["highlights"][1]["time_anchor"] = {"page": 1, "start_s": 8.5, "end_s": 8.5}
    run.write_text(f"analysis/jobs/{bvid}.final.md", job_text(evidence_items))
    run.write_json(f"analysis/out/{bvid}.json", analysis)
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "零成本" not in report
        assert "A7：命中" in report

        analysis["virality"]["title_formula"] = "陈述式标题"
        run.write_json(f"analysis/out/{bvid}.json", analysis)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A7：通过" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_redaction_in_report_and_jsonl():
    root = ROOT / "data" / "_test_report_redact"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    run.write_json("videos.json", {"query": {"keyword": "AI工具"},
                                   "videos": [{"bvid": "BV1000000506", "rank": 1, "title": "视频6",
                                               "author": "up", "duration_s": 300, "play": 1000, "like": 100,
                                               "partition": "@老王说AI https://example.com/partition"}]})
    analysis = _make_analysis("BV1000000506", [_claim("title", source="title")])
    analysis["meta"]["partition"] = "@老王说AI https://example.com/partition"
    analysis["virality"]["title_formula"] = "@老王说AI 的方法"
    analysis["virality"]["audience"] = "@老王说AI 的粉丝"
    analysis["virality"]["share_reason"] = "见 https://example.com/x"
    analysis["virality"]["cover_text"] = "@老王说AI 封面"
    analysis["virality"]["emotion"] = ["@老王说AI 的情绪"]
    run.write_json("analysis/BV1000000506.json", analysis)
    try:
        write_outputs(run)
        report = (run.path / "report.md").read_text(encoding="utf-8")
        jsonl = (run.path / "analysis.jsonl").read_text(encoding="utf-8")
        for text in (report, jsonl):
            assert "老王说AI" not in text
            assert "example.com" not in text
            assert "@用户1" in text
            assert "[链接]" in text
        partition_line = next(line for line in report.splitlines() if "题材/分区频次" in line)
        assert "老王说AI" not in partition_line
        assert "example.com" not in partition_line
        assert "@用户1" in partition_line
        assert "[链接]" in partition_line
        exported = json.loads(jsonl.splitlines()[0])
        assert exported["meta"]["partition"] == "@用户1 [链接]"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _fixture_e_run(root: Path) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    videos = [{"bvid": f"BV10000004{index:02d}", "rank": index, "title": f"视频{index}",
               "author": "up", "duration_s": 300, "play": 1000, "like": 100,
               "partition": "软件应用" if index == 1 else "日常"}
              for index in range(1, 11)]
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "coverage": {"value": "partial"},
                                   "videos": videos})
    for video in videos:
        run.write_text(f"analysis/jobs/{video['bvid']}.final.md", "job")
    run.write_json("enrich/BV1000000401.json", {
        "comments": [{"message": "AI工具很好用"} for _ in range(3)],
        "danmaku": {"total": 80, "peaks": [
            {"start_s": 0, "count": 60, "samples": []},
            {"start_s": 390, "count": 20, "samples": []},
        ], "top_tokens": []},
    })
    for index in range(1, 9):
        bvid = f"BV10000004{index:02d}"
        if index <= 7:
            highlights = [_claim("title", source="title"), _claim("audience", source="comment")]
        else:
            highlights = [_claim("title", source="title")]
        if index == 1:
            anchor_claim = _claim("audience", source="danmaku", anchor=True)
            anchor_claim["evidence_id"] = "E2"
            highlights.append(anchor_claim)
        analysis = _make_analysis(bvid, highlights)
        if index == 1:
            analysis["provenance"] = {"failed_claims": 1}
        run.write_json(f"analysis/{bvid}.json", analysis)
    for index in (9, 10):
        bvid = f"BV10000004{index:02d}"
        run.write_json(f"insufficient/{bvid}.json", {
            "bvid": bvid, "status": "insufficient_material", "layer": "L2",
            "failed_claims": 1,
            "issues": [{"path": "$.highlights[0]", "message": "引文未命中"},
                       {"path": "$.highlights", "message": "没有通过证据校验的结论"}],
        })
    return run


def test_fixture_e_statuses_and_report_order():
    root = ROOT / "data" / "_test_fixture_e"
    run = _fixture_e_run(root)
    try:
        stats = build_stats(run)
        counts = stats["counts"]
        assert counts["accepted"] == 8
        assert counts["a4"] == 7
        assert counts["title_claims_videos"] == 8
        assert counts["insufficient"] == 2
        assert counts["pending"] == 0
        assert counts["failed_claims"] == 3
        assert [row["rank"] for row in stats["rows"]] == list(range(1, 9))
        assert stats["partitions"]
        assert stats["comment_topics"]
        assert stats["danmaku_buckets"]

        result = write_outputs(run)
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A4 非标题证据：**7/10**" in report
        assert "标题统计：**8**" in report
        assert "素材不足 2" in report
        assert "单条引文失败 3" in report
        jsonl = [json.loads(line) for line in (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [item["bvid"] for item in jsonl] == [f"BV10000004{index:02d}" for index in range(1, 9)]
        assert "| E-ID |" in report
        assert "P1 8.0–8.0s" in report
        assert "题材/分区频次" in report
        assert "热评主题" in report
        assert "弹幕时间分布" in report
        assert "390–420s 20" in report
        with (run.path / "summary.csv").open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert [int(row["rank"]) for row in rows] == list(range(1, 9))
        assert result["outputs"]["acceptance"]
    finally:
        shutil.rmtree(root, ignore_errors=True)
