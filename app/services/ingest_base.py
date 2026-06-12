from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.exc import IntegrityError

from app.services.errors import (
    log_ingest_error,
    make_ingest_error,
)
from app.services.ingest_upsert import (
    UPSERT_CREATED,
    UPSERT_SUPPRESSED,
    UPSERT_UPDATED,
    recover_after_integrity_conflict,
    upsert_job_relations,
)


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestUpsertOutcome:
    status: str
    error: Optional[str] = None
    error_code: str = ""
    stage: str = ""


def append_error_sample(error_samples: list[str], *, limit: int, message: str) -> None:
    if len(error_samples) < int(limit):
        error_samples.append(str(message))


def upsert_with_savepoint_and_recovery(
    db,
    *,
    normalized: Dict[str, Any],
    upsert_job_fn: Callable[[Any, Dict[str, Any]], Tuple[Optional[Any], str]],
    now_fn: Callable[[], datetime],
    source: str = "",
    run_id: object = "",
    stage: str = "upsert",
    rollback_on_integrity: bool = True,
    rollback_on_exception: bool = True,
    commit_on_recovered_update: bool = False,
) -> IngestUpsertOutcome:
    try:
        with db.begin_nested():
            job, upsert_status = upsert_job_fn(db, normalized)
            if job is not None and upsert_status != UPSERT_SUPPRESSED:
                db.flush()
                upsert_job_relations(db, job_id=job.id, data=normalized)
        return IngestUpsertOutcome(status=upsert_status)

    except IntegrityError:
        if rollback_on_integrity:
            db.rollback()

        try:
            recover_status = recover_after_integrity_conflict(
                db,
                normalized,
                now=now_fn(),
            )
            if recover_status == UPSERT_UPDATED:
                if commit_on_recovered_update:
                    db.commit()
                return IngestUpsertOutcome(status=UPSERT_UPDATED)
            if recover_status == UPSERT_SUPPRESSED:
                return IngestUpsertOutcome(status=UPSERT_SUPPRESSED)
            return IngestUpsertOutcome(
                status="error",
                error="IntegrityError: fingerprint collision, but existing not found after rollback",
                error_code="ingest_integrity_conflict",
                stage=stage,
            )
        except Exception as e:
            err = make_ingest_error(
                e,
                source=source,
                stage=stage,
                run_id=run_id,
                job_id=normalized.get("external_id") or "",
                message=f"IntegrityError follow-up failed: {type(e).__name__}: {e}",
            )
            log_ingest_error(LOGGER, err, include_traceback=False, level=logging.WARNING)
            return IngestUpsertOutcome(
                status="error",
                error=err.message,
                error_code=err.error_code,
                stage=stage,
            )

    except Exception as e:
        if rollback_on_exception:
            db.rollback()
        err = make_ingest_error(
            e,
            source=source,
            stage=stage,
            run_id=run_id,
            job_id=normalized.get("external_id") or "",
        )
        log_ingest_error(LOGGER, err, include_traceback=False, level=logging.WARNING)
        return IngestUpsertOutcome(
            status="error",
            error=err.message,
            error_code=err.error_code,
            stage=stage,
        )


def apply_upsert_outcome_counts(
    outcome: IngestUpsertOutcome,
    *,
    created: int,
    updated: int,
    errors: int,
    error_samples: list[str],
    error_samples_limit: int,
) -> tuple[int, int, int]:
    if outcome.status == UPSERT_CREATED:
        return created + 1, updated, errors
    if outcome.status == UPSERT_UPDATED:
        return created, updated + 1, errors
    if outcome.error:
        append_error_sample(
            error_samples,
            limit=error_samples_limit,
            message=outcome.error,
        )
        return created, updated, errors + 1
    return created, updated, errors
