"""W1 只读 Web API 回归。"""

from __future__ import annotations

from archive_refs import archive_field
import copy
import gc
import hashlib
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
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
        analysis = copy.deepcopy(json.loads(
            (ROOT / "schemas" / "vectors" / "title-only.json").read_text(encoding="utf-8")))
        analysis["bvid"] = bvid
        analysis["meta"]["title"] = "测试标题一" if bvid == BV1 else "测试标题二"
        analysis["highlights"][0]["quote"] = analysis["meta"]["title"]
        analysis["highlights"][0]["evidence_id"] = "E0"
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
    app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state", gui_dir=tmp / "gui",
                     token="test-token", test_mode=True)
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
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state", gui_dir=tmp / "gui",
                         token="test-token", test_mode=True)
        client = TestClient(app)
        assert client.get("/api/runs").status_code == 401
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/session?token=test-token").status_code == 200
        runs_response = client.get("/api/runs")
        assert runs_response.status_code == 200
        assert "Content-Security-Policy" in runs_response.headers
        null_origin = client.get("/api/runs", headers={"origin": "null"})
        assert null_origin.status_code == 403
        bad_origin = client.get("/api/runs", headers={"origin": "http://127.0.0.1:9999"})
        assert bad_origin.status_code == 403
        malformed_origin = client.get("/api/runs", headers={"origin": "http://127.0.0.1:bad"})
        assert malformed_origin.status_code == 403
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
        assert summary["metrics"]["a3"] == 1
        assert summary["metrics"]["a3_total"] == 1
        videos = client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"]
        assert {row["bvid"]: row["analysis"] for row in videos} == {BV1: True, BV2: False}
        assert videos[0]["analysis_state"] == "valid"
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
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state", gui_dir=tmp / "gui",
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
        app = create_app(runs_dir=real_root, state_dir=tmp / "state", gui_dir=tmp / "gui",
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
        assert ai_data["metrics"]["a8l"]["status"] == "not_applicable"
        assert m4_data["metrics"]["a8l"]["status"] == "not_integrated"
        assert m4_data["report_valid"] is True and m4_data["acceptance_valid"] is True
        assert ai_data["report_valid"] is True and ai_data["acceptance_valid"] is True
        assert client.get(f"/api/runs/{m4.name}/report").status_code == 200
        assert client.get(f"/api/runs/{ai.name}/report").status_code == 200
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
        assert summary["metrics"]["a3_total"] == 0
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
        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        job.unlink()
        os.utime(report, (old, old))
        client = _client(tmp)
        response = client.get(f"/api/runs/{RUN_ID}/report")
        assert response.status_code == 409
        assert "不属于当前有效批次" in response.json()["detail"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_invalid_schema_is_reported_without_false_success():
    tmp = ROOT / "data" / "_test_web_schema"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        analysis_path = run / "analysis" / f"{BV1}.json"
        analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
        analysis["forbidden_extra_field"] = True
        analysis_path.write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
        client = _client(tmp)
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["metrics"]["a3"] == 0
        assert summary["metrics"]["a3_total"] == 1
        rows = client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"]
        target = next(row for row in rows if row["bvid"] == BV1)
        assert target["analysis"] is True
        assert target["analysis_state"] == "invalid"
        assert target["schema_valid"] is False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@contextmanager
def _directory_link(link: Path, target: Path):
    if os.name == "nt":
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
        )
        if created.returncode != 0:
            pytest.skip("当前环境无法创建 Windows junction")
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        yield
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


def test_file_access_cannot_escape_run_via_junction():
    tmp = ROOT / "data" / "_test_web_junction"
    outside = ROOT / "data" / "_test_web_junction_outside"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(outside, ignore_errors=True)
    try:
        run = _make_run(tmp)
        (run / "covers" / f"{BV1}.jpg").write_bytes(b"inside-cover")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/covers/{BV1}").status_code == 200
        covers = run / "covers"
        shutil.rmtree(covers, ignore_errors=True)
        outside.mkdir(parents=True)
        (outside / f"{BV1}.jpg").write_bytes(b"outside-secret")
        with _directory_link(covers, outside):
            response = client.get(f"/api/runs/{RUN_ID}/covers/{BV1}")
            assert response.status_code in (403, 404)
            assert b"outside-secret" not in response.content
        for directory in ("transcripts", "evidence", "analysis"):
            target = run / directory
            shutil.rmtree(target, ignore_errors=True)
            external = outside / directory
            external.mkdir(parents=True, exist_ok=True)
            (external / "marker.json").write_text("outside", encoding="utf-8")
            with _directory_link(target, external):
                assert client.get(f"/api/runs/{RUN_ID}").status_code == 403
                assert client.get(f"/api/runs/{RUN_ID}/videos/{BV1}").status_code == 403
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)

