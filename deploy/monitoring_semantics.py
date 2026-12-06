"""Canonical, secret-safe comparison helpers for WorldOS monitoring YAML."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import yaml

MAX_YAML_BYTES = 2 * 1024 * 1024
DURATION_TOKEN = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d|w|y)")
SECRET_KEY = re.compile(r"(?:password|token|secret|credential|api[_-]?key|private[_-]?key|authorization)", re.I)
URL_USERINFO = re.compile(r"https?://[^/@\s:]+:[^/@\s]+@", re.I)
UNITS = {"ms": Decimal("0.001"), "s": Decimal(1), "m": Decimal(60), "h": Decimal(3600),
         "d": Decimal(86400), "w": Decimal(604800), "y": Decimal(31536000)}


class UniqueSafeLoader(yaml.SafeLoader):
    """Safe YAML loader that refuses duplicate mapping keys."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        self.flatten_mapping(node)
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in result
            except TypeError as exc:
                raise yaml.constructor.ConstructorError(None, None, "unhashable mapping key", key_node.start_mark) from exc
            if duplicate:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate mapping key {key!r}", key_node.start_mark)
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def _json_value(value: Any, depth: int = 0, seen: set[int] | None = None) -> Any:
    if depth > 48:
        raise ValueError("YAML nesting exceeds the supported depth")
    if seen is None:
        seen = set()
    if isinstance(value, (dict, list)):
        identity = id(value)
        if identity in seen:
            raise ValueError("recursive YAML aliases are unsupported")
        seen.add(identity)
        try:
            if isinstance(value, dict):
                if any(not isinstance(key, str) for key in value):
                    raise ValueError("YAML mapping keys must be strings")
                for key, child in value.items():
                    if SECRET_KEY.search(key) and not key.lower().endswith(("_file", "_path")):
                        raise ValueError(f"inline secret-like field {key!r} is not allowed")
                    _json_value(child, depth + 1, seen)
                return {key: _json_value(child, depth + 1, seen.copy()) for key, child in value.items()}
            return [_json_value(child, depth + 1, seen.copy()) for child in value]
        finally:
            seen.remove(identity)
    if value is None or isinstance(value, (bool, int, str)):
        if isinstance(value, str) and URL_USERINFO.search(value):
            raise ValueError("inline URL credentials are not allowed in monitoring configuration")
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("non-finite YAML numbers are unsupported")
        return value
    raise ValueError(f"unsupported YAML scalar type: {type(value).__name__}")


def parse_yaml(raw: bytes, label: str) -> Any:
    if not raw or len(raw) > MAX_YAML_BYTES:
        raise ValueError(f"{label} must be non-empty and no larger than 2 MiB")
    try:
        source = raw.decode("utf-8")
        parsed = yaml.load(source, Loader=UniqueSafeLoader)
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"{label} is invalid or ambiguous YAML") from exc
    return _json_value(parsed)


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def yaml_semantic_sha256(raw: bytes, label: str) -> str:
    parsed = parse_yaml(raw, label)
    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must have a top-level mapping")
    return _canonical_hash(parsed)


def duration_seconds(value: Any, label: str) -> str:
    if value is None or value == "":
        return "0"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"{label} is not a finite duration") from exc
        if not number.is_finite() or number < 0:
            raise ValueError(f"{label} must be a finite non-negative duration")
        return _decimal_text(number)
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a Prometheus duration")
    position, total = 0, Decimal(0)
    for match in DURATION_TOKEN.finditer(value):
        if match.start() != position:
            raise ValueError(f"{label} contains an unsupported duration format")
        try:
            amount = Decimal(match.group(1))
        except InvalidOperation as exc:
            raise ValueError(f"{label} contains an invalid duration") from exc
        total += amount * UNITS[match.group(2)]
        position = match.end()
    if position != len(value) or position == 0:
        raise ValueError(f"{label} contains an unsupported duration format")
    return _decimal_text(total)


