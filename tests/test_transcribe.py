"""transcribe 命令回归：继承运行、失败归因、真实 CLI 入口、报告 A8。"""

from __future__ import annotations

import json
import shutil
import sys
import wave
from pathlib import Path

import bili_radar.transcribe as transcribe_module
from bili_radar.asr import AsrOptions, transcribe_wav
from bili_radar.cli import main as cli_main
from bili_radar.http import ApiError
from bili_radar.run import Run
from bili_radar.transcribe import TranscribeOptions, prepare_run

ROOT = Path(__file__).resolve().parents[1]


class FakeLimits:
    def snapshot(self) -> dict:
        return {"date": "2026-11-29", "used": 2, "daily_limit": 300, "remaining": 298,
                "stopped": False, "stop_reason": None, "stopped_at": None}


class FakeClient:
    def __init__(self) -> None:
        self.stats = {"requests": 2, "retries": 0, "cache_hits": 0, "blocked": 0,
                      "errors": 0, "bytes": 1024}
        self.limits = FakeLimits()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _video(bvid: str, rank: int, duration: int) -> dict:
    return {"bvid": bvid, "aid": rank, "rank": rank, "title": f"视频{rank}",
            "author": "up", "pubdate_iso": "2026-11-01", "duration_s": duration,
            "play": 10000, "like": 500, "tags": ["AI工具"], "partition": "科技"}


def _source_run(root: Path, videos: list[dict]) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root / "runs", "AI工具", {"days": 30})
    run.write_json("videos.json", {
        "query": {"keyword": "AI工具", "window_begin_iso": "2026-10-28", "window_end_iso": "2026-11-27"},
        "coverage": {"value": "partial", "stop_reason": "limit_reached", "platform_truncated": True},
        "videos": videos,
    })
    for video in videos:
        run.write_json(f"enrich/{video['bvid']}.json", {
            "status": "ok", "stat": {}, "comments": [{"message": "评论", "like": 1}],
            "danmaku": {"total": 3, "peaks": []},
            "pages": [{"page": 1, "cid": 1000 + video["rank"], "duration": video["duration_s"]}],
        })
    return run


def _patch_pipeline(monkeypatch, *, fail: bool = False, segments: int = 14) -> dict:
    calls = {"playurl": 0, "to_wav": 0, "asr": 0}

    def fake_playurl(client, bvid, cid, **kwargs):
        calls["playurl"] += 1
        if fail:
            raise ApiError("network", "CDN 不可达")
        return {"dash": {"audio": [{"id": 30280, "baseUrl": "https://cdn/audio.m4a",
                                    "backupUrl": ["https://cdn2/audio.m4a"],
                                    "bandwidth": 190000}]}}

    def fake_download(client, urls, bvid, **kwargs):
        return b"x" * 4096, urls[0]

    def fake_to_wav(src, dst, **kwargs):
        calls["to_wav"] += 1
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(b"wav")

    def fake_asr(wav, options, *, job_path, out_path):
        calls["asr"] += 1
        return {"ok": True, "device": "cuda", "compute_type": "int8_float16", "language": "zh",
                "segments": [{"start": index * 5.0, "end": index * 5.0 + 4.9,
                              "text": f"第{index}段：" + chr(0xA000 + index) * 20,
                              "avg_logprob": -0.2, "no_speech_prob": 0.01}
                             for index in range(segments)]}

    monkeypatch.setattr(transcribe_module, "playurl", fake_playurl)
    monkeypatch.setattr(transcribe_module, "download_audio", fake_download)
    monkeypatch.setattr(transcribe_module, "to_wav", fake_to_wav)
    monkeypatch.setattr(transcribe_module, "transcribe_wav", fake_asr)
    monkeypatch.setenv("BILI_RADAR_ASR_PYTHON", sys.executable)
    return calls