def test_report_and_acceptance_share_batch_validity():
    import os
    import time

    tmp = ROOT / "data" / "_test_web_acceptance_batch"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        (run / "acceptance.csv").write_text("bvid,analysis\nBV1,True\n", encoding="utf-8")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200

        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        backup = job.read_bytes()
        job.unlink()
        old = time.time() - 60
        os.utime(run / "report.md", (old, old))
        os.utime(run / "acceptance.csv", (old, old))
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409

        # 恢复原任务书集合后恢复
        job.write_bytes(backup)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200

        # 空任务书批次：即使有报告也不得展示
        for item in (run / "analysis" / "jobs").glob("*.final.md"):
            item.unlink()
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_partition_ranking_a8l_not_applicable():
    tmp = ROOT / "data" / "_test_web_partition"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        payload["query"] = {"source": "ranking", "rid": 4}
        (run / "videos.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        client = _client(tmp)
        data = client.get(f"/api/runs/{RUN_ID}").json()
        assert data["metrics"]["a8l"]["applicable"] is False
        assert data["metrics"]["a8l"]["status"] == "not_applicable"
        payload["query"] = {"source": "ranking"}
        (run / "videos.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        data = client.get(f"/api/runs/{RUN_ID}").json()
        assert data["metrics"]["a8l"]["applicable"] is False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_artifact_metadata_binds_content_not_mtime():
    import os
    import time
    from bili_radar.report_analysis import write_outputs
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_web_artifact_binding"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        write_outputs(Run(run), formats={"md"})
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 404

        # 复制旧报告回来并把 mtime 调新，内容指纹仍不匹配
        old = (run / "report.md").read_text(encoding="utf-8")
        (run / "report.md").write_text("# 旧报告\n" + old, encoding="utf-8")
        future = time.time() + 5
        os.utime(run / "report.md", (future, future))
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409

        # 恢复当前报告，再篡改 batch id / accepted 集合
        write_outputs(Run(run), formats={"md"})
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        manifest["stages"]["analyze_collect"]["jobs_batch"] = "other-batch"
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409

        manifest["stages"]["analyze_collect"]["jobs_batch"] = "batch-1"
        manifest["stages"]["analyze_collect"]["accepted_bvids"] = [BV1, BV2]
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409

        # 重新生成全部有效产物后恢复
        manifest["stages"]["analyze_collect"]["accepted_bvids"] = [BV1]
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        write_outputs(Run(run), formats={"md", "csv"})
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_file_symlink_cannot_escape_run():
    tmp = ROOT / "data" / "_test_web_symlink"
    outside = ROOT / "data" / "_test_web_symlink_outside.json"
    shutil.rmtree(tmp, ignore_errors=True)
    outside.unlink(missing_ok=True)
    try:
        run = _make_run(tmp)
        client = _client(tmp)
        url = f"/api/runs/{RUN_ID}/videos/{BV1}"
        assert client.get(url).status_code == 200
        outside.write_text("outside-secret", encoding="utf-8")
        target = run / "transcripts" / f"{BV1}.json"
        target.parent.mkdir(exist_ok=True)
        try:
            os.symlink(outside, target)
        except OSError:
            pytest.skip("当前环境无法创建符号链接")
        # Indexed before the link appeared. Reads must still recheck the path.
        response = client.get(url)
        assert response.status_code == 403
        assert "outside-secret" not in response.text
        # A fresh index omits the entire run.
        client.app.state.index.rebuild()
        response = client.get(url)
        assert response.status_code == 404
        assert "outside-secret" not in response.text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        outside.unlink(missing_ok=True)

def test_run_directory_junction_outside_runs_is_ignored():
    tmp = ROOT / "data" / "_test_web_run_junction"
    outside = ROOT / "data" / "_test_web_external_run"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(outside, ignore_errors=True)
    try:
        external_run = _make_run(outside)
        (tmp / "runs").mkdir(parents=True)
        with _directory_link(tmp / "runs" / RUN_ID, external_run):
            client = _client(tmp)
            listed = client.get("/api/runs").json()["runs"]
            assert all(item["run_id"] != RUN_ID for item in listed)
            assert client.get(f"/api/runs/{RUN_ID}").status_code == 404
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)


def test_invalid_bvid_never_reads_external_transcript():
    tmp = ROOT / "data" / "_test_web_invalid_bvid"
    outside = ROOT / "data" / "_test_web_invalid_bvid_external.json"
    shutil.rmtree(tmp, ignore_errors=True)
    outside.unlink(missing_ok=True)
    try:
        run = _make_run(tmp, accepted=[BV1])
        payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        payload["videos"][0]["bvid"] = "..\\outside-marker"
        (run / "videos.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        outside.write_text("outside-transcript-marker", encoding="utf-8")
        client = _client(tmp)
        response = client.get(f"/api/runs/{RUN_ID}/videos/{BV1}")
        assert response.status_code in (403, 404)
        assert "outside-transcript-marker" not in response.text
        listing = client.get(f"/api/runs/{RUN_ID}/videos")
        assert listing.status_code in (403, 404)
        assert "outside-transcript-marker" not in listing.text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        outside.unlink(missing_ok=True)

def test_cli_emit_jobs_invalidates_bound_artifacts():
    import subprocess
    import sys

    tmp = ROOT / "data" / "_test_web_cli_emit"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)

        def cli(*args):
            result = subprocess.run(
                [sys.executable, "-m", "bili_radar", *args, "--run-dir", str(run), "--quiet"],
                cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            assert result.returncode == 0, result.stderr

        cli("report", "--format", "md,csv")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200

        # 真实 CLI 产物生成后移除一份任务书：内容集合变化
        accepted_job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        backup = accepted_job.read_bytes()
        accepted_job.unlink()
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        accepted_job.write_bytes(backup)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200

        # 真实 CLI：生成新任务书但尚未收集
        cli("analyze", "--emit-jobs")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["accepted"] == 0
        assert summary["metrics"]["a3_total"] == 0

        # 新批次收集 + 重新生成报告后恢复
        out = run / "analysis" / "out"
        out.mkdir(exist_ok=True)
        (out / f"{BV1}.json").write_bytes((run / "analysis" / f"{BV1}.json").read_bytes())
        cli("analyze", "--collect")
        cli("report", "--format", "md,csv")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_bound_artifacts_rejected_when_jobs_empty():
    from bili_radar.report_analysis import write_outputs
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_web_empty_bound"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        write_outputs(Run(run), formats={"md", "csv"})
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        for job in (run / "analysis" / "jobs").glob("*.final.md"):
            job.unlink()
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_task_job_set_change_invalidates_and_restore():
    from bili_radar.report_analysis import write_outputs
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_web_job_set"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        write_outputs(Run(run), formats={"md", "csv"})
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200

        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        backup = job.read_bytes()
        job.unlink()
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["accepted"] == 0
        assert summary["metrics"]["a3_total"] == 0

        job.write_bytes(backup)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200

        # 替换任务书 BV（数量不变）
        job.rename(run / "analysis" / "jobs" / "BV1000000003.final.md")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        # 按新集合重新生成后恢复
        write_outputs(Run(run), formats={"md", "csv"})
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_legacy_artifact_rejects_missing_accepted_job():
    tmp = ROOT / "data" / "_test_web_legacy_missing_job"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        (run / "acceptance.csv").write_text("bvid,analysis\nBV1,True\nBV2,False\n", encoding="utf-8")
        assert not (run / "analysis" / "artifact-validity.json").exists()
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200
        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        backup = job.read_bytes()
        job.unlink()
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
        summary = client.get(f"/api/runs/{RUN_ID}").json()
        assert summary["counts"]["accepted"] == 0
        assert summary["report_valid"] is False
        assert summary["acceptance_valid"] is False
        rows = client.get(f"/api/runs/{RUN_ID}/videos").json()["videos"]
        assert len(rows) == 2
        assert sum(1 for row in rows if row["analysis"]) == 0
        job.write_bytes(backup)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_legacy_artifact_rejects_replaced_accepted_job():
    tmp = ROOT / "data" / "_test_web_legacy_replace_job"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        (run / "acceptance.csv").write_text("bvid,analysis\nBV1,True\n", encoding="utf-8")
        client = _client(tmp)
        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        job.rename(run / "analysis" / "jobs" / "BV1000000003.final.md")
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _legacy_cli(tmp: Path, run: Path, *args: str) -> None:
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", "bili_radar", *args, "--run-dir", str(run), "--quiet"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr


def test_legacy_markdown_only_does_not_validate_old_csv():
    tmp = ROOT / "data" / "_test_web_legacy_md_only"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        (run / "acceptance.csv").write_text("bvid,analysis\nBV1,True\nBV2,False\n", encoding="utf-8")
        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        job.unlink()
        _legacy_cli(tmp, run, "report", "--format", "md")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_legacy_csv_only_does_not_validate_old_markdown():
    tmp = ROOT / "data" / "_test_web_legacy_csv_only"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = _make_run(tmp)
        job = run / "analysis" / "jobs" / f"{BV1}.final.md"
        job.unlink()
        _legacy_cli(tmp, run, "report", "--format", "csv")
        client = _client(tmp)
        assert client.get(f"/api/runs/{RUN_ID}/acceptance").status_code == 200
        assert client.get(f"/api/runs/{RUN_ID}/report").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_real_legacy_ai_tool_archives_without_accepted_bvids():
    import pytest

    archives = [ROOT / "data" / "runs" / name for name in (
        archive_field("legacyMixed"),
        archive_field("legacySingle"),
    )]
    if not all(path.exists() for path in archives):
        pytest.skip("缺少 AI工具 历史归档副本")
    tmp = ROOT / "data" / "_test_web_ai_tool_legacy"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "runs").mkdir(parents=True)
        for source in archives:
            target = tmp / "runs" / source.name
            shutil.copytree(source, target)
            assert not (target / "analysis" / "artifact-validity.json").exists()
            job = next((target / "analysis" / "jobs").glob("*.final.md"))
            backup = job.read_bytes()
            job.rename(target / "analysis" / "jobs" / "BV9999999999.final.md")
            client = _client(tmp)
            expected = 9 if source.name.startswith("20261129T210409") else 0
            summary = client.get(f"/api/runs/{source.name}").json()
            assert summary["counts"]["accepted"] == expected
            assert summary["report_valid"] is False
            assert summary["acceptance_valid"] is False
            assert client.get(f"/api/runs/{source.name}/report").status_code == 409
            assert client.get(f"/api/runs/{source.name}/acceptance").status_code == 409
            (target / "analysis" / "jobs" / "BV9999999999.final.md").rename(job)
            assert client.get(f"/api/runs/{source.name}/report").status_code == 200
            assert client.get(f"/api/runs/{source.name}/acceptance").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_real_ai_tool_legacy_mixed_format_cli():
    import pytest

    source = ROOT / "data" / "runs" / archive_field("legacyMixed")
    if not source.exists():
        pytest.skip("缺少 AI工具 历史归档副本")
    tmp = ROOT / "data" / "_test_web_ai_tool_mixed"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "runs").mkdir(parents=True)

        def prepare() -> tuple[pathlib.Path, pathlib.Path, bytes]:
            target = tmp / "runs" / source.name
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target)
            job = next((target / "analysis" / "jobs").glob("*.final.md"))
            backup = job.read_bytes()
            job.rename(target / "analysis" / "jobs" / "BV9999999999.final.md")
            return target, job, backup

        target, job, backup = prepare()
        _legacy_cli(tmp, target, "report", "--format", "md")
        client = _client(tmp)
        assert client.get(f"/api/runs/{source.name}/report").status_code == 200
        assert client.get(f"/api/runs/{source.name}/acceptance").status_code == 409

        shutil.rmtree(tmp / "runs", ignore_errors=True)
        (tmp / "runs").mkdir()
        target, job, backup = prepare()
        _legacy_cli(tmp, target, "report", "--format", "csv")
        client = _client(tmp)
        assert client.get(f"/api/runs/{source.name}/acceptance").status_code == 200
        assert client.get(f"/api/runs/{source.name}/report").status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
