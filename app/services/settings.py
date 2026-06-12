from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.settings_actions import (
    parse_scoring_terms_action,
    save_filter_settings_action,
    save_scoring_settings_action,
    save_search_settings_action,
)
from app.services.settings_search_view import build_search_settings_context


def _form_get(form: Mapping[str, Any], name: str, default: str | None = None) -> str | None:
    value = form.get(name, default)
    return value if isinstance(value, str) or value is None else str(value)


def _form_getlist(form: Mapping[str, Any], name: str) -> list[str]:
    getlist = getattr(form, "getlist", None)
    if callable(getlist):
        return [str(value) for value in getlist(name)]
    value = form.get(name)
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [str(item) for item in value]
    return [str(value)]


def collect_search_settings_form(form: Mapping[str, Any]) -> dict[str, str | list[str] | None]:
    return {
        "city": _form_get(form, "city"),
        "radius_km_raw": _form_get(form, "radius_km"),
        "keywords": _form_get(form, "keywords"),
        "arbeitnow_city_targets": _form_get(form, "arbeitnow_city_targets"),
        "ba_branche_raw": _form_get(form, "ba_branche"),
        "gmail_label": _form_get(form, "gmail_label"),
        "gmail_query": _form_get(form, "gmail_query"),
        "gmail_max_messages_raw": _form_get(form, "gmail_max_messages"),
        "gmail_credentials_file": _form_get(form, "gmail_credentials_file"),
        "enabled_sources": (
            _form_getlist(form, "enabled_sources")
            if _form_get(form, "settings_section") == "common"
            else None
        ),
    }


def collect_filter_settings_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {
        "exclude_terms_raw": _form_get(form, "exclude_terms", "") or "",
        "exclude_partial_terms_raw": _form_get(form, "exclude_partial_terms", "") or "",
    }


def collect_scoring_settings_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {
        "score_bonus_terms_raw": _form_get(form, "score_bonus_terms", "") or "",
        "score_penalty_terms_raw": _form_get(form, "score_penalty_terms", "") or "",
    }


__all__ = [
    "build_search_settings_context",
    "collect_filter_settings_form",
    "collect_scoring_settings_form",
    "collect_search_settings_form",
    "parse_scoring_terms_action",
    "save_filter_settings_action",
    "save_scoring_settings_action",
    "save_search_settings_action",
]
