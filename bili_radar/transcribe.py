"""transcribe：为冻结榜单补本地文稿。

v0.1 用「继承运行」的方式启动：复制源运行的 `videos.json` 与 `enrich/`，
不重跑 discover / fetch，只在新的运行目录里新增 `audio/` 与 `transcripts/`。
这样已签收的冻结运行目录不会被改动。
"""

from __future__ import annotations

import copy
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .asr import (AsrOptions, AsrUnavailable, METADATA_ONLY_CHARS, audio_candidates,
                  build_transcript, download_audio, effective_metrics, locate_pages,
                  metadata_only_transcript, pick_audio, playurl, to_wav, transcribe_wav,
                  transcript_state, worker_command)
from .http import ApiError, BiliClient, BudgetExceeded
from .limits import StopSignal
from .log import EventLog
from .run import Run
from .wbi import WbiSigner


@dataclass
class TranscribeOptions:
    limit: int = 0
    force: bool = False
    keep_audio: bool = True
    asr: AsrOptions = field(default_factory=AsrOptions)

    def fingerprint(self) -> dict:
        return {"mode": "inherit", "limit": self.limit, **self.asr.fingerprint()}


def prepare_run(source_run: Run, runs_dir: str | Path, options: TranscribeOptions) -> Run:
    payload = source_run.read_json("videos.json", {}) or {}
    videos = list(payload.get("videos") or [])
    if not videos:
        raise RuntimeError(f"{source_run.path} 没有 videos.json，无法继承榜单")
    keyword = str((payload.get("query") or {}).get("keyword") or "run")
    params = {"mode": "inherit", "source_run": source_run.path.name,
              "asr_fingerprint": options.asr.fingerprint()}
    run = Run.create(runs_dir, keyword, params)

    payload = copy.deepcopy(payload)
    payload["run_id"] = run.path.name
    payload["source_run"] = source_run.path.name
    run.write_json("videos.json", payload)

    copied = 0
    for video in videos:
        bvid = str(video.get("bvid") or "")
        if not bvid:
            continue
        enrich = source_run.read_json(f"enrich/{bvid}.json", {}) or {}
        if enrich:
            run.write_json(f"enrich/{bvid}.json", enrich)
            copied += 1
        cover = source_run.path / "covers" / f"{bvid}.jpg"
        if cover.exists():
            (run.path / "covers").mkdir(parents=True, exist_ok=True)
            shutil.copy2(cover, run.path / "covers" / cover.name)

    manifest = run.read_json("manifest.json", {}) or {}
    manifest["source_run"] = source_run.path.name
    manifest["inherited"] = {
        "videos": len(videos), "enrich": copied,
        "coverage": (payload.get("coverage") or {}).get("value"),
        "stop_reason": (payload.get("coverage") or {}).get("stop_reason"),
    }
    run.write_json("manifest.json", manifest)
    return run


def _existing_state(run: Run, bvid: str) -> str:
    return transcript_state(run.read_json(f"transcripts/{bvid}.json", {}) or {})


