from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Optional, TypedDict

from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.models import FilterProfile, FilterProfileChange
from app.services.term_parsing import split_csv_terms
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user_id


WeightedTerm = dict[str, float | str]


class FilterTermsSnapshot(TypedDict):
    exclude_terms: list[str]
    exclude_partial_terms: list[str]
    score_bonus_terms: list[WeightedTerm]
    score_penalty_terms: list[WeightedTerm]


def _active_profile_name(db) -> str:
    user_id = _active_user_id(db)
    if user_id is None:
        raise RuntimeError("active user is required for filter profile access")
    return f"user:{user_id}"


def _active_user_id(db) -> int | None:
    try:
        user_id = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        user_id = 0
    return user_id if user_id > 0 else None


def _safe_json_list(raw: Optional[str], default_values: tuple[str, ...]) -> list[str]:
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                out: list[str] = []
                for x in data:
                    s = str(x or "").strip()
                    if not s:
                        continue
                    if s.lower() not in [y.lower() for y in out]:
                        out.append(s)
                if out:
                    return out
        except (TypeError, JSONDecodeError):
            pass
    return [x for x in default_values if str(x or "").strip()]


def _norm_terms(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        s = str(raw or "").strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def parse_terms_text(raw: str) -> list[str]:
    parts = split_csv_terms(raw or "", dedupe_case_insensitive=False)
    return _norm_terms(parts)


def validate_terms_text(raw: str) -> None:
    text = str(raw or "")
    if "|" in text:
        raise ValueError("pipe_not_allowed")
    if ":" in text:
        raise ValueError("weight_syntax_not_allowed")


def terms_to_text(values: list[str]) -> str:
    return "\n".join(_norm_terms(values))


def terms_to_inline_text(values: list[str]) -> str:
    return ", ".join(_norm_terms(values))


def _safe_weighted_json_list(
    raw: Optional[str],
    default_values: tuple[str, ...],
) -> list[WeightedTerm]:
    data = None
    if raw:
        try:
            data = json.loads(raw)
        except (TypeError, JSONDecodeError):
            data = None
    if not isinstance(data, list):
        data = list(default_values)
    return _norm_weighted_terms(data)


def _parse_weighted_term(raw, default_weight: float) -> tuple[str, float] | None:
    if isinstance(raw, dict):
        term = str(raw.get("term") or "").strip()
        weight_raw = raw.get("weight", default_weight)
    else:
        text = str(raw or "").strip()
        if not text:
            return None
        term = text
        weight_raw = default_weight
        if ":" in text:
            left, _, right = text.rpartition(":")
            if left.strip():
                term = left.strip()
                weight_raw = right.strip()
    if not term:
        return None
    try:
        weight = float(weight_raw)
    except (TypeError, ValueError):
        weight = float(default_weight)
    return term, weight


def _split_weighted_terms_line(raw: str, default_weight: float) -> list[tuple[str, float]]:
    text = str(raw or "").strip()
    if not text:
        return []

    terms_part = text
    weight = float(default_weight)
    if "|" in text:
        raise ValueError("pipe_not_allowed")

    if ":" in text:
        if text.count(":") > 1:
            raise ValueError("invalid_weighted_syntax")
        left, _, right = text.rpartition(":")
        if left.strip():
            terms_part = left.strip()
            try:
                weight = float(str(right).strip())
            except (TypeError, ValueError):
                raise ValueError("invalid_weight")

    parts = [part.strip() for part in str(terms_part).replace(";", ",").split(",")]
    out: list[tuple[str, float]] = []
    for part in parts:
        term = str(part or "").strip()
        if not term:
            raise ValueError("empty_term")
        out.append((term, weight))
    return out


def _norm_weighted_terms(
    values,
    *,
    default_weight: float = 0.0,
) -> list[WeightedTerm]:
    out: list[WeightedTerm] = []
    seen: set[str] = set()
    for raw in values or ():
        parsed_items: list[tuple[str, float]] = []
        if isinstance(raw, str):
            parsed_items = _split_weighted_terms_line(raw, default_weight)
        else:
            parsed = _parse_weighted_term(raw, default_weight)
            if parsed:
                parsed_items = [parsed]
        for term, weight in parsed_items:
            clean_term = str(term or "").strip()
            if not clean_term:
                continue
            key = clean_term.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"term": clean_term, "weight": weight})
    return out


def parse_weighted_terms_text(raw: str, *, default_weight: float) -> list[WeightedTerm]:
    lines = [str(line or "").strip() for line in str(raw or "").splitlines()]
    return _norm_weighted_terms(lines, default_weight=default_weight)


def _weight_to_text(weight: float) -> str:
    if float(weight).is_integer():
        return str(int(weight))
    return f"{weight:g}"


