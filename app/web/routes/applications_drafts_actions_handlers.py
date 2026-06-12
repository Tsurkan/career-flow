from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Request

from app.services.draft_workbench import (
    collect_draft_action_decision_form,
    collect_draft_llm_review_form,
    collect_draft_text_form,
)


@dataclass
class DraftActionsDeps:
    SessionLocal: Callable[[], Any]
    tr: Callable[[str], str]
    value_error_http: Callable[[ValueError], tuple[str, int]]
    require_job_pipeline_http: Callable[[Any, int], tuple[Any, Any, tuple[str, int] | None]]
    request_section: Callable[[], str]
    request_active_section: Callable[[str], str]
    json_or_redirect: Callable[[dict, str], Any]
    workbench_url: Callable[[int, str], str]
    workbench_draft_payload: Callable[[Any, Any, Any, Any], dict]
    decorate_workbench_payload: Callable[[dict, str], dict]
    client_workbench_payload: Callable[[dict], dict]

    PIPELINE_STATUSES_TERMINAL: tuple[str, ...]
    PIPELINE_STATUS_APPLIED: str
    PIPELINE_STATUS_DRAFT_READY: str
    PIPELINE_STATUS_REVIEWED: str
    PIPELINE_STATUS_LABELS: dict[str, str]

    create_initial_drafts: Callable[[Any, int], Any]
    ensure_llm_review_applied: Callable[[Any, int], Any]
    get_draft_by_job: Callable[[Any, int], Any]
    get_job_and_pipeline: Callable[[Any, int], tuple[Any, Any]]
    get_draft_text: Callable[[Any, str], str]
    save_draft_text: Callable[[Any, int, str, str], Any]
    save_llm_review_response: Callable[[Any, int, str], Any]
    llm_review_state: Callable[..., dict]
    set_pipeline_process_status_for_job: Callable[..., tuple[Any, bool, str | None]]
    save_action_decision: Callable[..., Any]
    get_candidate_profile: Callable[[Any], Any]
    remember_profile_action: Callable[..., Any]
    promote_profile_memory_fact_to_resume_builder: Callable[..., dict]
    action_requires_regeneration: Callable[..., bool]
    resolve_llm_review_payload: Callable[[Any], dict | None]
    apply_llm_review_to_draft: Callable[[Any, int], Any]
    regenerate_draft_text: Callable[[Any, int, str], Any]
    restore_previous_draft_text: Callable[[Any, int, str], Any]
    return_pipeline_to_draft_ready_for_job: Callable[..., tuple[Any, bool, str | None]]
    url_for: Callable[..., str]


def applications_draft_create(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        job, pipeline_item, error_http = deps.require_job_pipeline_http(db, job_id)
        if error_http:
            return error_http

        current = (pipeline_item.status or "").strip().lower()
        if current in deps.PIPELINE_STATUSES_TERMINAL or current == deps.PIPELINE_STATUS_APPLIED:
            return deps.tr("drafts.error.pipeline_item_terminal"), 400

        try:
            draft = deps.create_initial_drafts(db, job_id)
        except ValueError as exc:
            return deps.value_error_http(exc)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft

        payload = {
            "ok": True,
            "job_id": job_id,
            "status": pipeline_item.status,
            "status_label": deps.PIPELINE_STATUS_LABELS.get(pipeline_item.status, pipeline_item.status),
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft),
                    active_section="llm",
                )
            ),
            "redirect_url": deps.workbench_url(job_id, section="llm"),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section="llm"))
    finally:
        db.close()


def applications_draft_save(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section()
        form_payload = collect_draft_text_form(request.form)
        try:
            draft = deps.save_draft_text(db, job_id, section=section, **form_payload)
        except ValueError as exc:
            return deps.value_error_http(exc)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft
        job, pipeline_item = deps.get_job_and_pipeline(db, job_id)
        active_section = deps.request_active_section(section)

        payload = {
            "ok": True,
            "job_id": job_id,
            "section": section,
            "text": deps.get_draft_text(draft, section),
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section=section))
    finally:
        db.close()


def applications_draft_save_llm_review(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        form_payload = collect_draft_llm_review_form(request.form)
        try:
            draft = deps.save_llm_review_response(db, job_id, raw_text=form_payload["response_text"])
        except ValueError as exc:
            return deps.value_error_http(exc)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft
        job, pipeline_item = deps.get_job_and_pipeline(db, job_id)
        active_section = deps.request_active_section("llm")
        state = deps.llm_review_state(draft, persist_payload=True, db=db)
        parse_ok = bool(state["parse_ok"])
        validation_errors = list(state["validation_errors"] or [])
        item = pipeline_item
        if parse_ok:
            item, _changed, error = deps.set_pipeline_process_status_for_job(
                db,
                job_id=job_id,
                target_status=deps.PIPELINE_STATUS_DRAFT_READY,
            )
            if not item:
                return deps.tr("drafts.error.pipeline_item_not_found"), 404
            if error and error not in {"already in target status", "cannot move status backward"}:
                return deps.tr("drafts.error.invalid_transition", error=error), 400
        payload = {
            "ok": True,
            "job_id": job_id,
            "parse_ok": parse_ok,
            "validation_errors": validation_errors,
            "message": (
                deps.tr("drafts.error.llm_saved_applied")
                if parse_ok
                else (validation_errors[0] if validation_errors else deps.tr("drafts.error.llm_saved_invalid"))
            ),
            "status": (item.status if item else (pipeline_item.status if pipeline_item else "")),
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=(item or pipeline_item), draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section="llm"))
    finally:
        db.close()


