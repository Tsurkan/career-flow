from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from app.models import SourceRunHistory
from app.services.ingest_runtime_context import get_current_ingest_user_id


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def save_source_run_history(
    db,
    *,
    source: str,
    started_at: datetime,
    finished_at: datetime,
    ok: bool,
    fetched: int = 0,
    created: int = 0,
    updated: int = 0,
    skipped: int = 0,
    errors: int = 0,
    error_text: Optional[str] = None,
    params: Optional[dict[str, Any]] = None,
    user_id: int | None = None,
) -> None:
    resolved_user_id = user_id
    if resolved_user_id is None:
        resolved_user_id = get_current_ingest_user_id()
    try:
        resolved_user_id = int(resolved_user_id or 0) or None
    except (TypeError, ValueError):
        resolved_user_id = None

    row = SourceRunHistory(
        user_id=resolved_user_id,
        source=(source or "").strip(),
        started_at=started_at,
        finished_at=finished_at,
        ok=1 if ok else 0,
        fetched=_to_int(fetched),
        created=_to_int(created),
        updated=_to_int(updated),
        skipped=_to_int(skipped),
        errors=_to_int(errors),
        error_text=(error_text or "").strip() or None,
        params_json=json.dumps(params or {}, ensure_ascii=False),
    )
    db.add(row)
