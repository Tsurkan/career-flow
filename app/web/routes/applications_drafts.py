from __future__ import annotations

from flask import Response, jsonify, redirect, render_template, request, url_for

from app.db import SessionLocal
from app.models import (
    ApplicationDraft,
    PIPELINE_STATUSES_TERMINAL,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_REVIEWED,
)
from app.services.application_drafts import (
    action_item_key,
    DRAFT_SECTIONS,
    create_initial_drafts,
    ensure_llm_review_applied,
    get_candidate_profile,
    get_draft_by_job,
    get_draft_text,
    get_job_and_pipeline,
    llm_review_state,
    regenerate_draft_text,
    resolve_llm_review_payload,
    restore_previous_draft_text,
    save_action_decision,
    save_draft_text,
    save_llm_review_response,
    apply_llm_review_to_draft,
)
from app.services.draft_workbench import (
    action_requires_regeneration,
    build_draft_pdf_export,
    build_workbench_draft_payload,
    client_workbench_payload,
    decorate_workbench_payload,
)
from app.services.cover_letter_pdf_export import get_primary_job_contact
from app.services.application_pipeline import (
    PIPELINE_STATUS_LABELS,
    return_pipeline_to_draft_ready_for_job,
    set_pipeline_process_status_for_job,
)
from app.services.profile_evidence import remember_profile_action
from app.services.resume_builder import promote_profile_memory_fact_to_resume_builder
from app.services.resume_export import (
    SUPPORTED_RESUME_PDF_STYLES,
    extract_resume_text_role_line,
    normalize_resume_pdf_style,
    split_resume_export_sections,
    strip_resume_export_header_duplicates,
)
from app.i18n import T
from app.web.routes.common import _safe_back_url
from app.web.routes.applications_drafts_actions_handlers import (
    DraftActionsDeps,
    applications_draft_action_decision as _handle_applications_draft_action_decision,
    applications_draft_create as _handle_applications_draft_create,
    applications_draft_regenerate as _handle_applications_draft_regenerate,
    applications_draft_return_to_draft as _handle_applications_draft_return_to_draft,
    applications_draft_review as _handle_applications_draft_review,
    applications_draft_save as _handle_applications_draft_save,
    applications_draft_save_llm_review as _handle_applications_draft_save_llm_review,
    applications_draft_undo as _handle_applications_draft_undo,
)
from app.web.routes.applications_drafts_page_handlers import (
    DraftPageDeps,
    applications_draft_export_pdf as _handle_applications_draft_export_pdf,
    applications_draft_workbench as _handle_applications_draft_workbench,
)


def _is_json_request() -> bool:
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = (request.headers.get("Accept") or "").lower()
    if "application/json" in accept:
        return True
    return False


def _request_section(req=None) -> str:
    source = req if req is not None else request
    section = (source.form.get("section") or source.args.get("section") or "resume").strip().lower()
    if section not in DRAFT_SECTIONS:
        section = "resume"
    return section


def _request_active_section(default: str = "resume", req=None) -> str:
    source = req if req is not None else request
    section = (source.form.get("active_section") or source.args.get("active_section") or default).strip().lower()
    if section not in {"resume", "letter", "llm"}:
        return default
    return section


def _tr(key: str, **kwargs) -> str:
    text = T.get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def _request_pdf_style(req=None) -> str:
    source = req if req is not None else request
    return normalize_resume_pdf_style(source.args.get("style") or source.form.get("style"))


_strip_resume_export_header_duplicates = strip_resume_export_header_duplicates
_extract_resume_text_role_line = extract_resume_text_role_line
_split_resume_export_sections = split_resume_export_sections

def _workbench_draft_payload(db, *, job, pipeline_item, draft: ApplicationDraft | None) -> dict:
    return build_workbench_draft_payload(
        db,
        job=job,
        pipeline_item=pipeline_item,
        draft=draft,
        translate=_tr,
        action_key_builder=action_item_key,
    )


def _decorate_workbench_payload(payload: dict, *, active_section: str) -> dict:
    return decorate_workbench_payload(
        payload,
        active_section=active_section,
        translate=_tr,
    )


def _client_workbench_payload(payload: dict) -> dict:
    return client_workbench_payload(payload)


def _json_or_redirect(payload: dict, *, default_redirect: str):
    next_url = request.form.get("next") or request.args.get("next")
    if next_url:
        return redirect(_safe_back_url(next_url))
    if _is_json_request():
        return jsonify(payload)
    return redirect(default_redirect)


def _workbench_url(job_id: int, *, section: str = "") -> str:
    params = {"job_id": job_id}
    sec = (section or "").strip().lower()
    if sec in {"resume", "letter", "llm"}:
        params["section"] = sec
    return url_for("applications_draft_workbench", **params)


def _value_error_http(exc: ValueError):
    msg = str(exc)
    if "not found" in msg:
        return msg, 404
    return msg, 400


def _require_job_pipeline_http(db, job_id: int):
    job, pipeline_item = get_job_and_pipeline(db, job_id)
    if not job:
        return None, None, (_tr("drafts.error.job_not_found"), 404)
    if not pipeline_item:
        return None, None, (_tr("drafts.error.pipeline_item_not_found"), 404)
    return job, pipeline_item, None


