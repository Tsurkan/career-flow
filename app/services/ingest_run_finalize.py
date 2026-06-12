from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.services.ingest_runtime_context import get_current_ingest_user_id
from app.services.source_run_history import save_source_run_history
from app.services.source_run_state import commit_source_run_update, load_source_cursor, save_source_cursor


def finalize_source_run(
    db,
    *,
    sr,
    source: str,
    started_at: datetime,
    finished_at: datetime,
    ok: bool,
    stats: dict,
    params: dict,
    cursor_updates: Optional[dict] = None,
    last_error: Optional[str] = None,
) -> dict:
    current: dict = {}

    def apply_update() -> dict:
        nonlocal current
        if ok:
            sr.last_success_at = finished_at
        sr.last_error = (last_error or "").strip() or None

        previous = load_source_cursor(sr)
        active_run_id = str(previous.get("active_run_id") or "").strip()
        if not active_run_id:
            active_progress_prev = previous.get("active_progress")
            if isinstance(active_progress_prev, dict):
                active_run_id = str(active_progress_prev.get("run_id") or "").strip()

        current = previous
        if cursor_updates:
            current.update(cursor_updates)
        if active_run_id:
            current["last_run_id"] = active_run_id
        current["active_run_id"] = None
        current["cancel_requested"] = None
        current["cancel_requested_at"] = None
        current["last_run_stats"] = stats
        resolved_user_id = get_current_ingest_user_id()
        if resolved_user_id is not None:
            user_key = f"user:{int(resolved_user_id)}"
            by_user_stats = current.get("last_run_stats_by_user")
            if not isinstance(by_user_stats, dict):
                by_user_stats = {}
            by_user_stats[user_key] = dict(stats or {})
            current["last_run_stats_by_user"] = by_user_stats

            by_user_error = current.get("last_error_by_user")
            if not isinstance(by_user_error, dict):
                by_user_error = {}
            by_user_error[user_key] = sr.last_error or ""
            current["last_error_by_user"] = by_user_error
        save_source_cursor(sr, current)

        save_source_run_history(
            db,
            source=source,
            started_at=started_at,
            finished_at=finished_at,
            ok=ok,
            fetched=int(stats.get("fetched") or 0),
            created=int(stats.get("created") or 0),
            updated=int(stats.get("updated") or 0),
            skipped=int(stats.get("skipped") or 0),
            errors=int(stats.get("errors") or 0),
            error_text=sr.last_error,
            params=params,
        )
        return current

    result = commit_source_run_update(
        db,
        label=f"finalize:{source}",
        apply_update=apply_update,
    )
    return result if isinstance(result, dict) else current
