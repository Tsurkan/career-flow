from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import settings
from app.db import SessionLocal, engine
from app.models import SourceRun
from app.services.ingest_runtime_context import (
    reset_current_ingest_user_id,
    reset_current_ingest_run_id,
    set_current_ingest_run_id,
    set_current_ingest_user_id,
)
from app.services.ingest_run_finalize import finalize_source_run
from app.services.job_retention import run_job_retention_cleanup_if_due
from app.services.source_run_state import (
    build_last_run_stats,
    ensure_source_run,
    load_source_cursor,
    save_source_cursor,
)
from app.services.user_context import get_active_user_id


LOGGER = logging.getLogger(__name__)

Runner = Callable[[], dict]


def configured_ingest_max_workers(drivername: str) -> int:
    _ = drivername
    raw_value = getattr(settings, "ingest_max_workers", None)
    if raw_value is None:
        configured = 4
    else:
        try:
            configured = int(raw_value)
        except (TypeError, ValueError):
            configured = 4
    return max(1, configured)


_MAX_WORKERS = configured_ingest_max_workers(engine.url.drivername)
_EXECUTOR = ThreadPoolExecutor(max_workers=_MAX_WORKERS, thread_name_prefix="jobhunt-ingest")
_LOCK = threading.Lock()
_RUNNING_BY_SOURCE: dict[str, Future] = {}
_CLAIM_STALE_AFTER_SECONDS = 10 * 60


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _normalize_sources(sources: list[str] | tuple[str, ...]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for source in sources or []:
        key = str(source or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _parse_iso_naive(raw: object) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _cursor_claim_is_busy(cursor: dict, now: datetime) -> bool:
    active = cursor.get("active_progress") if isinstance(cursor, dict) else None
    if not isinstance(active, dict):
        return False
    state = str(active.get("state") or "").strip().lower()
    if state not in {"queued", "running"}:
        return False
    updated_at = _parse_iso_naive(active.get("updated_at"))
    if updated_at is None:
        return True
    return (now - updated_at) <= timedelta(seconds=_CLAIM_STALE_AFTER_SECONDS)


def _lock_source_run_row(db, source: str) -> SourceRun:
    query = db.query(SourceRun).filter(SourceRun.source == source)
    if engine.url.drivername.startswith("postgresql"):
        query = query.with_for_update()
    row = query.first()
    if row is not None:
        return row
    created = SourceRun(source=source)
    db.add(created)
    db.flush()
    return created


def _claim_sources_queued(
    sources: list[str],
    queued_at: datetime,
    *,
    run_id: str,
    user_id: int | None,
) -> list[str]:
    now = _utcnow()
    db = SessionLocal()
    try:
        claimed_rows: dict[str, SourceRun] = {}
        busy: list[str] = []
        for source in sources:
            row = _lock_source_run_row(db, source)
            cursor = load_source_cursor(row)
            if _cursor_claim_is_busy(cursor, now):
                busy.append(source)
                continue
            claimed_rows[source] = row

        if busy:
            db.rollback()
            return sorted(set(busy))

        for source in sources:
            row = claimed_rows[source]
            cursor = load_source_cursor(row)
            cursor["active_progress"] = {
                "state": "queued",
                "pct": 0,
                "detail": "",
                "updated_at": queued_at.isoformat(timespec="seconds"),
                "run_id": run_id,
            }
            if user_id is not None:
                cursor["active_progress"]["user_id"] = int(user_id)
                cursor["active_user_id"] = int(user_id)
            cursor["active_run_id"] = run_id
            save_source_cursor(row, cursor)
        db.commit()
        return []
    except IntegrityError:
        db.rollback()
        return sorted(set(sources))
    finally:
        db.close()


def _cleanup_done_locked() -> None:
    done_sources = [source for source, future in _RUNNING_BY_SOURCE.items() if future.done()]
    for source in done_sources:
        _RUNNING_BY_SOURCE.pop(source, None)


def _busy_sources_locked(sources: list[str]) -> list[str]:
    _cleanup_done_locked()
    active = sorted(source for source, future in _RUNNING_BY_SOURCE.items() if not future.done())
    requested = set(sources)
    return [source for source in active if source in requested]


def get_active_ingest_sources(requested_sources: list[str] | tuple[str, ...] | None = None) -> list[str]:
    requested = set(_normalize_sources(requested_sources or []))
    with _LOCK:
        _cleanup_done_locked()
        active = sorted(source for source, future in _RUNNING_BY_SOURCE.items() if not future.done())
    if not requested:
        return active
    return [source for source in active if source in requested]


def _forget_future(future: Future) -> None:
    with _LOCK:
        for source, stored_future in list(_RUNNING_BY_SOURCE.items()):
            if stored_future is future:
                _RUNNING_BY_SOURCE.pop(source, None)


def _mark_sources_failed(sources: list[str], started_at: datetime, error: str) -> None:
    LOGGER.error("ingest_job_mark_failed sources=%s error=%s", ",".join(sources), error)
    finished_at = _utcnow()
    db = SessionLocal()
    try:
        for source in sources:
            sr = ensure_source_run(db, source)
            sr.last_run_at = started_at
            stats = build_last_run_stats(
                started_at=started_at,
                finished_at=finished_at,
                fetched=0,
                created=0,
                updated=0,
                skipped=0,
                errors=1,
            )
            finalize_source_run(
                db,
                sr=sr,
                source=source,
                started_at=started_at,
                finished_at=finished_at,
                ok=False,
                stats=stats,
                params={"background": True},
                cursor_updates={"active_progress": None},
                last_error=error,
            )
    finally:
        db.close()


def _release_queued_claim(sources: list[str], *, run_id: str) -> None:
    db = SessionLocal()
    try:
        for source in sources:
            sr = db.query(SourceRun).filter(SourceRun.source == source).first()
            if sr is None:
                continue
            cursor = load_source_cursor(sr)
            active = cursor.get("active_progress") if isinstance(cursor.get("active_progress"), dict) else {}
            active_run_id = str(cursor.get("active_run_id") or "").strip()
            active_progress_run_id = str(active.get("run_id") or "").strip()
            if run_id not in {active_run_id, active_progress_run_id}:
                continue
            cursor["active_progress"] = None
            if active_run_id == run_id:
                cursor["active_run_id"] = None
            save_source_cursor(sr, cursor)
        db.commit()
    except SQLAlchemyError:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        LOGGER.exception("ingest_job_release_claim_failed run_id=%s sources=%s", run_id, ",".join(sources))
    finally:
        db.close()


def _run_background(
    job_id: str,
    sources: list[str],
    started_at: datetime,
    runner: Runner,
    *,
    user_id: int | None,
) -> dict:
    LOGGER.info("ingest_job_started job_id=%s sources=%s", job_id, ",".join(sources))
    run_token = set_current_ingest_run_id(job_id)
    user_token = set_current_ingest_user_id(user_id)
    try:
        result = runner()
        if isinstance(result, dict):
            result.setdefault("job_id", job_id)
            result.setdefault("background", True)
            LOGGER.info(
                "ingest_job_finished job_id=%s sources=%s ok=%s fetched=%s created=%s updated=%s errors=%s",
                job_id,
                ",".join(sources),
                bool(result.get("ok")),
                result.get("fetched", ""),
                result.get("created", ""),
                result.get("updated", ""),
                result.get("errors", ""),
            )
            cleanup_result = run_job_retention_cleanup_if_due()
            if cleanup_result:
                result["cleanup"] = cleanup_result
            return result
        LOGGER.error(
            "ingest_job_invalid_result job_id=%s sources=%s result_type=%s",
            job_id,
            ",".join(sources),
            type(result).__name__,
        )
        return {"ok": False, "job_id": job_id, "background": True, "error": "invalid result type"}
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        LOGGER.exception("Background ingest job %s failed for %s", job_id, ", ".join(sources))
        _mark_sources_failed(sources, started_at, error)
        return {"ok": False, "job_id": job_id, "background": True, "error": error}
    finally:
        reset_current_ingest_user_id(user_token)
        reset_current_ingest_run_id(run_token)


def submit_ingest_job(
    *,
    sources: list[str] | tuple[str, ...],
    runner: Runner,
) -> dict:
    source_keys = _normalize_sources(sources)
    if not source_keys:
        return {"ok": False, "started": False, "error": "no sources requested"}

    job_id = uuid.uuid4().hex
    started_at = _utcnow()
    user_id: int | None = None
    db_user = SessionLocal()
    try:
        user_id = get_active_user_id(db_user)
    finally:
        db_user.close()

    db_busy_sources = _claim_sources_queued(
        source_keys,
        started_at,
        run_id=job_id,
        user_id=user_id,
    )
    if db_busy_sources:
        LOGGER.info(
            "ingest_job_busy_db requested_sources=%s busy_sources=%s",
            ",".join(source_keys),
            ",".join(db_busy_sources),
        )
        return {
            "ok": False,
            "started": False,
            "busy": True,
            "busy_sources": db_busy_sources,
            "error": "Ingest is already running. Wait for the current run to finish.",
        }

    with _LOCK:
        busy_sources = _busy_sources_locked(source_keys)
        if busy_sources:
            _release_queued_claim(source_keys, run_id=job_id)
            LOGGER.info(
                "ingest_job_busy requested_sources=%s busy_sources=%s",
                ",".join(source_keys),
                ",".join(busy_sources),
            )
            return {
                "ok": False,
                "started": False,
                "busy": True,
                "busy_sources": busy_sources,
                "error": "Ingest is already running. Wait for the current run to finish.",
            }
        try:
            future = _EXECUTOR.submit(
                _run_background,
                job_id,
                source_keys,
                started_at,
                runner,
                user_id=user_id,
            )
        except RuntimeError as exc:
            _mark_sources_failed(
                source_keys,
                started_at,
                f"{type(exc).__name__}: {exc}",
            )
            return {
                "ok": False,
                "started": False,
                "error": f"failed to submit ingest job: {type(exc).__name__}",
            }
        for source in source_keys:
            _RUNNING_BY_SOURCE[source] = future
        future.add_done_callback(_forget_future)

    LOGGER.info("ingest_job_submitted job_id=%s sources=%s", job_id, ",".join(source_keys))
    return {
        "ok": True,
        "started": True,
        "background": True,
        "job_id": job_id,
        "sources": source_keys,
    }
