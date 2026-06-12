from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Request, redirect, url_for

_MANUAL_DESCRIPTION_ERROR_KEYS = {
    "manual_description_empty": "job.detail.errors.manual_description_empty",
    "manual_description_not_allowed": "job.detail.errors.manual_description_not_allowed",
}


@dataclass
class JobsActionDeps:
    SessionLocal: Callable[[], Any]
    evaluate_pre_submit_gate: Callable[..., dict]
    apply_gate_payload: Callable[..., str]
    mark_job_as_applied: Callable[..., bool]
    mark_job_as_unapplied: Callable[..., bool]
    save_job_manual_description_action: Callable[..., tuple[bool, bool, str]]
    save_user_job_contact: Callable[..., tuple[Any, str | None]]
    save_company_profile_for_job: Callable[..., tuple[Any, str | None]]
    update_job_from_form: Callable[..., tuple[bool, str | None]]
    save_apply_metadata_for_job: Callable[..., tuple[bool, str | None]]
    enrich_job_detail_action: Callable[..., bool]
    set_job_pipeline_apply_in_progress_action: Callable[..., tuple[bool, bool, str]]
    reactivate_job_action: Callable[..., bool]
    hide_job_action: Callable[..., bool]
    unhide_job_action: Callable[..., bool]
    delete_job_action: Callable[..., bool]
    mark_job_unavailable_action: Callable[..., bool]
    t: Callable[[str], str]
    redirect_next: Callable[[str], Any]
    safe_back_url: Callable[[str], str]


def _redirect_job_detail_or_next(request: Request, *, job_id: int, next_default_endpoint: str, redirect_next):
    next_url = request.form.get("next") or request.args.get("next")
    if next_url:
        return redirect_next(next_default_endpoint)
    return redirect(url_for("job_detail", job_id=job_id))


def _gate_blocked_response(
    request: Request,
    *,
    deps: JobsActionDeps,
    job_id: int,
    gate: dict,
    override_for: str,
):
    blocks = [str(block).strip() for block in (gate.get("blocks") or []) if str(block).strip()]
    message = deps.t("job.detail.errors.pre_submit_gate")
    if blocks:
        message += ": " + " | ".join(blocks)
    next_url = (request.form.get("next") or request.args.get("next") or "").strip()
    referrer = (request.referrer or "").strip()
    if next_url.startswith(f"/jobs/{job_id}") or f"/jobs/{job_id}" in referrer:
        return redirect(
            url_for(
                "job_detail",
                job_id=job_id,
                gate_error=" | ".join(blocks),
                override_for=override_for,
            )
        )
    return message, 400


def _mutate_job_and_redirect_jobs_list(request: Request, *, deps: JobsActionDeps, job_id: int, mutator):
    db = deps.SessionLocal()
    try:
        if not mutator(db, job_id):
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return deps.redirect_next("jobs_list")
    finally:
        db.close()


def _run_jobs_list_action(request: Request, *, deps: JobsActionDeps, job_id: int, mutator):
    db = deps.SessionLocal()
    try:
        if not mutator(db, job_id):
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return deps.redirect_next("jobs_list")
    finally:
        db.close()


def apply_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    override_reason = (request.form.get("override_reason") or "").strip()
    apply_channel = (request.form.get("apply_channel") or "").strip()
    apply_channel_detail = (request.form.get("apply_channel_detail") or "").strip()
    user_note = (request.form.get("user_note") or "").strip()
    db = deps.SessionLocal()
    try:
        gate = deps.evaluate_pre_submit_gate(
            db,
            job_id=job_id,
            is_manual_apply=False,
            override_reason=override_reason,
        )
        if not gate.get("ok"):
            return _gate_blocked_response(
                request,
                deps=deps,
                job_id=job_id,
                gate=gate,
                override_for="apply",
            )
        ok = deps.mark_job_as_applied(
            db,
            job_id=job_id,
            create_pipeline_if_missing=False,
            override_reason=override_reason,
            gate_payload_json=deps.apply_gate_payload(gate, override_reason=override_reason),
            apply_channel=apply_channel,
            apply_channel_detail=apply_channel_detail,
            user_note=user_note,
        )
        if not ok:
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return deps.redirect_next("jobs_waiting")
    finally:
        db.close()


