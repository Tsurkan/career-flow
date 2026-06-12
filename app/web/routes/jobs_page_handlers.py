from __future__ import annotations

import json
from json import JSONDecodeError
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Callable

from flask import Request

from app.services.list_defaults import LIST_DEFAULTS


@dataclass
class JobsPageDeps:
    SessionLocal: Callable[[], Any]
    build_jobs_listing_context: Callable[..., dict]
    inactive_cutoff: Callable[[], Any]
    build_jobs_feed_page: Callable[..., dict]
    log_jobs_query_telemetry: Callable[..., Any]
    load_user_search_settings: Callable[..., dict]
    jobs_list_base_query: Callable[..., str]
    jobs_page_config: Callable[..., dict[str, object]]
    render_template: Callable[..., Any]
    build_jobs_smart_alerts_payload: Callable[..., dict]
    format_dt_de_time: Callable[[Any], str]
    build_smart_alerts: Callable[..., dict]
    jsonify: Callable[[Any], Any]
    load_visible_job_for_detail: Callable[..., Any]
    is_deleted: Callable[..., bool]
    has_action: Callable[..., bool]
    safe_back_url: Callable[[str], str]
    job_detail_gate_meta: Callable[[Request], dict[str, object]]
    build_job_detail_page_context: Callable[..., tuple[dict, list[str]]]
    format_date_de: Callable[[Any], str]
    supported_resume_pdf_styles: Any
    build_waiting_page_payload: Callable[..., dict]
    build_processed_page_payload: Callable[..., dict]
    t: Callable[[str], str]


def jobs_list(request: Request, *, deps: JobsPageDeps):
    started_at = perf_counter()
    page_size = LIST_DEFAULTS.jobs_feed_page_size

    db = deps.SessionLocal()
    try:
        inactive_cutoff = deps.inactive_cutoff()
        listing_ctx = deps.build_jobs_listing_context(
            db,
            request.args,
            inactive_cutoff=inactive_cutoff,
            show_inactive=False,
        )
        page_payload = deps.build_jobs_feed_page(
            db,
            q=listing_ctx["query"],
            inactive_cutoff=inactive_cutoff,
            page=int(listing_ctx["page"]),
            page_size=page_size,
            sort_by=str(listing_ctx["sort_by"]),
        )
        duration_ms = int((perf_counter() - started_at) * 1000)
        page_items = list(page_payload["items"] or [])
        source_filters = list(listing_ctx["source_filters"] or [])
        deps.log_jobs_query_telemetry(
            "jobs.list",
            duration_ms=duration_ms,
            total_rows=int(page_payload["items_total"] or 0),
            page_rows=len(page_items),
            page=int(page_payload["page"] or 1),
            sort_by=str(page_payload["sort_by"] or ""),
            source_filters_count=len(source_filters),
            search_text=str(listing_ctx["search_text"] or ""),
        )
        user_search_cfg = deps.load_user_search_settings(db)
        gmail_enabled = bool(user_search_cfg.get("gmail_enabled"))
        enabled_sources = list(user_search_cfg.get("enabled_sources") or [])

        return deps.render_template(
            "jobs.html",
            items=page_items,
            items_total=page_payload["items_total"],
            page=page_payload["page"],
            total_pages=page_payload["total_pages"],
            page_links=page_payload["page_links"],
            base_query=deps.jobs_list_base_query(
                search_text=str(listing_ctx["search_text"]),
                show_excluded=bool(listing_ctx["show_excluded"]),
                show_hidden=bool(listing_ctx["show_hidden"]),
                show_online=bool(listing_ctx["show_online"]),
                source_filters_all=bool(listing_ctx["source_filters_all"]),
                source_filters=list(listing_ctx["source_filters"] or []),
                sort_by=page_payload["sort_by"],
            ),
            show_excluded=bool(listing_ctx["show_excluded"]),
            show_hidden=bool(listing_ctx["show_hidden"]),
            show_online=bool(listing_ctx["show_online"]),
            search_text=str(listing_ctx["search_text"]),
            sort_by=page_payload["sort_by"],
            has_online=bool(listing_ctx["has_online"]),
            available_sources=list(listing_ctx["available_sources"] or []),
            source_filters=list(listing_ctx["source_filters"] or []),
            source_filters_all=bool(listing_ctx["source_filters_all"]),
            jobs_page_config=deps.jobs_page_config(
                include_ba_it_100=bool(user_search_cfg.get("ba_it_100_enabled")),
                include_gmail=gmail_enabled,
                enabled_tasks=enabled_sources,
                active_user_id=int(listing_ctx["active_user_id"] or 0) or None,
            ),
            gmail_enabled=gmail_enabled,
        )
    finally:
        db.close()


