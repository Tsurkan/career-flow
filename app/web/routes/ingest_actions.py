from __future__ import annotations

from flask import Request

from app.i18n import T
from app.web.routes.ingest_shared import (
    IngestRouteDeps,
    busy_payload,
    busy_response_for_sources,
    json_or_redirect,
    read_optional_param,
)


def ingest_ba(request: Request, deps: IngestRouteDeps):
    busy_response = busy_response_for_sources(request, deps, ["ba"])
    if busy_response is not None:
        return busy_response
    cfg = deps.load_runtime_ingest_settings()["ba"]
    result = deps.submit_ingest_job(
        sources=["ba"],
        runner=lambda: deps.run_ba_ingest(
            city=cfg["city"],
            radius_km=cfg["radius_km"],
            page_size=cfg["page_size"],
            days=cfg["days"],
            keywords=cfg["keywords"],
        ),
    )
    return json_or_redirect(request, result)


def ingest_ba_it_100km(request: Request, deps: IngestRouteDeps):
    busy_response = busy_response_for_sources(request, deps, ["ba"])
    if busy_response is not None:
        return busy_response
    cfg = deps.load_runtime_ingest_settings().get("ba") or {}
    result = deps.submit_ingest_job(
        sources=["ba"],
        runner=lambda: deps.run_ba_ingest(
            city=cfg.get("city") or "",
            radius_km=int(cfg.get("radius_km") or 0),
            page_size=int(cfg.get("page_size") or deps.settings.ba_page_size),
            days=int(cfg.get("days") or deps.settings.ba_max_days),
            keywords=cfg.get("keywords") or "",
            extra_params=dict(cfg.get("extra_params") or {}),
        ),
    )
    return json_or_redirect(request, result)


def ingest_jooble(request: Request, deps: IngestRouteDeps):
    busy_response = busy_response_for_sources(request, deps, ["jooble"])
    if busy_response is not None:
        return busy_response
    cfg = deps.load_runtime_ingest_settings()["jooble"]
    result = deps.submit_ingest_job(
        sources=["jooble"],
        runner=lambda: deps.run_jooble_ingest(
            keywords=cfg["keywords"],
            location=cfg["location"],
            radius_km=cfg["radius_km"],
            page_size=deps.settings.jooble_page_size,
            max_pages=deps.settings.jooble_max_pages,
            api_key=deps.settings.jooble_api_key,
        ),
    )
    return json_or_redirect(request, result)


def ingest_arbeitnow(request: Request, deps: IngestRouteDeps):
    busy_response = busy_response_for_sources(request, deps, ["arbeitnow"])
    if busy_response is not None:
        return busy_response
    cfg = deps.load_runtime_ingest_settings()["arbeitnow"]
    result = deps.submit_ingest_job(
        sources=["arbeitnow"],
        runner=lambda: deps.run_arbeitnow_ingest(
            page_size=deps.settings.arbeitnow_page_size,
            max_pages=deps.settings.arbeitnow_max_pages,
            city=cfg["city"],
            city_targets=cfg["city_targets"],
            radius_km=cfg["radius_km"],
            keywords=cfg["keywords"],
            allow_remote_anywhere=True,
        ),
    )
    return json_or_redirect(request, result)


def ingest_kleinanzeigen(request: Request, deps: IngestRouteDeps):
    busy_response = busy_response_for_sources(request, deps, ["kleinanzeigen"])
    if busy_response is not None:
        return busy_response
    cfg = deps.load_runtime_ingest_settings()["kleinanzeigen"]
    result = deps.submit_ingest_job(
        sources=["kleinanzeigen"],
        runner=lambda: deps.run_kleinanzeigen_ingest(
            keywords=cfg["keywords"],
            city=cfg["city"],
            radius_km=cfg["radius_km"],
            cities_file=str(deps.settings.kleinanzeigen_cities_file),
            allow_remote_anywhere=True,
        ),
    )
    return json_or_redirect(request, result)


