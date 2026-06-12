from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.models import UserSearchSettings
from app.services.source_catalog import DEFAULT_ENABLED_INGEST_TASKS, normalize_enabled_ingest_tasks
from app.services.user_context import get_active_user, get_active_user_id


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _derive_gmail_token_file(credentials_file: str) -> str:
    text = str(credentials_file or "").strip()
    if not text:
        return ""
    return str(Path(text).expanduser().with_name("gmail_token.json"))


def validate_gmail_settings(cfg: dict[str, object]) -> dict[str, object]:
    label = str(cfg.get("gmail_label") or "").strip()
    credentials_file = str(cfg.get("gmail_credentials_file") or "").strip()
    token_file = _derive_gmail_token_file(credentials_file)
    configured = bool(label)
    errors: list[str] = []
    if configured:
        if not label:
            errors.append("gmail_label_required")
        if not credentials_file:
            errors.append("gmail_credentials_file_required")
        if credentials_file and not Path(credentials_file).expanduser().exists():
            errors.append("gmail_credentials_file_not_found")
        if token_file and not Path(token_file).expanduser().exists():
            errors.append("gmail_token_file_not_found")
    return {
        "configured": configured,
        "enabled": bool(configured and not errors),
        "errors": errors,
    }


def _sources_to_csv(values: list[str] | tuple[str, ...] | set[str] | None) -> str:
    return ",".join(normalize_enabled_ingest_tasks(values))


def _sources_from_csv(raw: object) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return list(DEFAULT_ENABLED_INGEST_TASKS)
    return normalize_enabled_ingest_tasks(text.split(","))


def get_or_create_active_user_search_settings(db) -> UserSearchSettings:
    user = get_active_user(db)
    row = (
        db.query(UserSearchSettings)
        .filter(UserSearchSettings.user_id == user.id)
        .first()
    )
    if row:
        return row

    row = UserSearchSettings(
        user_id=user.id,
        city="",
        radius_km=0,
        keywords="",
        arbeitnow_city_targets_csv="",
        ba_it_100_enabled=0,
        ba_branche=None,
        gmail_label="",
        gmail_query="",
        gmail_max_messages=int(settings.gmail_max_messages or 50),
        gmail_credentials_file="",
        gmail_token_file="",
        enabled_sources_csv=_sources_to_csv(DEFAULT_ENABLED_INGEST_TASKS),
    )
    db.add(row)
    db.commit()
    return row


def load_active_user_search_settings(db) -> dict[str, object]:
    row = get_or_create_active_user_search_settings(db)
    city = str(row.city or "").strip()
    radius_km = _safe_int(row.radius_km, 0)
    keywords = str(row.keywords or "").strip()
    city_targets = str(row.arbeitnow_city_targets_csv or "").strip()
    if not city_targets and city:
        city_targets = city

    ba_branche = _safe_int(getattr(row, "ba_branche", None), 0)
    gmail_max_messages = _safe_int(getattr(row, "gmail_max_messages", None), int(settings.gmail_max_messages or 50))
    user_id = int(row.user_id)

    gmail_label = str(getattr(row, "gmail_label", "") or "").strip()
    gmail_query = str(getattr(row, "gmail_query", "") or "").strip()
    gmail_credentials_file = str(getattr(row, "gmail_credentials_file", "") or "").strip()
    gmail_token_file = _derive_gmail_token_file(gmail_credentials_file)
    enabled_sources = _sources_from_csv(getattr(row, "enabled_sources_csv", "") or "")

    out = {
        "user_id": user_id,
        "city": city,
        "radius_km": max(0, radius_km),
        "keywords": keywords,
        "arbeitnow_city_targets_csv": city_targets,
        "ba_branche": (int(ba_branche) if ba_branche > 0 else None),
        "ba_it_100_enabled": bool(int(ba_branche > 0)),
        "gmail_label": gmail_label,
        "gmail_query": gmail_query,
        "gmail_max_messages": max(1, gmail_max_messages),
        "gmail_credentials_file": gmail_credentials_file,
        "gmail_token_file": gmail_token_file,
        "enabled_sources": enabled_sources,
    }
    gmail_validation = validate_gmail_settings(out)
    out.update(gmail_validation)
    out.update(
        {
            "gmail_configured": bool(gmail_validation.get("configured")),
            "gmail_enabled": bool(gmail_validation.get("enabled")),
            "gmail_errors": list(gmail_validation.get("errors") or []),
        }
    )
    return out

def save_active_user_search_settings(
    db,
    *,
    city: str,
    radius_km: int,
    keywords: str,
    arbeitnow_city_targets_csv: str,
    ba_branche: int | None,
    gmail_label: str | None = None,
    gmail_query: str | None = None,
    gmail_max_messages: int | None = None,
    gmail_credentials_file: str | None = None,
    enabled_sources: list[str] | tuple[str, ...] | set[str] | None = None,
) -> UserSearchSettings:
    row = get_or_create_active_user_search_settings(db)
    current = load_active_user_search_settings(db)
    row.city = str(city or "").strip()
    row.radius_km = max(0, _safe_int(radius_km, 0))
    row.keywords = str(keywords or "").strip()
    row.arbeitnow_city_targets_csv = str(arbeitnow_city_targets_csv or "").strip()
    branch = _safe_int(ba_branche, 0)
    if branch <= 0:
        row.ba_branche = None
        row.ba_it_100_enabled = 0
    else:
        row.ba_branche = int(branch)
        row.ba_it_100_enabled = 1
    _ = int(getattr(row, "user_id", 0) or 0)
    if gmail_label is not None:
        row.gmail_label = str(gmail_label or "").strip()
    else:
        row.gmail_label = str(current.get("gmail_label") or "").strip()
    if gmail_query is not None:
        row.gmail_query = str(gmail_query or "").strip()
    else:
        row.gmail_query = str(current.get("gmail_query") or "").strip()
    if gmail_max_messages is not None:
        row.gmail_max_messages = max(1, _safe_int(gmail_max_messages, int(settings.gmail_max_messages or 50)))
    else:
        row.gmail_max_messages = max(1, _safe_int(current.get("gmail_max_messages"), int(settings.gmail_max_messages or 50)))
    if gmail_credentials_file is not None:
        row.gmail_credentials_file = str(gmail_credentials_file or "").strip()
    else:
        row.gmail_credentials_file = str(current.get("gmail_credentials_file") or "").strip()
    row.gmail_token_file = str(getattr(row, "gmail_token_file", "") or "").strip()
    if enabled_sources is not None:
        row.enabled_sources_csv = _sources_to_csv(enabled_sources)
    else:
        row.enabled_sources_csv = _sources_to_csv(list(current.get("enabled_sources") or DEFAULT_ENABLED_INGEST_TASKS))
    db.commit()
    return row


def get_active_user_search_settings_user_id(db) -> int | None:
    try:
        uid = int(get_active_user_id(db) or 0)
    except (TypeError, ValueError):
        uid = 0
    return uid if uid > 0 else None
