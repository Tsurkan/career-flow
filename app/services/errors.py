from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Optional


@dataclass(frozen=True)
class AppServiceError(Exception):
    message: str
    error_code: str
    stage: str
    source: str = ""
    run_id: str = ""
    job_id: str = ""
    cause_type: str = ""

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class IngestServiceError(AppServiceError):
    pass


def _normalize_text(value: object, *, max_len: int = 256) -> str:
    text = str(value or "").strip()
    if len(text) > max_len:
        return text[:max_len]
    return text


def _ingest_error_code_from_exception(exc: BaseException) -> str:
    name = type(exc).__name__.lower()
    if "cancel" in name:
        return "ingest_cancelled"
    if "integrity" in name:
        return "ingest_integrity_conflict"
    if "timeout" in name:
        return "ingest_timeout"
    if "value" in name:
        return "ingest_invalid_input"
    if "runtime" in name:
        return "ingest_runtime_error"
    return "ingest_unhandled_error"


def make_ingest_error(
    exc: BaseException,
    *,
    source: str,
    stage: str,
    run_id: object = "",
    job_id: object = "",
    message: Optional[str] = None,
) -> IngestServiceError:
    err_message = _normalize_text(message if message is not None else str(exc), max_len=1000)
    if not err_message:
        err_message = _normalize_text(type(exc).__name__, max_len=256)
    return IngestServiceError(
        message=err_message,
        error_code=_ingest_error_code_from_exception(exc),
        stage=_normalize_text(stage, max_len=64) or "unknown",
        source=_normalize_text(source, max_len=64),
        run_id=_normalize_text(run_id, max_len=64),
        job_id=_normalize_text(job_id, max_len=128),
        cause_type=type(exc).__name__,
    )


def structured_error_fields(
    *,
    source: object = "",
    run_id: object = "",
    job_id: object = "",
    stage: object = "",
    error_code: object = "",
) -> dict[str, str]:
    return {
        "source": _normalize_text(source, max_len=64),
        "run_id": _normalize_text(run_id, max_len=64),
        "job_id": _normalize_text(job_id, max_len=128),
        "stage": _normalize_text(stage, max_len=64),
        "error_code": _normalize_text(error_code, max_len=64),
    }


def log_ingest_error(
    logger: logging.Logger,
    err: IngestServiceError,
    *,
    include_traceback: bool = True,
    level: int = logging.ERROR,
) -> None:
    payload = structured_error_fields(
        source=err.source,
        run_id=err.run_id,
        job_id=err.job_id,
        stage=err.stage,
        error_code=err.error_code,
    )
    message = f"ingest_error cause={err.cause_type} message={err.message}"
    if include_traceback:
        logger.log(level, message, extra=payload, exc_info=True)
    else:
        logger.log(level, message, extra=payload)
