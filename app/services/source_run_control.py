from __future__ import annotations

from sqlalchemy.exc import SQLAlchemyError

from app.models import SourceRun
from app.services.source_run_state import commit_source_run_update, load_source_cursor, save_source_cursor
from app.services.time_utils import utc_now_naive


class IngestCancelledError(RuntimeError):
    pass


def request_source_run_cancel(
    db,
    sources: list[str] | tuple[str, ...],
) -> list[str]:
    requested: list[str] = []
    if not sources:
        return requested
    now = utc_now_naive().isoformat(timespec="seconds")

    def apply_update() -> list[str]:
        requested.clear()
        for source in sources:
            source_name = str(source or "").strip()
            if not source_name:
                continue
            sr = db.query(SourceRun).filter(SourceRun.source == source_name).first()
            if sr is None:
                sr = SourceRun(source=source_name)
                db.add(sr)
            cursor = load_source_cursor(sr)
            cursor["cancel_requested"] = True
            cursor["cancel_requested_at"] = now
            save_source_cursor(sr, cursor)
            requested.append(source_name)
        return sorted(set(requested))

    commit_source_run_update(
        db,
        label="cancel",
        apply_update=apply_update,
    )
    return sorted(set(requested))


def raise_if_source_run_cancelled(db, sr: SourceRun | None) -> None:
    if sr is None:
        return
    try:
        db.refresh(sr)
    except SQLAlchemyError:
        pass
    try:
        cursor = load_source_cursor(sr)
    except (AttributeError, TypeError, ValueError):
        cursor = {}
    cancel_requested = bool(cursor.get("cancel_requested"))

    if cancel_requested:
        raise IngestCancelledError("cancelled")


def clear_source_run_statuses(
    db,
    sources: list[str] | tuple[str, ...] | None = None,
) -> int:
    query = db.query(SourceRun)
    rows = query.all()
    if sources:
        allowed = {str(source).strip() for source in sources if str(source).strip()}
        rows = [row for row in rows if row.source in allowed]

    changed = 0

    def apply_update() -> int:
        nonlocal changed
        changed = 0
        for sr in rows:
            cursor = load_source_cursor(sr)
            cursor["active_progress"] = None
            cursor["cancel_requested"] = None
            cursor["cancel_requested_at"] = None
            save_source_cursor(sr, cursor)
            sr.last_error = None
            sr.last_run_at = sr.last_success_at
            changed += 1
        return changed

    commit_source_run_update(
        db,
        label="clear",
        apply_update=apply_update,
    )
    return changed
