from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Literal

from app.db import SessionLocal
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.job_scoring_sync import rescore_all_jobs
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.user_context import get_active_user_id


LOGGER = logging.getLogger(__name__)

RescoreMode = Literal["all", "score", "excluded"]

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jobhunt-rescore")
_LOCK = threading.Lock()
_LATEST_FUTURE: Future | None = None
_LAST_RESULT: dict[str, object] | None = None
_ACTIVE_COUNT = 0


def _normalize_mode(mode: str) -> RescoreMode:
    if mode in {"score", "excluded"}:
        return mode
    return "all"


def _run_rescore_job(job_id: str, mode: RescoreMode, user_id: int | None) -> dict[str, object]:
    global _ACTIVE_COUNT
    with _LOCK:
        _ACTIVE_COUNT += 1
    LOGGER.info("job_rescore_started job_id=%s mode=%s", job_id, mode)
    token = set_current_ingest_user_id(user_id)
    db = SessionLocal()
    try:
        apply_runtime_filter_terms(db)
        updated, total = rescore_all_jobs(
            db,
            update_score=mode in {"all", "score"},
            update_excluded=mode in {"all", "excluded"},
        )
        result: dict[str, object] = {
            "ok": True,
            "job_id": job_id,
            "mode": mode,
            "updated": updated,
            "total": total,
        }
        LOGGER.info(
            "job_rescore_finished job_id=%s mode=%s updated=%s total=%s",
            job_id,
            mode,
            updated,
            total,
        )
        return result
    except Exception as exc:
        LOGGER.exception("job_rescore_failed job_id=%s mode=%s", job_id, mode)
        return {
            "ok": False,
            "job_id": job_id,
            "mode": mode,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        db.close()
        reset_current_ingest_user_id(token)
        with _LOCK:
            _ACTIVE_COUNT = max(0, _ACTIVE_COUNT - 1)


def _finish_rescore(future: Future) -> None:
    global _LAST_RESULT
    try:
        result = future.result()
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    with _LOCK:
        _LAST_RESULT = result


def submit_rescore_job(*, mode: str) -> dict[str, object]:
    global _LATEST_FUTURE
    mode_norm = _normalize_mode(mode)
    job_id = uuid.uuid4().hex
    db = SessionLocal()
    try:
        user_id = get_active_user_id(db)
    finally:
        db.close()
    future = _EXECUTOR.submit(_run_rescore_job, job_id, mode_norm, user_id)
    future.add_done_callback(_finish_rescore)
    with _LOCK:
        _LATEST_FUTURE = future
    return {
        "ok": True,
        "started": True,
        "background": True,
        "job_id": job_id,
        "mode": mode_norm,
    }


def get_rescore_status() -> dict[str, object]:
    with _LOCK:
        running = _ACTIVE_COUNT > 0 or (_LATEST_FUTURE is not None and not _LATEST_FUTURE.done())
        last_result = dict(_LAST_RESULT or {})
    return {
        "running": running,
        "last_result": last_result,
    }