def save_manual_description(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        exists, _changed, error = deps.save_job_manual_description_action(
            db,
            job_id=job_id,
            manual_full_text=request.form.get("manual_full_text", ""),
        )
        if not exists:
            return deps.t("job.detail.errors.job_not_found"), 404
        if error:
            return deps.t(_MANUAL_DESCRIPTION_ERROR_KEYS.get(error, "common.error")), 400
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def save_job_contact(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        _row, error = deps.save_user_job_contact(
            db,
            job_id=job_id,
            name=request.form.get("contact_name", ""),
            email=request.form.get("contact_email", ""),
            phone=request.form.get("contact_phone", ""),
            source="user_entered",
        )
        if error == "job_not_found":
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def save_company_profile(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        _row, error = deps.save_company_profile_for_job(
            db,
            job_id=job_id,
            notes=request.form.get("company_notes", ""),
            aliases_text=request.form.get("company_aliases", ""),
        )
        if error == "job_not_found":
            return deps.t("job.detail.errors.job_not_found"), 404
        if error == "alias_conflict":
            return deps.t("company_profile.error.alias_conflict"), 400
        if error:
            return deps.t("common.error"), 400
        db.commit()
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def save_job_edit(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        exists, error = deps.update_job_from_form(db, job_id=job_id, form_payload=request.form)
        if not exists:
            return deps.t("job.detail.errors.job_not_found"), 404
        if error == "required":
            return deps.t("job.detail.edit.error.required"), 400
        if error:
            return deps.t("common.error"), 400
        db.commit()
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def save_apply_metadata(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        exists, error = deps.save_apply_metadata_for_job(
            db,
            job_id=job_id,
            apply_channel=request.form.get("apply_channel", ""),
            apply_channel_detail=request.form.get("apply_channel_detail", ""),
            user_note=request.form.get("user_note", ""),
        )
        if not exists:
            if error == "pipeline_item_not_found":
                return deps.t("job.detail.errors.pipeline_item_not_found"), 404
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def enrich_job_detail(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        if not deps.enrich_job_detail_action(db, job_id=job_id):
            return deps.t("job.detail.errors.job_not_found"), 404
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="job_detail",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def apply_job_manual(request: Request, *, deps: JobsActionDeps, job_id: int):
    override_reason = (request.form.get("override_reason") or "").strip()
    apply_channel = (request.form.get("apply_channel") or "").strip()
    apply_channel_detail = (request.form.get("apply_channel_detail") or "").strip()
    user_note = (request.form.get("user_note") or "").strip()
    db = deps.SessionLocal()
    try:
        gate = deps.evaluate_pre_submit_gate(
            db,
            job_id=job_id,
            is_manual_apply=True,
            override_reason=override_reason,
        )
        if not gate.get("ok"):
            return _gate_blocked_response(
                request,
                deps=deps,
                job_id=job_id,
                gate=gate,
                override_for="apply_manual",
            )
        ok = deps.mark_job_as_applied(
            db,
            job_id=job_id,
            create_pipeline_if_missing=True,
            pipeline_created_by="jobs_apply_manual",
            override_reason=override_reason,
            gate_payload_json=deps.apply_gate_payload(gate, override_reason=override_reason),
            apply_channel=apply_channel,
            apply_channel_detail=apply_channel_detail,
            user_note=user_note,
        )
        if not ok:
            return deps.t("job.detail.errors.job_not_found"), 404
        db.commit()
        return deps.redirect_next("jobs_waiting")
    finally:
        db.close()


def unapply_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    return _mutate_job_and_redirect_jobs_list(
        request,
        deps=deps,
        job_id=job_id,
        mutator=lambda db, jid: deps.mark_job_as_unapplied(
            db,
            job_id=jid,
            create_pipeline_if_missing=True,
            pipeline_created_by="jobs_unapply",
        ),
    )


def mark_pipeline_apply_in_progress(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        exists, _changed, error = deps.set_job_pipeline_apply_in_progress_action(
            db,
            job_id=job_id,
        )
        if not exists:
            return deps.t("job.detail.errors.pipeline_item_not_found"), 404
        if error:
            return deps.t("job.detail.errors.invalid_transition").format(error=error), 400
        return _redirect_job_detail_or_next(
            request,
            job_id=job_id,
            next_default_endpoint="jobs_list",
            redirect_next=deps.redirect_next,
        )
    finally:
        db.close()


def reactivate_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        if not deps.reactivate_job_action(db, job_id=job_id):
            return deps.t("job.detail.errors.job_not_found"), 404
        return redirect(deps.safe_back_url(request.referrer))
    finally:
        db.close()


def hide_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    return _run_jobs_list_action(
        request,
        deps=deps,
        job_id=job_id,
        mutator=lambda db, jid: deps.hide_job_action(db, job_id=jid),
    )


def unhide_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    return _run_jobs_list_action(
        request,
        deps=deps,
        job_id=job_id,
        mutator=lambda db, jid: deps.unhide_job_action(db, job_id=jid),
    )


def delete_job(request: Request, *, deps: JobsActionDeps, job_id: int):
    return _run_jobs_list_action(
        request,
        deps=deps,
        job_id=job_id,
        mutator=lambda db, jid: deps.delete_job_action(db, job_id=jid),
    )


def mark_job_unavailable(request: Request, *, deps: JobsActionDeps, job_id: int):
    return _run_jobs_list_action(
        request,
        deps=deps,
        job_id=job_id,
        mutator=lambda db, jid: deps.mark_job_unavailable_action(db, job_id=jid),
    )