def applications_draft_action_decision(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        form_payload = collect_draft_action_decision_form(request.form)
        action_key = str(form_payload["action_key"])
        status = str(form_payload["status"])
        kind = str(form_payload["kind"])
        text = str(form_payload["text"])
        question_id = str(form_payload["question_id"])
        subject_key = str(form_payload["subject_key"])
        save_to_profile = bool(form_payload["save_to_profile"])
        try:
            draft = deps.save_action_decision(
                db,
                job_id,
                action_key=action_key,
                status=status,
                kind=kind,
                text=text,
                question_id=question_id,
                subject_key=subject_key,
            )
        except ValueError as exc:
            return deps.value_error_http(exc)
        job, pipeline_item = deps.get_job_and_pipeline(db, job_id)
        profile = deps.get_candidate_profile(db)
        clean_status = str(status or "").strip().lower()
        promoted_to_builder = False
        if save_to_profile and clean_status == "builder":
            deps.remember_profile_action(
                db,
                profile=profile,
                kind=kind,
                text=text,
                status="confirmed",
                question_id=question_id,
            )
            promotion = deps.promote_profile_memory_fact_to_resume_builder(
                db,
                profile=profile,
                kind=kind,
                text=text,
            )
            promoted_to_builder = bool(promotion.get("ok"))
            db.commit()
            db.refresh(draft)
        elif save_to_profile and clean_status not in {"skip", "later", "unknown"}:
            deps.remember_profile_action(
                db,
                profile=profile,
                kind=kind,
                text=text,
                status=status,
                question_id=question_id,
            )
            db.commit()
            db.refresh(draft)
        auto_regenerated = False
        if deps.action_requires_regeneration(kind=kind, status=status, question_id=question_id) and deps.resolve_llm_review_payload(draft):
            draft = deps.apply_llm_review_to_draft(db, job_id)
            auto_regenerated = True
        active_section = deps.request_active_section("resume")
        payload = {
            "ok": True,
            "job_id": job_id,
            "action_key": action_key,
            "status": status,
            "auto_regenerated": auto_regenerated,
            "promoted_to_builder": promoted_to_builder,
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section=active_section))
    finally:
        db.close()


def applications_draft_regenerate(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section()
        try:
            draft = deps.regenerate_draft_text(db, job_id, section=section)
        except ValueError as exc:
            return deps.value_error_http(exc)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft
        job, pipeline_item = deps.get_job_and_pipeline(db, job_id)
        active_section = deps.request_active_section(section)

        payload = {
            "ok": True,
            "job_id": job_id,
            "section": section,
            "text": deps.get_draft_text(draft, section),
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section=section))
    finally:
        db.close()


def applications_draft_undo(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section()
        try:
            draft = deps.restore_previous_draft_text(db, job_id, section=section)
        except ValueError as exc:
            return deps.value_error_http(exc)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft
        job, pipeline_item = deps.get_job_and_pipeline(db, job_id)
        active_section = deps.request_active_section(section)
        payload = {
            "ok": True,
            "job_id": job_id,
            "section": section,
            "text": deps.get_draft_text(draft, section),
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section=section))
    finally:
        db.close()


def applications_draft_review(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section()
        job_detail_url = deps.url_for("job_detail", job_id=job_id)
        draft = deps.get_draft_by_job(db, job_id)
        if not draft:
            return deps.tr("drafts.error.draft_not_found"), 404

        item, _changed, error = deps.set_pipeline_process_status_for_job(
            db,
            job_id=job_id,
            target_status=deps.PIPELINE_STATUS_REVIEWED,
        )
        if not item:
            return deps.tr("drafts.error.pipeline_item_not_found"), 404
        if error == "pipeline status is terminal":
            return deps.tr("drafts.error.pipeline_item_terminal"), 400
        if error == "draft is not ready":
            return deps.tr("drafts.error.draft_not_ready"), 400
        if error:
            return deps.tr("drafts.error.invalid_transition", error=error), 400
        job, _pipeline_item = deps.get_job_and_pipeline(db, job_id)
        active_section = deps.request_active_section(section)

        payload = {
            "ok": True,
            "job_id": job_id,
            "status": item.status,
            "status_label": deps.PIPELINE_STATUS_LABELS.get(item.status, item.status),
            "section": section,
            "redirect_url": job_detail_url,
            "draft": deps.client_workbench_payload(
                deps.decorate_workbench_payload(
                    deps.workbench_draft_payload(db, job=job, pipeline_item=item, draft=draft),
                    active_section=active_section,
                )
            ),
        }
        return deps.json_or_redirect(payload, job_detail_url)
    finally:
        db.close()


def applications_draft_return_to_draft(*, request: Request, deps: DraftActionsDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section()
        item, _changed, error = deps.return_pipeline_to_draft_ready_for_job(db, job_id=job_id)
        if not item:
            return deps.tr("drafts.error.pipeline_item_not_found"), 404
        if error == "only reviewed status can be returned to draft_ready":
            return deps.tr("drafts.error.only_reviewed_return"), 400
        if error:
            return deps.tr("drafts.error.invalid_transition", error=error), 400

        payload = {
            "ok": True,
            "job_id": job_id,
            "status": item.status,
            "status_label": deps.PIPELINE_STATUS_LABELS.get(item.status, item.status),
            "section": section,
        }
        return deps.json_or_redirect(payload, deps.workbench_url(job_id, section=section))
    finally:
        db.close()
