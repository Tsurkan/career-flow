from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Any


CANONICAL_FIELDS: tuple[str, ...] = (
    "source",
    "external_id",
    "title",
    "company_name",
    "company_city",
    "location_text",
    "is_remote",
    "url",
    "description_any",
    "published_at",
    "tags_any",
    "location_or_city",
)

QUALITY_FIELDS: tuple[str, ...] = (
    "title",
    "company_name",
    "url",
    "location_or_city",
    "description_any",
    "published_at",
    "external_id",
)


def _has_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    return True


def _has_description_any(row: dict[str, Any]) -> bool:
    return _has_value(row.get("description_text")) or _has_value(row.get("description_html"))


def _has_tags_any(row: dict[str, Any]) -> bool:
    tags = row.get("tags_json")
    if tags is None:
        return False
    if isinstance(tags, list):
        return len(tags) > 0
    if isinstance(tags, str):
        raw = tags.strip()
        if not raw:
            return False
        if raw == "[]":
            return False
        try:
            parsed = json.loads(raw)
        except (TypeError, JSONDecodeError):
            return True
        if isinstance(parsed, list):
            return len(parsed) > 0
        return bool(parsed)
    return bool(tags)


def _field_present(field: str, row: dict[str, Any]) -> bool:
    if field == "description_any":
        return _has_description_any(row)
    if field == "tags_any":
        return _has_tags_any(row)
    if field == "location_or_city":
        return _has_value(row.get("location_text")) or _has_value(row.get("company_city"))
    if field == "is_remote":
        return ("is_remote" in row) and (row.get("is_remote") is not None)
    return _has_value(row.get(field))


def init_mapping_diagnostics() -> dict[str, Any]:
    return {
        "mapping_total": 0,
        "mapping_missing_counts": {field: 0 for field in CANONICAL_FIELDS},
        "_quality_present_checks": 0,
        "_quality_total_checks": 0,
    }


def observe_mapping_row(diag: dict[str, Any], normalized: dict[str, Any]) -> None:
    if not isinstance(diag, dict) or not isinstance(normalized, dict):
        return

    try:
        diag["mapping_total"] = int(diag.get("mapping_total") or 0) + 1
    except (TypeError, ValueError):
        diag["mapping_total"] = 1

    missing_counts = diag.get("mapping_missing_counts")
    if not isinstance(missing_counts, dict):
        missing_counts = {field: 0 for field in CANONICAL_FIELDS}
        diag["mapping_missing_counts"] = missing_counts

    for field in CANONICAL_FIELDS:
        if _field_present(field, normalized):
            continue
        missing_counts[field] = int(missing_counts.get(field) or 0) + 1

    present_checks = 0
    for field in QUALITY_FIELDS:
        if _field_present(field, normalized):
            present_checks += 1

    diag["_quality_present_checks"] = int(diag.get("_quality_present_checks") or 0) + present_checks
    diag["_quality_total_checks"] = int(diag.get("_quality_total_checks") or 0) + len(QUALITY_FIELDS)


def finalize_mapping_diagnostics(diag: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(diag, dict):
        return {
            "mapping_total": 0,
            "mapping_missing_counts": {field: 0 for field in CANONICAL_FIELDS},
            "mapping_missing_rates_pct": {field: 0 for field in CANONICAL_FIELDS},
            "mapping_quality_pct": 0,
        }

    total = int(diag.get("mapping_total") or 0)
    raw_counts = diag.get("mapping_missing_counts")
    if not isinstance(raw_counts, dict):
        raw_counts = {}

    missing_counts: dict[str, int] = {}
    for field in CANONICAL_FIELDS:
        missing_counts[field] = int(raw_counts.get(field) or 0)

    if total <= 0:
        rates = {field: 0 for field in CANONICAL_FIELDS}
    else:
        rates = {
            field: int(round(100.0 * (missing_counts[field] / float(total))))
            for field in CANONICAL_FIELDS
        }

    q_total = int(diag.get("_quality_total_checks") or 0)
    q_present = int(diag.get("_quality_present_checks") or 0)
    if q_total <= 0:
        quality = 0
    else:
        quality = int(round(100.0 * (q_present / float(q_total))))
    if quality < 0:
        quality = 0
    if quality > 100:
        quality = 100

    return {
        "mapping_total": total,
        "mapping_missing_counts": missing_counts,
        "mapping_missing_rates_pct": rates,
        "mapping_quality_pct": quality,
    }
