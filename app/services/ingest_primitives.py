from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from app.services.time_utils import utc_now_naive


def utcnow_naive() -> datetime:
    return utc_now_naive()


def to_str(val: Any, max_len: int | None = None) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip()
    else:
        try:
            s = str(val).strip()
        except (TypeError, ValueError):
            return None
    if not s:
        return None
    if max_len is not None and len(s) > max_len:
        s = s[:max_len]
    return s


def to_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default
