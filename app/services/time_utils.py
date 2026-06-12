from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from typing import Optional

try:
    from zoneinfo import ZoneInfo as _ZoneInfo
except Exception:  # pragma: no cover - zoneinfo may be missing in some envs
    _ZoneInfo = None  # type: ignore[misc,assignment]

from app.config import settings


def utc_now_naive() -> datetime:
    """
    Return naive UTC datetime for DB fields stored without timezone info.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_fromtimestamp_naive(ts: int | float) -> datetime:
    """
    Build naive UTC datetime from unix timestamp.
    """
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)


def _get_local_tz() -> tzinfo:
    tz_name = getattr(settings, "timezone", None) or ""
    if tz_name and _ZoneInfo is not None:
        try:
            return _ZoneInfo(tz_name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def to_local(dt: Optional[datetime]) -> Optional[datetime]:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_get_local_tz())


def format_date_de(dt: Optional[datetime]) -> str:
    local = to_local(dt)
    return local.strftime("%d.%m.%Y") if local else ""


def format_dt_de_time(dt: Optional[datetime]) -> str:
    local = to_local(dt)
    return local.strftime("%d.%m.%Y %H:%M") if local else ""


def format_dt_de_time_sec(dt: Optional[datetime]) -> str:
    local = to_local(dt)
    return local.strftime("%d.%m.%Y %H:%M:%S") if local else ""


def format_date_iso(dt: Optional[datetime]) -> str:
    local = to_local(dt)
    return local.strftime("%Y-%m-%d") if local else ""
