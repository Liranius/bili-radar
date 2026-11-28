"""analyze 阶段回归：任务书脱敏/上限、L2 校验、收集归属与重收。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from bili_radar import schema as schema_lib
from bili_radar.analyze import collect, emit_jobs, load_schema
from bili_radar.report_analysis import build_stats
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]
BV = "BV1624BD3A64"
TITLE = "视频样本 D3A64"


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
        put_vector(run, "title-only.json")
        assert collect(run)["accepted"] == 1
        assert run.read_json(f"analysis/{BV}.json")["highlights"][0]["claim_type"] == "title_claim"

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
        assert summary["rejected"] == 1
        assert not (run.path / f"analysis/{BV}.json").exists()
        assert (run.path / f"rejected/{BV}.json").exists()
        counts = build_stats(run)["counts"]
        assert counts["accepted"] == 0
        assert counts["rejected"] == 1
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
