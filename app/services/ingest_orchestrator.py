from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db import SessionLocal
from app.services.errors import log_ingest_error, make_ingest_error
from app.models import SourceRun
from app.services.ingest_arbeitnow import run_arbeitnow_ingest
from app.services.ingest_ba import run_ba_ingest
from app.services.ingest_gmail import run_gmail_ingest
from app.services.ingest_kleinanzeigen import run_kleinanzeigen_ingest
from app.services.ingest_jooble import run_jooble_ingest
from app.services.ingest_runtime_context import (
    get_current_ingest_user_id,
    reset_current_ingest_user_id,
    set_current_ingest_user_id,
)
from app.services.source_run_state import (
    commit_source_run_update,
    build_last_run_stats,
    load_source_cursor,
    save_source_cursor,
)
from app.services.source_catalog import ingest_task_run_sources
from app.services.term_parsing import split_csv_terms
from app.services.user_search_settings import (
    load_active_user_search_settings,
    validate_gmail_settings,
)
from app.services.user_context import get_active_user_id


LOGGER = logging.getLogger(__name__)


def load_runtime_ingest_settings() -> dict:
    db = SessionLocal()
    try:
        user_cfg = load_active_user_search_settings(db)
        city = str(user_cfg.get("city") or "").strip()
        radius_km = int(user_cfg.get("radius_km") or 0)
        keywords = str(user_cfg.get("keywords") or "").strip()
        arbeitnow_csv = str(user_cfg.get("arbeitnow_city_targets_csv") or "").strip()
        ba_branche = user_cfg.get("ba_branche")
        gmail_label = str(user_cfg.get("gmail_label") or "").strip()
        gmail_query = str(user_cfg.get("gmail_query") or "").strip()
        gmail_max_messages = int(user_cfg.get("gmail_max_messages") or settings.gmail_max_messages or 50)
        gmail_credentials_file = str(user_cfg.get("gmail_credentials_file") or "").strip()
        gmail_token_file = str(user_cfg.get("gmail_token_file") or "").strip()
        gmail_validation = validate_gmail_settings(
            {
                "gmail_label": gmail_label,
                "gmail_query": gmail_query,
                "gmail_credentials_file": gmail_credentials_file,
                "gmail_token_file": gmail_token_file,
            }
        )

        ba_days = int(settings.ba_max_days)
        shared_keywords = keywords
        arbeitnow_city_targets = split_csv_terms(
            arbeitnow_csv
        )
        if not arbeitnow_city_targets and city:
            arbeitnow_city_targets = [city]

        return {
            "enabled_sources": list(user_cfg.get("enabled_sources") or []),
            "ba": {
                "city": city,
                "radius_km": radius_km,
                "page_size": int(settings.ba_page_size),
                "days": ba_days,
                "keywords": keywords,
                "extra_params": (
                    {"branche": int(ba_branche)}
                    if ba_branche is not None
                    else {}
                ),
            },
            "jooble": {
                "keywords": shared_keywords,
                "location": city,
                "radius_km": radius_km,
            },
            "arbeitnow": {
                "city": city,
                "city_targets": arbeitnow_city_targets,
                "radius_km": radius_km,
                "keywords": keywords,
                "city_targets_csv": arbeitnow_csv,
            },
            "kleinanzeigen": {
                "city": city,
                "radius_km": radius_km,
                "keywords": keywords,
            },
            "gmail": {
                "label": gmail_label,
                "query": gmail_query,
                "max_messages": max(1, gmail_max_messages),
                "credentials_file": gmail_credentials_file,
                "token_file": gmail_token_file,
                "enabled": bool(gmail_validation.get("enabled")),
                "errors": list(gmail_validation.get("errors") or []),
            },
        }
    finally:
        db.close()


def run_ingest_guarded(source: str, runner, *, user_id: int | None = None):
    user_token = set_current_ingest_user_id(user_id)
    try:
        result = runner()
    except Exception as e:
        log_ingest_error(
            LOGGER,
            make_ingest_error(
                e,
                source=source,
                stage="run_ingest_guarded",
            ),
        )
        return {
            "source": source,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 1,
            "error_samples": [str(e)],
            "ok": False,
            "error": str(e),
        }
    finally:
        reset_current_ingest_user_id(user_token)
    if isinstance(result, dict):
        result.setdefault("source", source)
        return result
    return {
        "source": source,
        "fetched": 0,
        "created": 0,
        "updated": 0,
        "errors": 1,
        "error_samples": ["invalid result type"],
        "ok": False,
        "error": "invalid result type",
    }


def _task_cancel_requested(task_source: str) -> bool:
    run_sources = ingest_task_run_sources(task_source)
    db = SessionLocal()
    try:
        try:
            rows = db.query(SourceRun).filter(SourceRun.source.in_(run_sources)).all()
        except SQLAlchemyError:
            LOGGER.warning(
                "task_cancel_check_failed",
                extra={
                    "source": task_source,
                    "run_id": "",
                    "job_id": "",
                    "stage": "cancel_check",
                    "error_code": "ingest_runtime_error",
                },
            )
            return False
        for row in rows:
            if bool(load_source_cursor(row).get("cancel_requested")):
                return True
        return False
    finally:
        db.close()