def weighted_terms_to_text(values) -> str:
    items = _norm_weighted_terms(values)
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for item in items:
        term = str(item.get("term") or "").strip()
        if not term:
            continue
        weight = float(item.get("weight") or 0.0)
        weight_text = _weight_to_text(weight)
        if weight_text not in grouped:
            grouped[weight_text] = []
            order.append(weight_text)
        grouped[weight_text].append(term)
    lines: list[str] = []
    for weight_text in order:
        lines.append(f"{', '.join(grouped[weight_text])}: {weight_text}")
    return "\n".join(lines)


def get_or_create_default_profile(db) -> FilterProfile:
    user_id = _active_user_id(db)
    if user_id is None:
        raise RuntimeError("active user is required for filter profile access")
    profile_name = _active_profile_name(db)
    row = db.query(FilterProfile).filter(FilterProfile.user_id == user_id).first()
    if row:
        return row

    row = FilterProfile(
        user_id=user_id,
        name=profile_name,
        exclude_terms_json=json.dumps(list(settings.exclude_terms), ensure_ascii=False),
        exclude_partial_terms_json=json.dumps(
            list(settings.exclude_partial_terms),
            ensure_ascii=False,
        ),
        score_bonus_terms_json=json.dumps(
            _norm_weighted_terms(settings.score_bonus_terms),
            ensure_ascii=False,
        ),
        score_penalty_terms_json=json.dumps(
            _norm_weighted_terms(settings.score_penalty_terms),
            ensure_ascii=False,
        ),
        updated_at=utc_now_naive(),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(FilterProfile).filter(FilterProfile.user_id == user_id).first()
        if existing:
            return existing
        raise
    return row


def load_active_filter_terms(db) -> dict[str, object]:
    row = get_or_create_default_profile(db)
    return {
        "exclude_terms": tuple(_safe_json_list(row.exclude_terms_json, settings.exclude_terms)),
        "exclude_partial_terms": tuple(
            _safe_json_list(
                row.exclude_partial_terms_json,
                settings.exclude_partial_terms,
            )
        ),
        "score_bonus_terms": _safe_weighted_json_list(
            row.score_bonus_terms_json, settings.score_bonus_terms
        ),
        "score_penalty_terms": _safe_weighted_json_list(
            row.score_penalty_terms_json, settings.score_penalty_terms
        ),
    }


def save_active_filter_terms(
    db,
    *,
    exclude_terms: Optional[list[str]] = None,
    exclude_partial_terms: Optional[list[str]] = None,
    score_bonus_terms=None,
    score_penalty_terms=None,
    actor: Optional[str] = None,
) -> FilterProfile:
    row = get_or_create_default_profile(db)
    prev: FilterTermsSnapshot = {
        "exclude_terms": list(_safe_json_list(row.exclude_terms_json, settings.exclude_terms)),
        "exclude_partial_terms": list(_safe_json_list(
            row.exclude_partial_terms_json,
            settings.exclude_partial_terms,
        )),
        "score_bonus_terms": list(_safe_weighted_json_list(
            row.score_bonus_terms_json, settings.score_bonus_terms
        )),
        "score_penalty_terms": list(_safe_weighted_json_list(
            row.score_penalty_terms_json, settings.score_penalty_terms
        )),
    }
    cur: FilterTermsSnapshot = {
        "exclude_terms": (
            _norm_terms(exclude_terms)
            if exclude_terms is not None
            else list(prev["exclude_terms"])
        ),
        "exclude_partial_terms": (
            _norm_terms(exclude_partial_terms)
            if exclude_partial_terms is not None
            else list(prev["exclude_partial_terms"])
        ),
        "score_bonus_terms": (
            _norm_weighted_terms(score_bonus_terms)
            if score_bonus_terms is not None
            else list(prev["score_bonus_terms"])
        ),
        "score_penalty_terms": (
            _norm_weighted_terms(score_penalty_terms)
            if score_penalty_terms is not None
            else list(prev["score_penalty_terms"])
        ),
    }

    row.exclude_terms_json = json.dumps(cur["exclude_terms"], ensure_ascii=False)
    row.exclude_partial_terms_json = json.dumps(
        cur["exclude_partial_terms"],
        ensure_ascii=False,
    )
    row.score_bonus_terms_json = json.dumps(cur["score_bonus_terms"], ensure_ascii=False)
    row.score_penalty_terms_json = json.dumps(cur["score_penalty_terms"], ensure_ascii=False)
    row.updated_at = utc_now_naive()

    if prev != cur:
        db.add(
            FilterProfileChange(
                profile_id=row.id,
                actor=(actor or "").strip() or "ui",
                payload_json=json.dumps({"before": prev, "after": cur}, ensure_ascii=False),
            )
        )

    db.commit()
    return row
