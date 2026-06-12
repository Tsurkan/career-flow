from __future__ import annotations

import json
from json import JSONDecodeError
import logging
import time
from datetime import datetime
from typing import Callable, Optional, TypeVar

from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.db import SessionLocal
from app.models import SourceRun
from app.services.ingest_runtime_context import (
    get_current_ingest_run_id,
    get_current_ingest_user_id,
)


LOGGER = logging.getLogger(__name__)
_DB_LOCK_RETRY_DELAYS = (0.2, 0.5, 1.0, 2.0, 4.0)
_PROGRESS_HEARTBEAT_SECONDS = 3
_T = TypeVar("_T")


def _progress_timestamp_now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def _is_transient_lock_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in ("deadlock", "lock timeout"))


def _commit_source_run_update(
    db,
    *,
    label: str,
    apply_update: Callable[[], _T],
    raise_on_locked: bool = True,
) -> _T | None:
    attempts = len(_DB_LOCK_RETRY_DELAYS) + 1
    for attempt in range(attempts):
        try:
            result = apply_update()
            db.commit()
            return result
        except OperationalError as exc:
            if not _is_transient_lock_error(exc):
                raise
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            if attempt >= attempts - 1:
                LOGGER.warning("source_run_update_locked_give_up label=%s", label)
                if raise_on_locked:
                    raise
                return None
            delay = _DB_LOCK_RETRY_DELAYS[attempt]
            LOGGER.warning(
                "source_run_update_locked_retry label=%s attempt=%s delay=%s",
                label,
                attempt + 1,
                delay,
            )
            time.sleep(delay)

    return None


def commit_source_run_update(
    db,
    *,
    label: str,
    apply_update: Callable[[], _T],
    raise_on_locked: bool = True,
) -> _T | None:
    return _commit_source_run_update(
        db,
        label=label,
        apply_update=apply_update,
        raise_on_locked=raise_on_locked,
    )


def _same_progress_state(existing: object, incoming: dict) -> bool:
    if not isinstance(existing, dict):
        return False
    existing_keys = {str(key) for key in existing.keys() if str(key) != "updated_at"}
    incoming_keys = {str(key) for key in incoming.keys() if str(key) != "updated_at"}
    if existing_keys != incoming_keys:
        return False
    for key in incoming_keys:
        if existing.get(key) != incoming.get(key):
            return False
    return True


def _parse_progress_timestamp(raw: object) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _should_persist_progress(existing: object, incoming: dict) -> bool:
    if not isinstance(existing, dict):
        return True
    if not _same_progress_state(existing, incoming):
        return True

    existing_ts = _parse_progress_timestamp(existing.get("updated_at"))
    incoming_ts = _parse_progress_timestamp(incoming.get("updated_at"))
    if existing_ts is None or incoming_ts is None:
        return str(existing.get("updated_at") or "") != str(incoming.get("updated_at") or "")

    elapsed = (incoming_ts - existing_ts).total_seconds()
    return elapsed >= float(_PROGRESS_HEARTBEAT_SECONDS)


def ensure_source_run(db, source: str) -> SourceRun:
    row = db.query(SourceRun).filter(SourceRun.source == source).first()
    if row:
        return row

    def apply_update() -> SourceRun:
        existing = db.query(SourceRun).filter(SourceRun.source == source).first()
        if existing:
            return existing
        created = SourceRun(source=source)
        db.add(created)
        return created

    row = _commit_source_run_update(
        db,
        label=f"ensure:{source}",
        apply_update=apply_update,
    )
    if row is None:
        raise RuntimeError(f"failed to ensure source_run row for source={source}")
    return row


def mark_source_run_started(
    db,
    source: str,
    started_at: datetime,
    *,
    run_id: str | None = None,
) -> SourceRun:
    row = ensure_source_run(db, source)
    resolved_run_id = (run_id or get_current_ingest_run_id() or "").strip() or None
    resolved_user_id = get_current_ingest_user_id()

    def apply_update() -> SourceRun:
        target = db.query(SourceRun).filter(SourceRun.source == source).first() or row
        target.last_run_at = started_at
        target.last_error = None
        cursor = load_source_cursor(target)
        if not bool(cursor.get("cancel_requested")):
            cursor["cancel_requested"] = None
            cursor["cancel_requested_at"] = None
        cursor["active_progress"] = {
            "state": "running",
            "pct": 0,
            "detail": "",
            "updated_at": started_at.isoformat(timespec="seconds"),
        }
        if resolved_run_id:
            cursor["active_progress"]["run_id"] = resolved_run_id
            cursor["active_run_id"] = resolved_run_id
        if resolved_user_id is not None:
            cursor["active_progress"]["user_id"] = int(resolved_user_id)
            cursor["active_user_id"] = int(resolved_user_id)
        save_source_cursor(target, cursor)
        return target

    updated_row = _commit_source_run_update(
        db,
        label=f"start:{source}",
        apply_update=apply_update,
    )
    if updated_row is None:
        raise RuntimeError(f"failed to mark source_run started for source={source}")
    return updated_row