def _decimal_text(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f") if normalized else "0"


def _string_mapping(value: Any, label: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in value.items()):
        raise ValueError(f"{label} must be a string-to-string mapping")
    return dict(value)


def _rules_projection(groups: Any, *, source: bool) -> list[dict[str, Any]]:
    if not isinstance(groups, list):
        raise ValueError("alert rule groups must be an array")
    normalized_groups: list[dict[str, Any]] = []
    names: set[str] = set()
    source_group_fields = {"name", "interval", "limit", "rules"}
    loaded_group_fields = {
        "name", "file", "interval", "limit", "rules", "evaluationTime",
        "lastEvaluation", "partialResponseStrategy",
    }
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("name"), str) or not group["name"]:
            raise ValueError("alert rule group must have a non-empty name")
        allowed_group_fields = source_group_fields if source else loaded_group_fields
        if set(group) - allowed_group_fields:
            raise ValueError("alert rule group contains unsupported fields")
        if group["name"] in names:
            raise ValueError("duplicate alert rule group names are ambiguous")
        names.add(group["name"])
        rules = group.get("rules")
        if not isinstance(rules, list):
            raise ValueError("alert rule group must have a rules array")
        interval = group.get("interval")
        limit = group.get("limit", 0)
        normalized_rules = []
        identities: set[tuple[str, str]] = set()
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError("alert rule must be a mapping")
            if source:
                source_rule_fields = {"alert", "record", "expr", "for", "keep_firing_for", "labels", "annotations"}
                if set(rule) - source_rule_fields:
                    raise ValueError("staged alert rule contains unsupported fields")
                alert_name, record_name = rule.get("alert"), rule.get("record")
                if bool(alert_name) == bool(record_name):
                    raise ValueError("each rule must declare exactly one alert or record name")
                name = alert_name or record_name
                query = rule.get("expr")
                kind = "alerting" if alert_name else "recording"
                duration = rule.get("for")
                keep_firing = rule.get("keep_firing_for")
            else:
                loaded_rule_fields = {
                    "name", "query", "type", "duration", "keepFiringFor", "labels",
                    "annotations", "health", "lastError", "alerts", "state", "evaluationTime",
                    "lastEvaluation",
                }
                if set(rule) - loaded_rule_fields:
                    raise ValueError("loaded alert rule contains unsupported fields")
                name, query, kind = rule.get("name"), rule.get("query"), rule.get("type")
                duration = rule.get("duration")
                keep_firing = rule.get("keepFiringFor")
            if not isinstance(name, str) or not name or not isinstance(query, str) or not query.strip():
                raise ValueError("alert rule must include a name and query")
            if kind not in {"alerting", "recording"}:
                raise ValueError("alert rule type is unsupported")
            identity = (kind, name)
            if identity in identities:
                raise ValueError("duplicate alert rule identity in group")
            identities.add(identity)
            if kind == "recording" and (duration not in (None, 0, "") or keep_firing not in (None, 0, "")):
                raise ValueError("recording rules cannot declare alert-only durations")
            normalized_rules.append({
                "type": kind, "name": name, "query": query.strip(),
                "duration_seconds": duration_seconds(duration, "rule duration") if kind == "alerting" else "0",
                "keep_firing_for_seconds": duration_seconds(keep_firing, "keep_firing_for") if kind == "alerting" else "0",
                "labels": _string_mapping(rule.get("labels"), "rule labels"),
                "annotations": _string_mapping(rule.get("annotations"), "rule annotations"),
            })
        normalized_groups.append({
            "name": group["name"],
            "interval_seconds": duration_seconds(interval, "group interval") if interval else "0",
            "limit": limit if isinstance(limit, int) and not isinstance(limit, bool) else _raise_limit(),
            "rules": normalized_rules,
        })
    normalized_groups.sort(key=lambda item: item["name"])
    return normalized_groups


def _raise_limit() -> int:
    raise ValueError("alert rule group limit must be an integer")


def source_rules_semantic_sha256(raw: bytes) -> str:
    parsed = parse_yaml(raw, "staged alert rules")
    if not isinstance(parsed, dict) or set(parsed) != {"groups"}:
        raise ValueError("staged alert rules must contain exactly a groups field")
    return _canonical_hash(_rules_projection(parsed["groups"], source=True))


def loaded_rules_semantic_sha256(groups: Any) -> str:
    return _canonical_hash(_rules_projection(groups, source=False))

