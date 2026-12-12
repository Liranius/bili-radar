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
        suffix = client.get(f"/api/runs/{M4}/videos/{BV}/audio",
                            headers={"range": "bytes=-100"})
        assert suffix.status_code == 206
        audio_file = ROOT / "data" / "runs" / M4 / "audio" / f"{BV}-p1.m4a"
        size = audio_file.stat().st_size
        assert suffix.headers["content-range"] == f"bytes {size - 100}-{size - 1}/{size}"
        assert suffix.content == audio_file.read_bytes()[-100:]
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
                                   "page": 1, "language_revision": 1, "corrections": []},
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
        assert len(summary["denominator_detail"]) == 5
        assert len(summary["numerator_detail"]) == 4
        assert 4 in {row["rank"] for row in summary["denominator_detail"]}
        assert 4 in {row["rank"] for row in summary["excluded_detail"]}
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
        payload = {"classification": "L", "status": "fail", "page": 1,
                   "language_revision": 1, "corrections": []}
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

def test_import_clips_and_noop_save_preserves_basis():
    tmp = ROOT / "data" / "_test_w2_clips"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        row = next(item for item in reviews if item["rank"] == 8)
        quality = row["quality"]
        assert len(quality["clips"]) == 5
        assert [clip["result"] for clip in quality["clips"]] == ["material", "match", "match", "match", "material"]
        assert len(quality["corrections"]) == 2
        assert quality["basis"]
        payload = {key: quality[key] for key in ("classification", "status", "page", "language_revision", "clips", "corrections", "basis")}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{quality['bvid'] if 'bvid' in quality else archive_field("m4Video8")}",
                              json=payload, headers={"If-Match": str(quality["revision"])})
        assert response.status_code == 200
        latest = response.json()["record"]
        assert latest["clips"] == quality["clips"]
        assert latest["corrections"] == quality["corrections"]
        assert latest["basis"] == quality["basis"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_import_rejects_quality_conflict_before_writing():
    import pytest
    from bili_radar.review_import import import_m4
    from bili_radar.reviews import ReviewStore
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_w2_conflict"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        review_data = json.loads((ROOT / "data" / "private-acceptance" / "M4-20261205" / "M4-P1-review.json").read_text(encoding="utf-8"))
        for record in review_data["records"]:
            if record.get("rank") == 8:
                record["quality_review"] = "fail"
        altered = tmp / "review.json"
        altered.parent.mkdir(parents=True)
        altered.write_text(json.dumps(review_data, ensure_ascii=False), encoding="utf-8")
        store = ReviewStore(tmp / "gui")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, review_path=altered)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))

        # 明确 page=0 也不得被默认修正
        for record in review_data["records"]:
            if record.get("rank") == 8:
                record["clip_reviews"][0]["page"] = 0
                record["clip_reviews"][0]["end_s"] = 5.7
        altered.write_text(json.dumps(review_data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, review_path=altered)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_invalid_reviews_are_rejected_without_mutation():
    tmp = ROOT / "data" / "_test_w2_invalid"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        before = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        bad_quality = {
            "classification": "L", "status": "pass", "page": 999,
            "language_revision": 1, "clips": [], "corrections": [], "basis": "invalid",
        }
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=bad_quality, headers={"If-Match": str(rank8["quality"]["revision"])}).status_code == 400
        bad_time = {
            "classification": "L", "status": "pass", "page": 1,
            "language_revision": 1, "clips": [],
            "corrections": [{"start_s": 5, "end_s": 1, "asr": "x", "corrected": "y"}],
            "basis": "invalid",
        }
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=bad_time, headers={"If-Match": str(rank8["quality"]["revision"])}).status_code == 400
        bad_asr = {
            "classification": "L", "status": "pass", "page": 1,
            "language_revision": 1, "clips": [],
            "corrections": [{"start_s": 0, "end_s": 3.72, "asr": "完全不存在", "corrected": "y"}],
            "basis": "invalid",
        }
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=bad_asr, headers={"If-Match": str(rank8["quality"]["revision"])}).status_code == 400
        rank3 = next(item for item in reviews if item["rank"] == 3)
        bad_language = {
            "classification": "M", "page": 999, "basis": "invalid",
            "windows": [{"label": "开头", "start_s": 0, "end_s": 30}],
            "language_span": [9999, -1],
        }
        assert client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                          json=bad_language, headers={"If-Match": str(rank3["language"]["revision"])}).status_code == 400
        bad_span = dict(bad_language, page=1)
        assert client.put(f"/api/runs/{M4}/reviews/language/{BV}",
                          json=bad_span, headers={"If-Match": str(rank3["language"]["revision"])}).status_code == 400
        after = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        assert (after["numerator"], after["denominator"], after["status"]) == (
            before["numerator"], before["denominator"], before["status"])
        current = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        current_rank8 = next(item for item in current if item["rank"] == 8)
        assert current_rank8["quality"]["revision"] == rank8["quality"]["revision"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_invalid_child_pages_do_not_change_a8l():
    tmp = ROOT / "data" / "_test_w2_child_pages"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        revision = rank8["quality"]["revision"]
        pending = {"classification": "L", "status": "pending", "page": 1,
                   "language_revision": 1, "clips": [], "corrections": [], "basis": "pending"}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json=pending, headers={"If-Match": str(revision)})
        assert response.status_code == 200
        pending_revision = response.json()["record"]["revision"]
        assert response.json()["a8l"]["numerator"] == 3
        events = (tmp / "gui" / M4 / "reviews" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        base = {"classification": "L", "status": "pass", "page": 1,
                "language_revision": 1, "clips": [], "corrections": [], "basis": "invalid"}
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json={**base, "page": 0}, headers={"If-Match": str(pending_revision)}).status_code == 400
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json={**base, "clips": [{"id": "x", "page": 999, "start_s": 0, "end_s": 1, "result": "match"}]},
                          headers={"If-Match": str(pending_revision)}).status_code == 400
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json={**base, "corrections": [{"page": 999, "start_s": 0, "end_s": 3.72,
                                                         "asr": archive_field("rawSegment"), "corrected": "x"}]},
                          headers={"If-Match": str(pending_revision)}).status_code == 400
        after = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        current = next(item for item in after if item["rank"] == 8)["quality"]
        assert current["revision"] == pending_revision and current["status"] == "pending"
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 3
        assert len((tmp / "gui" / M4 / "reviews" / "events.jsonl").read_text(encoding="utf-8").splitlines()) == len(events)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_import_rejects_bidirectional_conflicts():
    import pytest
    from bili_radar.review_import import import_m4
    from bili_radar.reviews import ReviewStore
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_w2_conflicts"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        a8l_data = json.loads((ROOT / "data" / "private-acceptance" / "M4-20261205" / "M4-A8-L-recalculation.json").read_text(encoding="utf-8"))
        for record in a8l_data["records"]:
            if record.get("rank") == 8:
                record["in_A8_L_numerator"] = False
        changed_a8l = tmp / "a8l.json"
        changed_a8l.parent.mkdir(parents=True)
        changed_a8l.write_text(json.dumps(a8l_data, ensure_ascii=False), encoding="utf-8")
        store = ReviewStore(tmp / "gui")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, a8l_path=changed_a8l)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))

        shutil.rmtree(tmp, ignore_errors=True)
        review_data = json.loads((ROOT / "data" / "private-acceptance" / "M4-20261205" / "M4-P1-review.json").read_text(encoding="utf-8"))
        for record in review_data["records"]:
            if record.get("rank") == 2:
                record["classification"] = "M"
                record["language_span"] = [0, 171]
        changed_review = tmp / "review.json"
        changed_review.parent.mkdir(parents=True)
        changed_review.write_text(json.dumps(review_data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, review_path=changed_review)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_non_integer_pages_rejected():
    tmp = ROOT / "data" / "_test_w2_fractional_pages"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        revision = rank8["quality"]["revision"]
        pending = {"classification": "L", "status": "pending", "page": 1,
                   "language_revision": 1, "clips": [], "corrections": [], "basis": "pending"}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json=pending, headers={"If-Match": str(revision)})
        assert response.status_code == 200
        pending_revision = response.json()["record"]["revision"]
        assert response.json()["a8l"]["numerator"] == 3
        base = {"classification": "L", "status": "pass", "page": 1.5,
                "language_revision": 1, "clips": [], "corrections": [], "basis": "bad"}
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=base, headers={"If-Match": str(pending_revision)}).status_code == 400
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json={**base, "page": 1, "clips": [{"id": "x", "page": 1.5,
                                  "start_s": 0, "end_s": 1, "result": "match"}]},
                          headers={"If-Match": str(pending_revision)}).status_code == 400
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json={**base, "page": 1, "corrections": [{"page": 1.5, "start_s": 0,
                                  "end_s": 3.72, "asr": archive_field("rawSegment"), "corrected": "x"}]},
                          headers={"If-Match": str(pending_revision)}).status_code == 400
        current = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                       if item["rank"] == 8)["quality"]
        assert current["revision"] == pending_revision and current["status"] == "pending"
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_language_change_invalidates_old_quality():
    tmp = ROOT / "data" / "_test_w2_language_change"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        revision = rank8["language"]["revision"]
        windows = rank8["language"]["windows"]
        n_payload = {"classification": "N", "page": 1, "windows": windows}
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json=n_payload, headers={"If-Match": str(revision)}).status_code == 200
        l_payload = {"classification": "L", "page": 1, "windows": windows,
                     "language_span": [0, 741]}
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json=l_payload, headers={"If-Match": str(revision + 1)}).status_code == 200
        summary = client.get(f"/api/runs/{M4}/metrics/a8l").json()
        assert (summary["numerator"], summary["denominator"]) == (3, 5)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_import_rejects_bad_clip_atomically():
    import pytest
    from bili_radar.review_import import import_m4
    from bili_radar.reviews import ReviewStore
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_w2_clip_atomic"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        review_data = json.loads((ROOT / "data" / "private-acceptance" / "M4-20261205" / "M4-P1-review.json").read_text(encoding="utf-8"))
        for record in review_data["records"]:
            if record.get("rank") == 8:
                record["clip_reviews"][0]["end_s"] = -1
        altered = tmp / "review.json"
        altered.parent.mkdir(parents=True)
        altered.write_text(json.dumps(review_data, ensure_ascii=False), encoding="utf-8")
        store = ReviewStore(tmp / "gui")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, review_path=altered)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))

        for record in review_data["records"]:
            if record.get("rank") == 8:
                record["clip_reviews"][0]["page"] = 0
                record["clip_reviews"][0]["end_s"] = 5.7
        altered.write_text(json.dumps(review_data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError):
            import_m4(Run(ROOT / "data" / "runs" / M4), store, review_path=altered)
        assert not (tmp / "gui").exists() or not list((tmp / "gui").rglob("*.json"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_import_rolls_back_mid_write_failure():
    import pytest
    from bili_radar.review_import import import_m4
    from bili_radar.reviews import ReviewStore
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_w2_import_rollback"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = Run(ROOT / "data" / "runs" / M4)
        store = ReviewStore(tmp / "gui")
        # 导入前已有的一条复核记录必须保留
        store.append(run.path.name, run.path, "language", archive_field("m4Video3"), {
            "classification": "L", "page": 1,
            "windows": [{"label": "开头", "start_s": 0, "end_s": 30}],
            "basis": "pre-existing",
        })
        before_file = store.review_path(run.path.name, "language", archive_field("m4Video3")).read_bytes()
        before_events = store.events_path(run.path.name).read_bytes()
        original = store.append
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 3:
                raise OSError("simulated write failure")
            return original(*args, **kwargs)

        store.append = flaky
        with pytest.raises(OSError):
            import_m4(run, store)
        assert calls["n"] == 3
        assert store.review_path(run.path.name, "language", archive_field("m4Video3")).read_bytes() == before_file
        assert store.events_path(run.path.name).read_bytes() == before_events
        assert not list((tmp / "gui" / M4 / "reviews" / "transcript").glob("*.json"))
        store.append = original
        imported = import_m4(run, store)
        assert imported["language"] + imported["quality"] > 0
        assert store.latest(run.path.name, "transcript", archive_field("m4Video8"))["status"] == "pass"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_quality_requires_current_language_stage_and_page():
    tmp = ROOT / "data" / "_test_w2_quality_stage"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        quality = {"classification": "L", "status": "pass", "page": 1,
                   "clips": [], "corrections": [], "basis": "x"}
        # 未分类时禁止质量写入
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=quality, headers={"If-Match": "0"}).status_code == 400
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        language_revision = rank8["language"]["revision"]
        windows = rank8["language"]["windows"]
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json={"classification": "N", "page": 1, "windows": windows},
                          headers={"If-Match": str(language_revision)}).status_code == 200
        quality_revision = rank8["quality"]["revision"]
        n_response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                                json={**quality, "language_revision": language_revision + 1},
                                headers={"If-Match": str(quality_revision)})
        assert n_response.status_code == 400
        assert "L/M" in n_response.json()["error"]["message"]
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json={"classification": "L", "page": 1, "windows": windows},
                          headers={"If-Match": str(language_revision + 1)}).status_code == 200
        page_response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                                   json={**quality, "page": 2, "language_revision": language_revision + 2},
                                   headers={"If-Match": str(quality_revision)})
        assert page_response.status_code == 400
        assert "分 P" in page_response.json()["error"]["message"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_stale_quality_revision_rejected():
    tmp = ROOT / "data" / "_test_w2_stale_quality"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        language_revision = rank8["language"]["revision"]
        windows = rank8["language"]["windows"]
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json={"classification": "N", "page": 1, "windows": windows},
                          headers={"If-Match": str(language_revision)}).status_code == 200
        assert client.put(f"/api/runs/{M4}/reviews/language/{RANK_8}",
                          json={"classification": "L", "page": 1, "windows": windows},
                          headers={"If-Match": str(language_revision + 1)}).status_code == 200
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 3
        review_row = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                          if item["rank"] == 8)
        assert review_row["quality_effective"] is False
        assert review_row["quality_current_status"] == "pending"
        videos = client.get(f"/api/runs/{M4}/videos").json()["videos"]
        assert next(item for item in videos if item["bvid"] == archive_field("m4Video8"))["review_status"] == "language_done"
        pending_rows = client.get(f"/api/runs/{M4}/videos?filter=review").json()["videos"]
        assert archive_field("m4Video8") in {item["bvid"] for item in pending_rows}
        detail = client.get(f"/api/runs/{M4}/videos/{RANK_8}").json()
        assert detail["review"]["quality_current_status"] == "pending"
        events = (tmp / "gui" / M4 / "reviews" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        quality_revision = rank8["quality"]["revision"]
        stale = {"classification": "L", "status": "pass", "page": 1,
                 "language_revision": language_revision, "clips": [], "corrections": [], "basis": "stale"}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json=stale, headers={"If-Match": str(quality_revision)})
        assert response.status_code == 409
        current = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                       if item["rank"] == 8)["quality"]
        assert current["revision"] == quality_revision
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 3
        assert len((tmp / "gui" / M4 / "reviews" / "events.jsonl").read_text(encoding="utf-8").splitlines()) == len(events)
        fresh = {**stale, "language_revision": language_revision + 2}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json=fresh, headers={"If-Match": str(quality_revision)})
        assert response.status_code == 200
        assert response.json()["a8l"]["numerator"] == 4
        assert response.json()["record"]["language_revision"] == language_revision + 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_import_does_not_rollback_concurrent_manual_save():
    import threading
    from fastapi.testclient import TestClient
    from bili_radar.review_import import import_m4
    from bili_radar.run import Run

    tmp = ROOT / "data" / "_test_w2_import_concurrent"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        other = TestClient(client.app)
        other.get("/api/session?token=test-token")
        store = client.app.state.reviews
        run = Run(ROOT / "data" / "runs" / M4)
        videos = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))["videos"]
        bvid = next(item["bvid"] for item in videos if item["rank"] == 10)
        original = store.append
        ready = threading.Event()
        release = threading.Event()
        calls = {"n": 0}
        captured = {}

        def flaky(*args, **kwargs):
            if threading.current_thread().name != "ImportThread":
                return original(*args, **kwargs)
            calls["n"] += 1
            result = original(*args, **kwargs)
            if calls["n"] == 1:
                ready.set()
                release.wait(5)
            if calls["n"] == 2:
                raise OSError("simulated import failure")
            return result

        store.append = flaky

        def do_import():
            try:
                import_m4(run, store)
            except Exception as error:
                captured["error"] = error

        thread = threading.Thread(target=do_import, name="ImportThread")
        thread.start()
        assert ready.wait(5)
        payload = {"classification": "L", "page": 1, "basis": "concurrent manual save",
                   "windows": [{"label": "开头", "start_s": 0, "end_s": 30}]}
        result = {}

        def save():
            response = other.put(f"/api/runs/{M4}/reviews/language/{bvid}", json=payload,
                                 headers={"If-Match": "0"})
            result["status"] = response.status_code

        saver = threading.Thread(target=save)
        saver.start()
        saver.join(0.2)
        assert saver.is_alive(), result
        release.set()
        thread.join(10)
        saver.join(10)
        assert isinstance(captured.get("error"), OSError)
        assert result.get("status") == 200
        stored = store.latest(run.path.name, "language", bvid)
        assert stored and stored["basis"] == "concurrent manual save"
        store.append = original
        imported = import_m4(run, store)
        assert imported["language"] + imported["quality"] > 0
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_cli_import_does_not_rollback_web_save_cross_process():
    import os
    import subprocess
    import sys
    import threading
    import time
    from fastapi.testclient import TestClient

    tmp = ROOT / "data" / "_test_w2_cross_process"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        other = TestClient(client.app)
        other.get("/api/session?token=test-token")
        run = ROOT / "data" / "runs" / M4
        videos = json.loads((run / "videos.json").read_text(encoding="utf-8"))["videos"]
        bvid = next(item["bvid"] for item in videos if item["rank"] == 10)
        ready = tmp / "ready"
        release = tmp / "release"
        error = tmp / "error"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        worker = subprocess.Popen([
            sys.executable, str(ROOT / "tests" / "_w2_import_worker.py"),
            "--run-dir", str(run), "--gui-dir", str(tmp / "gui"),
            "--ready", str(ready), "--release", str(release), "--error", str(error),
        ], env=env)
        deadline = time.time() + 15
        while not ready.exists() and time.time() < deadline:
            time.sleep(0.05)
        assert ready.exists()
        payload = {"classification": "N", "page": 1, "basis": "cross-process manual save",
                   "windows": [{"label": "开头", "start_s": 0, "end_s": 30}]}
        result = {}

        def save():
            response = other.put(f"/api/runs/{M4}/reviews/language/{bvid}", json=payload,
                                 headers={"If-Match": "0"})
            result["status"] = response.status_code
            result["body"] = response.json()

        saver = threading.Thread(target=save)
        saver.start()
        saver.join(0.3)
        assert saver.is_alive(), result
        release.write_text("go", encoding="utf-8")
        worker.wait(timeout=15)
        saver.join(15)
        assert result.get("status") == 200, result
        assert "PermissionError" in error.read_text(encoding="utf-8") or "OSError" in error.read_text(encoding="utf-8")
        stored = client.app.state.reviews.latest(M4, "language", bvid)
        assert stored and stored["basis"] == "cross-process manual save"
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        assert client.get(f"/api/runs/{M4}/metrics/a8l").json()["numerator"] == 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_pending_quality_is_not_marked_done():
    tmp = ROOT / "data" / "_test_w2_pending_state"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        reviews = client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
        rank8 = next(item for item in reviews if item["rank"] == 8)
        quality_revision = rank8["quality"]["revision"]
        quality = {"classification": "L", "status": "pending", "page": 1,
                   "language_revision": 1, "clips": [], "corrections": [], "basis": "pending"}
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json=quality, headers={"If-Match": str(quality_revision)})
        assert response.status_code == 200
        assert response.json()["a8l"]["numerator"] == 3
        row = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                   if item["rank"] == 8)
        assert row["quality_effective"] is True
        assert row["quality_current_status"] == "pending"
        videos = client.get(f"/api/runs/{M4}/videos").json()["videos"]
        assert next(item for item in videos if item["bvid"] == archive_field("m4Video8"))["review_status"] == "language_done"
        pending = client.get(f"/api/runs/{M4}/videos?filter=review").json()["videos"]
        assert archive_field("m4Video8") in {item["bvid"] for item in pending}
        assert client.get(f"/api/runs/{M4}/videos/{RANK_8}").json()["review"]["status"] == "pending"
        pass_payload = {**quality, "status": "pass", "basis": "restored"}
        assert client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                          json=pass_payload, headers={"If-Match": str(quality_revision + 1)}).json()["a8l"]["numerator"] == 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_quality_requires_language_revision():
    tmp = ROOT / "data" / "_test_w2_language_revision_required"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        rank8 = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                     if item["rank"] == 8)
        response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                              json={"classification": "L", "status": "pass", "page": 1,
                                    "clips": [], "corrections": []},
                              headers={"If-Match": str(rank8["quality"]["revision"])})
        assert response.status_code == 400
        assert "language_revision" in response.json()["error"]["message"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_invalid_reason_messages_are_specific():
    tmp = ROOT / "data" / "_test_w2_error_reasons"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        client = _client(tmp)
        assert client.post(f"/api/runs/{M4}/reviews/import").status_code == 200
        rank8 = next(item for item in client.get(f"/api/runs/{M4}/reviews").json()["reviews"]
                     if item["rank"] == 8)
        revision = rank8["quality"]["revision"]
        base = {"classification": "L", "status": "pass", "page": 1,
                "language_revision": 1, "clips": [], "corrections": [], "basis": "x"}

        def error(payload):
            response = client.put(f"/api/runs/{M4}/reviews/transcript/{RANK_8}",
                                  json=payload, headers={"If-Match": str(revision)})
            assert response.status_code == 400
            return response.json()["error"]["message"]

        assert "分 P" in error({**base, "page": 999})
        assert "子记录分 P" in error({**base, "clips": [{"page": 999, "start_s": 0, "end_s": 1, "result": "match"}]})
        assert "子记录分 P" in error({**base, "corrections": [{"page": 999, "start_s": 0, "end_s": 3.72, "asr": "x", "corrected": "y"}]})
        assert "校订时间" in error({**base, "corrections": [{"start_s": 5, "end_s": 1, "asr": "x", "corrected": "y"}]})
        assert "校订原句" in error({**base, "corrections": [{"start_s": 0, "end_s": 3.72, "asr": "不存在", "corrected": "y"}]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def test_run_lock_releases_thread_after_open_failure():
    import pytest
    import threading
    from bili_radar.reviews import ReviewStore

    tmp = ROOT / "data" / "_test_w2_lock_failure"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        store = ReviewStore(tmp / "gui")
        lock = store.run_lock("test-run")
        original = lock._open_locked

        def fail_open():
            raise PermissionError("simulated lock open failure")

        lock._open_locked = fail_open
        with pytest.raises(PermissionError):
            with lock:
                pass
        lock._open_locked = original
        acquired = []
        worker = threading.Thread(target=lambda: acquired.append(lock.__enter__()) or lock.__exit__(None, None, None))
        worker.start()
        worker.join(2)
        assert not worker.is_alive()
        assert acquired
        assert lock.depth == 0
        assert lock.handle is None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
