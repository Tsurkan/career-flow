from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.models import (
    Application,
    ApplicationDraft,
    ApplicationPipeline,
    Job,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_REVIEWED,
)
from app.services.application_apply_metadata import (
    APPLY_CHANNEL_COMPANY_SITE,
    APPLY_CHANNEL_EMAIL,
    APPLY_CHANNEL_GMAIL_DRAFT,
    APPLY_CHANNEL_MANUAL_OTHER,
    APPLY_CHANNEL_SOURCE_PORTAL,
    APPLY_CHANNELS,
    normalize_apply_channel,
)
from app.services.application_pipeline import mark_job_as_applied, set_pipeline_process_status_for_job
from app.services.application_submit_gate import apply_gate_payload, evaluate_pre_submit_gate
from app.services.gmail_drafts import build_gmail_draft_payload, normalize_recipient_email
from app.services.job_contacts import get_user_job_contact, job_contact_payload, save_user_job_contact
from app.services.url_security import safe_external_http_url
from app.services.user_context import get_active_user_id
from app.services.user_jobs import is_job_assigned_to_active_user


def _form_text(form: Mapping[str, Any], name: str) -> str:
    value = form.get(name, "")
    return value if isinstance(value, str) else str(value or "")


def collect_final_review_confirm_form(form: Mapping[str, Any]) -> dict[str, str | bool]:
    return {
        "contact_name": _form_text(form, "contact_name"),
        "contact_email": _form_text(form, "contact_email"),
        "contact_phone": _form_text(form, "contact_phone"),
        "apply_channel": _form_text(form, "apply_channel"),
        "apply_channel_detail": _form_text(form, "apply_channel_detail"),
        "user_note": _form_text(form, "user_note"),
        "confirm_checked_text": form.get("confirm_checked_text") == "1",
        "confirm_checked_documents": form.get("confirm_checked_documents") == "1",
        "confirm_sent": form.get("confirm_sent") == "1",
        "confirm_ignore_warnings": form.get("confirm_ignore_warnings") == "1",
    }


def _latest_pipeline_item(db, *, job_id: int) -> ApplicationPipeline | None:
    user_id = get_active_user_id(db)
    return (
        db.query(ApplicationPipeline)
        .filter(ApplicationPipeline.job_id == int(job_id), ApplicationPipeline.user_id == int(user_id))
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )


def _latest_draft(db, *, job_id: int) -> ApplicationDraft | None:
    user_id = get_active_user_id(db)
    return (
        db.query(ApplicationDraft)
        .filter(ApplicationDraft.job_id == int(job_id), ApplicationDraft.user_id == int(user_id))
        .order_by(ApplicationDraft.id.desc())
        .first()
    )


