"""审计 formal/raw 模式的独立进程回归。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BV = "BV1000000001"
_MISSING = object()


def _make_run(root: Path, *, display_quote: object = "标题",
              formal: bool = True, quote: str = "标题",
              evidence_id: str = "E0", anchor: dict | None = None,
              structure: list | None = None) -> Path:
    (root / "analysis" / "jobs").mkdir(parents=True)
    (root / "evidence").mkdir(parents=True)
    job = ("- [E0] source=title | 标题\n"
           "- [E1] source=transcript | P1 0.0–1.0s | 原句\n")
    (root / "analysis" / "jobs" / f"{BV}.final.md").write_text(job, encoding="utf-8")
    hook = {
        "claim_type": "transcript_observation", "evidence_source": "transcript",
        "verification": "verified", "evidence_id": "E1", "quote": "原句",
        "time_anchor": anchor or {"page": 1, "start_s": 0.0, "end_s": 1.0},
        "type": ["story"], "why": "hook",
    }
    analysis = {
        "bvid": BV,
        "highlights": [{"claim_type": "title_claim", "evidence_source": "title",
                        "verification": "verified", "evidence_id": evidence_id,
                        "quote": quote, "type": "insight", "strength": 3, "why": "标题"}],
        "hook": hook,
        "structure": structure or [],
    }
    if formal:
        entries = {
            "highlights[0]": {"quote": quote,
                              "sent_span": [0, len(str(display_quote or ""))],
                              "match": "exact"},
            "hook": {"quote": "原句", "display_quote": "原句", "sent_span": [0, 2],
                     "match": "exact"},
        }
        if display_quote is not _MISSING:
            entries["highlights[0]"]["display_quote"] = display_quote
        analysis["provenance"] = {"display_quotes": entries}
    (root / "analysis" / f"{BV}.json").write_text(
        json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
    raw_analysis = dict(analysis)
    raw_analysis.pop("provenance", None)
    (root / "analysis" / "out").mkdir()
    (root / "analysis" / "out" / f"{BV}.json").write_text(
        json.dumps(raw_analysis, ensure_ascii=False), encoding="utf-8")
    (root / "evidence" / f"{BV}.json").write_text(json.dumps({
        "items": [
            {"id": "E0", "source": "title", "sent_text": "标题",
             "original_text": "标题", "redactions": []},
            {"id": "E1", "source": "transcript", "sent_text": "原句",
             "original_text": "原句", "redactions": [], "page": 1,
             "start_s": 0.0, "end_s": 1.0},
        ]}, ensure_ascii=False), encoding="utf-8")
    return root


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "tools/audit_analysis_inputs.py", str(root), *args],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_formal_display_quote_missing_empty_null():
    root = ROOT / "data" / "_test_audit_modes_formal"
    shutil.rmtree(root, ignore_errors=True)
    try:
        for value in (_MISSING, "", None):
            shutil.rmtree(root, ignore_errors=True)
            _make_run(root, display_quote=value)
            out = root / "audit.json"
            result = _run(root, "--mode", "formal", "--out", str(out))
            assert result.returncode == 1, result.stdout + result.stderr
            payload = _load(out)
            assert any(issue["type"] == "display_quote_missing" for issue in payload["issues"])
            assert payload["counts"]["quotes_mapping_ok"] == 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_normal_formal_and_raw_modes():
    root = ROOT / "data" / "_test_audit_modes_normal"
    shutil.rmtree(root, ignore_errors=True)
    try:
        _make_run(root)
        out = root / "formal.json"
        result = _run(root, "--mode", "formal", "--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        payload = _load(out)
        assert payload["mode"] == "formal" and payload["mapping_applicable"] is True
        assert payload["counts"]["quotes_mapping_ok"] == 2

        raw_out = root / "raw.json"
        result = _run(root, "--mode", "raw", "--out", str(raw_out))
        assert result.returncode == 0, result.stdout + result.stderr
        payload = _load(raw_out)
        assert payload["mode"] == "raw" and payload["mapping_applicable"] is False
        assert payload["counts"]["quotes_mapping_ok"] == 0
        assert not any(issue["type"] == "legacy_unverified" for issue in payload["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_raw_rejects_tampering_and_bad_anchor_structure():
    root = ROOT / "data" / "_test_audit_modes_raw_bad"
    shutil.rmtree(root, ignore_errors=True)
    try:
        _make_run(root, formal=False, quote="伪造引文")
        out = root / "raw.json"
        result = _run(root, "--mode", "raw", "--out", str(out))
        assert result.returncode == 1
        assert any(issue["type"] == "quote_not_in_sent" for issue in _load(out)["issues"])

        shutil.rmtree(root, ignore_errors=True)
        _make_run(root, formal=False, anchor={"page": 1, "start_s": 5.0, "end_s": 6.0},
                  structure=[{"page": 1, "start_s": 5.0, "end_s": 6.0,
                              "role": "demo", "summary": "越界"}])
        result = _run(root, "--mode", "raw", "--out", str(out))
        assert result.returncode == 1
        types = {issue["type"] for issue in _load(out)["issues"]}
        assert "anchor_out_of_range" in types
        assert "structure_uncovered" in types

        shutil.rmtree(root, ignore_errors=True)
        _make_run(root, formal=False, evidence_id="E9")
        result = _run(root, "--mode", "raw", "--out", str(out))
        assert result.returncode == 1
        assert any(issue["type"] == "unsent_id" for issue in _load(out)["issues"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_default_outputs_do_not_overwrite():
    root = ROOT / "data" / "_test_audit_modes_defaults"
    shutil.rmtree(root, ignore_errors=True)
    try:
        _make_run(root)
        assert _run(root, "--mode", "formal").returncode == 0
        assert _run(root, "--mode", "raw").returncode == 0
        formal_out = root / "analysis" / "input-audit.json"
        raw_out = root / "analysis" / "input-audit-raw.json"
        assert formal_out.exists() and raw_out.exists()
        formal = _load(formal_out)
        raw = _load(raw_out)
        assert formal["mode"] == "formal" and formal["counts"]["quotes_mapping_ok"] == 2
        assert raw["mode"] == "raw" and raw["mapping_applicable"] is False
        assert formal["analysis_dir"] != raw["analysis_dir"]
    finally:
        shutil.rmtree(root, ignore_errors=True)
