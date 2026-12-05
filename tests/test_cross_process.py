"""独立进程命令级回归：emit-jobs → collect → report。"""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]
BV = "BV1000000001"
BV2 = "BV1000000002"


def _run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-m", "bili_radar", *args], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", env=env)


def _make_transcript_run(root: Path) -> Run:
    run = Run.create(root / "runs", "跨进程", {})
    run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
        {"bvid": BV, "title": "【测试昵称甲乙丙】AI 实践，李四 推荐",
         "author": "测试昵称甲乙丙", "duration_s": 60, "play": 100, "like": 10,
         "tags": [], "partition": "测试"},
        {"bvid": BV2, "title": "视频B", "author": "李四", "duration_s": 60,
         "play": 100, "like": 10, "tags": [], "partition": "测试"},
    ]})
    run.write_json(f"transcripts/{BV}.json", {
        "source": "asr", "status": "ok", "chars": 20,
        "pages": [{"page": 1, "source": "asr", "duration_s": 60.0}],
        "segments": [{"page": 1, "start": 0.0, "end": 5.0,
                      "text": "大家好我是测试昵称甲乙丙，@张三 也在，今天聊 AI。"}],
    })
    run.write_json(f"enrich/{BV}.json", {
        "comments": [{"message": "测试昵称甲乙丙 讲得清楚", "like": 3, "rpid": 1}],
        "danmaku": {"total": 2, "peaks": [{"start_s": 0, "end_s": 30, "count": 2,
                                           "samples": [{"t": 1.0, "text": "测试昵称甲乙丙 说得对"}]}]},
    })
    return run


def _analysis_from_evidence(run: Run) -> dict:
    evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
    items = {item["source"]: item for item in evidence["items"]}
    title = items["title"]
    transcript = next(item for item in evidence["items"] if item["source"] == "transcript")
    data = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
    data["bvid"] = BV
    data["evidence_level"] = "transcript"
    data["meta"]["title"] = title["sent_text"]
    data["highlights"] = [
        {"claim_type": "title_claim", "evidence_source": "title", "verification": "verified",
         "evidence_id": title["id"], "quote": title["sent_text"], "type": "insight",
         "strength": 3, "why": "标题"},
        {"claim_type": "transcript_observation", "evidence_source": "transcript",
         "verification": "verified", "evidence_id": transcript["id"],
         "quote": transcript["sent_text"],
         "time_anchor": {"page": transcript["page"], "start_s": transcript["start_s"],
                         "end_s": transcript["end_s"]},
         "type": "insight", "strength": 3, "why": "口播"},
    ]
    data["hook"] = {
        "claim_type": "transcript_observation", "evidence_source": "transcript",
        "verification": "verified", "evidence_id": transcript["id"],
        "quote": transcript["sent_text"],
        "time_anchor": {"page": transcript["page"], "start_s": transcript["start_s"],
                        "end_s": transcript["end_s"]},
        "type": ["story"], "why": "脱敏口播开场",
    }
    data["scores"]["hook"] = 7
    return data