def merge_transcripts(existing: dict, addition: dict) -> dict:
    """续跑时把新补的分 P 合并进已有文稿，并按实际文段重算字数与覆盖率。"""

    merged = copy.deepcopy(existing)
    seen: set[tuple] = set()
    segments: list[dict] = []
    for segment in (existing.get("segments") or []) + (addition.get("segments") or []):
        key = (int(segment.get("page") or 1), round(float(segment.get("start") or 0), 2),
               round(float(segment.get("end") or 0), 2))
        if key in seen:
            continue
        seen.add(key)
        segments.append(segment)
    merged["segments"] = sorted(segments, key=lambda item: (int(item.get("page") or 1),
                                                            float(item.get("start") or 0)))
    pages = {int(page.get("page") or 1): page for page in existing.get("pages") or []}
    for page in addition.get("pages") or []:
        pages[int(page.get("page") or 1)] = page
    merged["pages"] = [pages[key] for key in sorted(pages)]
    metrics = effective_metrics(merged)
    merged["chars"] = metrics["chars"]
    merged["coverage"] = metrics["coverage"]
    merged["status"] = "ok"
    merged.pop("reason", None)
    merged["warnings"] = list(dict.fromkeys((existing.get("warnings") or [])
                                            + (addition.get("warnings") or [])))
    merged["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return merged


def _transcribe_page(client: BiliClient, run: Run, bvid: str, page: dict,
                     options: TranscribeOptions, signer: WbiSigner,
                     log: EventLog) -> dict:
    page_no = int(page.get("page") or 1)
    cid = int(page.get("cid") or 0)
    duration = float(page.get("duration") or 0)
    if cid <= 0:
        return {"page": page_no, "cid": cid, "duration": duration, "error": "missing_cid"}
    if duration and duration > options.asr.max_minutes * 60:
        return {"page": page_no, "cid": cid, "duration": duration,
                "error": f"duration_over_limit（{duration:.0f}s > {options.asr.max_minutes} 分钟）"}
    try:
        data = playurl(client, bvid, cid, signer=signer)
        track = pick_audio(data.get("dash") or {})
        if track is None:
            return {"page": page_no, "cid": cid, "duration": duration, "error": "no_audio_track"}
        raw, used = download_audio(client, audio_candidates(track), bvid)
        m4a = run.path / "audio" / f"{bvid}-p{page_no}.m4a"
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(raw)
        log.info("transcribe.audio", f"{bvid} P{page_no}: {len(raw) / 1024:.0f} KB")
        wav = run.path / "audio" / "tmp" / f"{bvid}-p{page_no}.wav"
        try:
            to_wav(m4a, wav)
            result = transcribe_wav(wav, options.asr,
                                    job_path=run.path / "audio" / "tmp" / f"{bvid}-p{page_no}.job.json",
                                    out_path=run.path / "audio" / "tmp" / f"{bvid}-p{page_no}.asr.json")
        finally:
            wav.unlink(missing_ok=True)
        if not options.keep_audio:
            m4a.unlink(missing_ok=True)
        return {"page": page_no, "cid": cid, "duration": duration, "result": result,
                "audio": str(m4a.relative_to(run.path)) if options.keep_audio else ""}
    except (StopSignal, BudgetExceeded):
        # 平台拦截/预算耗尽必须中止整批，不能降级成单条失败
        raise
    except TimeoutError as exc:
        return {"page": page_no, "cid": cid, "duration": duration, "error": f"timeout（{exc}）"}
    except ApiError as exc:
        return {"page": page_no, "cid": cid, "duration": duration, "error": f"download_failed（{exc}）"}
    except AsrUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - 普通单条失败不阻断后续视频
        return {"page": page_no, "cid": cid, "duration": duration,
                "error": f"asr_failed（{type(exc).__name__}: {exc}）"}


def transcribe_video(client: BiliClient, run: Run, video: dict, options: TranscribeOptions,
                     log: EventLog, signer: WbiSigner) -> dict:
    bvid = str(video.get("bvid") or "")
    started = time.time()
    duration = int(video.get("duration_s") or 0)
    if duration > options.asr.max_minutes * 60:
        detail = f"视频时长 {duration}s 超过上限 {options.asr.max_minutes} 分钟"
        transcript = metadata_only_transcript(video, "duration_over_limit", detail)
        run.write_json(f"transcripts/{bvid}.json", transcript)
        return {"bvid": bvid, "status": "metadata_only", "reason": "duration_over_limit",
                "chars": 0, "coverage": 0.0, "pages": 0}

    enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}
    pages = locate_pages(video, enrich, limit=options.asr.pages)
    entries: list[dict] = []
    for page in pages:
        entry = _transcribe_page(client, run, bvid, page, options, signer, log)
        entries.append(entry)
        log.info("transcribe.progress",
                 f"{bvid} P{page.get('page')} {'ok' if 'result' in entry else entry.get('error')}")

    transcript = build_transcript(video, entries, options=options.asr)
    raw_chars = int(transcript.get("chars") or 0)
    if transcript["chars"] < METADATA_ONLY_CHARS:
        reason = next((entry["error"].split("（")[0] for entry in entries if entry.get("error")),
                      "too_few_chars")
        detail = (f"仅取得 {transcript['chars']} 字（门槛 {METADATA_ONLY_CHARS} 字）；"
                  f"失败页：{'、'.join(entry['error'] for entry in entries if entry.get('error')) or '无'}")
        transcript = metadata_only_transcript(video, reason, detail, pages=pages,
                                              raw_chars=raw_chars)
    run.write_json(f"transcripts/{bvid}.json", transcript)
    state = transcript_state(transcript)
    return {
        "bvid": bvid,
        "status": "ok" if state == "ok" else "metadata_only",
        "reason": transcript.get("reason", ""),
        "chars": int(transcript.get("chars") or 0),
        "coverage": float(transcript.get("coverage") or 0),
        "pages": len(transcript.get("pages") or []),
        "elapsed_s": round(time.time() - started, 1),
    }