def _channel_options(job: Job, contact_payload: dict[str, str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    email = str(contact_payload.get("email") or "").strip()
    if email:
        rows.append({"key": APPLY_CHANNEL_EMAIL, "detail": email, "href": f"mailto:{email}"})
    job_url = safe_external_http_url(job.url)
    if job_url:
        rows.append({"key": APPLY_CHANNEL_SOURCE_PORTAL, "detail": str(job.source or ""), "href": job_url})
    company_site = safe_external_http_url(job.company_site)
    if company_site:
        rows.append({"key": APPLY_CHANNEL_COMPANY_SITE, "detail": str(job.company_site or ""), "href": company_site})
    rows.append({"key": APPLY_CHANNEL_MANUAL_OTHER, "detail": "", "href": ""})
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for row in rows:
        ident = (row["key"], row["detail"])
        if ident not in seen:
            seen.add(ident)
            out.append(row)
    return out


def build_final_review_payload(db, *, job_id: int) -> dict:
    job = db.query(Job).filter(Job.id == int(job_id)).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=int(job_id)):
        return {"ok": False, "not_found": True}

    pipeline_item = _latest_pipeline_item(db, job_id=int(job_id))
    draft = _latest_draft(db, job_id=int(job_id))
    contact = get_user_job_contact(db, job_id=int(job_id))
    contact_data = job_contact_payload(contact)
    gate = evaluate_pre_submit_gate(db, job_id=int(job_id), is_manual_apply=True, override_reason="final_review")
    status = str(getattr(pipeline_item, "status", "") or "").strip().lower()
    hard_blocks: list[str] = []
    if not draft:
        hard_blocks.append("final_review.block.no_draft")
    if status not in {PIPELINE_STATUS_REVIEWED, PIPELINE_STATUS_APPLY_IN_PROGRESS, PIPELINE_STATUS_APPLIED}:
        hard_blocks.append("final_review.block.not_reviewed")

    subject = f"Bewerbung als {str(job.title or '').strip()}".strip()
    if str(job.company_name or "").strip():
        subject = f"{subject} bei {str(job.company_name or '').strip()}"

    warnings = [str(item).strip() for item in (gate.get("warnings") or []) if str(item).strip()]
    payload = {
        "ok": not hard_blocks,
        "job": job,
        "pipeline_status": status,
        "draft": draft,
        "contact": contact_data,
        "gate": gate,
        "hard_blocks": hard_blocks,
        "warnings": warnings,
        "has_warnings": bool(warnings),
        "subject": subject,
        "channels": _channel_options(job, contact_data),
        "default_channel": APPLY_CHANNEL_EMAIL if contact_data.get("email") else APPLY_CHANNEL_SOURCE_PORTAL,
        "resume_pdf_url": f"/applications/drafts/{int(job.id)}/export.pdf?section=resume&style=ats",
        "letter_pdf_url": f"/applications/drafts/{int(job.id)}/export.pdf?section=letter&style=ats",
        "draft_url": f"/applications/drafts/{int(job.id)}",
        "job_url": f"/jobs/{int(job.id)}",
    }
    payload["gmail_draft"] = build_gmail_draft_payload(payload)
    gmail_draft = payload["gmail_draft"]
    if gmail_draft.get("ok"):
        payload["channels"] = [
            {
                "key": APPLY_CHANNEL_GMAIL_DRAFT,
                "detail": str(gmail_draft.get("recipient") or "gmail"),
                "href": "",
            },
            *list(payload.get("channels") or []),
        ]
        payload["default_channel"] = APPLY_CHANNEL_GMAIL_DRAFT
    return payload


def confirm_final_review_sent(
    db,
    *,
    job_id: int,
    contact_name: str = "",
    contact_email: str = "",
    contact_phone: str = "",
    apply_channel: str = "",
    apply_channel_detail: str = "",
    user_note: str = "",
    confirm_checked_text: bool = False,
    confirm_checked_documents: bool = False,
    confirm_sent: bool = False,
    confirm_ignore_warnings: bool = False,
) -> tuple[bool, dict, str | None]:
    payload = build_final_review_payload(db, job_id=int(job_id))
    if payload.get("not_found"):
        return False, payload, "job_not_found"
    if payload.get("hard_blocks"):
        return False, payload, "hard_blocked"
    if not (confirm_checked_text and confirm_checked_documents and confirm_sent):
        return False, payload, "confirmations_missing"

    warnings = list(payload.get("warnings") or [])
    if warnings and not confirm_ignore_warnings:
        return False, payload, "warnings_not_confirmed"

    contact, contact_error = save_user_job_contact(
        db,
        job_id=int(job_id),
        name=contact_name,
        email=contact_email,
        phone=contact_phone,
        source="user_entered",
    )
    if contact_error:
        return False, payload, contact_error

    channel = normalize_apply_channel(apply_channel)
    if channel not in APPLY_CHANNELS:
        channel = APPLY_CHANNEL_MANUAL_OTHER
    detail = str(apply_channel_detail or "").strip()
    if channel == APPLY_CHANNEL_EMAIL and not detail:
        detail = str(getattr(contact, "email", "") or "").strip()
    if channel in {APPLY_CHANNEL_EMAIL, APPLY_CHANNEL_GMAIL_DRAFT}:
        normalized_detail = normalize_recipient_email(detail)
        if not normalized_detail:
            normalized_detail = normalize_recipient_email(str(getattr(contact, "email", "") or ""))
        detail = normalized_detail

    set_pipeline_process_status_for_job(
        db,
        job_id=int(job_id),
        target_status=PIPELINE_STATUS_APPLY_IN_PROGRESS,
    )
    gate = evaluate_pre_submit_gate(
        db,
        job_id=int(job_id),
        is_manual_apply=True,
        override_reason="final_review_confirmed" if warnings else "",
    )
    ok = mark_job_as_applied(
        db,
        job_id=int(job_id),
        create_pipeline_if_missing=False,
        override_reason="final_review_confirmed" if warnings else "",
        gate_payload_json=apply_gate_payload(gate, override_reason="final_review_confirmed" if warnings else ""),
        apply_channel=channel,
        apply_channel_detail=detail,
        user_note=user_note,
    )
    if not ok:
        return False, payload, "apply_failed"

    db.flush()
    user_id = get_active_user_id(db)
    app_row = (
        db.query(Application)
        .filter(Application.job_id == int(job_id), Application.user_id == int(user_id))
        .order_by(Application.id.desc())
        .first()
    )
    if app_row:
        app_row.ansprechpartner_name = str(getattr(contact, "name", "") or "").strip() or None
        contact_bits = [
            str(getattr(contact, "email", "") or "").strip(),
            str(getattr(contact, "phone", "") or "").strip(),
        ]
        app_row.ansprechpartner_kontakt = " / ".join(bit for bit in contact_bits if bit) or None
    return True, build_final_review_payload(db, job_id=int(job_id)), None