def _draft_actions_deps() -> DraftActionsDeps:
    return DraftActionsDeps(
        SessionLocal=SessionLocal,
        tr=_tr,
        value_error_http=_value_error_http,
        require_job_pipeline_http=_require_job_pipeline_http,
        request_section=_request_section,
        request_active_section=_request_active_section,
        json_or_redirect=lambda payload, default_redirect: _json_or_redirect(
            payload,
            default_redirect=default_redirect,
        ),
        workbench_url=lambda job_id, section: _workbench_url(job_id, section=section),
        workbench_draft_payload=_workbench_draft_payload,
        decorate_workbench_payload=lambda payload, active_section: _decorate_workbench_payload(
            payload,
            active_section=active_section,
        ),
        client_workbench_payload=_client_workbench_payload,
        PIPELINE_STATUSES_TERMINAL=PIPELINE_STATUSES_TERMINAL,
        PIPELINE_STATUS_APPLIED=PIPELINE_STATUS_APPLIED,
        PIPELINE_STATUS_DRAFT_READY=PIPELINE_STATUS_DRAFT_READY,
        PIPELINE_STATUS_REVIEWED=PIPELINE_STATUS_REVIEWED,
        PIPELINE_STATUS_LABELS=PIPELINE_STATUS_LABELS,
        create_initial_drafts=create_initial_drafts,
        ensure_llm_review_applied=ensure_llm_review_applied,
        get_draft_by_job=get_draft_by_job,
        get_job_and_pipeline=get_job_and_pipeline,
        get_draft_text=get_draft_text,
        save_draft_text=save_draft_text,
        save_llm_review_response=save_llm_review_response,
        llm_review_state=llm_review_state,
        set_pipeline_process_status_for_job=set_pipeline_process_status_for_job,
        save_action_decision=save_action_decision,
        get_candidate_profile=get_candidate_profile,
        remember_profile_action=remember_profile_action,
        promote_profile_memory_fact_to_resume_builder=promote_profile_memory_fact_to_resume_builder,
        action_requires_regeneration=action_requires_regeneration,
        resolve_llm_review_payload=resolve_llm_review_payload,
        apply_llm_review_to_draft=apply_llm_review_to_draft,
        regenerate_draft_text=regenerate_draft_text,
        restore_previous_draft_text=restore_previous_draft_text,
        return_pipeline_to_draft_ready_for_job=return_pipeline_to_draft_ready_for_job,
        url_for=url_for,
    )


def _draft_page_deps() -> DraftPageDeps:
    return DraftPageDeps(
        SessionLocal=SessionLocal,
        require_job_pipeline_http=_require_job_pipeline_http,
        request_section=lambda req: _request_section(req),
        request_pdf_style=lambda req: _request_pdf_style(req),
        get_draft_by_job=get_draft_by_job,
        ensure_llm_review_applied=ensure_llm_review_applied,
        workbench_draft_payload=_workbench_draft_payload,
        decorate_workbench_payload=lambda payload, active_section: _decorate_workbench_payload(
            payload,
            active_section=active_section,
        ),
        client_workbench_payload=_client_workbench_payload,
        PIPELINE_STATUS_DRAFT_READY=PIPELINE_STATUS_DRAFT_READY,
        PIPELINE_STATUS_REVIEWED=PIPELINE_STATUS_REVIEWED,
        PIPELINE_STATUS_LABELS=PIPELINE_STATUS_LABELS,
        supported_resume_pdf_styles=SUPPORTED_RESUME_PDF_STYLES,
        safe_back_url=_safe_back_url,
        build_draft_pdf_export=build_draft_pdf_export,
        get_candidate_profile=get_candidate_profile,
        get_primary_job_contact=get_primary_job_contact,
        render_template=render_template,
        Response=Response,
        tr=_tr,
    )




def register(app):
    @app.get("/applications/drafts/<int:job_id>")
    def applications_draft_workbench(job_id: int):
        return _handle_applications_draft_workbench(
            request=request,
            deps=_draft_page_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/create")
    def applications_draft_create(job_id: int):
        return _handle_applications_draft_create(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/save")
    def applications_draft_save(job_id: int):
        return _handle_applications_draft_save(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/llm-review")
    def applications_draft_save_llm_review(job_id: int):
        return _handle_applications_draft_save_llm_review(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/action-decision")
    def applications_draft_action_decision(job_id: int):
        return _handle_applications_draft_action_decision(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/regenerate")
    def applications_draft_regenerate(job_id: int):
        return _handle_applications_draft_regenerate(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/undo")
    def applications_draft_undo(job_id: int):
        return _handle_applications_draft_undo(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/review")
    def applications_draft_review(job_id: int):
        return _handle_applications_draft_review(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.post("/applications/drafts/<int:job_id>/return-to-draft")
    def applications_draft_return_to_draft(job_id: int):
        return _handle_applications_draft_return_to_draft(
            request=request,
            deps=_draft_actions_deps(),
            job_id=job_id,
        )

    @app.get("/applications/drafts/<int:job_id>/export.pdf")
    def applications_draft_export_pdf(job_id: int):
        return _handle_applications_draft_export_pdf(
            request=request,
            deps=_draft_page_deps(),
            job_id=job_id,
        )