def ingest_all(request: Request, deps: IngestRouteDeps):
    runtime_cfg = deps.load_runtime_ingest_settings()
    ba_it_enabled = False
    gmail_enabled = bool((runtime_cfg.get("gmail") or {}).get("enabled"))
    enabled_sources = (
        list(runtime_cfg.get("enabled_sources") or [])
        if "enabled_sources" in runtime_cfg
        else None
    )
    requested_task_sources = deps.ingest_all_task_sources(
        include_ba_it_100=ba_it_enabled,
        include_gmail=gmail_enabled,
        enabled_tasks=enabled_sources,
    )
    requested_run_sources = deps.resolve_run_sources_for_tasks(requested_task_sources)
    db = deps.SessionLocal()
    try:
        busy_sources = deps.get_busy_sources(db, requested_run_sources)
    finally:
        db.close()
    enabled_task_sources = [
        task_source
        for task_source in requested_task_sources
        if not any(source in busy_sources for source in deps.ingest_task_run_sources(task_source))
    ]
    if not enabled_task_sources:
        return json_or_redirect(request, busy_payload(busy_sources))

    parallel = (request.form.get("parallel") or request.args.get("parallel") or "0") == "1"
    gmail_label_raw = read_optional_param(request, "gmail_label")
    gmail_query_raw = read_optional_param(request, "gmail_query")
    gmail_max_messages_raw = read_optional_param(request, "gmail_max_messages")
    gmail_backfill = (read_optional_param(request, "gmail_backfill") or "0").strip() == "1"
    gmail_force_reprocess = (read_optional_param(request, "gmail_force_reprocess") or "0").strip() == "1"

    gmail_label = None if gmail_label_raw is None else str(gmail_label_raw).strip()
    gmail_query = None if gmail_query_raw is None else str(gmail_query_raw).strip()
    gmail_max_messages = None
    if gmail_max_messages_raw is not None:
        try:
            gmail_max_messages = int(str(gmail_max_messages_raw).strip())
        except (TypeError, ValueError):
            gmail_max_messages = None

    enabled_run_sources = deps.resolve_run_sources_for_tasks(enabled_task_sources)
    result = deps.submit_ingest_job(
        sources=enabled_run_sources,
        runner=lambda: deps.run_all_ingests(
            parallel=parallel,
            enabled_sources=enabled_task_sources,
            gmail_label=gmail_label,
            gmail_query=gmail_query,
            gmail_backfill=gmail_backfill,
            gmail_force_reprocess=gmail_force_reprocess,
            gmail_max_messages=gmail_max_messages,
        ),
    )
    if busy_sources:
        result["skipped_busy_sources"] = busy_sources
    return json_or_redirect(request, result)


def ingest_gmail(request: Request, deps: IngestRouteDeps):
    return _ingest_gmail_for_sources(
        request,
        deps,
        ["stepstone_email", "indeed_email"],
    )


def ingest_gmail_stepstone(request: Request, deps: IngestRouteDeps):
    return _ingest_gmail_for_sources(
        request,
        deps,
        ["stepstone_email"],
    )


def ingest_gmail_indeed(request: Request, deps: IngestRouteDeps):
    return _ingest_gmail_for_sources(
        request,
        deps,
        ["indeed_email"],
    )


def _ingest_gmail_for_sources(
    request: Request,
    deps: IngestRouteDeps,
    selected_sources: list[str],
):
    busy_response = busy_response_for_sources(request, deps, selected_sources)
    if busy_response is not None:
        return busy_response

    runtime_cfg = deps.load_runtime_ingest_settings()
    gmail_cfg = runtime_cfg.get("gmail") or {}
    if not bool(gmail_cfg.get("enabled")):
        return json_or_redirect(
            request,
            {
                "ok": False,
                "error": T.get(
                    "ingest.error.gmail_not_configured",
                    "Gmail source is not configured for the active user.",
                ),
                "validation_errors": list(gmail_cfg.get("errors") or []),
            },
        )
    label_raw = read_optional_param(request, "label")
    query_raw = read_optional_param(request, "query")
    label = (gmail_cfg.get("label") or "") if label_raw is None else str(label_raw)
    query = (gmail_cfg.get("query") or "") if query_raw is None else str(query_raw)
    label = (label or "").strip()
    query = (query or "").strip()
    backfill = (request.form.get("backfill") or request.args.get("backfill") or "0").strip() == "1"
    force_reprocess = (request.form.get("force_reprocess") or request.args.get("force_reprocess") or "0").strip() == "1"
    max_messages_raw = (request.form.get("max_messages") or request.args.get("max_messages") or "").strip()
    try:
        if max_messages_raw:
            max_messages = int(max_messages_raw)
        else:
            max_messages = int(gmail_cfg.get("max_messages") or deps.settings.gmail_max_messages)
    except (TypeError, ValueError):
        max_messages = int(gmail_cfg.get("max_messages") or deps.settings.gmail_max_messages)

    result = deps.submit_ingest_job(
        sources=list(selected_sources),
        runner=lambda: deps.run_gmail_ingest(
            label=label,
            query=query,
            providers=list(selected_sources),
            max_messages=max_messages,
            backfill=backfill,
            force_reprocess=force_reprocess,
            credentials_file=str(gmail_cfg.get("credentials_file") or ""),
            token_file=str(gmail_cfg.get("token_file") or ""),
        ),
    )
    return json_or_redirect(request, result)
