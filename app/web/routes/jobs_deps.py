from __future__ import annotations

from urllib.parse import urlencode

from flask import Request, jsonify, render_template, request

from app.services.source_catalog import build_jobs_page_source_config
from app.i18n import T
from app.web.routes.jobs_actions_handlers import JobsActionDeps
from app.web.routes.jobs_page_handlers import JobsPageDeps


def t(key: str) -> str:
    return T.get(key, key)


def jobs_page_config(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | None = None,
    active_user_id: int | None = None,
) -> dict[str, object]:
    return {
        "active_user_id": active_user_id,
        "storage": {
            "filters": "jobs_filters_v2",
            "scroll": "jobsScrollY",
            "insight_tab": "jobsInsightTab",
            "ingest_reload": "jobsIngestReloadAfterFinish",
        },
        "endpoints": {
            "fetch_all": "/ingest/all",
            "stop_all": "/ingest/stop",
            "clear_statuses": "/source-statuses/clear",
        },
        "messages": {
            "fetch": t("jobs.actions.fetch"),
            "stop_refresh": t("jobs.actions.stop_refresh"),
            "refresh_single_hint": t("jobs.sources.refresh_single_hint"),
            "overlay_error": t("jobs.overlay.error"),
            "common_error": t("common.error"),
            "loading_short": t("common.loading_short"),
            "placeholder": t("common.placeholder"),
            "status_label": {
                "ok": t("jobs.sources.status.ok"),
                "error": t("jobs.sources.status.error"),
                "interrupted": t("jobs.sources.status.interrupted"),
                "never": t("jobs.sources.status.never"),
                "queued": t("jobs.sources.status.queued"),
                "running": t("jobs.sources.status.running"),
            },
            "alerts": {
                "new_jobs": t("jobs.alerts.new_jobs"),
                "remote_jobs": t("jobs.alerts.remote_jobs"),
                "top_companies": t("jobs.alerts.top_companies"),
                "top_sources": t("jobs.alerts.top_sources"),
            },
            "gmail_group_label": t("jobs.sources.gmail_group"),
        },
        **build_jobs_page_source_config(
            include_ba_it_100=include_ba_it_100,
            include_gmail=include_gmail,
            enabled_tasks=enabled_tasks,
            translate=t,
        ),
    }


def jobs_list_base_query(
    *,
    search_text: str,
    show_excluded: bool,
    show_hidden: bool,
    show_online: bool,
    source_filters_all: bool,
    source_filters: list[str],
    sort_by: str,
) -> str:
    params: list[tuple[str, str]] = []
    if search_text:
        params.append(("q", search_text))
    if show_excluded:
        params.append(("show_excluded", "1"))
    if show_hidden:
        params.append(("show_hidden", "1"))
    if show_online:
        params.append(("show_online", "1"))
    if not source_filters_all:
        params.append(("source_mode", "custom"))
    for source in source_filters:
        params.append(("source", source))
    if sort_by:
        params.append(("sort", sort_by))
    return urlencode(params)


def job_detail_gate_meta(req: Request | None = None) -> dict[str, object]:
    args = req.args if req is not None else request.args
    gate_error = (args.get("gate_error") or "").strip()
    override_for = (args.get("override_for") or "").strip().lower()
    if override_for not in {"apply", "apply_manual"}:
        override_for = ""
    return {
        "gate_error": gate_error,
        "show_apply_override": override_for == "apply",
        "show_apply_manual_override": override_for == "apply_manual",
    }


def build_jobs_page_deps(
    *,
    SessionLocal,
    build_jobs_listing_context,
    inactive_cutoff,
    build_jobs_feed_page,
    log_jobs_query_telemetry,
    load_user_search_settings,
    load_visible_job_for_detail,
    is_deleted,
    has_action,
    safe_back_url,
    build_job_detail_page_context,
    format_date_de,
    format_dt_de_time,
    supported_resume_pdf_styles,
    build_waiting_page_payload,
    build_processed_page_payload,
    build_jobs_smart_alerts_payload,
    build_smart_alerts,
) -> JobsPageDeps:
    return JobsPageDeps(
        SessionLocal=SessionLocal,
        build_jobs_listing_context=build_jobs_listing_context,
        inactive_cutoff=inactive_cutoff,
        build_jobs_feed_page=build_jobs_feed_page,
        log_jobs_query_telemetry=log_jobs_query_telemetry,
        load_user_search_settings=load_user_search_settings,
        jobs_list_base_query=jobs_list_base_query,
        jobs_page_config=jobs_page_config,
        render_template=render_template,
        build_jobs_smart_alerts_payload=build_jobs_smart_alerts_payload,
        format_dt_de_time=format_dt_de_time,
        build_smart_alerts=build_smart_alerts,
        jsonify=jsonify,
        load_visible_job_for_detail=load_visible_job_for_detail,
        is_deleted=is_deleted,
        has_action=has_action,
        safe_back_url=safe_back_url,
        job_detail_gate_meta=job_detail_gate_meta,
        build_job_detail_page_context=build_job_detail_page_context,
        format_date_de=format_date_de,
        supported_resume_pdf_styles=supported_resume_pdf_styles,
        build_waiting_page_payload=build_waiting_page_payload,
        build_processed_page_payload=build_processed_page_payload,
        t=t,
    )


def build_jobs_action_deps(
    *,
    SessionLocal,
    evaluate_pre_submit_gate,
    apply_gate_payload,
    mark_job_as_applied,
    mark_job_as_unapplied,
    save_job_manual_description_action,
    save_user_job_contact,
    save_company_profile_for_job,
    update_job_from_form,
    save_apply_metadata_for_job,
    enrich_job_detail_action,
    set_job_pipeline_apply_in_progress_action,
    reactivate_job_action,
    hide_job_action,
    unhide_job_action,
    delete_job_action,
    mark_job_unavailable_action,
    redirect_next,
    safe_back_url,
) -> JobsActionDeps:
    return JobsActionDeps(
        SessionLocal=SessionLocal,
        evaluate_pre_submit_gate=evaluate_pre_submit_gate,
        apply_gate_payload=apply_gate_payload,
        mark_job_as_applied=mark_job_as_applied,
        mark_job_as_unapplied=mark_job_as_unapplied,
        save_job_manual_description_action=save_job_manual_description_action,
        save_user_job_contact=save_user_job_contact,
        save_company_profile_for_job=save_company_profile_for_job,
        update_job_from_form=update_job_from_form,
        save_apply_metadata_for_job=save_apply_metadata_for_job,
        enrich_job_detail_action=enrich_job_detail_action,
        set_job_pipeline_apply_in_progress_action=set_job_pipeline_apply_in_progress_action,
        reactivate_job_action=reactivate_job_action,
        hide_job_action=hide_job_action,
        unhide_job_action=unhide_job_action,
        delete_job_action=delete_job_action,
        mark_job_unavailable_action=mark_job_unavailable_action,
        t=t,
        redirect_next=redirect_next,
        safe_back_url=safe_back_url,
    )