def transcribe_run(client: BiliClient, run: Run, options: TranscribeOptions,
                   log: Optional[EventLog] = None) -> dict:
    log = log or EventLog()
    payload = run.read_json("videos.json", {}) or {}
    videos = list(payload.get("videos") or [])
    if not videos:
        raise RuntimeError("videos.json 里没有视频")
    if options.limit:
        videos = videos[: options.limit]
    # 没有 venv / ffmpeg 时提前失败，避免下载完音频才报错
    worker_command(options.asr)
    signer = WbiSigner(client)

    results: list[dict] = []
    started = time.time()
    for index, video in enumerate(videos, start=1):
        bvid = str(video.get("bvid") or "")
        existing = run.read_json(f"transcripts/{bvid}.json", {}) or {}
        existing_pages = {int(page.get("page") or 1) for page in existing.get("pages") or []
                          if page.get("source") != "none"}
        wanted = locate_pages(video, run.read_json(f"enrich/{bvid}.json", {}) or {},
                              limit=options.asr.pages)
        missing_pages = [page for page in wanted
                         if int(page.get("page") or 1) not in existing_pages]
        state = transcript_state(existing)
        if not options.force and state == "ok" and not missing_pages:
            results.append({"bvid": bvid, "status": "cached",
                            "chars": int(existing.get("chars") or 0),
                            "coverage": float(existing.get("coverage") or 0)})
            log.info("transcribe.progress", f"[{index}/{len(videos)}] {bvid} cached")
            continue
        try:
            if not options.force and state == "ok" and missing_pages:
                # 续跑：--max-pages 变大时只补缺失的分 P，再合并
                additions = []
                for page in missing_pages:
                    additions.append(_transcribe_page(client, run, bvid, page, options, signer, log))
                addition = build_transcript(video, additions, options=options.asr)
                merged = merge_transcripts(existing, addition)
                run.write_json(f"transcripts/{bvid}.json", merged)
                summary = {"bvid": bvid, "status": "ok", "reason": "",
                           "chars": int(merged.get("chars") or 0),
                           "coverage": float(merged.get("coverage") or 0),
                           "pages": len(merged.get("pages") or []), "merged_pages": len(missing_pages)}
            else:
                summary = transcribe_video(client, run, video, options, log, signer)
        except (StopSignal, BudgetExceeded):
            raise
        results.append(summary)
        log.info("transcribe.progress",
                 f"[{index}/{len(videos)}] {bvid} {summary['status']} chars={summary.get('chars', 0)}")

    by_status: dict[str, int] = {}
    for item in results:
        by_status[item["status"]] = by_status.get(item["status"], 0) + 1
    summary = {
        "count": len(results),
        "usable": sum(1 for item in results if item["status"] in ("ok", "cached")),
        "material_count": sum(1 for item in results if item["status"] == "ok"),
        "status": by_status,
        "chars_total": sum(item.get("chars", 0) for item in results),
        "elapsed_s": round(time.time() - started, 1),
        "results": results,
    }
    run.record_stage("transcribe", count=len(results), usable=summary["usable"],
                     status=by_status, elapsed_s=summary["elapsed_s"])
    return summary