def api_jobs_smart_alerts(request: Request, *, deps: JobsPageDeps):
    started_at = perf_counter()
    db = deps.SessionLocal()
    try:
        listing_ctx = deps.build_jobs_listing_context(
            db,
            request.args,
            inactive_cutoff=deps.inactive_cutoff(),
            show_inactive=False,
        )
        payload = deps.build_jobs_smart_alerts_payload(
            db,
            q=listing_ctx["query"],
            format_dt=deps.format_dt_de_time,
            alert_builder=deps.build_smart_alerts,
        )
        alerts = payload.get("smart_alerts") if isinstance(payload, dict) else {}
        new_total = 0
        if isinstance(alerts, dict):
            try:
                new_total = int(alerts.get("new_total") or 0)
            except (TypeError, ValueError):
                new_total = 0
        duration_ms = int((perf_counter() - started_at) * 1000)
        deps.log_jobs_query_telemetry(
            "jobs.smart_alerts",
            duration_ms=duration_ms,
            total_rows=new_total,
            source_filters_count=len(list(listing_ctx["source_filters"] or [])),
            search_text=str(listing_ctx["search_text"] or ""),
        )
        return deps.jsonify(payload)
    finally:
        db.close()


def job_detail(request: Request, *, deps: JobsPageDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        job = deps.load_visible_job_for_detail(db, job_id)
        if not job:
            return deps.t("job.detail.errors.job_not_found"), 404
        if deps.is_deleted(db, job_id):
            return deps.t("job.detail.errors.job_not_found"), 404

        applied = deps.has_action(db, job_id, "applied")

        tags = []
        if job.tags_json:
            try:
                tags = json.loads(job.tags_json)
            except (TypeError, JSONDecodeError):
                tags = []

        back_url = deps.safe_back_url(request.args.get("back") or request.referrer)
        gate_meta = deps.job_detail_gate_meta(request)
        job_payload, related_cities = deps.build_job_detail_page_context(
            db,
            job,
            tags=tags,
            applied=applied,
            gate_meta=gate_meta,
            format_date=deps.format_date_de,
            format_dt=deps.format_dt_de_time,
        )
        return deps.render_template(
            "job_detail.html",
            job=job_payload,
            related_cities=related_cities,
            back_url=back_url,
            pdf_style_options=deps.supported_resume_pdf_styles,
        )
    finally:
        db.close()


def jobs_waiting(request: Request, *, deps: JobsPageDeps):
    _ = request
    db = deps.SessionLocal()
    try:
        page_payload = deps.build_waiting_page_payload(
            db,
            args=request.args,
            page_size=LIST_DEFAULTS.jobs_lifecycle_page_size,
        )
        return deps.render_template(
            "jobs_waiting.html",
            **page_payload,
        )
    finally:
        db.close()


def jobs_processed(request: Request, *, deps: JobsPageDeps):
    _ = request
    db = deps.SessionLocal()
    try:
        page_payload = deps.build_processed_page_payload(
            db,
            args=request.args,
            page_size=LIST_DEFAULTS.jobs_lifecycle_page_size,
        )
        return deps.render_template(
            "jobs_processed.html",
            **page_payload,
        )
    finally:
        db.close()
