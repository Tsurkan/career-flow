from app.db import SessionLocal
from app.services.application_context import (
    has_action,
    is_deleted,
)
from app.services.application_pipeline import (
    mark_job_as_applied,
    mark_job_as_unapplied,
)
from app.services.application_submit_gate import (
    apply_gate_payload,
    evaluate_pre_submit_gate,
)
from app.services.job_contacts import save_user_job_contact
from app.services.company_profiles import save_company_profile_for_job
from app.services.job_edit import update_job_from_form
from app.services.jobs import (
    build_job_detail_page_context,
    build_jobs_feed_page,
    build_jobs_listing_context,
    build_jobs_smart_alerts_payload,
    build_processed_page_payload as _service_build_processed_page_payload,
    build_waiting_page_payload as _service_build_waiting_page_payload,
    delete_job_action,
    enrich_job_detail_action,
    hide_job_action,
    load_visible_job_for_detail,
    log_jobs_query_telemetry,
    mark_job_unavailable_action,
    reactivate_job_action,
    save_apply_metadata_for_job,
    save_job_manual_description_action,
    set_job_pipeline_apply_in_progress_action,
    unhide_job_action,
)
from app.services.resume_export import SUPPORTED_RESUME_PDF_STYLES
from app.services.smart_alerts import build_smart_alerts
from app.services.user_search_settings import load_active_user_search_settings
from app.web.routes import job_detail_routes, jobs_list_routes, jobs_workflow_routes
from app.web.routes.common import (
    _fmt_date_de,
    _fmt_dt_de_time,
    _inactive_cutoff,
    _redirect_next,
    _safe_back_url,
)
from app.web.routes.jobs_actions_handlers import JobsActionDeps
from app.web.routes.jobs_deps import (
    build_jobs_action_deps,
    build_jobs_page_deps,
    jobs_page_config,
)
from app.web.routes.jobs_page_handlers import JobsPageDeps


def _jobs_page_config(
    *,
    include_ba_it_100: bool,
    include_gmail: bool = True,
    enabled_tasks: list[str] | tuple[str, ...] | None = None,
    active_user_id: int | None = None,
) -> dict[str, object]:
    return jobs_page_config(
        include_ba_it_100=include_ba_it_100,
        include_gmail=include_gmail,
        enabled_tasks=enabled_tasks,
        active_user_id=active_user_id,
    )


def _jobs_page_deps() -> JobsPageDeps:
    return build_jobs_page_deps(
        SessionLocal=SessionLocal,
        build_jobs_listing_context=build_jobs_listing_context,
        inactive_cutoff=_inactive_cutoff,
        build_jobs_feed_page=build_jobs_feed_page,
        log_jobs_query_telemetry=log_jobs_query_telemetry,
        load_user_search_settings=load_active_user_search_settings,
        load_visible_job_for_detail=load_visible_job_for_detail,
        is_deleted=is_deleted,
        has_action=has_action,
        safe_back_url=_safe_back_url,
        build_job_detail_page_context=build_job_detail_page_context,
        format_date_de=_fmt_date_de,
        format_dt_de_time=_fmt_dt_de_time,
        supported_resume_pdf_styles=SUPPORTED_RESUME_PDF_STYLES,
        build_waiting_page_payload=_service_build_waiting_page_payload,
        build_processed_page_payload=_service_build_processed_page_payload,
        build_jobs_smart_alerts_payload=build_jobs_smart_alerts_payload,
        build_smart_alerts=build_smart_alerts,
    )


def _jobs_action_deps() -> JobsActionDeps:
    return build_jobs_action_deps(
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
        redirect_next=_redirect_next,
        safe_back_url=_safe_back_url,
    )


def register(app):
    jobs_list_routes.register(app, jobs_page_deps=_jobs_page_deps)
    job_detail_routes.register(app, jobs_page_deps=_jobs_page_deps)
    jobs_workflow_routes.register(app, jobs_action_deps=_jobs_action_deps)
