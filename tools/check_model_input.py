"""Q13 复核：`final.md` 不含完整文稿/昵称/URL/rpid，且证据条数与字符数在上限内。

用法：python tools/check_model_input.py <run_dir> [--out out.json]
只读运行目录；证据映射、原文、昵称都只在本地读取，不打印具体值。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

WINDOW = 121
URL_RE = re.compile(r"https?://")


def check_video(run: Path, video: dict) -> tuple[dict, list[str]]:
    bvid = video["bvid"]
    job = (run / "analysis" / "jobs" / f"{bvid}.final.md").read_text(encoding="utf-8")
    # 输出契约里的 schema 自带 $id URL，不算外发素材；只看业务输入部分
    business = job.split("## 输出契约")[0]
    evidence = json.loads((run / "evidence" / f"{bvid}.json").read_text(encoding="utf-8"))
    transcript = json.loads((run / "transcripts" / f"{bvid}.json").read_text(encoding="utf-8"))
    enrich = json.loads((run / "enrich" / f"{bvid}.json").read_text(encoding="utf-8"))
    items = evidence["items"]
    issues: list[str] = []

    if len(items) > 8:
        issues.append(f"{bvid}: 证据 {len(items)} 条 > 8")
    for item in items:
        if len(item["sent_text"]) > 120:
            issues.append(f"{bvid} {item['id']}: 片段 {len(item['sent_text'])} 字 > 120")

    full = "".join(segment["text"] for segment in transcript.get("segments") or [])
    leaked = sum(1 for start in range(0, max(0, len(full) - WINDOW), 5)
                 if len(full[start:start + WINDOW]) == WINDOW and full[start:start + WINDOW] in job)
    if leaked:
        issues.append(f"{bvid}: 任务书出现 {leaked} 个完整文稿 121 字窗口")

    sent_chars = sum(len(item["sent_text"]) for item in items if item["source"] == "transcript")
    if sent_chars and transcript.get("chars") and sent_chars >= transcript["chars"]:
        issues.append(f"{bvid}: 发送文稿片段覆盖全稿")

    tags = " ".join(str(tag) for tag in video.get("tags") or [])
    owners = [str((enrich.get("owner") or {}).get("name") or "")]
    owners += [str(comment.get("author") or "") for comment in enrich.get("comments") or []]
    for name in owners:
        if name and len(name) >= 2 and name in business and name not in tags:
            issues.append(f"{bvid}: 业务输入出现昵称")
    if URL_RE.search(business):
        issues.append(f"{bvid}: 业务输入出现 URL")
    for comment in enrich.get("comments") or []:
        rpid = str(comment.get("rpid") or "")
        if rpid and rpid in business:
            issues.append(f"{bvid}: 业务输入出现 rpid")

    return {
        "bvid": bvid,
        "items": len(items),
        "chars": sum(len(item["sent_text"]) for item in items),
        "transcript_chars": transcript.get("chars", 0),
        "sent_transcript_chars": sent_chars,
        "job_chars": len(job),
    }, issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Q13 模型输入边界复核")
    parser.add_argument("run", help="运行目录")
    parser.add_argument("--out", default="data/_probe/q13.json", help="结果 JSON")
    args = parser.parse_args()

    run = Path(args.run)
    payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
    per_video, issues = [], []
    for video in payload["videos"]:
        stats, video_issues = check_video(run, video)
        per_video.append(stats)
        issues.extend(video_issues)

    total_items = sum(item["items"] for item in per_video)
    total_chars = sum(item["chars"] for item in per_video)
    if total_items > 40:
        issues.append(f"整次证据 {total_items} 条 > 40")
    if total_chars > 4000:
        issues.append(f"整次证据 {total_chars} 字 > 4000")

    result = {"run": run.name, "videos": len(payload["videos"]), "evidence_items": total_items,
              "evidence_chars": total_chars,
              "max_items_per_video": max(item["items"] for item in per_video),
              "issues": issues, "per_video": per_video}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({key: result[key] for key in ("videos", "evidence_items", "evidence_chars",
                                                   "max_items_per_video", "issues")},
                     ensure_ascii=False, indent=2))
    for item in per_video:
        print(f"{item['bvid']}: items={item['items']} chars={item['chars']} "
              f"sent_transcript={item['sent_transcript_chars']}/{item['transcript_chars']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
