"""analyze 阶段回归：任务书脱敏/上限、L2 校验、收集归属与重收。"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from bili_radar import schema as schema_lib
from bili_radar.analyze import collect, emit_jobs, load_schema
from bili_radar.cli import main as cli_main
from bili_radar.http import ApiError
from bili_radar.report_analysis import build_stats
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]
BV = "BV1624BD3A64"
TITLE = "视频样本 D3A64"


def job_text(items: list[dict]) -> str:
    """按 build_job 的格式生成任务书里的证据行，供 collect 复核“实际发送”。"""

    lines = ["## 证据片段（引用时必须逐字取自对应片段）"]
    for item in items:
        anchor = ""
        if item.get("source") == "danmaku":
            anchor = f" | 时间：{item.get('time_s')}s"
        elif item.get("source") == "transcript":
            anchor = f" | P{item.get('page')} {item.get('start_s')}–{item.get('end_s')}s"
        lines.append(f"- [{item['id']}] source={item['source']}{anchor} | {item['sent_text']}")
    return "\n".join(lines)


def make_run(root: Path, *, videos: int = 1) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    items = []
    for index in range(1, videos + 1):
        bvid = BV if index == 1 else f"BV100000000{index}"
        items.append({
            "bvid": bvid, "title": TITLE if index == 1 else f"AI工具 {index}",
            "author": "up", "duration_s": 356,
            "play": 688819, "like": 14833, "favorite": 4149, "reply": 262, "danmaku": 219,
            "tags": ["AI工具"], "description": "", "partition": "软件应用",
        })
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": items})
    for video in items:
        bvid = video["bvid"]
        run.write_json(f"transcripts/{bvid}.json", {"source": "none", "chars": 0, "coverage": 0.0})
        run.write_json(f"enrich/{bvid}.json", {
            "stat": {"view": 688819, "like": 14833, "coin": 170, "favorite": 4149,
                     "share": 95, "reply": 262, "danmaku": 219},
            "comments": [], "danmaku": {"total": 0, "peaks": [], "top_tokens": []},
            "sources": {"comments": "empty", "danmaku": "empty"},
        })
    evidence = {
        "bvid": BV, "keyword": "AI工具",
        "items": [
            {"id": "E0", "source": "title", "sent_text": TITLE, "original_text": TITLE,
             "original_span": [0, len(TITLE)], "redactions": []},
            {"id": "E1", "source": "comment", "sent_text": "找不到信息就喜欢瞎编",
             "original_text": "找不到信息就喜欢瞎编", "original_span": [0, 10],
             "redactions": [], "rpid": 1},
            {"id": "E3", "source": "danmaku", "sent_text": "这也太真实了",
             "original_text": "这也太真实了", "original_span": [0, 6],
             "redactions": [], "time_s": 8.0, "page": 1},
        ],
        "stats": {"items": 3},
    }
    run.write_json(f"evidence/{BV}.json", evidence)
    run.write_text(f"analysis/jobs/{BV}.final.md", job_text(evidence["items"]))
    (run.path / "analysis" / "out").mkdir(parents=True, exist_ok=True)
    return run


def put_vector(run: Run, name: str) -> None:
    shutil.copyfile(ROOT / "schemas/vectors" / name, run.path / "analysis/out" / f"{BV}.json")


def test_emit_jobs_redacts_and_caps_global_budget():
    root = ROOT / "data" / "_test_analyze_bulk"
    run = make_run(root, videos=10)
    try:
        videos = run.read_json("videos.json")["videos"]
        for index, video in enumerate(videos, start=1):
            video["title"] = f"AI工具 @张三{index}"
            video["tags"] = [f"AI工具 @张三{index}", f"https://example.com/tag{index}"]
            video["partition"] = f"软件应用 https://example.com/part{index}"
            video["description"] = (
                "这是一段很长的前置说明，用来避免还原检查直接跳过整段。"
                f"详情见 https://example.com/{index} ，AI工具很好用。"
                "后面还有更多补充说明，确保片段不会覆盖全文。"
            )
            run.write_json(f"enrich/{video['bvid']}.json", {
                "stat": {"view": 1000, "like": 100, "coin": 1, "favorite": 2, "share": 3, "reply": 4, "danmaku": 5},
                "comments": [
                    {"rpid": index, "author": f"小明{index}", "like": 10,
                     "message": f"AI工具第一句{index}。AI工具第二句{index}。"},
                    {"rpid": index + 100, "author": "小红", "like": 5,
                     "message": f"AI工具另一个评论{index}，还有更多内容。"},
                ],
                "danmaku": {"total": 0, "peaks": [], "top_tokens": []},
                "sources": {"comments": "ok", "danmaku": "empty"},
            })
        run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": videos})
        summary = emit_jobs(run)
        assert summary["evidence_total"] <= 40
        assert summary["chars_total"] <= 4000
        assert summary["evidence_total"] >= 20
        for video in videos:
            job = (run.path / f"analysis/jobs/{video['bvid']}.final.md").read_text(encoding="utf-8")
            assert "张三" not in job
            assert "example.com" not in job
            assert "@用户" in job
            assert "[链接" in job
            assert "小明" not in job

        # 同一运行从 10 份缩到 2 份时，最终保留的任务书必须重新满足整组上限
        second = emit_jobs(run, limit=2)
        final_jobs = list((run.path / "analysis/jobs").glob("*.final.md"))
        assert len(final_jobs) == 2
        kept = [video["bvid"] for video in videos[:2]]
        kept_items = sum(len((run.read_json(f"evidence/{bvid}.json") or {}).get("items") or []) for bvid in kept)
        kept_chars = sum(int((run.read_json(f"evidence/{bvid}.json") or {}).get("stats", {}).get("chars") or 0)
                         for bvid in kept)
        assert kept_items <= 40
        assert kept_chars <= 4000
        assert second["evidence_total"] <= 40
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_exact_and_final_artifact_revalidates():
    root = ROOT / "data" / "_test_analyze_collect"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    # 模型伪造金币数，L2 必须用本地详情覆盖
    path = run.path / "analysis/out" / f"{BV}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["meta"]["coin"] = 9876543
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        summary = collect(run)
        assert summary["accepted"] == 1
        analysis = json.loads((run.path / f"analysis/{BV}.json").read_text(encoding="utf-8"))
        assert analysis["meta"]["coin"] == 170
        assert analysis["highlights"][0]["match"] == "exact"
        assert schema_lib.validate(analysis, load_schema()) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_normalized_match_backfills_original():
    root = ROOT / "data" / "_test_analyze_norm"
    run = make_run(root)
    put_vector(run, "normalized-match.json")
    try:
        assert collect(run)["accepted"] == 1
        analysis = run.read_json(f"analysis/{BV}.json")
        assert analysis["highlights"][0]["match"] == "normalized"
        assert analysis["highlights"][0]["quote"] == "找不到信息就喜欢瞎编"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _reject_case(name: str) -> dict:
    root = ROOT / "data" / "_test_analyze_reject"
    run = make_run(root)
    put_vector(run, name)
    try:
        return collect(run)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_mismatched_quote():
    assert _reject_case("evidence-mismatch.json")["accepted"] == 0


def test_collect_rejects_missing_evidence_source_at_l1():
    assert _reject_case("invalid-missing-evidence-source.json")["accepted"] == 0


def test_collect_rejects_structure_when_no_transcript():
    assert _reject_case("invalid-no-transcript-structure.json")["accepted"] == 0


def test_collect_rejects_self_declared_transcript():
    assert _reject_case("invalid-claims-transcript.json")["accepted"] == 0


def test_collect_accepts_title_only_and_danmaku():
    root = ROOT / "data" / "_test_analyze_ok"
    run = make_run(root)
    try:
        evidence = run.read_json(f"evidence/{BV}.json")
        full_items = evidence["items"]
        # 仅有标题时 evidence_level=metadata_only；一旦有弹幕/评论必须是 comments
        evidence["items"] = [item for item in full_items if item["source"] == "title"]
        run.write_json(f"evidence/{BV}.json", evidence)
        run.write_text(f"analysis/jobs/{BV}.final.md", job_text(evidence["items"]))
        put_vector(run, "title-only.json")
        assert collect(run)["accepted"] == 1
        assert run.read_json(f"analysis/{BV}.json")["highlights"][0]["claim_type"] == "title_claim"

        evidence["items"] = full_items
        run.write_json(f"evidence/{BV}.json", evidence)
        run.write_text(f"analysis/jobs/{BV}.final.md", job_text(full_items))
        put_vector(run, "danmaku-8s.json")
        assert collect(run)["accepted"] == 1
        assert run.read_json(f"analysis/{BV}.json")["highlights"][0]["claim_type"] == "audience_reaction"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_filename_bv_mismatch():
    root = ROOT / "data" / "_test_analyze_mismatch"
    run = make_run(root)
    data = json.loads((ROOT / "schemas/vectors/valid-comments-only.json").read_text(encoding="utf-8"))
    data["bvid"] = "BV1000000000"
    (run.path / "analysis/out" / f"{BV}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_recollect_reject_removes_stale_analysis():
    root = ROOT / "data" / "_test_analyze_recollect"
    run = make_run(root)
    try:
        put_vector(run, "valid-comments-only.json")
        assert collect(run)["accepted"] == 1
        assert (run.path / f"analysis/{BV}.json").exists()

        put_vector(run, "evidence-mismatch.json")
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 0
        assert summary["insufficient"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
        assert (run.path / f"insufficient/{BV}.json").exists()
        counts = build_stats(run)["counts"]
        assert counts["accepted"] == 0
        assert counts["rejected"] == 0
        assert counts["insufficient"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_missing_author_at_final_validation():
    root = ROOT / "data" / "_test_analyze_author"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    try:
        videos = run.read_json("videos.json")["videos"]
        videos[0].pop("author", None)
        run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": videos})
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
        rejected = run.read_json(f"rejected/{BV}.json")
        assert rejected["layer"] == "L2-final"
        assert any("author" in issue["message"] for issue in rejected["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_missing_duration_instead_of_faking_one():
    root = ROOT / "data" / "_test_analyze_duration"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    try:
        videos = run.read_json("videos.json")["videos"]
        videos[0].pop("duration_s", None)
        run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": videos})
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
        rejected = run.read_json(f"rejected/{BV}.json")
        assert any("duration_s" in issue["path"] for issue in rejected["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_corrupt_json_recollect_leaves_rejected_record():
    root = ROOT / "data" / "_test_analyze_corrupt"
    run = make_run(root)
    try:
        put_vector(run, "valid-comments-only.json")
        assert collect(run)["accepted"] == 1
        (run.path / "analysis/out" / f"{BV}.json").write_text("{broken", encoding="utf-8")
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
        rejected = run.read_json(f"rejected/{BV}.json")
        assert rejected["layer"] == "L0"
        assert rejected["raw_text"].startswith("{broken")
        assert build_stats(run)["counts"]["rejected"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_non_object_json_leaves_rejected_record():
    root = ROOT / "data" / "_test_analyze_list"
    run = make_run(root)
    try:
        (run.path / "analysis/out" / f"{BV}.json").write_text("[]", encoding="utf-8")
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        rejected = run.read_json(f"rejected/{BV}.json")
        assert rejected["layer"] == "L0"
        assert rejected["raw"] == []
        assert build_stats(run)["counts"]["rejected"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_counts_failed_claims_per_quote():
    root = ROOT / "data" / "_test_analyze_failed_quotes"
    run = make_run(root)
    path = run.path / "analysis/out" / f"{BV}.json"
    data = json.loads((ROOT / "schemas/vectors/valid-comments-only.json").read_text(encoding="utf-8"))
    bad_evidence = dict(data["highlights"][0])
    bad_evidence["evidence_id"] = "E99"
    bad_quote = dict(data["highlights"][0])
    bad_quote["quote"] = "这条引文不存在"
    data["highlights"].extend([bad_evidence, bad_quote])
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        summary = collect(run)
        assert summary["accepted"] == 1
        assert summary["failed_claims"] == 2
        analysis = run.read_json(f"analysis/{BV}.json")
        assert analysis["provenance"]["failed_claims"] == 2
        assert build_stats(run)["counts"]["failed_claims"] == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_fetch_all_failed_is_undetermined(monkeypatch):
    import bili_radar.cli as cli

    root = ROOT / "data" / "_test_cli_fetch_failed"
    shutil.rmtree(root, ignore_errors=True)
    bvid = "BV1000000801"

    class FakeClient:
        stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 0, "errors": 1, "bytes": 0}
        def __init__(self):
            self.limits = SimpleNamespace(snapshot=lambda: {"used": 1, "daily_limit": 300})
        def get_json(self, *args, **kwargs):
            raise ApiError(500, "network down", http_status=500)
        def close(self):
            pass

    def fake_discover(client, options, log=None):
        return {
            "query": {"keyword": options.keyword},
            "coverage": {"value": "complete", "stop_reason": "natural_end", "candidate_count": 1},
            "videos": [{"bvid": bvid, "aid": 1, "rank": 1, "title": "测试视频",
                        "author": "up", "duration_s": 300, "play": 1000, "like": 100}],
        }

    monkeypatch.setattr(cli, "_make_client", lambda args, log: FakeClient())
    monkeypatch.setattr(cli, "discover", fake_discover)
    try:
        assert cli_main(["discover", "--runs-dir", str(root), "--keyword", "AI工具",
                         "--limit", "1", "--quiet"]) == 0
        run = Run.latest(root)
        assert cli_main(["fetch", "--run-dir", str(run.path), "--quiet"]) == 0
        assert run.read_json(f"enrich/{bvid}.json")["status"] == "failed"
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs", "--quiet"]) == 0

        evidence = run.read_json(f"evidence/{bvid}.json")
        title = next(item for item in evidence["items"] if item["source"] == "title")
        analysis = {
            "bvid": bvid,
            "meta": {"title": "测试视频", "author": "up", "duration_s": 300},
            "evidence_level": "metadata_only", "structure": [], "hook": None,
            "highlights": [{
                "claim_type": "title_claim", "evidence_source": "title",
                "verification": "verified", "evidence_id": title["id"],
                "quote": title["sent_text"], "type": "insight", "strength": 3,
                "why": "标题给出主题", "match": "exact",
            }],
            "virality": {"status": "hypothesis", "title_formula": "陈述式标题",
                         "emotion": ["curiosity"], "audience": "用户", "share_reason": "假设"},
            "scores": {"hook": None, "structure": None, "evidence": 3, "emotion": 3},
        }
        run.write_json(f"analysis/out/{bvid}.json", analysis)
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定" in report
        assert "fetch" in report
        assert (run.path / f"analysis/{bvid}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_old_output_outside_current_jobs_is_undetermined():
    root = ROOT / "data" / "_test_cli_old_output"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    bv1, bv2 = "BV1000000802", "BV1000000803"
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": [
        {"bvid": bv1, "rank": 1, "title": "视频1", "author": "up", "duration_s": 300, "play": 1000, "like": 100},
        {"bvid": bv2, "rank": 2, "title": "视频2", "author": "up", "duration_s": 300, "play": 900, "like": 90},
    ]})
    for bvid in (bv1, bv2):
        run.write_json(f"transcripts/{bvid}.json", {"source": "none", "chars": 0, "coverage": 0})
    old = {"bvid": bv2, "marker": "old-analysis"}
    run.write_json(f"analysis/{bv2}.json", old)
    run.write_json(f"analysis/out/{bv2}.json", old)
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs",
                         "--limit", "1", "--quiet"]) == 0
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert run.read_json(f"analysis/{bv2}.json")["marker"] == "old-analysis"
        executions = run.read_json("manifest.json")["executions"]
        collect_exec = [entry for entry in executions if entry["stage"] == "analyze_collect"][-1]
        assert collect_exec["accepted"] == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_missing_jobs_dir_keeps_old_output_out_of_batch():
    root = ROOT / "data" / "_test_cli_missing_jobs"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    bv1, bv2 = "BV1000000901", "BV1000000902"
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": [
        {"bvid": bv1, "rank": 1, "title": "视频1", "author": "up", "duration_s": 300, "play": 1000, "like": 100},
        {"bvid": bv2, "rank": 2, "title": "视频2", "author": "up", "duration_s": 300, "play": 900, "like": 90},
    ]})
    run.write_json(f"analysis/{bv2}.json", {"bvid": bv2, "marker": "old-analysis"})
    run.write_json(f"analysis/out/{bv2}.json", {"bvid": bv2, "marker": "old-output"})
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert run.read_json(f"analysis/{bv2}.json")["marker"] == "old-analysis"
        collect_exec = [entry for entry in run.read_json("manifest.json")["executions"]
                        if entry["stage"] == "analyze_collect"][-1]
        assert collect_exec["accepted"] == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        assert "A6 运行：无法判定" in (run.path / "report.md").read_text(encoding="utf-8")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_outside_frozen_list_gets_l0_even_with_current_jobs():
    root = ROOT / "data" / "_test_cli_outside_l0"
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    bv1, bv2, outside = "BV1000000903", "BV1000000904", "BV9999999999"
    run.write_json("videos.json", {"query": {"keyword": "AI工具"}, "videos": [
        {"bvid": bv1, "rank": 1, "title": "视频1", "author": "up", "duration_s": 300, "play": 1000, "like": 100},
        {"bvid": bv2, "rank": 2, "title": "视频2", "author": "up", "duration_s": 300, "play": 900, "like": 90},
    ]})
    for bvid in (bv1, bv2):
        run.write_json(f"transcripts/{bvid}.json", {"source": "none", "chars": 0, "coverage": 0})
    run.write_json(f"analysis/{bv2}.json", {"bvid": bv2, "marker": "old-analysis"})
    run.write_json(f"analysis/out/{outside}.json", {"bvid": outside})
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs",
                         "--limit", "1", "--quiet"]) == 0
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert (run.path / f"rejected/{outside}.json").exists()
        rejected = run.read_json(f"rejected/{outside}.json")
        assert rejected["layer"] == "L0"
        assert run.read_json(f"analysis/{bv2}.json")["marker"] == "old-analysis"
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        assert "A6 运行：无法判定" in (run.path / "report.md").read_text(encoding="utf-8")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_complete_flow_a6_passes_with_agent_wait(monkeypatch):
    import bili_radar.cli as cli

    root = ROOT / "data" / "_test_cli_complete_a6"
    shutil.rmtree(root, ignore_errors=True)
    bvid = "BV1000000701"

    class FakeClient:
        stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 0, "errors": 0, "bytes": 0}
        def __init__(self):
            self.limits = SimpleNamespace(snapshot=lambda: {"used": 1, "daily_limit": 300})
        def close(self):
            pass

    def fake_discover(client, options, log=None):
        return {
            "query": {"keyword": options.keyword},
            "coverage": {"value": "complete", "stop_reason": "natural_end", "candidate_count": 1},
            "videos": [{"bvid": bvid, "aid": 1, "rank": 1, "title": "测试视频",
                        "author": "up", "duration_s": 300, "play": 1000, "like": 100}],
        }

    def fake_fetch(client, run, options, log=None):
        run.write_json(f"transcripts/{bvid}.json", {"source": "none", "chars": 0, "coverage": 0})
        run.write_json(f"enrich/{bvid}.json", {
            "stat": {"view": 1000, "like": 100, "coin": 1, "favorite": 2,
                     "share": 3, "reply": 4, "danmaku": 5},
            "comments": [{"message": "测试评论"} for _ in range(20)],
            "danmaku": {"total": 60, "peaks": [{"start_s": 0, "count": 60, "samples": []}], "top_tokens": []},
            "sources": {"comments": "ok", "danmaku": "ok"},
        })
        return {"count": 1, "status": {"ok": 1}, "comments_total": 20, "danmaku_total": 60, "elapsed_s": 1}

    monkeypatch.setattr(cli, "_make_client", lambda args, log: FakeClient())
    monkeypatch.setattr(cli, "discover", fake_discover)
    monkeypatch.setattr(cli, "fetch_run", fake_fetch)
    try:
        assert cli_main(["discover", "--runs-dir", str(root), "--keyword", "AI工具",
                         "--limit", "1", "--quiet"]) == 0
        run = Run.latest(root)
        assert cli_main(["fetch", "--run-dir", str(run.path), "--quiet"]) == 0
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs", "--quiet"]) == 0

        evidence = run.read_json(f"evidence/{bvid}.json")
        title_item = next(item for item in evidence["items"] if item["source"] == "title")
        analysis = {
            "bvid": bvid,
            "meta": {"title": "测试视频", "author": "up", "duration_s": 300},
            "evidence_level": "metadata_only",
            "structure": [], "hook": None,
            "highlights": [{
                "claim_type": "title_claim", "evidence_source": "title",
                "verification": "verified", "evidence_id": title_item["id"],
                "quote": title_item["sent_text"], "type": "insight", "strength": 3,
                "why": "标题给出主题", "match": "exact",
            }],
            "virality": {"status": "hypothesis", "title_formula": "陈述式标题",
                         "emotion": ["curiosity"], "audience": "用户", "share_reason": "假设"},
            "scores": {"hook": None, "structure": None, "evidence": 3, "emotion": 3},
        }
        run.write_json(f"analysis/out/{bvid}.json", analysis)

        manifest = run.read_json("manifest.json")
        shifted = datetime.now().astimezone() - timedelta(seconds=420)
        for entry in manifest["executions"]:
            started = datetime.strptime(entry["started_at"], "%Y-%m-%dT%H:%M:%S%z") - timedelta(seconds=420)
            ended = datetime.strptime(entry["ended_at"], "%Y-%m-%dT%H:%M:%S%z") - timedelta(seconds=420)
            entry["started_at"] = started.strftime("%Y-%m-%dT%H:%M:%S%z")
            entry["ended_at"] = ended.strftime("%Y-%m-%dT%H:%M:%S%z")
        run.write_json("manifest.json", manifest)

        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        stats = build_stats(run)
        assert stats["a6"]["status"] == "pass"
        assert 415 <= stats["a6"]["agent_wait_s"] <= 425
        assert stats["a6"]["wall_clock_excluding_agent_wait_s"] < 30
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：扣除 Agent 等待" in report and "通过" in report
        assert str(shifted.year) in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_second_collect_failure_keeps_a6_undetermined():
    root = ROOT / "data" / "_test_analyze_cli_a6"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    common = {"model_calls": 0, "cost_cny": 0, "success": True}
    run.record_execution("discover", 5, started_at="2026-11-28T10:00:00+0800",
                         ended_at="2026-11-28T10:00:05+0800", **common)
    run.record_execution("fetch", 5, started_at="2026-11-28T10:00:05+0800",
                         ended_at="2026-11-28T10:00:10+0800", count=1, material_count=1, **common)
    run.record_execution("analyze_jobs", 2, started_at="2026-11-28T10:00:10+0800",
                         ended_at="2026-11-28T10:00:12+0800", count=1, batch="2026-11-28T10:00:12+0800",
                         **common)
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        (run.path / "analysis/out" / f"{BV}.json").unlink()
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 2
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定（本次分析收集未成功）" in report
        assert (run.path / f"analysis/{BV}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _seed_successful_stages(run: Run) -> None:
    manifest = run.read_json("manifest.json")
    manifest["stages"] = {
        "discover": {"coverage": "partial", "stop_reason": "limit_reached", "candidates": 1},
        "fetch": {"count": 1},
        "analyze_jobs": {"count": 1},
        "analyze_collect": {"accepted": 1, "rejected": 0},
    }
    run.write_json("manifest.json", manifest)


def test_cli_new_jobs_batch_without_collect_is_undetermined():
    root = ROOT / "data" / "_test_analyze_cli_new_batch"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    _seed_successful_stages(run)
    common = {"model_calls": 0, "cost_cny": 0, "success": True}
    run.record_execution("discover", 5, started_at="2026-11-28T10:00:00+0800",
                         ended_at="2026-11-28T10:00:05+0800", **common)
    run.record_execution("fetch", 5, started_at="2026-11-28T10:00:05+0800",
                         ended_at="2026-11-28T10:00:10+0800", count=1, material_count=1, **common)
    run.record_execution("analyze_jobs", 2, started_at="2026-11-28T10:00:10+0800",
                         ended_at="2026-11-28T10:00:12+0800", count=1, batch="old-batch", **common)
    try:
        assert cli_main(["analyze", "--run-dir", str(run.path), "--collect", "--quiet"]) == 0
        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs", "--quiet"]) == 0
        batches = [entry.get("batch") for entry in run.read_json("manifest.json")["executions"]
                   if entry.get("stage") == "analyze_jobs"]
        assert len(batches) == 2
        assert len(set(batches)) == 2
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定（当前批次任务书尚未收集）" in report
        assert (run.path / f"analysis/{BV}.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_missing_fetch_and_collect_executions_are_undetermined():
    root = ROOT / "data" / "_test_analyze_cli_missing_exec"
    run = make_run(root)
    put_vector(run, "valid-comments-only.json")
    _seed_successful_stages(run)
    common = {"model_calls": 0, "cost_cny": 0, "success": True}
    run.record_execution("discover", 5, started_at="2026-11-28T10:00:00+0800",
                         ended_at="2026-11-28T10:00:05+0800", **common)
    run.record_execution("analyze_jobs", 2, started_at="2026-11-28T10:00:05+0800",
                         ended_at="2026-11-28T10:00:07+0800", count=1, batch="old-batch", **common)
    try:
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md", "--quiet"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A6 运行：无法判定（缺少当前批次必要执行记录" in report
        assert "fetch" in report and "analyze_collect" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_collect_rejects_bv_outside_frozen_list_with_record():
    root = ROOT / "data" / "_test_analyze_outside"
    run = make_run(root)
    outside = "BV9999999999"
    data = json.loads((ROOT / "schemas/vectors/valid-comments-only.json").read_text(encoding="utf-8"))
    data["bvid"] = outside
    (run.path / "analysis/out" / f"{outside}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        summary = collect(run)
        assert summary["accepted"] == 0
        assert summary["rejected"] == 1
        assert (run.path / f"rejected/{outside}.json").exists()
        rejected = run.read_json(f"rejected/{outside}.json")
        assert rejected["bvid"] == outside
        assert rejected["layer"] == "L0"
        assert build_stats(run)["counts"]["rejected"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)
