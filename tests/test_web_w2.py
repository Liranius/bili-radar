"""W2：文稿/证据/音频/复核 overlay/A8-L。"""

from __future__ import annotations

from archive_refs import archive_field
import hashlib
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from bili_radar.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
M4 = archive_field("m4")
AI = archive_field("ai")
BV = archive_field("m4Video3")
RANK_8 = archive_field("m4Video8")


def _snapshot(root: Path) -> dict:
    return {str(path.relative_to(root)): (hashlib.sha256(path.read_bytes()).hexdigest(),
                                          path.stat().st_mtime_ns)
            for path in root.rglob("*") if path.is_file()}


def _client(tmp: Path) -> TestClient:
    app = create_app(runs_dir=ROOT / "data" / "runs", state_dir=tmp / "state",
                     gui_dir=tmp / "gui", token="test-token", test_mode=True)
    client = TestClient(app)
    assert client.get("/api/session?token=test-token").status_code == 200
    return client


def _language_payload() -> dict:
    return {"classification": "L", "page": 1,
            "windows": [{"label": "开头", "start_s": 0, "end_s": 30}],
            "language_span": [0, 200], "basis": "测试听辨"}


def test_transcript_evidence_and_audio_range():
    tmp = ROOT / "data" / "_test_w2_media"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        before = _snapshot(ROOT / "data" / "runs" / M4)
        client = _client(tmp)
        transcript = client.get(f"/api/runs/{M4}/videos/{BV}/transcript")
        assert transcript.status_code == 200
        body = transcript.json()
        assert body["state"] == "ok"
        assert body["segments"] and body["segments"][0]["start"] >= 0
        evidence = client.get(f"/api/runs/{M4}/videos/{BV}/evidence").json()
        assert evidence["items"] and evidence["items"][0]["id"] == "E0"
        audio = client.get(f"/api/runs/{M4}/videos/{BV}/audio")
        assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mp4"
        ranged = client.get(f"/api/runs/{M4}/videos/{BV}/audio",
                            headers={"range": "bytes=0-99"})
        assert ranged.status_code == 206
        assert ranged.headers["content-range"].startswith("bytes 0-99/")
        assert len(ranged.content) == 100
        assert client.get(f"/api/runs/{M4}/videos/BV1bad/transcript").status_code == 404
        assert _snapshot(ROOT / "data" / "runs" / M4) == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_review_overlay_write_cas_and_a8l_import():
    tmp = ROOT / "data" / "_test_w2_reviews"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        before = _snapshot(ROOT / "data" / "runs" / M4)
        client = _client(tmp)
        assert client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                          json=_language_payload()).status_code == 428
        language = client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                              json=_language_payload(), headers={"If-Match": "0"})
        assert language.status_code == 200
        record = language.json()["record"]
        assert record["revision"] == 1
        conflict = client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                              json=_language_payload(), headers={"if-match": "0"})
        assert conflict.status_code == 409
        missing_span = dict(_language_payload(), classification="M", language_span=None)
        assert client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                          json=missing_span, headers={"If-Match": "1"}).status_code == 400
        quality = client.put(f"/api/runs/{M4}/reviews/transcript/{BV}",
                             json={"classification": "L", "status": "pass",
                                   "page": 1, "corrections": []},
                             headers={"If-Match": "0"})
        assert quality.status_code == 200
        assert (tmp / "gui" / M4 / "reviews" / "language" / f"{BV}.json").exists()
        assert _snapshot(ROOT / "data" / "runs" / M4) == before
        imported = client.post(f"/api/runs/{M4}/reviews/import")
        assert imported.status_code == 200
        summary = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        assert summary["status"] == "pass"
        run_summary = client.get(f"/api/runs/{M4}").json()
        assert run_summary["metrics"]["a8l"]["status"] == "pass"
        assert run_summary["metrics"]["a8l"]["numerator"] == 4
        assert client.get(f"/api/runs/{M4}/report").json()["a8l"]["numerator"] == 4
        assert client.get(f"/api/runs/{M4}/acceptance").json()["a8l"]["numerator"] == 4
        videos = client.get(f"/api/runs/{M4}/videos").json()["videos"]
        assert {row["review_status"] for row in videos} == {"done"}
        assert (summary["numerator"], summary["denominator"]) == (4, 5)
        assert summary["counts"] == {"L": 4, "N": 5, "M": 1, "U": 0}
        assert summary["ratio"] == 0.8
        snapshot = json.loads((tmp / "gui" / M4 / "a8l.json").read_text(encoding="utf-8"))
        assert (snapshot["numerator"], snapshot["denominator"]) == (4, 5)
        import sqlite3
        with sqlite3.connect(tmp / "state" / "gui.sqlite") as conn:
            assert conn.execute("SELECT COUNT(*) FROM review_index").fetchone()[0] == 15
            assert conn.execute(
                "SELECT status FROM review_index WHERE run_id=? AND bvid=? AND kind='transcript'",
                (M4, archive_field("m4Video8"))).fetchone()[0] == "pass"
        rank8 = next(row for row in summary["rows"] if row["rank"] == 8)
        assert rank8["classification"] == "L" and rank8["quality"] == "pass"
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8_review = next(row for row in reviews if row["rank"] == 8)
        assert len(rank8_review["quality"]["corrections"]) == 2
        assert rank8_review["quality"]["corrections"][0]["corrected"] == archive_field("firstCorrection")
        assert archive_field("secondCorrectionPart") in rank8_review["quality"]["corrections"][1]["corrected"]
        import subprocess
        import sys
        cli = subprocess.run(
            [sys.executable, "-m", "bili_radar", "metrics", "--run-dir",
             str(ROOT / "data" / "runs" / M4), "--gui-dir", str(tmp / "gui"), "--quiet"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        assert cli.returncode == 0, cli.stderr
        cli_data = json.loads(cli.stdout)
        assert (cli_data["numerator"], cli_data["denominator"], cli_data["status"]) == (4, 5, "pass")
        ai = client.get(f"/api/runs/{AI}/metrics/a8l").json()
        assert ai["status"] == "not_applicable"
        assert _snapshot(ROOT / "data" / "runs" / M4) == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_review_fingerprint_stale():
    tmp = ROOT / "data" / "_test_w2_stale"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                          json=_language_payload(), headers={"If-Match": "0"}).status_code == 200
        summary = client.get(f"/api/runs/{M4}/reviews").json()
        row = next(item for item in summary["reviews"] if item["bvid"] == BV)
        assert row["language_stale"] is False
        # 不改正式运行；用 overlay 副本无法模拟源文件变化时，直接验证 store 的指纹比较
        from bili_radar.reviews import ReviewStore
        store = ReviewStore(tmp / "gui")
        run = ROOT / "data" / "runs" / M4
        latest = store.latest(M4, "language", BV)
        assert latest and not store._is_stale(run, latest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_review_stale_after_transcript_change_in_copy():
    tmp = ROOT / "data" / "_test_w2_stale_copy"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "runs").mkdir(parents=True)
        target = tmp / "runs" / M4
        shutil.copytree(ROOT / "data" / "runs" / M4, target)
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         gui_dir=tmp / "gui", token="test-token", test_mode=True)
        client = TestClient(app)
        client.get("/api/session?token=test-token")
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        transcript = target / "transcripts" / f"{BV}.json"
        data = json.loads(transcript.read_text(encoding="utf-8"))
        data["segments"].append({"page": 1, "start": 400, "end": 401, "text": "指纹变化"})
        transcript.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        summary = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        assert summary["status"] == "stale"
        rows = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        row = next(item for item in rows if item["bvid"] == BV)
        assert row["language_stale"] is True
        assert row["quality_stale"] is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_stale_non_language_review_does_not_break_a8l():
    tmp = ROOT / "data" / "_test_w2_stale_n"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "runs").mkdir(parents=True)
        target = tmp / "runs" / M4
        shutil.copytree(ROOT / "data" / "runs" / M4, target)
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         gui_dir=tmp / "gui", token="test-token", test_mode=True)
        client = TestClient(app)
        client.get("/api/session?token=test-token")
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        transcript = target / "transcripts" / (archive_field("m4Video1") + ".json")
        data = json.loads(transcript.read_text(encoding="utf-8"))
        data["segments"].append({"page": 1, "start": 1, "end": 2, "text": "N stale"})
        transcript.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["status"] == "pass"
        rows = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        row = next(item for item in rows if item["bvid"] == archive_field("m4Video1"))
        assert row["language_stale"] is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_m4_import_uses_source_audio_fingerprint():
    tmp = ROOT / "data" / "_test_w2_import_hash"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "runs").mkdir(parents=True)
        target = tmp / "runs" / M4
        shutil.copytree(ROOT / "data" / "runs" / M4, target)
        audio = target / "audio" / (archive_field("m4Video8") + "-p1.m4a")
        with audio.open("ab") as handle:
            handle.write(b"tampered")
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         gui_dir=tmp / "gui", token="test-token", test_mode=True)
        client = TestClient(app)
        client.get("/api/session?token=test-token")
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        summary = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        assert summary["status"] == "stale"
        rows = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        row = next(item for item in rows if item["bvid"] == archive_field("m4Video8"))
        assert row["language_stale"] is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_quality_review_recalculates_a8l():
    tmp = ROOT / "data" / "_test_w2_quality_recalc"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        rank3 = client.get(f"/api/runs/{M4}/reviews/transcript/{BV}").json()
        revision = rank3["revisions"][-1]["revision"]
        payload = {"classification": "L", "status": "fail", "page": 1, "corrections": []}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{BV}",
                              json=payload, headers={"If-Match": str(revision)})
        assert response.status_code == 200
        summary = response.json()["a8l"]
        assert (summary["status"], summary["numerator"], summary["denominator"]) == ("fail", 3, 5)
        pass_payload = {**payload, "status": "pass"}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{BV}",
                              json=pass_payload, headers={"If-Match": str(revision + 1)})
        assert response.status_code == 200
        assert response.json()["a8l"]["numerator"] == 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_cli_reviews_import_m4():
    import subprocess
    import sys

    tmp = ROOT / "data" / "_test_w2_cli_reviews"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "bili_radar", "reviews", "import",
             "--run-dir", str(ROOT / "data" / "runs" / M4),
             "--gui-dir", str(tmp), "--quiet"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert data["imported"] == {"language": 10, "quality": 5, "skipped": 0}
        assert (data["a8l"]["numerator"], data["a8l"]["denominator"]) == (4, 5)
        assert (tmp / M4 / "a8l.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