def test_cross_process_redaction_and_collect():
    root = ROOT / "data" / "_test_cross_process"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = _make_transcript_run(root)
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        job = (run.path / "analysis" / "jobs" / f"{BV}.final.md").read_text(encoding="utf-8")
        evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
        for name in ("测试昵称甲乙丙", "李四", "张三"):
            assert name not in job
            for item in evidence["items"]:
                assert name not in item["sent_text"]
        for name in ("测试昵称甲乙丙", "李四"):
            assert any(redaction.get("original") == name
                       for item in evidence["items"] for redaction in item.get("redactions") or [])
        assert any(redaction.get("original") == "@张三"
                   for item in evidence["items"] for redaction in item.get("redactions") or [])
        run.write_json(f"analysis/out/{BV}.json", _analysis_from_evidence(run))
        collected = _run("analyze", "--run-dir", str(run.path), "--collect")
        assert collected.returncode == 0, collected.stdout + collected.stderr
        assert "通过 1 条" in collected.stdout
        assert "单条引文失败 0 条" in collected.stdout
        analysis = json.loads((run.path / "analysis" / f"{BV}.json").read_text(encoding="utf-8"))
        transcript_claim = next(claim for claim in analysis["highlights"]
                                if claim["claim_type"] == "transcript_observation")
        assert transcript_claim["quote"] == "大家好我是测试昵称甲乙丙，@张三 也在，今天聊 AI。"
        assert transcript_claim["time_anchor"] == {"page": 1, "start_s": 0.0, "end_s": 5.0}
        assert analysis["hook"]["quote"] == transcript_claim["quote"]
        assert analysis["hook"]["verification"] == "verified"

        reported = _run("report", "--run-dir", str(run.path), "--format", "md,csv,jsonl")
        assert reported.returncode == 0, reported.stdout + reported.stderr
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A4 非标题证据：**1/2**" in report
        jsonl = [json.loads(line) for line in
                 (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert any(claim["claim_type"] == "transcript_observation"
                   for claim in jsonl[0]["highlights"])
        for relative in ("report.md", "summary.csv", "analysis.jsonl", "events.jsonl"):
            text = (run.path / relative).read_text(encoding="utf-8")
            for name in ("测试昵称甲乙丙", "李四", "张三"):
                assert name not in text, relative

        # 独立进程内真实修改源文稿：旧证据必须被识别为过期
        transcript = json.loads((run.path / "transcripts" / f"{BV}.json").read_text(encoding="utf-8"))
        transcript["segments"][0]["text"] = "文稿已经改了，不再是原来的句子。"
        run.write_json(f"transcripts/{BV}.json", transcript)
        stale = _run("analyze", "--run-dir", str(run.path), "--collect")
        assert stale.returncode == 0
        assert "整份拒绝 1 条" in stale.stdout
        rejected = json.loads((run.path / "rejected" / f"{BV}.json").read_text(encoding="utf-8"))
        assert any(issue["path"] == "$.evidence" for issue in rejected["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_transcript_only_claim_survives():
    root = ROOT / "data" / "_test_cross_process_transcript_only"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = _make_transcript_run(root)
        payload = json.loads((run.path / "videos.json").read_text(encoding="utf-8"))
        payload["videos"] = [video for video in payload["videos"] if video["bvid"] == BV]
        run.write_json("videos.json", payload)
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        data = _analysis_from_evidence(run)
        transcript_claim = next(claim for claim in data["highlights"]
                                if claim["claim_type"] == "transcript_observation")
        data["highlights"] = [transcript_claim]
        data["hook"] = None
        run.write_json(f"analysis/out/{BV}.json", data)
        collected = _run("analyze", "--run-dir", str(run.path), "--collect")
        assert collected.returncode == 0, collected.stdout + collected.stderr
        assert "通过 1 条" in collected.stdout
        assert "单条引文失败 0 条" in collected.stdout
        assert _run("report", "--run-dir", str(run.path), "--format", "md,jsonl").returncode == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "A4 非标题证据：**1/1**" in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_short_name_identity_context():
    root = ROOT / "data" / "_test_cross_process_short"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "短名", {})
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": BV, "title": "UP主：鹳｜新手教程", "author": "鹳",
             "duration_s": 60, "play": 100, "like": 10, "tags": [], "partition": "测试"}]})
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        job = (run.path / "analysis" / "jobs" / f"{BV}.final.md").read_text(encoding="utf-8")
        evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
        assert "UP主：鹳" not in job
        assert "UP主：鹳" not in evidence["items"][0]["sent_text"]
        assert any(redaction.get("original") == "鹳"
                   for item in evidence["items"] for redaction in item.get("redactions") or [])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_short_identity_full_chain():
    cases = [
        ("王", "UP主：王｜王者荣耀新手教程", "王者荣耀新手教程", "UP主：王"),
        ("鹳", "作者：鹳｜新手教程，鹳鸟飞过", "鹳鸟飞过", "作者：鹳"),
    ]
    for index, (name, text, ordinary, identity) in enumerate(cases):
        root = ROOT / "data" / f"_test_cross_process_short_full_{index}"
        shutil.rmtree(root, ignore_errors=True)
        try:
            run = Run.create(root / "runs", "短名", {})
            run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
                {"bvid": BV, "title": text, "author": name, "duration_s": 60,
                 "play": 100, "like": 10, "tags": [], "partition": "测试"}]})
            segments = [{"page": 1, "start": 0.0, "end": 5.0, "text": text}]
            for fill in range(9):
                segments.append({"page": 1, "start": 5.0 + fill * 5.0,
                                 "end": 10.0 + fill * 5.0,
                                 "text": "补充内容" + chr(0xA000 + fill) * 20})
            run.write_json(f"transcripts/{BV}.json", {
                "source": "asr", "status": "ok", "chars": sum(len(item["text"]) for item in segments),
                "pages": [{"page": 1, "source": "asr", "duration_s": 60.0}],
                "segments": segments,
            })
            assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
            job = (run.path / "analysis" / "jobs" / f"{BV}.final.md").read_text(encoding="utf-8")
            assert identity not in job
            assert ordinary in job
            assert "[UP短1]" in job

            evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
            transcript_item = next(item for item in evidence["items"]
                                   if item["source"] == "transcript")
            expected = transcript_item["original_text"]
            assert ordinary in expected
            run.write_json(f"analysis/out/{BV}.json", _analysis_from_evidence(run))
            collected = _run("analyze", "--run-dir", str(run.path), "--collect")
            assert collected.returncode == 0, collected.stdout + collected.stderr
            assert "通过 1 条" in collected.stdout
            assert "单条引文失败 0 条" in collected.stdout
            analysis = json.loads((run.path / "analysis" / f"{BV}.json").read_text(encoding="utf-8"))
            claim = next(item for item in analysis["highlights"]
                         if item["claim_type"] == "transcript_observation")
            assert claim["quote"] == expected
            assert claim["time_anchor"] == {"page": transcript_item["page"],
                                            "start_s": transcript_item["start_s"],
                                            "end_s": transcript_item["end_s"]}
            assert _run("report", "--run-dir", str(run.path), "--format", "md,csv,jsonl").returncode == 0
            report = (run.path / "report.md").read_text(encoding="utf-8")
            jsonl = (run.path / "analysis.jsonl").read_text(encoding="utf-8")
            assert identity not in report and identity not in jsonl
            assert ordinary in report and ordinary in jsonl
            assert "A4 非标题证据：**1/1**" in report

            transcript = json.loads((run.path / "transcripts" / f"{BV}.json").read_text(encoding="utf-8"))
            transcript["segments"][0]["text"] = text + "（已修改）"
            run.write_json(f"transcripts/{BV}.json", transcript)
            stale = _run("analyze", "--run-dir", str(run.path), "--collect")
            assert stale.returncode == 0
            assert "整份拒绝 1 条" in stale.stdout
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_cross_process_partial_quote_and_cross_segment_identity():
    root = ROOT / "data" / "_test_cross_process_partial"
    shutil.rmtree(root, ignore_errors=True)
    try:
        name, title = "王", "UP主：王｜王者荣耀新手教程"
        run = Run.create(root / "runs", "部分引文", {})
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": BV, "title": title, "author": name, "duration_s": 60,
             "play": 100, "like": 10, "tags": [], "partition": "测试"}]})
        segments = [{"page": 1, "start": 0.0, "end": 2.0, "text": "UP主："},
                    {"page": 1, "start": 2.0, "end": 7.0, "text": "王｜王者荣耀新手教程"}]
        for fill in range(8):
            segments.append({"page": 1, "start": 7.0 + fill * 5.0,
                             "end": 12.0 + fill * 5.0,
                             "text": "补充内容" + chr(0xA000 + fill) * 20})
        run.write_json(f"transcripts/{BV}.json", {
            "source": "asr", "status": "ok",
            "chars": sum(len(item["text"]) for item in segments),
            "pages": [{"page": 1, "source": "asr", "duration_s": 60.0}],
            "segments": segments,
        })
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
        title_item = next(item for item in evidence["items"] if item["source"] == "title")
        transcript_item = next(item for item in evidence["items"]
                               if item["source"] == "transcript")
        title_quote = "[UP短1]｜王者荣耀新手教程"
        transcript_quote = transcript_item["sent_text"].split("UP主：", 1)[-1].strip()
        assert title_quote in title_item["sent_text"]
        assert transcript_quote.startswith("[UP短1]")
        data = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
        data["bvid"] = BV
        data["evidence_level"] = "transcript"
        data["meta"]["title"] = title_item["sent_text"]
        data["highlights"] = [
            {"claim_type": "title_claim", "evidence_source": "title",
             "verification": "verified", "evidence_id": title_item["id"],
             "quote": title_quote, "type": "insight", "strength": 3, "why": "标题部分引文"},
            {"claim_type": "transcript_observation", "evidence_source": "transcript",
             "verification": "verified", "evidence_id": transcript_item["id"],
             "quote": transcript_quote,
             "time_anchor": {"page": transcript_item["page"],
                             "start_s": transcript_item["start_s"],
                             "end_s": transcript_item["end_s"]},
             "type": "insight", "strength": 3, "why": "跨段部分引文"},
        ]
        data["hook"] = {
            "claim_type": "transcript_observation", "evidence_source": "transcript",
            "verification": "verified", "evidence_id": transcript_item["id"],
            "quote": transcript_quote,
            "time_anchor": {"page": transcript_item["page"],
                            "start_s": transcript_item["start_s"],
                            "end_s": transcript_item["end_s"]},
            "type": ["story"], "why": "跨段 Hook",
        }
        data["scores"]["hook"] = 7
        run.write_json(f"analysis/out/{BV}.json", data)
        collected = _run("analyze", "--run-dir", str(run.path), "--collect")
        assert collected.returncode == 0, collected.stdout + collected.stderr
        assert "通过 1 条" in collected.stdout
        assert "单条引文失败 0 条" in collected.stdout
        analysis = json.loads((run.path / "analysis" / f"{BV}.json").read_text(encoding="utf-8"))
        transcript_claim = next(item for item in analysis["highlights"]
                                if item["claim_type"] == "transcript_observation")
        assert transcript_claim["quote"].startswith("王｜")
        assert analysis["hook"]["quote"].startswith("王｜")
        assert _run("report", "--run-dir", str(run.path), "--format", "md,csv,jsonl").returncode == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        jsonl = [json.loads(line) for line in
                 (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        assert "A4 非标题证据：**1/1**" in report
        assert title_quote in report and title_quote in json.dumps(jsonl, ensure_ascii=False)
        assert transcript_quote in report and transcript_quote in json.dumps(jsonl, ensure_ascii=False)
        assert "[UP短1]" in report and "[UP短1]" in json.dumps(jsonl, ensure_ascii=False)
        assert "UP主：王" not in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_duplicate_substring_positions():
    root = ROOT / "data" / "_test_cross_process_duplicate"
    shutil.rmtree(root, ignore_errors=True)
    try:
        name = "王"
        text = "游戏王｜新手教程，作者：王｜新手教程"
        run = Run.create(root / "runs", "重复子串", {})
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": BV, "title": text, "author": name, "duration_s": 60,
             "play": 100, "like": 10, "tags": [], "partition": "测试"}]})
        segments = [{"page": 1, "start": 0.0, "end": 5.0, "text": text}]
        for fill in range(9):
            segments.append({"page": 1, "start": 5.0 + fill * 5.0,
                             "end": 10.0 + fill * 5.0,
                             "text": "补充内容" + chr(0xA000 + fill) * 20})
        run.write_json(f"transcripts/{BV}.json", {
            "source": "asr", "status": "ok",
            "chars": sum(len(item["text"]) for item in segments),
            "pages": [{"page": 1, "source": "asr", "duration_s": 60.0}],
            "segments": segments,
        })
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
        title_item = next(item for item in evidence["items"] if item["source"] == "title")
        transcript_item = next(item for item in evidence["items"]
                               if item["source"] == "transcript")
        assert "游戏王｜新手教程" in title_item["sent_text"]
        assert "作者：[UP短1]｜新手教程" in title_item["sent_text"]
        data = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
        data["bvid"] = BV
        data["evidence_level"] = "transcript"
        data["meta"]["title"] = title_item["sent_text"]
        data["highlights"] = [
            {"claim_type": "title_claim", "evidence_source": "title",
             "verification": "verified", "evidence_id": title_item["id"],
             "quote": "[UP短1]", "type": "insight", "strength": 3, "why": "占位符边界"},
            {"claim_type": "transcript_observation", "evidence_source": "transcript",
             "verification": "verified", "evidence_id": transcript_item["id"],
             "quote": "王｜新手教程",
             "time_anchor": {"page": transcript_item["page"],
                             "start_s": transcript_item["start_s"],
                             "end_s": transcript_item["end_s"]},
             "type": "insight", "strength": 3, "why": "普通文字"},
        ]
        data["hook"] = {
            "claim_type": "transcript_observation", "evidence_source": "transcript",
            "verification": "verified", "evidence_id": transcript_item["id"],
            "quote": "[UP短1]｜新手教 程",
            "time_anchor": {"page": transcript_item["page"],
                            "start_s": transcript_item["start_s"],
                            "end_s": transcript_item["end_s"]},
            "type": ["story"], "why": "身份昵称位置",
        }
        data["scores"]["hook"] = 7
        run.write_json(f"analysis/out/{BV}.json", data)
        collected = _run("analyze", "--run-dir", str(run.path), "--collect")
        assert collected.returncode == 0, collected.stdout + collected.stderr
        assert "单条引文失败 0 条" in collected.stdout
        assert _run("report", "--run-dir", str(run.path), "--format", "md,csv,jsonl").returncode == 0
        jsonl = [json.loads(line) for line in
                 (run.path / "analysis.jsonl").read_text(encoding="utf-8").splitlines() if line]
        record = jsonl[0]
        assert record["highlights"][0]["quote"] == "[UP短1]"
        assert record["highlights"][1]["quote"] == "王｜新手教程"
        assert record["hook"]["quote"] == "[UP短1]｜新手教程"
        report = (run.path / "report.md").read_text(encoding="utf-8")
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
                for line in report.splitlines() if line.startswith(f"| {BV} |")]
        assert any(cells[2] == "hook" and cells[5] == "[UP短1]｜新手教程"
                   for cells in rows if len(cells) >= 7)
        assert any(cells[2] == "title_claim" and cells[5] == "[UP短1]"
                   for cells in rows if len(cells) >= 7)
        assert any(cells[2] == "transcript_observation" and cells[5] == "王｜新手教程"
                   for cells in rows if len(cells) >= 7)
        assert "A3 结构校验：**1/1**" in report
        with (run.path / "acceptance.csv").open(encoding="utf-8-sig", newline="") as handle:
            acceptance = list(csv.DictReader(handle))
        assert acceptance[0]["schema_valid"] == "True"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_unverifiable_evidence_is_rejected():
    cases = ("control", "missing", "empty", "mapping_missing", "mapping_wrong")
    for case in cases:
        root = ROOT / "data" / f"_test_cross_process_evidence_{case}"
        shutil.rmtree(root, ignore_errors=True)
        try:
            run = Run.create(root / "runs", "证据", {})
            title = "UP主：王｜王者荣耀新手教程"
            run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
                {"bvid": BV, "title": title, "author": "王", "duration_s": 60,
                 "play": 100, "like": 10, "tags": [], "partition": "测试"}]})
            assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
            evidence_path = run.path / "evidence" / f"{BV}.json"
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            title_item = next(item for item in evidence["items"] if item["source"] == "title")
            data = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
            data["bvid"] = BV
            data["meta"]["title"] = title_item["sent_text"]
            data["highlights"][0]["quote"] = title_item["sent_text"]
            run.write_json(f"analysis/out/{BV}.json", data)
            if case == "missing":
                title_item.pop("original_text", None)
            elif case == "empty":
                title_item["original_text"] = ""
            elif case == "mapping_missing":
                title_item.pop("redactions", None)
            elif case == "mapping_wrong":
                title_item["redactions"] = [{"original": "李", "sent": "[UP短1]"}]
            if case != "control":
                evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
            collected = _run("analyze", "--run-dir", str(run.path), "--collect")
            assert collected.returncode == 0, collected.stdout + collected.stderr
            if case == "control":
                assert "通过 1 条" in collected.stdout
                assert (run.path / "analysis" / f"{BV}.json").exists()
                continue
            assert "通过 0 条" in collected.stdout
            assert not (run.path / "analysis" / f"{BV}.json").exists()
            assert any((run.path / kind / f"{BV}.json").exists()
                       for kind in ("rejected", "insufficient"))
            assert _run("report", "--run-dir", str(run.path), "--format", "md,jsonl").returncode == 0
            report = (run.path / "report.md").read_text(encoding="utf-8")
            assert "A4 非标题证据：**0/1**" in report
            assert (run.path / "analysis.jsonl").read_text(encoding="utf-8").strip() == ""
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_cross_process_mixed_names_and_incomplete_mapping():
    root = ROOT / "data" / "_test_cross_process_mapping"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "映射", {})
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": BV, "title": "作者：王｜新手教程，叶小明 出镜", "author": "王",
             "duration_s": 60, "play": 100, "like": 10, "tags": [], "partition": "测试"},
            {"bvid": BV2, "title": "视频B", "author": "叶小明", "duration_s": 60,
             "play": 100, "like": 10, "tags": [], "partition": "测试"},
        ]})
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        job = (run.path / "analysis" / "jobs" / f"{BV}.final.md").read_text(encoding="utf-8")
        evidence = json.loads((run.path / "evidence" / f"{BV}.json").read_text(encoding="utf-8"))
        mapping = json.loads((run.path / "evidence" / "redaction_map.json").read_text(encoding="utf-8"))
        assert mapping["short_names"]["王"] == "[UP短1]"
        assert mapping["names"]["叶小明"] == "[UP1]"
        for name in ("王", "叶小明"):
            assert name not in job
            for item in evidence["items"]:
                assert name not in item["sent_text"]

        # 历史不完整映射：删掉单字映射后重新生成，应补齐且保持多字编号
        run.write_json("evidence/redaction_map.json", {"names": {"叶小明": "[UP1]"},
                                                       "short_names": {}})
        assert _run("analyze", "--run-dir", str(run.path), "--emit-jobs").returncode == 0
        mapping = json.loads((run.path / "evidence" / "redaction_map.json").read_text(encoding="utf-8"))
        assert mapping["names"]["叶小明"] == "[UP1]"
        assert mapping["short_names"]["王"] == "[UP短1]"
        job = (run.path / "analysis" / "jobs" / f"{BV}.final.md").read_text(encoding="utf-8")
        assert "作者：王" not in job and "叶小明" not in job
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cross_process_same_batch_three_collects():
    root = ROOT / "data" / "_test_cross_process_history"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "历史", {})
        title = "测试标题"
        run.write_json("videos.json", {"query": {"keyword": "AI"}, "videos": [
            {"bvid": BV, "title": title, "author": "up", "duration_s": 100}]})
        run.write_json(f"evidence/{BV}.json", {
            "bvid": BV, "items": [{"id": "E0", "source": "title", "sent_text": title,
                                   "original_text": title, "redactions": []}], "stats": {}})
        run.write_text(f"analysis/jobs/{BV}.final.md", "## 输出契约\n\n- [E0] source=title | " + title + "\n")
        vector = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
        vector["bvid"] = BV
        vector["meta"]["title"] = title
        vector["highlights"][0]["quote"] = title
        run.write_json(f"analysis/out/{BV}.json", vector)
        assert _run("analyze", "--run-dir", str(run.path), "--collect").returncode == 0
        for index in (1, 2):
            current = json.loads((run.path / "analysis" / f"{BV}.json").read_text(encoding="utf-8"))
            current["highlights"][0]["why"] = f"第 {index} 次修改"
            (run.path / "analysis" / f"{BV}.json").write_bytes(
                json.dumps(current, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            run.write_json(f"analysis/out/{BV}.json", current)
            result = _run("analyze", "--run-dir", str(run.path), "--collect")
            assert result.returncode == 0, result.stdout + result.stderr
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        entries = history[BV]
        assert len(entries) == 2
        for entry in entries:
            archive = run.path / entry["archived"]
            import hashlib
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == entry["old_sha256"]
    finally:
        shutil.rmtree(root, ignore_errors=True)
