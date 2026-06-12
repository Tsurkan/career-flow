from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Request


@dataclass
class DraftPageDeps:
    SessionLocal: Callable[[], Any]
    require_job_pipeline_http: Callable[[Any, int], tuple[Any, Any, tuple[str, int] | None]]
    request_section: Callable[[Request], str]
    request_pdf_style: Callable[[Request], str]
    get_draft_by_job: Callable[[Any, int], Any]
    ensure_llm_review_applied: Callable[[Any, int], Any]
    workbench_draft_payload: Callable[..., dict]
    decorate_workbench_payload: Callable[[dict, str], dict]
    client_workbench_payload: Callable[[dict], dict]
    PIPELINE_STATUS_DRAFT_READY: str
    PIPELINE_STATUS_REVIEWED: str
    PIPELINE_STATUS_LABELS: dict[str, str]
    supported_resume_pdf_styles: Any
    safe_back_url: Callable[[str], str]
    build_draft_pdf_export: Callable[..., dict]
    get_candidate_profile: Callable[[Any], Any]
    get_primary_job_contact: Callable[[Any, int], Any]
    render_template: Callable[..., Any]
    Response: Any
    tr: Callable[[str], str]


def _resolve_workbench_section(request: Request, request_section: Callable[[Request], str]) -> str:
    raw_section = (request.args.get("section") or "").strip().lower()
    return raw_section if raw_section in {"resume", "letter", "llm"} else request_section(request)


def _pdf_response_headers(export_payload: dict, *, style: str) -> dict[str, str]:
    return {
        "Content-Disposition": f'inline; filename="{export_payload["filename"]}"',
        "X-JobHunt-PDF-Renderer": str(export_payload.get("renderer") or "unknown"),
        "X-JobHunt-PDF-Style": str(export_payload.get("style") or style or "ats"),
        "X-JobHunt-PDF-Pages": str(int(export_payload.get("pages") or 0)),
        "X-JobHunt-PDF-Rendered-Pages": str(int(export_payload.get("rendered_pages") or 0)),
        "X-JobHunt-PDF-Text-Chars": str(int(export_payload.get("extract_chars") or 0)),
        "X-JobHunt-PDF-Ready": "1" if export_payload.get("pdf_ready") else "0",
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Content-Type-Options": "nosniff",
    }


def applications_draft_workbench(request: Request, *, deps: DraftPageDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        job, pipeline_item, error_http = deps.require_job_pipeline_http(db, job_id)
        if error_http:
            return error_http

        section = _resolve_workbench_section(request, deps.request_section)
        draft = deps.get_draft_by_job(db, job_id)
        draft = deps.ensure_llm_review_applied(db, job_id) or draft
        payload = deps.workbench_draft_payload(db, job=job, pipeline_item=pipeline_item, draft=draft)
        llm_ready = bool((((payload.get("llm_review") or {}) if isinstance(payload, dict) else {}).get("parse_ok")))
        if not llm_ready:
            section = "llm"
        payload = deps.decorate_workbench_payload(
            payload,
            active_section=section,
        )
        status = (pipeline_item.status or "").strip().lower()
        can_review = status in (
            deps.PIPELINE_STATUS_DRAFT_READY,
            deps.PIPELINE_STATUS_REVIEWED,
        )
        can_return_to_draft = status == deps.PIPELINE_STATUS_REVIEWED

        return deps.render_template(
            "applications_draft_workbench.html",
            job={
                "id": job.id,
                "title": job.title,
                "company_name": job.company_name,
                "company_city": job.company_city or "",
                "source": job.source or "",
            },
            pipeline={
                "status": status,
                "status_label": deps.PIPELINE_STATUS_LABELS.get(status, status),
                "can_review": can_review,
                "can_return_to_draft": can_return_to_draft,
            },
            draft=payload,
            draft_client=deps.client_workbench_payload(payload),
            active_section=section,
            pdf_style_options=deps.supported_resume_pdf_styles,
            back_url=deps.safe_back_url(request.args.get("back") or request.referrer),
        )
    finally:
        db.close()


def applications_draft_export_pdf(request: Request, *, deps: DraftPageDeps, job_id: int):
    db = deps.SessionLocal()
    try:
        section = deps.request_section(request)
        try:
            style = deps.request_pdf_style(request)
        except ValueError as exc:
            return str(exc), 400
        job, _pipeline_item, error_http = deps.require_job_pipeline_http(db, job_id)
        if error_http:
            return error_http
        draft = deps.get_draft_by_job(db, job_id)
        if not draft:
            return deps.tr("drafts.error.draft_not_found"), 404
        profile = deps.get_candidate_profile(db)
        job_contact = deps.get_primary_job_contact(db, job_id) if section == "letter" else None
        try:
            export_payload = deps.build_draft_pdf_export(
                draft=draft,
                job=job,
                profile=profile,
                section=section,
                style=style,
                job_contact=job_contact,
            )
        except ValueError as exc:
            return str(exc), 400
        return deps.Response(
            export_payload["content"],
            mimetype="application/pdf",
            headers=_pdf_response_headers(export_payload, style=style),
        )
    finally:
        db.close()
