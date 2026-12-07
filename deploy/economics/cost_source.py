#!/usr/bin/env python3
"""Reconcile normalized cost rows to structured, byte-bound source line items."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
from typing import Any

MAX_LINE_ITEMS = 10_000


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _decimal(value: Any, label: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} must be a finite decimal") from None
    if (not parsed.is_finite() or len(parsed.as_tuple().digits) > 38
            or parsed.as_tuple().exponent < -12 or parsed.adjusted() > 18):
        raise ValueError(f"{label} is outside supported decimal precision")
    return parsed


def verify_cost_source(row: dict[str, Any], raw: bytes) -> dict[str, Any]:
    """Verify source-currency line totals and scope against one normalized row.

    This binds a declared amount to a structured export, but cannot authenticate
    the export's origin, completeness, or tax/discount interpretation.
    """
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                              parse_float=Decimal, parse_int=Decimal,
                              parse_constant=lambda value: (_ for _ in ()).throw(
                                  ValueError(f"invalid JSON constant: {value}")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("cost source must be valid structured JSON") from exc
    if not isinstance(document, dict) or set(document) != {"schema_version", "line_items"}:
        raise ValueError("cost source fields must match schema worldos-cost-lines-v1")
    if isinstance(document["schema_version"], bool) or document["schema_version"] != 1:
        raise ValueError("cost source schema_version must equal integer 1")
    lines = document["line_items"]
    if not isinstance(lines, list) or not lines or len(lines) > MAX_LINE_ITEMS:
        raise ValueError(f"cost source line_items must contain 1 to {MAX_LINE_ITEMS} entries")
    source_total = Decimal(0)
    ids: set[str] = set()
    category = row.get("category")
    currency = row.get("source_currency")
    period_start, period_end = row.get("period_start_utc"), row.get("period_end_utc")
    for index, line in enumerate(lines):
        label = f"cost source line_items[{index}]"
        if not isinstance(line, dict) or set(line) != {
            "line_id", "category", "currency", "amount", "period_start_utc", "period_end_utc",
        }:
            raise ValueError(f"{label} fields do not match schema worldos-cost-lines-v1")
        line_id = line["line_id"]
        if not isinstance(line_id, str) or not line_id.strip() or line_id in ids:
            raise ValueError(f"{label}.line_id must be non-empty and unique")
        ids.add(line_id)
        if line["category"] != category or line["currency"] != currency:
            raise ValueError(f"{label} category and currency must match its normalized cost record")
        if line["period_start_utc"] != period_start or line["period_end_utc"] != period_end:
            raise ValueError(f"{label} period must exactly match its normalized cost record")
        amount = _decimal(line["amount"], f"{label}.amount")
        with localcontext() as context:
            context.prec = 80
            source_total += amount
    if source_total < 0:
        raise ValueError("structured source line total must be non-negative after credits")
    fx = _decimal(row.get("fx_rate_to_usd"), "normalized FX rate")
    declared = _decimal(row.get("amount_usd"), "normalized USD amount")
    if fx <= 0 or declared < 0:
        raise ValueError("normalized USD amount and FX rate must be positive or zero as applicable")
    try:
        with localcontext() as context:
            context.prec = 80
            computed = (source_total * fx).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
            expected = declared.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    except InvalidOperation as exc:
        raise ValueError("normalized cost total is outside supported decimal precision") from exc
    if not computed.is_finite() or computed != expected:
        raise ValueError("normalized USD amount does not equal structured source line total times FX rate")
    return {"line_count": len(lines), "source_total": str(source_total),
            "source_currency": currency, "computed_amount_usd": str(computed)}
