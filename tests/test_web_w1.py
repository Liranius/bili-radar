"""W1 只读 Web API 回归。"""

from __future__ import annotations

from archive_refs import archive_field
import gc
import hashlib
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from bili_radar.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
RUN_ID = "20261201T120000-测试-run"
BV1 = "BV1000000001"
BV2 = "BV1000000002"


def _make_run(root: Path, *, accepted: list[str] | None = None,
              accepted_batch: str = "batch-1", latest_batch: str = "batch-1",
              run_id: str = RUN_ID, videos_override: list[dict] | None = None) -> Path:
    run = root / "runs" / run_id
    (run / "analysis" / "jobs").mkdir(parents=True)
    (run / "evidence").mkdir()
    (run / "covers").mkdir()
    videos = [
        {"bvid": BV1, "rank": 1, "title": "测试视频一", "author": "作者甲",
         "duration_s": 120, "play": 1000, "like": 100, "partition": "测试"},
        {"bvid": BV2, "rank": 2, "title": "测试视频二", "author": "作者乙",
         "duration_s": 90, "play": 900, "like": 80, "partition": "测试"},
    ]
    (run / "videos.json").write_text(json.dumps({
        "query": {"keyword": "测试", "source": "keyword"},
        "coverage": {"value": "complete", "returned": 2, "candidate_count": 2,
                     "selected_count": 2, "stop_reason": "natural_end"},
        "videos": videos if videos_override is None else videos_override,
    }, ensure_ascii=False), encoding="utf-8")
    # 两份正式分析都在，但当前批次只接受 BV1
    for bvid in (BV1, BV2):
        (run / "analysis" / "jobs" / f"{bvid}.final.md").write_text(
            f"- [E0] source=title | {'测试标题一' if bvid == BV1 else '测试标题二'}\n",
            encoding="utf-8")
        (run / "evidence" / f"{bvid}.json").write_text(json.dumps({
            "bvid": bvid,
            "items": [{"id": "E0", "source": "title",
                       "sent_text": "测试标题一" if bvid == BV1 else "测试标题二",
                       "original_text": "测试标题一" if bvid == BV1 else "测试标题二",
                       "redactions": []}],
        }, ensure_ascii=False), encoding="utf-8")
        analysis = {
            "bvid": bvid, "evidence_level": "metadata_only",
            "structure": [], "hook": None,
            "highlights": [{"claim_type": "title_claim", "evidence_source": "title",
                            "verification": "verified", "evidence_id": "E0",
                            "quote": "测试标题一" if bvid == BV1 else "测试标题二",
                            "type": "insight", "strength": 3, "why": "标题"}],
            "virality": {"status": "hypothesis", "title_formula": "测试",
                         "emotion": [], "audience": "", "share_reason": ""},
            "scores": {"hook": None, "structure": None, "evidence": 3, "emotion": 3},
        }
        (run / "analysis" / f"{bvid}.json").write_text(
            json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    accepted = [BV1] if accepted is None else accepted
    manifest = {
        "run_id": run_id,
        "created_at": "2026-12-01T12:00:00+0800",
        "stages": {"discover": {"updated_at": "2026-12-01T12:00:01+0800"},
                   "analyze_jobs": {"batch": latest_batch,
                                    "updated_at": "2026-12-01T12:00:02+0800"},
                   "analyze_collect": {"accepted_bvids": accepted,
                                       "jobs_batch": accepted_batch,
                                       "updated_at": "2026-12-01T12:00:03+0800"}},
        "executions": [{"stage": "analyze_jobs", "batch": latest_batch,
                        "started_at": "2026-12-01T12:00:02+0800",
                        "ended_at": "2026-12-01T12:00:03+0800"}],
    }
    (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (run / "report.md").write_text("# 测试报告\n\n- A4 1/2\n", encoding="utf-8")
    return run


def _snapshot(path: Path) -> dict[str, tuple[str, int]]:
    return {str(p.relative_to(path)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in path.rglob("*") if p.is_file()}


def _client(tmp: Path) -> TestClient:
    app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state", token="test-token",
                     test_mode=True)
    client = TestClient(app)
    response = client.get("/api/session?token=test-token")
    assert response.status_code == 200
    return client


def test_auth_and_readonly_api():
    tmp = ROOT / "data" / "_test_web_auth"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        before = _snapshot(run)
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         token="test-token", test_mode=True)
        client = TestClient(app)
        assert client.get("/api/runs").status_code == 401
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/session?token=test-token").status_code == 200
        assert client.get("/api/runs").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/videos").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/videos/{BV1}").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get("/api/runs/../../etc").status_code in (403, 404)
        assert _snapshot(run) == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_effective_batch_isolation():
    tmp = ROOT / "data" / "_test_web_batch"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp, accepted=[BV1], accepted_batch="batch-1", latest_batch="batch-1")
        client = _client(tmp)
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["accepted"] == 1
        assert summary["counts"]["pending"] == 1
        videos = client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"]
        assert {row["bvid"]: row["analysis"] for row in videos} == {BV1: True, BV2: False}
        assert client.get(f"/api/runs/{RUN_ID}/videos/{BV2}").json()["analysis"] is None

        # 新任务书已生成但尚未收集：旧正式分析必须全部隔离
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        manifest["stages"]["analyze_jobs"]["batch"] = "batch-2"
        manifest["executions"][0]["batch"] = "batch-2"
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["accepted"] == 0
        videos = client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"]
        assert all(not row["analysis"] for row in videos)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_index_rebuild_and_budget_readonly():
    tmp = ROOT / "data" / "_test_web_index"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        _make_run(tmp)
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         token="test-token", test_mode=True)
        client = TestClient(app)
        client.get("/api/session?token=test-token")
        assert client.get("/api/runs").json()["runs"][0]["run_id"] == RUN_ID
        client.close()
        del client
        gc.collect()
        (tmp / "state" / "gui.sqlite").unlink()
        client2 = _client(tmp)
        assert client2.get("/api/runs").json()["runs"][0]["run_id"] == RUN_ID
        budget = client2.get("/api/runs").json()["budget"]
        assert budget["used"] == 0
        assert not (tmp / "state" / "limits.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_real_runs_metrics_and_readonly():
    real_root = ROOT / "data" / "runs"
    m4 = real_root / archive_field("m4")
    ai = real_root / archive_field("ai")
    if not m4.exists() or not ai.exists():
        return
    tmp = ROOT / "data" / "_test_web_real"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        before_m4 = _snapshot(m4)
        before_ai = _snapshot(ai)
        app = create_app(runs_dir=real_root, state_dir=tmp / "state",
                         token="test-token", test_mode=True)
        client = TestClient(app)
        assert client.get("/api/session?token=test-token").status_code == 200
        m4_data = client.get(f"/api/runs/{m4.name}").json()
        ai_data = client.get(f"/api/runs/{ai.name}").json()
        m4_videos = client.get(f"/api/runs/{m4.name}/videos").json()["videos"]
        assert [row["rank"] for row in m4_videos] == list(range(1, 11))
        assert m4_videos[0]["bvid"] == archive_field("m4Video1")
        assert (m4_data["metrics"]["a1"], m4_data["metrics"]["a2"],
                m4_data["metrics"]["a3"], m4_data["metrics"]["a4"],
                m4_data["metrics"]["a8"]) == (10, 10, 10, 10, 4)
        assert (ai_data["metrics"]["a1"], ai_data["metrics"]["a2"],
                ai_data["metrics"]["a8"]) == (10, 9, 10)
        assert ai_data["coverage"]["value"] == "partial"
        assert ai_data["coverage"]["platform_truncated"] is True
        assert ai_data["coverage"]["candidate_count"] == 18
        assert ai_data["counts"]["videos"] == 10
        assert _snapshot(m4) == before_m4
        assert _snapshot(ai) == before_ai
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_missing_redaction_map_stays_missing():
    tmp = ROOT / "data" / "_test_web_missing_map"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        before = _snapshot(run)
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/videos/{BV1}").status_code == 200
        assert _snapshot(run) == before
        assert not (run / "evidence" / "redaction_map.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cross_run_concurrent_reads():
    from concurrent.futures import ThreadPoolExecutor

    tmp = ROOT / "data" / "_test_web_cross_run"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        _make_run(tmp, run_id="20261201T120000-甲-run")
        _make_run(tmp, run_id="20261201T120001-乙-run")
        client = _client(tmp)
        ids = ["20261201T120000-甲-run", "20261201T120001-乙-run"]

        def fetch(run_id: str) -> bool:
            response = client.get(f"/api/runs/{run_id}")
            return response.status_code == 200 and response.json()["run_id"] == run_id

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(fetch, ids * 8))
        assert all(results)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_empty_run_degrades():
    tmp = ROOT / "data" / "_test_web_empty"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp, accepted=[], videos_override=[])
        client = _client(tmp)
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["videos"] == 0
        assert client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"] == []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_old_manifest_without_batch_and_host_check():
    tmp = ROOT / "data" / "_test_web_old"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        manifest.pop("executions", None)
        manifest["stages"]["analyze_collect"].pop("jobs_batch", None)
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}").status_code == 200
        assert client.get("/api/runs", headers={"host": "evil.example"}).status_code == 403
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_stale_report_is_not_served():
    import os
    import time

    tmp = ROOT / "data" / "_test_web_stale_report"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        report = run / "report.md"
        old = time.time() - 60
        os.utime(report, (old, old))
        client = _client(tmp)
        response = client.get(f"/api/runs/{RUN_ID}/report")
        assert response.status_code == 409
        assert "旧报告" in response.json()["detail"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