def mark_source_run_queued(
    db,
    source: str,
    queued_at: datetime,
    *,
    run_id: str | None = None,
) -> SourceRun:
    row = ensure_source_run(db, source)
    resolved_run_id = (run_id or get_current_ingest_run_id() or "").strip() or None
    resolved_user_id = get_current_ingest_user_id()

    def apply_update() -> SourceRun:
        target = db.query(SourceRun).filter(SourceRun.source == source).first() or row
        cursor = load_source_cursor(target)
        cursor["active_progress"] = {
            "state": "queued",
            "pct": 0,
            "detail": "",
            "updated_at": queued_at.isoformat(timespec="seconds"),
        }
        if resolved_run_id:
            cursor["active_progress"]["run_id"] = resolved_run_id
            cursor["active_run_id"] = resolved_run_id
        if resolved_user_id is not None:
            cursor["active_progress"]["user_id"] = int(resolved_user_id)
            cursor["active_user_id"] = int(resolved_user_id)
        save_source_cursor(target, cursor)
        return target

    updated_row = _commit_source_run_update(
        db,
        label=f"queue:{source}",
        apply_update=apply_update,
    )
    if updated_row is None:
        raise RuntimeError(f"failed to mark source_run queued for source={source}")
    return updated_row


def load_source_cursor(sr: Optional[SourceRun]) -> dict:
    if not sr or not sr.cursor_json:
        return {}
    try:
        data = json.loads(sr.cursor_json) or {}
    except (TypeError, JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def save_source_cursor(sr: SourceRun, cursor: dict) -> None:
    sr.cursor_json = json.dumps(cursor or {}, ensure_ascii=False)


def _update_source_run_progress(sr: SourceRun, progress: dict) -> bool:
    cursor = load_source_cursor(sr)
    existing = cursor.get("active_progress")
    if not _should_persist_progress(existing, progress):
        return False
    cursor["active_progress"] = progress
    save_source_cursor(sr, cursor)
    return True


def _has_pending_non_source_run_changes(db, sr: SourceRun | None) -> bool:
    tracked_source_run_id = getattr(sr, "id", None)
    for collection in (db.new, db.dirty, db.deleted):
        for obj in collection:
            if obj is sr:
                continue
            if isinstance(obj, SourceRun) and tracked_source_run_id and obj.id == tracked_source_run_id:
                continue
            return True
    return False


def save_active_progress(
    db,
    sr: SourceRun,
    *,
    pct: int,
    detail: str = "",
    **extra: object,
) -> None:
    if sr is None:
        return
    updated_at = _progress_timestamp_now()
    progress = {
        "state": "running",
        "pct": max(0, min(100, int(pct))),
        "detail": (detail or "").strip(),
        "updated_at": updated_at,
    }
    resolved_user_id = get_current_ingest_user_id()
    if resolved_user_id is not None:
        progress["user_id"] = int(resolved_user_id)
    for key, value in extra.items():
        if value is None:
            continue
        progress[str(key)] = value
    source_run_id = getattr(sr, "id", None)

    if _has_pending_non_source_run_changes(db, sr):
        # Do not force-commit a batch of job writes just to update a progress
        # heartbeat. The next clean checkpoint/finalize will persist progress.
        return

    if not source_run_id:
        def apply_update_no_id() -> SourceRun:
            _update_source_run_progress(sr, progress)
            return sr

        _commit_source_run_update(
            db,
            label="progress:unsaved",
            apply_update=apply_update_no_id,
            raise_on_locked=False,
        )
        return

    if getattr(db, "in_transaction", lambda: False)():
        def apply_update_same_session() -> SourceRun | None:
            target = db.query(SourceRun).filter(SourceRun.id == source_run_id).first()
            if target is None:
                target = db.query(SourceRun).filter(SourceRun.source == sr.source).first()
            if target is None:
                return None
            _update_source_run_progress(target, progress)
            return target

        updated = _commit_source_run_update(
            db,
            label=f"progress:{getattr(sr, 'source', '') or source_run_id}",
            apply_update=apply_update_same_session,
            raise_on_locked=False,
        )
        if updated is not None:
            sr.cursor_json = updated.cursor_json
        return

    progress_db = SessionLocal()
    try:
        local_cursor = load_source_cursor(sr)
        local_existing = local_cursor.get("active_progress")
        if not _should_persist_progress(local_existing, progress):
            return
        live_sr = progress_db.query(SourceRun).filter(SourceRun.id == source_run_id).first()
        if live_sr is None:
            live_sr = progress_db.query(SourceRun).filter(SourceRun.source == sr.source).first()
        if live_sr is None:
            return
        if not _update_source_run_progress(live_sr, progress):
            sr.cursor_json = live_sr.cursor_json
            return
        try:
            progress_db.commit()
            sr.cursor_json = live_sr.cursor_json
        except OperationalError as exc:
            if not _is_transient_lock_error(exc):
                raise
            LOGGER.warning(
                "source_run_progress_locked_give_up label=%s",
                f"progress-side-session:{getattr(sr, 'source', '') or source_run_id}",
            )
            try:
                progress_db.rollback()
            except SQLAlchemyError:
                pass
    finally:
        progress_db.close()


def build_last_run_stats(
    *,
    started_at: datetime,
    finished_at: datetime,
    fetched: int,
    created: int,
    updated: int,
    skipped: int,
    errors: int,
) -> dict:
    return {
        "fetched": int(fetched),
        "created": int(created),
        "updated": int(updated),
        "skipped": int(skipped),
        "errors": int(errors),
        "duration_ms": int((finished_at - started_at).total_seconds() * 1000),
        "finished_at": finished_at.isoformat(timespec="seconds"),
    }
