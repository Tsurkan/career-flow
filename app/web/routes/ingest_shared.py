from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Request, jsonify, redirect

from app.i18n import T
from app.web.routes.common import _safe_back_url


@dataclass
class IngestRouteDeps:
    settings: Any
    SessionLocal: Callable[[], Any]
    engine: Any
    load_runtime_ingest_settings: Callable[[], dict]
    submit_ingest_job: Callable[..., dict]
    run_all_ingests: Callable[..., dict]
    run_ba_ingest: Callable[..., dict]
    run_jooble_ingest: Callable[..., dict]
    run_arbeitnow_ingest: Callable[..., dict]
    run_kleinanzeigen_ingest: Callable[..., dict]
    run_gmail_ingest: Callable[..., dict]
    get_busy_sources: Callable[..., list[str]]
    build_source_statuses: Callable[..., list[dict]]
    request_source_run_cancel: Callable[..., list[str]]
    clear_source_run_statuses: Callable[..., int]
    top_job_cities: Callable[..., list[tuple[str, int]]]
    ingest_all_task_sources: Callable[..., list[str]]
    ingest_task_run_sources: Callable[..., list[str]]
    resolve_run_sources_for_tasks: Callable[..., list[str]]
    ingest_run_sources: list[str]
    apply_runtime_filter_terms: Callable[[Any], None]
    rescore_all_jobs: Callable[[Any], tuple[int, int]]
    logger: Any


def read_optional_param(request: Request, name: str):
    if name in request.form:
        return request.form.get(name)
    if name in request.args:
        return request.args.get(name)
    return None


def json_or_redirect(request: Request, payload: dict):
    next_url = request.form.get("next") or request.args.get("next")
    if next_url:
        return redirect(_safe_back_url(next_url))
    return jsonify(payload)


def busy_payload(sources: list[str]):
    return {
        "ok": False,
        "busy": True,
        "busy_sources": list(sources or []),
        "error": T["ingest.error.busy"],
    }


def busy_response_for_sources(request: Request, deps: IngestRouteDeps, sources: list[str]):
    check_sources = sources
    db = deps.SessionLocal()
    try:
        busy_sources = deps.get_busy_sources(db, check_sources)
    finally:
        db.close()
    if busy_sources:
        deps.logger.info(
            "ingest_route_busy requested_sources=%s busy_sources=%s",
            ",".join(sources),
            ",".join(busy_sources),
        )
        return json_or_redirect(request, busy_payload(busy_sources))
    return None