def test_prepare_run_inherits_ranking_without_touching_source():
    root = ROOT / "data" / "_test_transcribe_inherit"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 90)]
    source = _source_run(root, videos)
    try:
        before = (source.path / "videos.json").read_text(encoding="utf-8")
        run = prepare_run(source, root / "runs", TranscribeOptions())
        assert run.path != source.path
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        assert [video["bvid"] for video in payload["videos"]] == ["BV1000000001", "BV1000000002"]
        assert payload["source_run"] == source.path.name
        assert payload["run_id"] == run.path.name
        assert (run.path / "enrich" / "BV1000000001.json").exists()
        manifest = json.loads((run.path / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["source_run"] == source.path.name
        assert manifest["inherited"]["videos"] == 2
        assert (source.path / "videos.json").read_text(encoding="utf-8") == before
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_transcribe_then_jobs_and_report(monkeypatch):
    root = ROOT / "data" / "_test_transcribe_cli"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 90)]
    source = _source_run(root, videos)
    client = FakeClient()
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: client)
    calls = _patch_pipeline(monkeypatch)
    try:
        code = cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0"])
        assert code == 0, code
        assert client.closed is True
        assert calls["playurl"] == 2 and calls["asr"] == 2

        run = Run(max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime))
        for video in videos:
            transcript = json.loads((run.path / "transcripts" / f"{video['bvid']}.json")
                                    .read_text(encoding="utf-8"))
            assert transcript["source"] == "asr"
            assert transcript["status"] == "ok"
            assert transcript["chars"] > 200
            assert transcript["segments"][0]["page"] == 1
            assert transcript["pages"][0]["coverage"] > 0.5
        manifest = json.loads((run.path / "manifest.json").read_text(encoding="utf-8"))
        assert [entry["stage"] for entry in manifest["executions"]] == ["transcribe"]
        assert manifest["executions"][0]["count"] == 2

        assert cli_main(["analyze", "--run-dir", str(run.path), "--emit-jobs"]) == 0
        job = (run.path / "analysis" / "jobs" / "BV1000000001.final.md").read_text(encoding="utf-8")
        assert "`evidence_level` 必须为 `transcript`" in job
        assert " | P1 " in job
        evidence = json.loads((run.path / "evidence" / "BV1000000001.json").read_text(encoding="utf-8"))
        assert any(item["source"] == "transcript" for item in evidence["items"])

        assert cli_main(["report", "--run-dir", str(run.path)]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A8 文稿覆盖：**2/2" in report
        assert "文稿来自本地 ASR" in report
        acceptance = (run.path / "acceptance.csv").read_text(encoding="utf-8-sig")
        assert "transcript_state" in acceptance and "ok" in acceptance
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_duration_limit_marks_metadata_only(monkeypatch):
    root = ROOT / "data" / "_test_transcribe_limit"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 2400)]
    source = _source_run(root, videos)
    client = FakeClient()
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: client)
    calls = _patch_pipeline(monkeypatch)
    try:
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--max-minutes", "30", "--min-interval", "0"]) == 0
        assert calls["playurl"] == 1
        run = max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime)
        blocked = json.loads((run / "transcripts" / "BV1000000002.json").read_text(encoding="utf-8"))
        assert blocked["source"] == "none"
        assert blocked["status"] == "metadata_only"
        assert blocked["reason"] == "duration_over_limit"
        assert blocked["segments"] == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_default_allows_40min_video(monkeypatch):
    root = ROOT / "data" / "_test_transcribe_default_limit"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 2400)]
    source = _source_run(root, videos)
    client = FakeClient()
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: client)
    _patch_pipeline(monkeypatch)
    try:
        # 默认上限 60 分钟：40 分钟的教程不再被降级为 metadata_only
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0"]) == 0
        run = max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime)
        transcript = json.loads(
            (run / "transcripts" / "BV1000000002.json").read_text(encoding="utf-8"))
        assert transcript["source"] == "asr"
        assert transcript["status"] == "ok"
        assert transcript["segments"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_download_failure_keeps_running(monkeypatch):
    root = ROOT / "data" / "_test_transcribe_fail"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 90)]
    source = _source_run(root, videos)
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
    _patch_pipeline(monkeypatch, fail=True)
    try:
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0"]) == 0
        run = max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime)
        for video in videos:
            transcript = json.loads((run / "transcripts" / f"{video['bvid']}.json")
                                    .read_text(encoding="utf-8"))
            assert transcript["status"] == "metadata_only"
            assert transcript["reason"] == "download_failed"
        assert cli_main(["report", "--run-dir", str(run)]) == 0
        assert "download_failed 2" in (run / "report.md").read_text(encoding="utf-8")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_worker_subprocess_contract(monkeypatch):
    root = ROOT / "data" / "_test_asr_worker"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    stub = root / "stub.py"
    stub.write_text(
        "import argparse, json\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--job'); p.add_argument('--out')\n"
        "a = p.parse_args()\n"
        "job = json.load(open(a.job, encoding='utf-8'))\n"
        "assert job['audio'].endswith('.wav')\n"
        "json.dump({'ok': True, 'device': 'cpu', 'compute_type': 'int8', 'language': 'zh',\n"
        "           'segments': [{'start': 0, 'end': 1.5, 'text': '测试片段',\n"
        "                         'avg_logprob': -0.2, 'no_speech_prob': 0.01}]},\n"
        "          open(a.out, 'w', encoding='utf-8'), ensure_ascii=False)\n",
        encoding="utf-8")
    wav = root / "silence.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 16000)
    monkeypatch.setenv("BILI_RADAR_ASR_CMD", json.dumps([sys.executable, str(stub)]))
    try:
        result = transcribe_wav(wav, AsrOptions(timeout_s=60),
                                job_path=root / "job.json", out_path=root / "out.json")
        assert result["ok"] is True
        assert result["segments"][0]["text"] == "测试片段"
        assert json.loads((root / "job.json").read_text(encoding="utf-8"))["model"] == "medium"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_transcribe_resume_hits_cache(monkeypatch):
    root = ROOT / "data" / "_test_transcribe_cached"
    videos = [_video("BV1000000001", 1, 60), _video("BV1000000002", 2, 90)]
    source = _source_run(root, videos)
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
    calls = _patch_pipeline(monkeypatch)
    try:
        assert cli_main(["transcribe", "--source-run", str(source.path),
                         "--runs-dir", str(root / "runs"), "--state-dir", str(root / "state"),
                         "--min-interval", "0", "--limit", "1"]) == 0
        run = Run(max((root / "runs").iterdir(), key=lambda path: path.stat().st_mtime))
        assert calls["asr"] == 1
        # 续跑同一目录：已有文稿命中缓存，只补第二条
        monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: FakeClient())
        assert cli_main(["transcribe", "--run-dir", str(run.path), "--min-interval", "0"]) == 0
        assert calls["asr"] == 2
        assert len([path for path in (root / "runs").iterdir() if path != source.path]) == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)
