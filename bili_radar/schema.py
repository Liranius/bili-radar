"""极简 JSON Schema 校验器（draft-07 子集）。

只实现项目用到的关键字，避免引入 jsonschema 依赖。未识别的关键字忽略。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _join(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def validate(instance: Any, schema: dict, *, path: str = "") -> list[dict]:
    issues: list[dict] = []
    if not isinstance(schema, dict):
        return issues

    expected = schema.get("type")
    if expected is not None:
        types = [expected] if isinstance(expected, str) else list(expected)
        unknown = [t for t in types if t not in _TYPE_CHECKS]
        if unknown:
            raise ValueError(f"schema 里出现不支持的类型：{unknown}")
        if not any(_TYPE_CHECKS[t](instance) for t in types):
            issues.append({"path": path or "$", "message": f"类型应为 {'/'.join(types)}，实际 {type(instance).__name__}"})
            return issues

    if "const" in schema and instance != schema["const"]:
        issues.append({"path": path or "$", "message": f"应等于 {schema['const']!r}"})
    if "enum" in schema and instance not in schema["enum"]:
        issues.append({"path": path or "$", "message": f"取值 {instance!r} 不在允许集合"})

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            issues.append({"path": path or "$", "message": f"长度不能小于 {schema['minLength']}"})
        if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
            issues.append({"path": path or "$", "message": f"长度不能大于 {schema['maxLength']}"})
        if "pattern" in schema and not re.search(str(schema["pattern"]), instance):
            issues.append({"path": path or "$", "message": f"不匹配模式 {schema['pattern']!r}"})

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            issues.append({"path": path or "$", "message": f"不能小于 {schema['minimum']}"})
        if "maximum" in schema and instance > schema["maximum"]:
            issues.append({"path": path or "$", "message": f"不能大于 {schema['maximum']}"})

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < int(schema["minItems"]):
            issues.append({"path": path or "$", "message": f"至少需要 {schema['minItems']} 项"})
        if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
            issues.append({"path": path or "$", "message": f"最多 {schema['maxItems']} 项"})
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(instance):
                issues.extend(validate(item, item_schema, path=_join(path, index)))

    if isinstance(instance, dict):
        for key in schema.get("required") or []:
            if key not in instance:
                issues.append({"path": path or "$", "message": f"缺少必填字段 {key!r}"})
        properties = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                issues.extend(validate(value, properties[key], path=_join(path, key)))
            elif additional is False:
                issues.append({"path": _join(path, key), "message": "不允许的额外字段"})
            elif isinstance(additional, dict):
                issues.extend(validate(value, additional, path=_join(path, key)))

    for keyword, mode in (("allOf", "all"), ("anyOf", "any"), ("oneOf", "one")):
        if keyword not in schema:
            continue
        results = [validate(instance, branch, path=path) for branch in schema[keyword] or []]
        passed = [len(result) == 0 for result in results]
        if mode == "all" and not all(passed):
            issues.append({"path": path or "$", "message": f"不满足 {keyword}"})
        if mode == "any" and not any(passed):
            issues.append({"path": path or "$", "message": f"不满足 {keyword} 任一分支"})
        if mode == "one" and sum(passed) != 1:
            issues.append({"path": path or "$", "message": f"必须且只能满足 {keyword} 一个分支"})
    return issues


def format_issues(issues: Iterable[dict], *, limit: int = 20) -> str:
    return "\n".join(f"- {issue['path']}: {issue['message']}" for issue in list(issues)[:limit])
