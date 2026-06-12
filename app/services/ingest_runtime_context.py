from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Optional


_CURRENT_INGEST_RUN_ID: ContextVar[Optional[str]] = ContextVar(
    "jobhunt_current_ingest_run_id",
    default=None,
)
_CURRENT_INGEST_USER_ID: ContextVar[Optional[int]] = ContextVar(
    "jobhunt_current_ingest_user_id",
    default=None,
)


def set_current_ingest_run_id(run_id: str | None) -> Token:
    value = (run_id or "").strip() or None
    return _CURRENT_INGEST_RUN_ID.set(value)


def reset_current_ingest_run_id(token: Token) -> None:
    _CURRENT_INGEST_RUN_ID.reset(token)


def get_current_ingest_run_id() -> str:
    return (_CURRENT_INGEST_RUN_ID.get() or "").strip()


def set_current_ingest_user_id(user_id: int | None) -> Token:
    value: Optional[int] = None
    try:
        numeric = int(user_id or 0)
    except (TypeError, ValueError):
        numeric = 0
    if numeric > 0:
        value = numeric
    return _CURRENT_INGEST_USER_ID.set(value)


def reset_current_ingest_user_id(token: Token) -> None:
    _CURRENT_INGEST_USER_ID.reset(token)


def get_current_ingest_user_id() -> int | None:
    value = _CURRENT_INGEST_USER_ID.get()
    if value is None:
        return None
    try:
        numeric = int(value)
    except (TypeError, ValueError):
        return None
    return numeric if numeric > 0 else None
