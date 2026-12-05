"""用正式任务书审计分析：引文、锚点、结构是否只依赖已发送内容。

审计结果直接写入 JSON（含检查器算出的计数与错误），任一项失败则退出码 1。

用法：python tools/audit_analysis_inputs.py <run_dir> [--analysis-dir DIR] [--out FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bili_radar.analyze import job_sent_items


def _parse_sent(job_text: str) -> dict[str, dict]:
    """复用正式收集的任务书解析器，标题中的 ' | ' 属于文本。"""

    sent: dict[str, dict] = {}
    for eid, record in job_sent_items(job_text).items():
        anchor = None
        if record.get("source") == "transcript" and "start_s" in record:
            anchor = {"page": record["page"], "start": record["start_s"],
                      "end": record["end_s"]}
        sent[eid] = {"source": record.get("source"), "text": record.get("text") or "",
                     "anchor": anchor, "time_s": record.get("time_s")}
    return sent


def _anchor_inside(anchor: dict, allowed: dict) -> bool:
    try:
        return (int(anchor.get("page") or 1) == allowed["page"]
                and float(anchor.get("start_s") or 0) >= allowed["start"] - 0.01
                and float(anchor.get("end_s") or 0) <= allowed["end"] + 0.05)
    except (TypeError, ValueError):
        return False


def _covered(ranges: list[tuple[float, float]], start: float, end: float) -> bool:
    cursor = start
    for seg_start, seg_end in sorted(ranges):
        if seg_end <= cursor:
            continue
        if seg_start > cursor + 0.05:
            break
        cursor = max(cursor, seg_end)
        if cursor >= end - 0.05:
            return True
    return cursor >= end - 0.05


def main() -> int:
    parser = argparse.ArgumentParser(description="分析输入审计")
    parser.add_argument("run")
    parser.add_argument("--analysis-dir", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--mode", choices=("formal", "raw"), default="formal",
                        help="formal=正式分析严格校验展示映射；raw=未收集模型输出")
    args = parser.parse_args()
    run = Path(args.run)
    if args.analysis_dir:
        analysis_dir = Path(args.analysis_dir)
    else:
        analysis_dir = run / "analysis" / ("out" if args.mode == "raw" else "")
    if args.out:
        out = Path(args.out)
    elif args.mode == "raw":
        out = run / "analysis" / "input-audit-raw.json"
    else:
        out = run / "analysis" / "input-audit.json"

    counts = {
        "videos": 0, "claims": 0, "quotes_in_sent": 0, "quotes_mapping_ok": 0,
        "anchored_claims": 0,
        "anchors_in_range": 0, "hook_claims": 0, "hooks_in_sent_range": 0,
        "structure_blocks": 0, "structure_covered": 0,
    }
    issues: list[dict] = []
    files: list[dict] = []
    for job in sorted((run / "analysis" / "jobs").glob("*.final.md")):
        bvid = job.name[:-len(".final.md")]
        text = job.read_text(encoding="utf-8")
        files.append({"file": str(job.relative_to(run)).replace("\\", "/"),
                      "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
        sent = _parse_sent(text)
        analysis_path = analysis_dir / f"{bvid}.json"
        counts["videos"] += 1
        if not analysis_path.exists():
            issues.append({"bvid": bvid, "type": "missing_analysis", "message": "缺少分析文件"})
            continue
        analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
        evidence_path = run / "evidence" / f"{bvid}.json"
        evidence = (json.loads(evidence_path.read_text(encoding="utf-8"))
                    if evidence_path.exists() else {})
        evidence_items = {str(item.get("id")): item
                          for item in evidence.get("items") or []}
        display = (analysis.get("provenance") or {}).get("display_quotes") or {}
        claims = [(f"highlights[{index}]", claim)
                  for index, claim in enumerate(analysis.get("highlights") or [])]
        hook = analysis.get("hook")
        if hook:
            claims.append(("hook", hook))
            counts["hook_claims"] += 1
        for path, claim in claims:
            counts["claims"] += 1
            eid = str(claim.get("evidence_id") or "")
            item = sent.get(eid)
            if item is None:
                issues.append({"bvid": bvid, "type": "unsent_id", "evidence_id": eid,
                               "message": "引用了未发送的 E-ID"})
                continue
            formal_quote = str(claim.get("quote") or "")
            entry = display.get(path) or {}
            quote_ok = False
            if args.mode == "raw":
                quote = formal_quote
                quote_ok = bool(quote and quote in item["text"])
                if quote_ok:
                    counts["quotes_in_sent"] += 1
                else:
                    issues.append({"bvid": bvid, "type": "quote_not_in_sent",
                                   "evidence_id": eid,
                                   "message": "原始模型引文不在已发送片段里"})
            else:
                mapping_ok = False
                if not entry:
                    issue_type = "mapping_missing" if display else "legacy_unverified"
                    issues.append({"bvid": bvid, "type": issue_type, "evidence_id": eid,
                                   "message": "正式分析缺少展示映射，无法核验"})
                else:
                    quote = str(entry.get("display_quote") or "")
                    if not quote:
                        issues.append({"bvid": bvid, "type": "display_quote_missing",
                                       "evidence_id": eid,
                                       "message": "正式映射缺少非空 display_quote"})
                    else:
                        mapping_ok = True
                        if str(entry.get("quote") or "") != formal_quote:
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "quote_record_mismatch",
                                           "evidence_id": eid,
                                           "message": "独立映射保存的原始引文与正式引文不一致"})
                        span = entry.get("sent_span") or []
                        if (len(span) != 2
                                or not (0 <= int(span[0]) <= int(span[1]) <= len(item["text"]))
                                or item["text"][int(span[0]):int(span[1])] != quote):
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "display_span_mismatch",
                                           "evidence_id": eid,
                                           "message": "展示引文与命中区间不一致"})
                        quote_ok = quote in item["text"]
                        if not quote_ok:
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "quote_not_in_sent",
                                           "evidence_id": eid,
                                           "message": "展示引文不在已发送片段里"})
                        else:
                            counts["quotes_in_sent"] += 1
                        evidence_item = evidence_items.get(eid) or {}
                        expected = quote
                        for redaction in evidence_item.get("redactions") or []:
                            expected = expected.replace(str(redaction.get("sent") or ""),
                                                        str(redaction.get("original") or ""))
                        original_text = str(evidence_item.get("original_text") or "")
                        if not evidence_item or not original_text:
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "evidence_missing",
                                           "evidence_id": eid,
                                           "message": "原始证据缺失或为空，无法核验逆映射"})
                        elif formal_quote != expected:
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "quote_mapping_mismatch",
                                           "evidence_id": eid,
                                           "message": "正式原文与展示引文的逆映射不一致"})
                        elif expected not in original_text:
                            mapping_ok = False
                            issues.append({"bvid": bvid, "type": "quote_original_missing",
                                           "evidence_id": eid,
                                           "message": "逆映射引文无法回查证据 original_text"})
                if not entry:
                    if formal_quote not in item["text"]:
                        issues.append({"bvid": bvid, "type": "quote_not_in_sent",
                                       "evidence_id": eid,
                                       "message": "正式引文不在已发送片段里"})
                    evidence_item = evidence_items.get(eid) or {}
                    original_text = str(evidence_item.get("original_text") or "")
                    if not evidence_item or not original_text:
                        issues.append({"bvid": bvid, "type": "evidence_missing",
                                       "evidence_id": eid,
                                       "message": "原始证据缺失或为空，无法核验逆映射"})
                    elif formal_quote not in original_text:
                        issues.append({"bvid": bvid, "type": "quote_original_missing",
                                       "evidence_id": eid,
                                       "message": "正式引文无法回查证据 original_text"})
                if mapping_ok:
                    counts["quotes_mapping_ok"] += 1
            claim_type = str(claim.get("claim_type") or "")
            source = str(claim.get("evidence_source") or "")
            anchor = claim.get("time_anchor")
            anchor_ok = False
            if claim_type == "transcript_observation":
                if not isinstance(anchor, dict):
                    issues.append({"bvid": bvid, "type": "missing_anchor", "evidence_id": eid,
                                   "message": "文稿结论缺少 time_anchor"})
                else:
                    counts["anchored_claims"] += 1
                    start_s = float(anchor.get("start_s") or 0)
                    end_s = float(anchor.get("end_s") or 0)
                    item_anchor = item.get("anchor")
                    if end_s < start_s:
                        issues.append({"bvid": bvid, "type": "anchor_reversed",
                                       "evidence_id": eid,
                                       "message": "time_anchor 的 end_s 小于 start_s"})
                    elif item_anchor is None:
                        issues.append({"bvid": bvid, "type": "anchor_not_allowed",
                                       "evidence_id": eid,
                                       "message": "该证据类型不允许带时间锚点"})
                    elif (int(anchor.get("page") or 1) != item_anchor["page"]
                          or start_s < item_anchor["start"] - 0.01
                          or end_s > item_anchor["end"] + 0.05):
                        issues.append({"bvid": bvid, "type": "anchor_out_of_range",
                                       "evidence_id": eid, "message": "锚点超出已发送区间"})
                    else:
                        counts["anchors_in_range"] += 1
                        anchor_ok = True
            elif source == "danmaku":
                if not isinstance(anchor, dict):
                    issues.append({"bvid": bvid, "type": "missing_anchor", "evidence_id": eid,
                                   "message": "弹幕结论缺少 time_anchor"})
                else:
                    counts["anchored_claims"] += 1
                    start_s = float(anchor.get("start_s") or 0)
                    end_s = float(anchor.get("end_s") or 0)
                    time_s = item.get("time_s")
                    if time_s is None or abs(start_s - time_s) > 1.0:
                        issues.append({"bvid": bvid, "type": "anchor_time_mismatch",
                                       "evidence_id": eid,
                                       "message": "弹幕时间锚点与证据时间不一致"})
                    elif int(anchor.get("page") or 1) != 1:
                        issues.append({"bvid": bvid, "type": "anchor_page_mismatch",
                                       "evidence_id": eid,
                                       "message": "弹幕 time_anchor 的分 P 与证据不一致"})
                    elif end_s < start_s:
                        issues.append({"bvid": bvid, "type": "anchor_reversed",
                                       "evidence_id": eid,
                                       "message": "time_anchor 的 end_s 小于 start_s"})
                    else:
                        counts["anchors_in_range"] += 1
                        anchor_ok = True
            elif anchor not in (None, {}):
                issues.append({"bvid": bvid, "type": "anchor_not_allowed",
                               "evidence_id": eid, "message": "该结论类型不允许带时间锚点"})
            else:
                anchor_ok = True
            if claim is hook and quote_ok and anchor_ok:
                counts["hooks_in_sent_range"] += 1
        ranges: dict[int, list[tuple[float, float]]] = {}
        for item in sent.values():
            if item["anchor"]:
                ranges.setdefault(item["anchor"]["page"], []).append(
                    (item["anchor"]["start"], item["anchor"]["end"]))
        for block in analysis.get("structure") or []:
            counts["structure_blocks"] += 1
            page = int(block.get("page") or 1)
            start_s = float(block.get("start_s") or 0)
            end_s = float(block.get("end_s") or 0)
            if end_s < start_s:
                issues.append({"bvid": bvid, "type": "structure_reversed",
                               "message": "structure 的 end_s 小于 start_s"})
                continue
            if _covered(ranges.get(page) or [], start_s, end_s):
                counts["structure_covered"] += 1
            else:
                issues.append({"bvid": bvid, "type": "structure_uncovered",
                               "message": "结构块没有已发送片段支撑"})

    result = {
        "method": "只读取 analysis/jobs/*.final.md；引文/锚点/结构逐条核对",
        "mode": args.mode,
        "mapping_applicable": args.mode == "formal",
        "analysis_dir": str(analysis_dir),
        "files": files,
        "counts": counts,
        "issues": issues,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False))
    print("issues", len(issues))
    for issue in issues[:10]:
        print(" ×", issue["bvid"], issue["type"], issue.get("evidence_id", ""), issue["message"])
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