def _clear_cancelled_queued_task(task_source: str) -> None:
    run_sources = ingest_task_run_sources(task_source)
    db = SessionLocal()
    try:
        rows = db.query(SourceRun).filter(SourceRun.source.in_(run_sources)).all()

        def apply_update() -> int:
            changed = 0
            finished_at = datetime.utcnow()
            stats = build_last_run_stats(
                started_at=finished_at,
                finished_at=finished_at,
                fetched=0,
                created=0,
                updated=0,
                skipped=1,
                errors=0,
            )
            stats["cancelled_before_start"] = True
            for row in rows:
                cursor = load_source_cursor(row)
                cursor["active_progress"] = None
                cursor["cancel_requested"] = None
                cursor["cancel_requested_at"] = None
                cursor["last_run_stats"] = stats
                save_source_cursor(row, cursor)
                changed += 1
            return changed

        commit_source_run_update(
            db,
            label=f"cancel_queued:{task_source}",
            apply_update=apply_update,
        )
    finally:
        db.close()


def _cancelled_before_start_result(task_source: str) -> dict:
    _clear_cancelled_queued_task(task_source)
    return {
        "source": task_source,
        "fetched": 0,
        "created": 0,
        "updated": 0,
        "errors": 0,
        "error_samples": [],
        "ok": False,
        "cancelled": True,
        "skipped_before_start": True,
    }


def sum_result_metric(results: dict[str, dict], key: str) -> int:
    total = 0
    for r in results.values():
        try:
            total += int(r.get(key) or 0)
        except (TypeError, ValueError):
            pass
    return total


def run_all_ingests(
    parallel: bool = False,
    *,
    enabled_sources: list[str] | tuple[str, ...] | None = None,
    gmail_label: str | None = None,
    gmail_query: str | None = None,
    gmail_backfill: bool = False,
    gmail_force_reprocess: bool = False,
    gmail_max_messages: int | None = None,
) -> dict:
    ingest_user_id = get_current_ingest_user_id()
    if ingest_user_id is None:
        db = SessionLocal()
        try:
            try:
                ingest_user_id = get_active_user_id(db)
            except SQLAlchemyError:
                LOGGER.warning(
                    "active_user_resolution_failed",
                    extra={
                        "source": "all",
                        "run_id": "",
                        "job_id": "",
                        "stage": "resolve_active_user",
                        "error_code": "ingest_runtime_error",
                    },
                )
                ingest_user_id = None
        finally:
            db.close()

    cfg = load_runtime_ingest_settings()
    tasks = {
        "gmail": lambda: run_gmail_ingest(
            label=cfg["gmail"]["label"] if gmail_label is None else gmail_label,
            query=cfg["gmail"]["query"] if gmail_query is None else gmail_query,
            max_messages=cfg["gmail"]["max_messages"] if gmail_max_messages is None else gmail_max_messages,
            backfill=bool(gmail_backfill),
            force_reprocess=bool(gmail_force_reprocess),
            credentials_file=cfg["gmail"]["credentials_file"],
            token_file=cfg["gmail"]["token_file"],
        ),
        "jooble": lambda: run_jooble_ingest(
            keywords=cfg["jooble"]["keywords"],
            location=cfg["jooble"]["location"],
            radius_km=cfg["jooble"]["radius_km"],
            page_size=settings.jooble_page_size,
            max_pages=settings.jooble_max_pages,
            api_key=settings.jooble_api_key,
        ),
        "arbeitnow": lambda: run_arbeitnow_ingest(
            page_size=settings.arbeitnow_page_size,
            max_pages=settings.arbeitnow_max_pages,
            city=cfg["arbeitnow"]["city"],
            city_targets=cfg["arbeitnow"]["city_targets"],
            radius_km=cfg["arbeitnow"]["radius_km"],
            keywords=cfg["arbeitnow"]["keywords"],
            allow_remote_anywhere=True,
        ),
        "kleinanzeigen": lambda: run_kleinanzeigen_ingest(
            keywords=cfg["kleinanzeigen"]["keywords"],
            city=cfg["kleinanzeigen"]["city"],
            radius_km=cfg["kleinanzeigen"]["radius_km"],
            cities_file=str(settings.kleinanzeigen_cities_file),
            allow_remote_anywhere=True,
        ),
        "ba": lambda: run_ba_ingest(
            city=cfg["ba"]["city"],
            radius_km=cfg["ba"]["radius_km"],
            page_size=cfg["ba"]["page_size"],
            days=cfg["ba"]["days"],
            keywords=cfg["ba"]["keywords"],
            extra_params=dict(cfg["ba"].get("extra_params") or {}),
        ),
    }
    if enabled_sources:
        allowed = {
            str(source).strip().lower()
            for source in enabled_sources
            if str(source).strip()
        }
        tasks = {
            source: runner
            for source, runner in tasks.items()
            if source in allowed
        }
    if not tasks:
        return {
            "ok": True,
            "parallel": bool(parallel),
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 0,
            "sources": {},
        }

    results: dict[str, dict] = {}
    if parallel:
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            futures = {
                pool.submit(run_ingest_guarded, source, runner, user_id=ingest_user_id): source
                for source, runner in tasks.items()
            }
            for future in as_completed(futures):
                source = futures[future]
                results[source] = future.result()
    else:
        for source, runner in tasks.items():
            if _task_cancel_requested(source):
                results[source] = _cancelled_before_start_result(source)
                continue
            results[source] = run_ingest_guarded(source, runner, user_id=ingest_user_id)

    return {
        "ok": all(bool(r.get("ok")) for r in results.values()),
        "parallel": bool(parallel),
        "fetched": sum_result_metric(results, "fetched"),
        "created": sum_result_metric(results, "created"),
        "updated": sum_result_metric(results, "updated"),
        "errors": sum_result_metric(results, "errors"),
        "sources": results,
    }
