"""文稿级抽检：独立于 L2 复算引文与时间锚点，并用 ffmpeg 验证锚点处有语音。

用法：
    python tools/spotcheck_transcripts.py <run_dir> [--bvid BV1 --bvid BV2] [--out out.json]

不指定 --bvid 时检查全部有文稿的视频；每条视频取至多 2 条 `transcript_observation`
结论与 2 个未发送文段。只读运行目录，不修改任何产物。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path


def volume_at(audio: Path, start: float, duration: float = 3.0) -> dict:
    """用 ffmpeg volumedetect 测锚点区间的平均/峰值音量，用于确认不是静音。

    注意要按整段测：ASR 片段的开头可能落在停顿里，只看起点 3 秒会误判为静音。
    """

    command = ["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{max(0.0, start):.2f}",
               "-t", f"{duration:.2f}", "-i", str(audio), "-af", "volumedetect",
               "-f", "null", "-"]
    completed = subprocess.run(command, capture_output=True, timeout=120)
    stderr = (completed.stderr or b"").decode("utf-8", errors="replace")
    mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", stderr)
    peak = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", stderr)
    return {"mean_db": float(mean.group(1)) if mean else None,
            "max_db": float(peak.group(1)) if peak else None}


def check_video(run: Path, bvid: str) -> dict:
    transcript = json.loads((run / "transcripts" / f"{bvid}.json").read_text(encoding="utf-8"))
    analysis = json.loads((run / "analysis" / f"{bvid}.json").read_text(encoding="utf-8"))
    evidence = json.loads((run / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
    audio = run / "audio" / f"{bvid}-p1.m4a"
    sent_ranges = [(int(item["page"]), float(item["start_s"]), float(item["end_s"]))
                   for item in evidence["items"] if item["source"] == "transcript"]
    claims = [claim for claim in analysis["highlights"]
              if claim.get("evidence_source") == "transcript" and claim.get("verification") == "verified"]
    unused = [segment for segment in transcript["segments"]
              if not any(segment["page"] == page
                         and segment["start"] >= start - 0.05
                         and segment["end"] <= end + 0.05
                         for page, start, end in sent_ranges)][:2]
    jsonl = (run / "analysis.jsonl").read_text(encoding="utf-8")
    report = (run / "report.md").read_text(encoding="utf-8")

    checks: list[dict] = []
    for claim in claims[:2]:
        anchor = claim["time_anchor"]
        covered = [item for item in transcript["segments"]
                   if item["page"] == anchor["page"]
                   and item["start"] >= anchor["start_s"] - 0.05
                   and item["end"] <= anchor["end_s"] + 0.05]
        covered.sort(key=lambda item: item["start"])
        found = bool(covered and abs(covered[0]["start"] - anchor["start_s"]) < 0.05
                     and abs(covered[-1]["end"] - anchor["end_s"]) < 0.05)
        segment_text = " ".join(item["text"] for item in covered) if found else None
        checks.append({
            "kind": "claim",
            "evidence_id": claim["evidence_id"],
            "quote": claim["quote"],
            "anchor": anchor,
            "segment_found": found,
            "quote_in_segment": bool(found and claim["quote"] in segment_text),
            "segment_text": segment_text,
            "audio": volume_at(audio, anchor["start_s"],
                               max(1.0, min(30.0, anchor["end_s"] - anchor["start_s"]))),
            "quote_in_jsonl": claim["quote"] in jsonl,
            "quote_in_report": claim["quote"] in report,
        })
    for segment in unused:
        checks.append({
            "kind": "unused_segment",
            "anchor": {"page": segment["page"], "start_s": segment["start"], "end_s": segment["end"]},
            "segment_text": segment["text"],
            "audio": volume_at(audio, segment["start"],
                               max(1.0, min(30.0, segment["end"] - segment["start"]))),
            "not_sent": not any(item["sent_text"] in segment["text"] for item in evidence["items"]
                                if item["source"] == "transcript"),
        })
    return {"bvid": bvid, "chars": transcript["chars"], "coverage": transcript["coverage"],
            "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description="文稿级抽检")
    parser.add_argument("run", help="运行目录")
    parser.add_argument("--bvid", action="append", default=[], help="只检查指定 BV（可重复）")
    parser.add_argument("--out", default="data/_probe/spotcheck.json", help="结果 JSON")
    args = parser.parse_args()

    run = Path(args.run)
    payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
    targets = args.bvid or [video["bvid"] for video in payload["videos"]
                            if (run / "transcripts" / f"{video['bvid']}.json").exists()]
    results = [check_video(run, bvid) for bvid in targets]

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    claims = [check for item in results for check in item["checks"] if check["kind"] == "claim"]
    unused = [check for item in results for check in item["checks"] if check["kind"] == "unused_segment"]
    for item in results:
        print(f"# {item['bvid']} {item['chars']} 字 coverage={item['coverage']}")
        for check in item["checks"]:
            anchor = check["anchor"]
            if check["kind"] == "claim":
                print(f"  [claim {check['evidence_id']}] P{anchor['page']} "
                      f"{anchor['start_s']}-{anchor['end_s']}s quote_in_segment={check['quote_in_segment']} "
                      f"mean={check['audio']['mean_db']}dB max={check['audio']['max_db']}dB "
                      f"jsonl={check['quote_in_jsonl']} report={check['quote_in_report']}")
            else:
                print(f"  [unused] P{anchor['page']} {anchor['start_s']}-{anchor['end_s']}s "
                      f"mean={check['audio']['mean_db']}dB not_sent={check['not_sent']}")
    print(f"\n合计：{len(results)} 条视频，{len(claims)} 条结论，{len(unused)} 个未发送文段")
    print("结论命中：", all(check["quote_in_segment"] and check["quote_in_jsonl"] and check["quote_in_report"]
                          for check in claims))
    print("未发送：", all(check["not_sent"] for check in unused))
    print("有语音：", all(check["audio"]["mean_db"] is not None and check["audio"]["mean_db"] > -45
                        for check in claims + unused))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
