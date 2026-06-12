from __future__ import annotations

from app.config import settings
from app.services.filter_profiles import (
    parse_terms_text,
    parse_weighted_terms_text,
    save_active_filter_terms,
    validate_terms_text,
)
from app.services.job_scoring_sync import rescore_all_jobs
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.user_search_settings import (
    load_active_user_search_settings,
    save_active_user_search_settings,
)


def save_search_settings_action(
    db,
    *,
    city: str | None,
    radius_km_raw: str | None,
    keywords: str | None,
    arbeitnow_city_targets: str | None,
    ba_branche_raw: str | None,
    gmail_label: str | None,
    gmail_query: str | None,
    gmail_max_messages_raw: str | None,
    gmail_credentials_file: str | None,
    enabled_sources: list[str] | tuple[str, ...] | None = None,
) -> None:
    current = load_active_user_search_settings(db)

    city = (city.strip() if isinstance(city, str) else str(current.get("city") or "").strip())
    radius_km_raw = (
        radius_km_raw.strip()
        if isinstance(radius_km_raw, str)
        else str(current.get("radius_km") or 0)
    )
    keywords = (
        keywords.strip()
        if isinstance(keywords, str)
        else str(current.get("keywords") or "").strip()
    )
    arbeitnow_city_targets = (
        arbeitnow_city_targets.strip()
        if isinstance(arbeitnow_city_targets, str)
        else str(current.get("arbeitnow_city_targets_csv") or "").strip()
    )
    ba_branche_raw = (
        ba_branche_raw.strip()
        if isinstance(ba_branche_raw, str)
        else (str(current.get("ba_branche")) if current.get("ba_branche") is not None else "")
    )
    gmail_label = (
        gmail_label.strip()
        if isinstance(gmail_label, str)
        else str(current.get("gmail_label") or "").strip()
    )
    gmail_query = (
        gmail_query.strip()
        if isinstance(gmail_query, str)
        else str(current.get("gmail_query") or "").strip()
    )
    gmail_max_messages_raw = (
        gmail_max_messages_raw.strip()
        if isinstance(gmail_max_messages_raw, str)
        else str(current.get("gmail_max_messages") or int(settings.gmail_max_messages or 50))
    )
    gmail_credentials_file = (
        gmail_credentials_file.strip()
        if isinstance(gmail_credentials_file, str)
        else str(current.get("gmail_credentials_file") or "").strip()
    )
    try:
        radius_km = int(radius_km_raw) if radius_km_raw != "" else 0
    except (TypeError, ValueError):
        radius_km = 0
    try:
        ba_branche = int(ba_branche_raw) if ba_branche_raw != "" else None
    except (TypeError, ValueError):
        ba_branche = None
    if ba_branche is not None and ba_branche <= 0:
        ba_branche = None
    try:
        gmail_max_messages = int(gmail_max_messages_raw) if gmail_max_messages_raw != "" else None
    except (TypeError, ValueError):
        gmail_max_messages = None

    save_active_user_search_settings(
        db,
        city=city,
        radius_km=radius_km,
        keywords=keywords,
        arbeitnow_city_targets_csv=arbeitnow_city_targets,
        ba_branche=ba_branche,
        gmail_label=gmail_label,
        gmail_query=gmail_query,
        gmail_max_messages=gmail_max_messages,
        gmail_credentials_file=gmail_credentials_file,
        enabled_sources=enabled_sources,
    )


def save_filter_settings_action(
    db,
    *,
    exclude_terms_raw: str,
    exclude_partial_terms_raw: str,
) -> None:
    validate_terms_text(exclude_terms_raw or "")
    validate_terms_text(exclude_partial_terms_raw or "")
    save_active_filter_terms(
        db,
        exclude_terms=parse_terms_text(exclude_terms_raw or ""),
        exclude_partial_terms=parse_terms_text(exclude_partial_terms_raw or ""),
        actor="ui",
    )
    apply_runtime_filter_terms(db)
    db.commit()
    rescore_all_jobs(db, update_score=False, update_excluded=True)


def parse_scoring_terms_action(
    *,
    score_bonus_terms_raw: str,
    score_penalty_terms_raw: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    bonus_terms = parse_weighted_terms_text(
        score_bonus_terms_raw or "",
        default_weight=5.0,
    )
    penalty_terms = parse_weighted_terms_text(
        score_penalty_terms_raw or "",
        default_weight=-5.0,
    )
    return bonus_terms, penalty_terms


def save_scoring_settings_action(
    db,
    *,
    bonus_terms: list[dict[str, object]],
    penalty_terms: list[dict[str, object]],
) -> None:
    save_active_filter_terms(
        db,
        score_bonus_terms=bonus_terms,
        score_penalty_terms=penalty_terms,
        actor="ui",
    )
    apply_runtime_filter_terms(db)
    db.commit()
    rescore_all_jobs(db, update_score=True, update_excluded=False)
