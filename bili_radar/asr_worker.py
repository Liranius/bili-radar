"""ASR 工作进程：在独立 venv 里加载 faster-whisper，把一段 wav 转成带时间戳的片段。

主 CLI 只通过子进程调用它，因此 bili-radar 本身不依赖 torch/ctranslate2。
用法：python -m bili_radar.asr_worker --job job.json --out out.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any


def patch_tempfile_for_windows_acl() -> None:
    """Windows 上 `tempfile.mkdtemp` 会给新目录写入仅当前用户可访问的 DACL，
    受限令牌（例如仓库沙箱）随后无法在其下创建文件，导致 huggingface_hub 下载失败。
    这里改成普通 `mkdir`，继承父目录 ACL；非 Windows 不做处理。"""

    if os.name != "nt":
        return
    import tempfile
    import uuid

    def mkdtemp(suffix: str = "", prefix: str = "tmp", dir: str | None = None) -> str:
        base = dir or tempfile.gettempdir()
        os.makedirs(base, exist_ok=True)
        for _ in range(50):
            name = os.path.join(base, f"{prefix}{uuid.uuid4().hex[:8]}{suffix}")
            try:
                os.mkdir(name)
                return name
            except FileExistsError:
                continue
        raise FileNotFoundError("无法创建临时目录")

    tempfile.mkdtemp = mkdtemp


def _site_bases() -> list[Path]:
    bases: list[Path] = []
    try:
        import sysconfig

        for key in ("purelib", "platlib"):
            path = sysconfig.get_paths().get(key)
            if path:
                bases.append(Path(path))
    except Exception:  # pragma: no cover
        pass
    bases.append(Path(sys.prefix) / "Lib" / "site-packages")
    seen: list[Path] = []
    for base in bases:
        if base.exists() and base not in seen:
            seen.append(base)
    return seen


def prepare_cuda_dlls() -> list[str]:
    """把 pip 安装的 cuBLAS / CUDA runtime DLL 目录加入搜索路径。

    Windows 下 ctranslate2 是延迟加载 cublas64_12.dll 的，只有真正用 CUDA 时才需要。
    """

    added: list[str] = []
    for base in _site_bases():
        nvidia = base / "nvidia"
        if not nvidia.exists():
            continue
        for sub in sorted(nvidia.iterdir()):
            bin_dir = sub / "bin"
            if not bin_dir.is_dir():
                continue
            if os.name == "nt":
                try:
                    os.add_dll_directory(str(bin_dir))
                except (AttributeError, OSError):
                    continue
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            added.append(str(bin_dir))
    return added


def cuda_device_count() -> int:
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


def load_wav(path: str):
    """读 16k 单声道 wav；直接传 ndarray 可以绕开 faster-whisper 的 PyAV 解码路径
    （av 19 与 faster-whisper 1.2 的 metadata_errors 参数不兼容）。"""

    import wave

    import numpy as np

    with wave.open(path, "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError("wav 必须是 16k 单声道 16bit PCM")
        frames = handle.readframes(handle.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _transcribe(job: dict[str, Any]) -> dict[str, Any]:
    from faster_whisper import WhisperModel

    prepare_cuda_dlls()
    device = str(job.get("device") or "auto")
    notes: list[str] = []
    if device == "auto":
        device = "cuda" if cuda_device_count() > 0 else "cpu"
        notes.append(f"自动选择设备：{device}")
    compute = str(job.get("compute_type") or ("int8_float16" if device == "cuda" else "int8"))
    download_root = str(job.get("download_root") or "")
    model_name = str(job.get("model") or "medium")

    def build(dev: str, comp: str):
        return WhisperModel(model_name, device=dev, compute_type=comp,
                            download_root=download_root or None)

    started = time.time()
    try:
        model = build(device, compute)
    except Exception as exc:  # CUDA 不可用时退 CPU
        if device != "cpu":
            notes.append(f"{device} 初始化失败，回退 CPU：{type(exc).__name__}: {exc}")
            device, compute = "cpu", "int8"
            model = build(device, compute)
        else:
            raise

    audio = load_wav(str(job["audio"]))
    segments_iter, info = model.transcribe(
        audio,
        language=str(job.get("language") or "zh"),
        beam_size=int(job.get("beam_size") or 5),
        vad_filter=bool(job.get("vad", True)),
        vad_parameters={"min_silence_duration_ms": 300},
        condition_on_previous_text=False,
        word_timestamps=False,
    )
    segments: list[dict[str, Any]] = []
    for segment in segments_iter:
        text = str(segment.text or "").strip()
        if not text:
            continue
        segments.append({
            "start": round(float(segment.start), 2),
            "end": round(float(segment.end), 2),
            "text": text,
            "avg_logprob": round(float(getattr(segment, "avg_logprob", 0.0) or 0.0), 4),
            "no_speech_prob": round(float(getattr(segment, "no_speech_prob", 0.0) or 0.0), 4),
        })
    return {
        "ok": True,
        "model": model_name,
        "device": device,
        "compute_type": compute,
        "language": str(getattr(info, "language", "") or job.get("language") or "zh"),
        "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 4),
        "duration_s": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
        "elapsed_s": round(time.time() - started, 1),
        "notes": notes,
        "segments": segments,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bili_radar.asr_worker")
    parser.add_argument("--job", required=True, help="任务 JSON")
    parser.add_argument("--out", required=True, help="输出 JSON")
    args = parser.parse_args(argv)

    patch_tempfile_for_windows_acl()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        job = json.loads(Path(args.job).read_text(encoding="utf-8"))
        result = _transcribe(job)
        code = 0
    except Exception as exc:  # noqa: BLE001 - 任何失败都要落盘给主进程
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                  "traceback": traceback.format_exc()[-2000:]}
        code = 1
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
