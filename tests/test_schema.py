"""结构校验回归：13 个分析向量的 L1 结果。"""

from __future__ import annotations

import json
from pathlib import Path

from bili_radar import schema as schema_lib
from bili_radar.analyze import PACKAGED_SCHEMA

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/analysis.schema.json").read_text(encoding="utf-8"))
EXPECTED = {
    "valid-comments-only.json": True,
    "invalid-missing-evidence-source.json": False,
    "invalid-score-out-of-range.json": False,
    "evidence-mismatch.json": True,
    "no-time-anchor.json": True,
    "normalized-match.json": True,
    "scope-violation.json": True,
    "invalid-no-transcript-structure.json": True,
    "wrong-time-range.json": True,
    "danmaku-8s.json": True,
    "title-only.json": True,
    "invalid-claims-transcript.json": True,
    "redacted-mention.json": True,
}


def test_all_vectors():
    for name, expected_pass in EXPECTED.items():
        data = json.loads((ROOT / "schemas/vectors" / name).read_text(encoding="utf-8"))
        issues = schema_lib.validate(data, SCHEMA)
        assert (not issues) is expected_pass, f"{name}: {issues[:3]}"


def test_packaged_schema_matches_repo_copy():
    assert PACKAGED_SCHEMA.exists(), "wheel 内必须带上分析 schema"
    packaged = json.loads(PACKAGED_SCHEMA.read_text(encoding="utf-8"))
    assert packaged == SCHEMA
