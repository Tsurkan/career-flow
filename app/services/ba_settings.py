from __future__ import annotations

import hashlib
import json
from json import JSONDecodeError
from datetime import datetime
from typing import Optional

from app.config import settings
from app.models import SourceRun
from app.services.time_utils import utc_now_naive


def get_ba_source_run(db, source: str = "ba") -> Optional[SourceRun]:
    source_name = (source or "ba").strip().lower() or "ba"
    return db.query(SourceRun).filter(SourceRun.source == source_name).first()


def _load_cursor_json(sr: Optional[SourceRun]) -> dict:
    if sr and sr.cursor_json:
        try:
            return json.loads(sr.cursor_json) or {}
        except (TypeError, JSONDecodeError):
            return {}
    return {}


def _safe_int(val, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _parse_iso_datetime(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def params_hash(city: str, radius_km: int, keywords: str) -> str:
    key = f"{city}|{radius_km}|{keywords}".lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def compute_max_pages(max_ergebnisse, page_size: int) -> int:
    total = _safe_int(max_ergebnisse, 0) if max_ergebnisse is not None else 0
    if total <= 0:
        return 0
    if page_size <= 0:
        return 0
    return (total + page_size - 1) // page_size


def compute_ba_days(
    sr: Optional[SourceRun],
    city: str,
    radius_km: int,
    keywords: str,
) -> int:
    if not sr:
        return settings.ba_max_days

    data = _load_cursor_json(sr)
    last_hash = data.get("last_params_hash") or ""
    current_hash = params_hash(city, radius_km, keywords)
    if last_hash != current_hash:
        return settings.ba_max_days

    if not sr.last_success_at:
        return settings.ba_max_days

    full_scan_interval = _safe_int(
        getattr(settings, "ba_full_scan_interval_days", 7),
        7,
    )
    if full_scan_interval < 1:
        full_scan_interval = 1

    last_full_scan_at = _parse_iso_datetime(data.get("last_full_scan_at"))
    if not last_full_scan_at:
        return settings.ba_max_days

    full_scan_age_days = (utc_now_naive() - last_full_scan_at).days
    if full_scan_age_days >= full_scan_interval:
        return settings.ba_max_days

    days = (utc_now_naive() - sr.last_success_at).days + 1
    if days < 1:
        days = 1
    if days > settings.ba_max_days:
        days = settings.ba_max_days
    return days
