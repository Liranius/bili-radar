"""本地 ASR：取匿名音频 → ffmpeg 转 wav → 独立 venv 的 faster-whisper 转写。

本模块不 import torch / faster_whisper：主 CLI 只做编排，重依赖在 asr_worker 里。
v0.1 边界（见设计文档 §6）：单条默认上限 30 分钟，分 P 默认只处理 P1（最多 3 P）；
下载失败、超时、字符过少都标 `metadata_only` 并写清原因。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .http import ApiError, BiliClient
from .wbi import WbiSigner

CN_TZ = timezone(timedelta(hours=8))
DEFAULT_MAX_MINUTES = 60
DEFAULT_PAGES = 1
MAX_PAGES = 3
MIN_CHARS = 200
MIN_COVERAGE = 0.5
METADATA_ONLY_CHARS = 60
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ASR_VENV = REPO_ROOT / "data" / "asr-venv"
DEFAULT_MODEL_ROOT = REPO_ROOT / "data" / "hf-cache"


class AsrUnavailable(RuntimeError):
    """ASR 运行环境缺失（venv / ffmpeg / 依赖）。"""


@dataclass
class AsrOptions:
    model: str = "medium"
    device: str = "auto"
    language: str = "zh"
    max_minutes: int = DEFAULT_MAX_MINUTES
    pages: int = DEFAULT_PAGES
    min_chars: int = MIN_CHARS
    min_coverage: float = MIN_COVERAGE
    timeout_s: int = 3600
    download_root: str = str(DEFAULT_MODEL_ROOT)
    asr_python: str = ""

    def fingerprint(self) -> dict:
        return {
            "model": self.model, "device": self.device, "language": self.language,
            "max_minutes": self.max_minutes, "pages": self.pages,
            "min_chars": self.min_chars, "min_coverage": self.min_coverage,
            "asr_version": 1,
        }


def now_iso() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


# ------------------------------------------------------------------ 运行环境
def asr_python(options: AsrOptions) -> str:
    candidates = [options.asr_python, os.environ.get("BILI_RADAR_ASR_PYTHON", "")]
    venv_python = DEFAULT_ASR_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    candidates.append(str(venv_python))
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise AsrUnavailable(f"未找到 ASR 解释器（期望 {venv_python}，可用 --asr-python 指定）")


def worker_command(options: AsrOptions) -> list[str]:
    override = os.environ.get("BILI_RADAR_ASR_CMD", "").strip()
    if override:
        command = json.loads(override)
        if not isinstance(command, list) or not command:
            raise AsrUnavailable("BILI_RADAR_ASR_CMD 必须是 JSON 数组")
        return [str(item) for item in command]
    return [asr_python(options), "-m", "bili_radar.asr_worker"]


def require_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise AsrUnavailable("未找到 ffmpeg，无法抽取音轨")
    return path


# ------------------------------------------------------------------ 取音频
def playurl(client: BiliClient, bvid: str, cid: int, *, signer: Optional[WbiSigner] = None) -> dict:
    signer = signer or WbiSigner(client)
    params = signer.sign({"bvid": bvid, "cid": cid, "qn": 80, "fnval": 16, "fnver": 0, "fourk": 1})
    payload = client.get_json("/x/player/wbi/playurl", params,
                              referer=f"https://www.bilibili.com/video/{bvid}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ApiError("invalid_payload", "playurl 响应缺少 data")
    return data


def pick_audio(dash: dict) -> Optional[dict]:
    tracks = [track for track in dash.get("audio") or [] if isinstance(track, dict)]
    usable = [track for track in tracks
              if (track.get("baseUrl") or track.get("base_url")) and int(track.get("bandwidth") or 0) > 0]
    if not usable:
        return None
    return max(usable, key=lambda track: int(track.get("bandwidth") or 0))


def audio_candidates(track: dict) -> list[str]:
    """baseUrl + backupUrl：mcdn 等 CDN 有不可达的情况，逐个退。"""

    urls: list[str] = []
    for key in ("baseUrl", "base_url", "backupUrl", "backup_url"):
        value = track.get(key)
        if isinstance(value, list):
            urls.extend(str(item) for item in value if item)
        elif value:
            urls.append(str(value))
    seen: list[str] = []
    for url in urls:
        if url not in seen:
            seen.append(url)
    return seen


def download_audio(client: BiliClient, urls: list[str], bvid: str, *,
                   max_urls: int = 4) -> tuple[bytes, str]:
    errors: list[str] = []
    for url in urls[:max_urls]:
        try:
            raw = client.get_bytes(url, referer=f"https://www.bilibili.com/video/{bvid}",
                                   max_attempts=1, timeout=90)
        except ApiError as exc:
            errors.append(str(exc))
            continue
        if raw and len(raw) >= 1024:
            return raw, url
        errors.append(f"响应过短 {len(raw or b'')} 字节")
    raise ApiError("network", "音频下载失败：" + "；".join(errors)[:300])


def to_wav(src: Path, dst: Path, *, timeout_s: float = 600) -> None:
    ffmpeg = require_ffmpeg()
    dst.parent.mkdir(parents=True, exist_ok=True)
    command = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
               "-i", str(src), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)]
    try:
        completed = subprocess.run(command, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"ffmpeg 超时（>{timeout_s:.0f}s）") from None
    if completed.returncode != 0 or not dst.exists() or dst.stat().st_size < 1024:
        message = (completed.stderr or b"").decode("utf-8", errors="replace")[-400:]
        raise RuntimeError(f"ffmpeg 转码失败：{message or completed.returncode}")


# ------------------------------------------------------------------ 转写
def transcribe_wav(wav: Path, options: AsrOptions, *, job_path: Path, out_path: Path) -> dict:
    job = {
        "audio": str(wav),
        "model": options.model,
        "device": options.device,
        "language": options.language,
        "download_root": options.download_root,
        "vad": True,
        "beam_size": 5,
    }
    job_path.parent.mkdir(parents=True, exist_ok=True)
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    if out_path.exists():
        out_path.unlink()
    command = worker_command(options) + ["--job", str(job_path), "--out", str(out_path)]
    started = time.time()
    try:
        completed = subprocess.run(command, capture_output=True, timeout=options.timeout_s,
                                   cwd=str(REPO_ROOT))
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"ASR 超时（>{options.timeout_s}s）") from None
    elapsed = round(time.time() - started, 1)
    if not out_path.exists():
        stderr = (completed.stderr or b"").decode("utf-8", errors="replace")[-600:]
        raise RuntimeError(f"ASR 进程没有输出（exit={completed.returncode}）：{stderr}")
    result = json.loads(out_path.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "ASR 失败"))
    result["worker_elapsed_s"] = elapsed
    return result


# ------------------------------------------------------------------ 文稿契约
def build_transcript(video: dict, page_entries: list[dict], *, options: AsrOptions) -> dict:
    """按设计 §5.2 组装 transcripts/<bvid>.json。

    `page_entries` 每项：{page, cid, duration, result} 或 {page, cid, duration, error}。
    """

    bvid = str(video.get("bvid") or "")
    segments: list[dict] = []
    page_stats: list[dict] = []
    warnings: list[str] = []
    total_speech = 0.0
    total_duration = 0.0
    model_notes: list[str] = []
    devices = [entry["result"].get("device") for entry in page_entries if entry.get("result")]
    for entry in page_entries:
        page = {"page": entry.get("page"), "cid": entry.get("cid")}
        page_no = int(page.get("page") or len(page_stats) + 1)
        duration = float(entry.get("duration") or video.get("duration_s") or 0)
        total_duration += duration
        if entry.get("error"):
            warnings.append(f"P{page_no}：{entry['error']}")
            page_stats.append({
                "page": page_no, "cid": page.get("cid"), "source": "none",
                "duration_s": round(duration, 2), "segments": 0, "chars": 0,
                "coverage": 0.0, "error": entry["error"],
            })
            continue
        result = entry.get("result") or {}
        page_speech = 0.0
        page_chars = 0
        count = 0
        for segment in result.get("segments") or []:
            start = max(0.0, float(segment.get("start") or 0))
            end = min(duration, float(segment.get("end") or 0)) if duration else float(segment.get("end") or 0)
            text = str(segment.get("text") or "").strip()
            if not text or end < start:
                continue
            segments.append({
                "page": page_no,
                "start": round(start, 2),
                "end": round(end, 2),
                "text": text,
                "avg_logprob": segment.get("avg_logprob"),
                "no_speech_prob": segment.get("no_speech_prob"),
            })
            page_speech += max(0.0, end - start)
            page_chars += len(text)
            count += 1
        total_speech += page_speech
        coverage = round(min(1.0, page_speech / duration), 4) if duration > 0 else 0.0
        page_stats.append({
            "page": page_no,
            "cid": page.get("cid"),
            "source": "asr",
            "duration_s": round(duration, 2),
            "segments": count,
            "chars": page_chars,
            "coverage": coverage,
        })
        model_notes.extend(result.get("notes") or [])
    if model_notes:
        warnings.extend(dict.fromkeys(model_notes))
    warnings.append("本地 ASR 转写，可能有错字；引文一律以本地稿件为准")
    chars = sum(len(segment["text"]) for segment in segments)
    coverage = round(min(1.0, total_speech / total_duration), 4) if total_duration > 0 else 0.0
    return {
        "bvid": bvid,
        "aid": int(video.get("aid") or 0),
        "source": "asr",
        "status": "ok",
        "detail": f"本地 faster-whisper {options.model}（{devices[0] if devices else '?'}）",
        "model": options.model,
        "language": (page_entries[0].get("result") or {}).get("language") or options.language,
        "segments": segments,
        "chars": chars,
        "coverage": coverage,
        "warnings": warnings,
        "pages": page_stats,
        "fetched_at": now_iso(),
    }


def metadata_only_transcript(video: dict, reason: str, detail: str, *,
                             pages: Optional[list[dict]] = None,
                             raw_chars: int = 0) -> dict:
    pages = pages if pages is not None else (video.get("pages") or [])
    return {
        "bvid": video.get("bvid"),
        "aid": int(video.get("aid") or 0),
        "source": "none",
        "status": "metadata_only",
        "reason": reason,
        "detail": detail,
        "segments": [],
        "chars": 0,
        "raw_chars": int(raw_chars or 0),
        "coverage": 0.0,
        "warnings": [detail],
        "pages": [
            {"page": page.get("page"), "cid": page.get("cid"), "source": "none",
             "duration_s": page.get("duration"), "segments": 0, "chars": 0, "coverage": 0.0}
            for page in pages
        ],
        "fetched_at": now_iso(),
    }


TRANSCRIPT_SOURCES = ("asr", "cc_subtitle", "ai_subtitle", "other_subtitle", "mixed")


def valid_segments(transcript: dict) -> list[dict]:
    """只保留可用的分 P 文段。

    有效分 P = 在 `pages` 里声明、`source != none`、且有时长；文段必须落在该 P 内。
    分 P 列表存在但文段指向未声明的分 P（例如只处理了 P1 却塞进 P2 文段）一律丢弃。
    """

    declared = {int(page.get("page") or 1): page for page in transcript.get("pages") or []}
    kept: list[dict] = []
    for segment in transcript.get("segments") or []:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        try:
            page = int(segment.get("page") or 1)
            start = float(segment.get("start") or 0)
            end = float(segment.get("end") or start)
        except (TypeError, ValueError):
            continue
        if start < 0 or end < start:
            continue
        if declared:
            meta = declared.get(page)
            if meta is None or str(meta.get("source") or "none") == "none":
                continue
            duration = float(meta.get("duration_s") or 0)
            # 文段必须落在该 P 内；起点在 P 结束之后、或裁剪后没有有效时长，一律丢弃
            if duration <= 0 or start >= duration:
                continue
            end = min(end, duration)
            if end <= start:
                continue
        kept.append({"page": page, "start": round(start, 2), "end": round(end, 2), "text": text})
    return kept


def effective_metrics(transcript: dict) -> dict:
    """按实际文段复算字数与覆盖率，不信任文件里缓存的 chars/coverage。

    覆盖率 = 有效文段时长（按分 P 截断）/ 有文段分 P 的总时长；没有时长信息时为 0。
    """

    segments = valid_segments(transcript)
    pages = {int(page.get("page") or 1): page for page in transcript.get("pages") or []}
    speech = 0.0
    total = 0.0
    for page_no in {segment["page"] for segment in segments}:
        duration = float((pages.get(page_no) or {}).get("duration_s") or 0)
        if duration <= 0:
            continue
        total += duration
        # 覆盖率按时间区间并集算：重叠文段不能重复计数
        merged: list[tuple[float, float]] = []
        for start, end in sorted((float(segment["start"]), float(segment["end"]))
                                 for segment in segments if segment["page"] == page_no):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        speech += sum(end - start for start, end in merged)
    coverage = round(min(1.0, speech / total), 4) if total > 0 else 0.0
    return {"segments": len(segments),
            "chars": sum(len(segment["text"]) for segment in segments),
            "coverage": coverage,
            "duration_s": round(total, 2)}


def has_transcript(transcript: dict) -> bool:
    """L2 判定：本地是否有可用于分析校验的文稿。

    以实际分 P 文段为准：source 合法、未被标成 metadata_only、且至少有一段正文。
    与 A8 的“达标文稿”分开，字数门槛由 A8 判断。
    """

    if not transcript:
        return False
    if transcript.get("status") == "metadata_only":
        return False
    if str(transcript.get("source") or "none") not in TRANSCRIPT_SOURCES:
        return False
    return effective_metrics(transcript)["segments"] > 0


def transcript_reason(transcript: dict, *, min_chars: int = MIN_CHARS,
                      min_coverage: float = MIN_COVERAGE) -> str:
    """Why A8 is not met: no_text / too_few_chars / below_a8_chars / below_a8_coverage / failure."""

    if not transcript:
        return "not_collected"
    metrics = effective_metrics(transcript)
    stored = str(transcript.get("reason") or "")
    if stored == "too_few_chars":
        raw = transcript.get("raw_chars")
        if raw is None:
            # 历史格式没有 raw_chars：保留原原因，不能推断为零文本
            return "too_few_chars"
        return "too_few_chars" if int(raw) > 0 else "no_text"
    if stored:
        return stored
    if transcript.get("status") == "metadata_only":
        return "metadata_only"
    if metrics["chars"] == 0:
        return "no_text"
    if metrics["chars"] < min_chars:
        return "below_a8_chars"
    if metrics["coverage"] < min_coverage:
        return "below_a8_coverage"
    return ""


def transcript_state(transcript: dict, *, min_chars: int = MIN_CHARS,
                     min_coverage: float = MIN_COVERAGE) -> str:
    """ok=有达标文稿；metadata_only=明确失败；none=未采集。按实际文段判定。"""

    if not transcript:
        return "none"
    source = str(transcript.get("source") or "none")
    if source == "none":
        return "metadata_only" if transcript.get("status") == "metadata_only" else "none"
    if transcript.get("status") == "metadata_only":
        return "metadata_only"
    metrics = effective_metrics(transcript)
    if metrics["chars"] < min_chars or metrics["coverage"] < min_coverage:
        return "metadata_only"
    return "ok"


def locate_pages(video: dict, enrich: dict, *, limit: int) -> list[dict]:
    pages = [page for page in (enrich.get("pages") or []) if page.get("cid")]
    if not pages:
        pages = [{"page": 1, "cid": video.get("cid"), "duration": video.get("duration_s")}]
    return pages[: max(1, min(MAX_PAGES, limit))]
