"""排行榜发现（ranking/v2）的离线回归。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bili_radar.cli import main as cli_main
from bili_radar.discover import (RankingOptions, RankingResponseError, discover_ranking)
from bili_radar.analyze import _record_reanalysis
from bili_radar.evidence import build_evidence
from bili_radar.http import ApiError, BlockedStop, BudgetExceeded
from bili_radar.limits import DailyBudgetExceeded
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]


def _item(bvid: str, *, duration: int = 60, play: int = 100, tname: str = "计算机技术") -> dict:
    return {
        "bvid": bvid,
        "aid": 1,
        "cid": 2,
        "title": f"标题-{bvid}",
        "duration": duration,
        "pubdate": 1764000000,
        "tname": tname,
        "owner": {"name": "UP", "mid": 1},
        "pic": "//i0.hdslb.com/x.jpg",
        "stat": {"view": play, "like": max(1, play // 20), "coin": 1, "favorite": 2,
                 "share": 3, "reply": 4, "danmaku": 5},
    }


class FakeClient:
    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error
        self.stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 0,
                      "errors": 0, "bytes": 0}
        self.limits = SimpleNamespace(snapshot=lambda: {
            "date": "2026-12-04", "used": 1, "daily_limit": 300, "remaining": 299,
            "stopped": False, "stop_reason": None, "stopped_at": None})

    def get_json(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return self.payload

    def close(self) -> None:
        pass


def _payload(items: list[dict]) -> dict:
    return {"code": 0, "message": "OK", "data": {"list": items, "note": "测试榜单"}}


def test_ranking_order_counts_and_identity():
    items = [_item("BVA", play=100), _item("BVB", duration=10),
             _item("BVA", play=200), _item("BVC", play=500)]
    result = discover_ranking(FakeClient(_payload(items)), RankingOptions(rid=0, limit=2))
    coverage = result["coverage"]
    assert [video["bvid"] for video in result["videos"]] == ["BVA", "BVC"]
    assert [video["rank"] for video in result["videos"]] == [1, 4]
    assert coverage["returned"] == 4
    assert coverage["candidate_count"] == 2
    assert coverage["selected_count"] == 2
    assert coverage["rejected"] == {"duration_min": 1}
    assert coverage["duplicates"] == 1
    assert coverage["returned"] == (coverage["candidate_count"]
                                    + sum(coverage["rejected"].values())
                                    + coverage["duplicates"])
    assert coverage["selected_count"] == min(coverage["candidate_count"], 2)
    assert result["ranking"]["sort"] == "platform_rank"


def test_ranking_empty_is_not_failure():
    result = discover_ranking(FakeClient(_payload([])), RankingOptions(rid=0, limit=10))
    assert result["coverage"]["value"] == "empty"
    assert result["coverage"]["selected_count"] == 0
    assert result["videos"] == []


@pytest.mark.parametrize("bad", [
    {"code": 0, "data": {}},
    {"code": 0, "data": {"list": None}},
    {"code": 0, "data": {"list": "oops"}},
])
def test_ranking_invalid_structure(bad):
    with pytest.raises(RankingResponseError):
        discover_ranking(FakeClient(bad), RankingOptions(rid=0, limit=10))


def _run_cli(monkeypatch, root: Path, client: FakeClient, *args: str) -> int:
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: client)
    return cli_main(["discover", "--runs-dir", str(root / "runs"), "--state-dir",
                     str(root / "state"), "--min-interval", "0", *args])


def test_cli_hot_writes_snapshot_and_contract(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(_payload([_item("BVA"), _item("BVB", duration=10)]))
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "1") == 0
        runs = list((root / "runs").iterdir())
        assert len(runs) == 1
        payload = json.loads((runs[0] / "videos.json").read_text(encoding="utf-8"))
        assert payload["query"]["source"] == "ranking"
        assert payload["query"]["rid"] == 0
        assert payload["coverage"]["returned"] == 2
        assert payload["coverage"]["candidate_count"] == 1
        assert payload["coverage"]["selected_count"] == 1
        snapshots = list((runs[0] / "discovery").glob("ranking-*.json"))
        assert len(snapshots) == 1
        snapshot = json.loads(snapshots[0].read_text(encoding="utf-8"))
        assert snapshot["rid"] == 0
        assert snapshot["items"][0]["bvid"] == "BVA"
        assert snapshot["snapshot_id"] == payload["query"]["snapshot_id"]
        assert snapshot["returned"] == 2
        assert snapshot["filter_rules"] == "ranking-v1"
        stage = json.loads((runs[0] / "manifest.json").read_text(encoding="utf-8"))["stages"]["discover"]
        assert stage["snapshot_id"] == payload["query"]["snapshot_id"]
        assert stage["filter_rules"] == "ranking-v1"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_hot_rejects_keyword_flags_and_bad_limit(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_args"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(_payload([]))
        assert _run_cli(monkeypatch, root, client, "--hot", "--keyword", "AI") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--days", "30") == 2
        assert _run_cli(monkeypatch, root, client, "--partition", "4") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "11") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "0") == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_hot_blocked_and_budget_exit_codes(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_stop"
    shutil.rmtree(root, ignore_errors=True)
    try:
        assert _run_cli(monkeypatch, root, FakeClient(error=BlockedStop()), "--hot") == 3
        run = list((root / "runs").iterdir())[0]
        assert (run / "discovery" / "stopped.json").exists()
        assert not (run / "videos.json").exists()

        shutil.rmtree(root, ignore_errors=True)
        daily = DailyBudgetExceeded("daily_budget", "预算用尽")
        assert _run_cli(monkeypatch, root, FakeClient(error=daily), "--hot") == 3

        shutil.rmtree(root, ignore_errors=True)
        assert _run_cli(monkeypatch, root, FakeClient(error=BudgetExceeded("上限")), "--hot") == 2

        shutil.rmtree(root, ignore_errors=True)
        assert _run_cli(monkeypatch, root, FakeClient(error=ApiError(-500)), "--hot") == 2
        run = list((root / "runs").iterdir())[0]
        assert (run / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_ranking_all_filtered_is_zero_candidates():
    result = discover_ranking(FakeClient(_payload([_item("BVB", duration=10)])),
                              RankingOptions(rid=0, limit=10))
    coverage = result["coverage"]
    assert coverage["returned"] == 1
    assert coverage["candidate_count"] == 0
    assert coverage["selected_count"] == 0
    assert coverage["rejected"] == {"duration_min": 1}
    assert coverage["value"] == "complete"


def test_wrong_material_level_is_rejected():
    from bili_radar.analyze import validate_analysis

    data = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
    data["bvid"] = "BV1000000001"
    evidence = {"bvid": "BV1000000001", "items": [
        {"id": "E0", "source": "title", "sent_text": data["meta"]["title"],
         "original_text": data["meta"]["title"], "redactions": []},
        {"id": "E1", "source": "danmaku", "sent_text": "弹幕", "original_text": "弹幕",
         "redactions": [], "time_s": 1.0, "page": 1},
    ], "stats": {}}
    video = {"bvid": "BV1000000001", "title": data["meta"]["title"], "duration_s": 300}
    normalized, issues = validate_analysis(data, video, evidence, {})
    assert normalized is None
    assert issues[0]["path"] == "$.evidence_level"


def test_expected_evidence_levels_by_material():
    from bili_radar.analyze import _expected_levels

    assert _expected_levels({}, {"items": [{"source": "title"}]}) == {"metadata_only"}
    assert _expected_levels({}, {"items": [{"source": "title"}, {"source": "danmaku"}]}) == {"comments"}
    transcript = {"source": "asr", "status": "ok", "chars": 1,
                  "pages": [{"page": 1, "source": "asr", "duration_s": 1.0}],
                  "segments": [{"page": 1, "start": 0.0, "end": 1.0, "text": "字" * 200}]}
    assert _expected_levels(transcript, {"items": []}) == {"transcript"}


def test_report_empty_sample_a4_a8_undetermined():
    root = ROOT / "data" / "_test_ranking_report_empty"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "排行榜", {})
        run.write_json("videos.json", {
            "query": {"source": "ranking", "rid": 0, "snapshot_at": "2026-12-04T19:00:00+0800"},
            "coverage": {"mode": "ranking", "value": "empty", "returned": 0,
                         "candidate_count": 0, "selected_count": 0, "stop_reason": "empty"},
            "videos": [],
        })
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A4 非标题证据：**无样本，无法判定**" in report
        assert "A8 文稿覆盖：**无样本，无法判定**" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_hot_empty_exit_zero(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_empty"
    shutil.rmtree(root, ignore_errors=True)
    try:
        assert _run_cli(monkeypatch, root, FakeClient(_payload([])), "--hot") == 0
        run = list((root / "runs").iterdir())[0]
        payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        assert payload["coverage"]["value"] == "empty"
        assert payload["coverage"]["selected_count"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_ranking_header_and_denominators():
    root = ROOT / "data" / "_test_ranking_report"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "排行榜", {})
        videos = [{"bvid": f"BV{index:010d}", "title": f"视频{index}", "rank": index,
                   "duration_s": 100, "play": 100, "partition": "测试"}
                  for index in range(1, 8)]
        run.write_json("videos.json", {
            "query": {"source": "ranking", "rid": 0, "partition_name": None,
                      "snapshot_at": "2026-12-04T19:00:00+0800"},
            "coverage": {"mode": "ranking", "value": "complete", "returned": 100,
                         "candidate_count": 94, "selected_count": 7,
                         "stop_reason": "limit_reached"},
            "videos": videos,
        })
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "排行榜快照" in report
        assert "返回 100 条" in report and "入选 7 条" in report
        assert "关键词：**" not in report
        assert "视频 7 条" in report and "任务书 0 份" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_keywordless_evidence_uses_title_and_danmaku_only():
    root = ROOT / "data" / "_test_ranking_evidence"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "排行榜", {})
        video = {"bvid": "BVA", "title": "标题内容", "description": "简介里的关键词",
                 "partition": "计算机技术"}
        run.write_json("videos.json", {"query": {"source": "ranking", "keyword": ""},
                                       "videos": [video]})
        run.write_json("enrich/BVA.json", {
            "comments": [{"message": "评论里的关键词", "like": 1}],
            "danmaku": {"peaks": [{"start_s": 0, "end_s": 30,
                                   "samples": [{"t": 1.0, "text": "弹幕样本"}]}]},
        })
        evidence = build_evidence(run, video, keyword="")
        sources = [item["source"] for item in evidence["items"]]
        assert sources[0] == "title"
        assert "danmaku" in sources
        assert "comment" not in sources and "description" not in sources
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reanalysis_archives_old_batch():
    root = ROOT / "data" / "_test_ranking_history"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "测试", {})
        old = {"bvid": "BVA", "provenance": {"batch": "old-batch"}, "title": "旧"}
        old_bytes = json.dumps(old, ensure_ascii=False, indent=2).encode("utf-8")
        run.write_bytes("analysis/BVA.json", old_bytes)
        assert _record_reanalysis(run, "BVA", old_bytes, old, "new-batch",
                                  "collect-1") == "old-batch"
        archived = next((run.path / "analysis" / "history" / "old-batch").glob("BVA-*.json"))
        assert archived.read_bytes() == old_bytes
        assert archived.name.endswith(hashlib.sha256(old_bytes).hexdigest()[:12] + ".json")
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        assert history["BVA"][0]["reanalyzed_from"] == "old-batch"
        assert history["BVA"][0]["batch"] == "new-batch"
        assert history["BVA"][0]["collect_version"] == "collect-1"
        # 再次写入新分析后旧归档不变
        run.write_json("analysis/BVA.json", {"bvid": "BVA", "provenance": {"batch": "new-batch"}})
        assert archived.read_bytes() == old_bytes
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _mini_collect(root: Path, batch: str, quote: str = "测试标题") -> Run:
    run = Run.create(root / "runs", "测试", {})
    title = "测试标题"
    run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
        {"bvid": "BV1000000001", "title": title, "author": "up", "duration_s": 100}]})
    run.write_json("evidence/BV1000000001.json", {
        "bvid": "BV1000000001", "items": [{"id": "E0", "source": "title", "sent_text": title,
                                  "original_text": title, "original_span": [0, len(title)],
                                  "redactions": []}], "stats": {}})
    run.write_text("analysis/jobs/BV1000000001.final.md",
                   "## 输出契约\n\n- [E0] source=title | " + title + "\n")
    vector = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
    vector["bvid"] = "BV1000000001"
    vector["meta"]["title"] = title
    vector["highlights"][0]["quote"] = quote
    run.write_json("analysis/out/BV1000000001.json", vector)
    run.record_execution("analyze_jobs", 0.1, success=True, batch=batch)
    return run


def test_collect_archives_old_analysis_on_success_and_failure():
    root = ROOT / "data" / "_test_ranking_reanalysis"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = _mini_collect(root, "batch-1")
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        first = json.loads((run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8"))
        first_version = first["provenance"]["collect_version"]
        old_bytes = (run.path / "analysis" / "BV1000000001.json").read_bytes()

        # 通过 → 通过：归档旧文件，新分析关联上一次收集版本
        run.write_json("analysis/out/BV1000000001.json", first)
        run.record_execution("analyze_jobs", 0.1, success=True, batch="batch-2")
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        entry = history["BV1000000001"][-1]
        assert entry["reanalyzed_from"] == first_version
        assert entry["outcome"] == "accepted"
        archived = next((run.path / "analysis" / "history").rglob("BV1000000001-*.json"))
        assert hashlib.sha256(archived.read_bytes()).hexdigest() == entry["old_sha256"]
        assert archived.read_bytes() == old_bytes
        new = json.loads((run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8"))
        assert new["provenance"]["reanalyzed_from"] == first_version

        # 通过 → 拒绝：旧归档仍在，当前报告不应再有通过的旧分析
        bad = json.loads((run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8"))
        bad["highlights"][0]["quote"] = "完全错误的引文"
        run.write_json("analysis/out/BV1000000001.json", bad)
        run.record_execution("analyze_jobs", 0.1, success=True, batch="batch-3")
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert not (run.path / "analysis" / "BV1000000001.json").exists()
        assert (run.path / "insufficient" / "BV1000000001.json").exists()
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        assert history["BV1000000001"][-1]["outcome"] == "insufficient"
        assert archived.read_bytes() == old_bytes
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,jsonl"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "通过 0 份" in report and "素材不足 1" in report
        assert (run.path / "analysis.jsonl").read_text(encoding="utf-8").strip() == ""
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_same_batch_three_collects_keep_distinct_versions():
    root = ROOT / "data" / "_test_ranking_history_same_batch"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = _mini_collect(root, "batch-1")
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        first_version = json.loads(
            (run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8")
        )["provenance"]["collect_version"]
        versions = [first_version]
        for index in range(1, 3):
            current = json.loads(
                (run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8"))
            current["highlights"][0]["why"] = f"第 {index} 次修改"
            # 使用紧凑 JSON，验证归档保留原始字节而不是重新序列化
            (run.path / "analysis" / "BV1000000001.json").write_bytes(
                json.dumps(current, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            run.write_json("analysis/out/BV1000000001.json", current)
            assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
            versions.append(json.loads(
                (run.path / "analysis" / "BV1000000001.json").read_text(encoding="utf-8")
            )["provenance"]["collect_version"])
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        entries = history["BV1000000001"]
        assert len(entries) == 2
        assert len({entry["collect_version"] for entry in entries}) == 2
        assert entries[0]["reanalyzed_from"] == versions[0]
        assert entries[1]["reanalyzed_from"] == versions[1]
        for entry in entries:
            archive = run.path / entry["archived"]
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == entry["old_sha256"]
        assert len(list((run.path / "analysis" / "history").rglob("BV1000000001-*.json"))) == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_source_run_rejects_stopped_source(monkeypatch):
    root = ROOT / "data" / "_test_ranking_stopped_source"
    shutil.rmtree(root, ignore_errors=True)
    try:
        source = Run.create(root / "runs", "停", {})
        source.write_json("videos.json", {"videos": []})
        source.write_json("discovery/stopped.json", {"reason": "blocked"})
        monkeypatch.setattr("bili_radar.cli._make_client",
                            lambda args, log: (_ for _ in ()).throw(AssertionError("不应初始化客户端")))
        runs_before = len(list((root / "runs").iterdir()))
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--min-interval", "0"]) == 2
        assert len(list((root / "runs").iterdir())) == runs_before
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_ranking_budget_writes_stopped_marker(monkeypatch):
    root = ROOT / "data" / "_test_ranking_budget"
    shutil.rmtree(root, ignore_errors=True)
    try:
        assert _run_cli(monkeypatch, root, FakeClient(error=BudgetExceeded("上限")), "--hot") == 2
        run = list((root / "runs").iterdir())[0]
        assert (run / "discovery" / "stopped.json").exists()
        assert not (run / "videos.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_snapshot_id_changes_with_stats_same_second(monkeypatch):
    fixed = "2026-12-04T19:00:00+0800"
    monkeypatch.setattr("bili_radar.discover.time.strftime", lambda *args: fixed)
    first = discover_ranking(FakeClient(_payload([_item("BVA", play=100)])),
                             RankingOptions(rid=0, limit=10))
    second = discover_ranking(FakeClient(_payload([_item("BVA", play=200)])),
                              RankingOptions(rid=0, limit=10))
    assert first["ranking"]["ranking_hash"] == second["ranking"]["ranking_hash"]
    assert first["query"]["snapshot_id"] != second["query"]["snapshot_id"]


def test_ranking_rejects_invalid_titles_durations_stats():
    result = discover_ranking(FakeClient(_payload([
        _item("BVB", duration=0), _item("BVC", duration=0),
        {"bvid": "BVD", "title": "", "duration": 60, "stat": {"view": 1}},
        {"bvid": "BVE", "title": "标题", "duration": 60, "stat": {"view": "--"}},
    ])), RankingOptions(rid=0, limit=10))
    coverage = result["coverage"]
    assert coverage["candidate_count"] == 0
    assert coverage["rejected"] == {"duration_missing": 2, "title_missing": 1,
                                    "invalid_stat": 1}
    assert coverage["returned"] == (coverage["candidate_count"]
                                    + sum(coverage["rejected"].values())
                                    + coverage["duplicates"])


def test_known_up_name_is_redacted_from_job_and_exports():
    root = ROOT / "data" / "_test_ranking_redaction"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "测试", {})
        name = "测试昵称甲乙丙"
        title = f"【{name}】视频样本 D3A64"
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": "BV1000000001", "title": title, "author": name, "duration_s": 300,
             "play": 100, "like": 10, "partition": "测试"}]})
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / "BV1000000001.final.md").read_text(encoding="utf-8")
        evidence = json.loads((run.path / "evidence" / "BV1000000001.json").read_text(encoding="utf-8"))
        title_item = next(item for item in evidence["items"] if item["source"] == "title")
        assert name not in job
        assert name not in title_item["sent_text"]
        assert any(redaction["original"] == name for redaction in title_item["redactions"])

        vector = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
        vector["bvid"] = "BV1000000001"
        vector["meta"]["title"] = title
        vector["highlights"][0]["quote"] = title_item["sent_text"]
        run.write_json("analysis/out/BV1000000001.json", vector)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md,csv,jsonl"]) == 0
        for relative in ("report.md", "summary.csv", "analysis.jsonl", "events.jsonl"):
            text = (run.path / relative).read_text(encoding="utf-8")
            assert name not in text, relative
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_ranking_handles_non_finite_and_bad_timestamps():
    bad = [
        {"bvid": "BV1000000003", "title": "毫秒", "duration": 60,
         "pubdate": 1764000000000, "stat": {"view": 1}},
        {"bvid": "BV1000000004", "title": "无穷", "duration": "Infinity", "stat": {"view": 1}},
        {"bvid": "BV1000000005", "title": "无穷播放", "duration": 60,
         "stat": {"view": "Infinity"}},
        {"bvid": "BV1000000006", "title": "空统计", "duration": 60, "stat": {}},
    ]
    result = discover_ranking(FakeClient(_payload(bad)), RankingOptions(rid=0, limit=10))
    coverage = result["coverage"]
    assert coverage["candidate_count"] == 0
    assert coverage["rejected"] == {"invalid_pubdate": 1, "duration_missing": 1,
                                    "invalid_stat": 1, "stat_missing": 1}
    assert coverage["returned"] == (coverage["candidate_count"]
                                    + sum(coverage["rejected"].values())
                                    + coverage["duplicates"])


def test_short_name_rule_is_explicit():
    from bili_radar.evidence import (redact_text, register_known_names, reset_known_names,
                                     short_name_warnings)

    reset_known_names()
    register_known_names(["王"])
    sent, _ = redact_text("王 的视频 @王")
    assert "@王" not in sent
    # 单字裸名与普通汉字无法可靠区分：不全文替换，但保留明确警告
    assert "王 的视频" in sent
    assert short_name_warnings()


def test_ranking_rejects_null_or_empty_view_and_infinite_duration():
    bad = [
        {"bvid": "BV1000000007", "title": "空播放", "duration": 60, "stat": {"view": None}},
        {"bvid": "BV1000000008", "title": "空字符串", "duration": 60, "stat": {"view": ""}},
        {"bvid": "BV1000000009", "title": "无穷时长", "duration": float("inf"),
         "stat": {"view": 1}},
    ]
    result = discover_ranking(FakeClient(_payload(bad)), RankingOptions(rid=0, limit=10))
    assert result["coverage"]["candidate_count"] == 0
    assert result["coverage"]["rejected"] == {"invalid_stat": 2, "duration_missing": 1}


def test_redaction_tokens_stable_across_hash_seeds():
    code = (
        "from bili_radar.evidence import reset_known_names, register_known_names, redact_text;"
        "reset_known_names(); register_known_names(['阿甲','阿乙','阿丙']);"
        "print(redact_text('阿甲 阿乙 阿丙')[0])"
    )
    outputs = []
    for seed in ("4", "8", "12"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONIOENCODING="utf-8")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                                text=True, encoding="utf-8", env=env)
        assert result.returncode == 0, result.stderr
        outputs.append(result.stdout.strip())
    assert len(set(outputs)) == 1


def test_taskbook_parser_keeps_pipe_in_title():
    from bili_radar.analyze import job_sent_items

    sent = job_sent_items("- [E0] source=title | 视频样本 C8430\n")
    assert sent["E0"]["text"] == "视频样本 C8430"


def test_transcript_reason_is_specific():
    from bili_radar.asr import transcript_reason

    assert transcript_reason({}) == "not_collected"
    assert transcript_reason({"source": "asr", "status": "ok",
                              "segments": [{"page": 1, "start": 0, "end": 1,
                                            "text": "字" * 179}],
                              "pages": [{"page": 1, "source": "asr", "duration_s": 60}]}) == "below_a8_chars"
    assert transcript_reason({"source": "none", "status": "metadata_only",
                              "reason": "download_failed"}) == "download_failed"
    assert transcript_reason({"source": "none", "status": "metadata_only",
                              "reason": "too_few_chars", "raw_chars": 0}) == "no_text"
    assert transcript_reason({"source": "none", "status": "metadata_only",
                              "reason": "too_few_chars", "raw_chars": 50}) == "too_few_chars"
    assert transcript_reason({"source": "none", "status": "metadata_only",
                              "reason": "too_few_chars"}) == "too_few_chars"
    assert transcript_reason({"source": "none", "status": "metadata_only",
                              "reason": "too_few_chars", "raw_chars": None}) == "too_few_chars"


def test_known_mapping_restores_short_names_and_incomplete_authors():
    from bili_radar.evidence import (apply_known_mapping, known_mapping, redact_text,
                                     restore_known_names)

    apply_known_mapping({"names": {"叶小明": "[UP1]"},
                         "short_names": {"王": "[UP短1]"}})
    sent, _ = redact_text("作者：王｜教程，叶小明 出镜")
    assert "作者：[UP短1]" in sent
    assert "[UP1]" in sent

    root = ROOT / "data" / "_test_ranking_mapping_merge"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "映射", {})
        run.write_json("videos.json", {"videos": [
            {"bvid": "BV1000000001", "author": "王"},
            {"bvid": "BV1000000002", "author": "叶小明"},
        ]})
        run.write_json("evidence/redaction_map.json",
                       {"names": {"叶小明": "[UP1]"}, "short_names": {}})
        restore_known_names(run)
        mapping = known_mapping()
        assert mapping["names"]["叶小明"] == "[UP1]"
        assert mapping["short_names"]["王"] == "[UP短1]"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_audit_rejects_forged_formal_quote():
    root = ROOT / "data" / "_test_audit_forged"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "analysis" / "jobs").mkdir(parents=True)
        (root / "evidence").mkdir(parents=True)
        job = "- [E0] source=title | 标题\n"
        (root / "analysis" / "jobs" / "BV1000000001.final.md").write_text(
            job, encoding="utf-8")
        (root / "evidence" / "BV1000000001.json").write_text(json.dumps({
            "items": [{"id": "E0", "source": "title", "sent_text": "标题",
                       "original_text": "标题", "redactions": []}]}, ensure_ascii=False),
            encoding="utf-8")
        (root / "analysis" / "BV1000000001.json").write_text(json.dumps({
            "bvid": "BV1000000001",
            "highlights": [{"claim_type": "title_claim", "evidence_source": "title",
                            "evidence_id": "E0", "quote": "伪造引文"}],
            "hook": None,
            "provenance": {"display_quotes": {"highlights[0]": {
                "quote": "标题", "display_quote": "标题", "sent_span": [0, 2]}}},
        }, ensure_ascii=False), encoding="utf-8")
        out = root / "audit.json"
        result = subprocess.run([sys.executable, "tools/audit_analysis_inputs.py",
                                 str(root), "--out", str(out)], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 1
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert any(issue["type"] in ("quote_record_mismatch", "quote_mapping_mismatch")
                   for issue in payload["issues"])
        assert payload["counts"]["quotes_mapping_ok"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_audit_rejects_missing_mapping_and_evidence():
    root = ROOT / "data" / "_test_audit_missing"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "analysis" / "jobs").mkdir(parents=True)
        (root / "evidence").mkdir(parents=True)
        (root / "analysis" / "jobs" / "BV1000000001.final.md").write_text(
            "- [E0] source=title | 标题\n", encoding="utf-8")
        (root / "analysis" / "BV1000000001.json").write_text(json.dumps({
            "bvid": "BV1000000001",
            "highlights": [{"claim_type": "title_claim", "evidence_source": "title",
                            "evidence_id": "E0", "quote": "标题"}],
            "hook": None,
        }, ensure_ascii=False), encoding="utf-8")
        out = root / "audit.json"
        result = subprocess.run([sys.executable, "tools/audit_analysis_inputs.py",
                                 str(root), "--out", str(out)], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 1
        payload = json.loads(out.read_text(encoding="utf-8"))
        types = {issue["type"] for issue in payload["issues"]}
        assert "legacy_unverified" in types
        assert "evidence_missing" in types
        assert payload["counts"]["quotes_mapping_ok"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_short_name_identity_context_is_redacted():
    from bili_radar.evidence import redact_text, register_known_names, reset_known_names

    reset_known_names()
    register_known_names(["鹳"])
    sent, redactions = redact_text("UP主：鹳｜新手教程，鹳鸟飞过")
    assert "UP主：鹳" not in sent
    assert "鹳鸟飞过" in sent
    assert any(redaction["original"] == "鹳" for redaction in redactions)


def test_old_analysis_duplicate_quote_is_conservative():
    from bili_radar.report_analysis import _display_quote

    item = {
        "original_text": "游戏王｜新手教程，作者：王｜新手教程",
        "redactions": [{"original": "王", "sent": "[UP短1]",
                        "match": "作者：王", "prefix": "作者："}],
    }
    assert _display_quote({"quote": "王｜新手教程"}, item) == "[引文]"


def test_stopped_run_cannot_enter_fetch(monkeypatch):
    root = ROOT / "data" / "_test_ranking_stopped"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(error=BlockedStop())
        assert _run_cli(monkeypatch, root, client, "--hot") == 3
        run = list((root / "runs").iterdir())[0]
        # 即使人为残留一份 videos.json，也必须被拒绝
        (run / "videos.json").write_text(json.dumps({"videos": []}), encoding="utf-8")
        monkeypatch.setattr("bili_radar.cli._make_client",
                            lambda args, log: (_ for _ in ()).throw(AssertionError("不应创建客户端")))
        assert cli_main(["fetch", "--run-dir", str(run), "--min-interval", "0"]) == 2
        assert cli_main(["report", "--run-dir", str(run), "--format", "md"]) == 2
        assert cli_main(["analyze", "--run-dir", str(run), "--collect"]) == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)
