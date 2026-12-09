"""Read frozen expectations from local data without publishing archive identifiers."""
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "private-acceptance" / "fixtures.json"
_values = json.loads(FIXTURES.read_text(encoding="utf-8")) if FIXTURES.is_file() else None


def archive_field(name: str) -> str:
    # Archive modules are imported even during pytest -m "not archive" collection.
    if _values is None:
        return "missing-archive-" + name
    value = _values[name]
    if not isinstance(value, str) or not value:
        raise ValueError("Invalid archive fixture field: " + name)
    return value
