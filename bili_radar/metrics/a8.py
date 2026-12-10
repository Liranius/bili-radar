"""正式 A8 单条指标。"""

from __future__ import annotations

from ..asr import effective_metrics, transcript_state


def evaluate(transcript: dict, *, min_chars: int = 200, min_coverage: float = 0.5) -> dict:
    metrics = effective_metrics(transcript or {})
    state = transcript_state(transcript or {}, min_chars=min_chars, min_coverage=min_coverage)
    passed = state == "ok"
    return {
        "a8": passed,
        "state": state,
        "chars": int(metrics.get("chars") or 0),
        "coverage": float(metrics.get("coverage") or 0),
        "segments": len((transcript or {}).get("segments") or []),
        "min_chars": min_chars,
        "min_coverage": min_coverage,
    }
