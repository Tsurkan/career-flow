from __future__ import annotations

import re
from typing import Optional

from app.models import ApplicationDraft, CandidateProfile, Job
from app.services.application_drafts_core import section_text
from app.services.application_drafts_resume import draft_resume_export_bundle
from app.services.cover_letter_pdf_export import build_cover_letter_pdf_render_model, render_cover_letter_pdf_result
from app.services.pdf_quality import analyze_pdf_bytes, analyze_pdf_render_bytes, summarize_pdf_quality
from app.services.resume_pdf_export import build_resume_pdf_render_model, render_resume_pdf_result


def _filename_part(value: str, *, fallback: str) -> str:
    clean = re.sub(r"\s+", "_", str(value or "").strip())
    clean = re.sub(r"[^A-Za-z0-9А-Яа-яЁёÄÖÜäöüß._-]+", "_", clean)
    clean = re.sub(r"_+", "_", clean).strip("._-")
    return (clean or fallback).strip("._-") or fallback


def draft_pdf_filename(*, job: Job, profile: Optional[CandidateProfile], section: str) -> str:
    prefix = "Anschreiben" if str(section or "").strip().lower() == "letter" else "Lebenslauf"
    person = _filename_part(str(getattr(profile, "full_name", "") or ""), fallback="Candidate")
    company = _filename_part(str(getattr(job, "company_name", "") or ""), fallback="Unternehmen")
    try:
        job_id = int(getattr(job, "id", 0) or 0)
    except (TypeError, ValueError):
        job_id = 0
    suffix = f"_{job_id}" if job_id > 0 else ""
    return f"{prefix}_{person}_{company}{suffix}.pdf"


def _safe_letter_subject_role(value: str) -> str:
    clean = re.sub(r"\s+", " ", str(value or "").strip())
    if not clean:
        return ""
    clean = re.sub(
        r"(?i)\b(senior|lead|principal|staff|head|manager|expert)\b[\s/-]*",
        "",
        clean,
    )
    return re.sub(r"\s+", " ", clean).strip(" -/")


def render_draft_pdf(
    *,
    title: str,
    subtitle: str,
    text: str,
    style: str = "ats",
    section: str = "resume",
    profile: Optional[CandidateProfile] = None,
    job_title: str = "",
    resume_model: Optional[dict] = None,
    job_contact=None,
) -> bytes:
    return bytes(
        render_draft_pdf_result(
            title=title,
            subtitle=subtitle,
            text=text,
            style=style,
            section=section,
            profile=profile,
            job_title=job_title,
            resume_model=resume_model,
            job_contact=job_contact,
        ).get("content") or b""
    )


def render_draft_pdf_result(
    *,
    title: str,
    subtitle: str,
    text: str,
    style: str = "ats",
    section: str = "resume",
    profile: Optional[CandidateProfile] = None,
    job_title: str = "",
    resume_model: Optional[dict] = None,
    job_contact=None,
) -> dict:
    if (section or "resume").lower() == "resume":
        model = build_resume_pdf_render_model(
            text=text,
            title=title,
            subtitle=subtitle,
            profile=profile,
            style=style,
            role_hint=job_title,
            resume_model=resume_model,
        )
        return render_resume_pdf_result(
            model=model,
            title=title,
            style=style,
        )
    model = build_cover_letter_pdf_render_model(text=text, profile=profile, job=Job(title=job_title), job_contact=job_contact)
    if subtitle:
        model["subject"] = subtitle
    return render_cover_letter_pdf_result(
        model=model,
        title=title,
    )


def build_draft_pdf_export(
    *,
    draft: ApplicationDraft,
    job: Job,
    profile: Optional[CandidateProfile],
    section: str,
    style: str,
    job_contact=None,
) -> dict:
    text = section_text(draft, section)
    if not text:
        raise ValueError("Draft text is empty")

    export_bundle = draft_resume_export_bundle(
        draft,
        candidate_profile=profile,
    )
    role_line = str(export_bundle.get("role_line") or "")
    person_name = str(getattr(profile, "full_name", "") or "").strip() or "Candidate"

    if section == "resume":
        title = person_name
        subtitle = role_line or "Lebenslauf"
        text = str(export_bundle.get("cleaned_text") or text)
        resume_model = export_bundle.get("model") if isinstance(export_bundle.get("model"), dict) else {}
    else:
        company = str(job.company_name or "").strip()
        target = str(job.title or "").strip()
        title = person_name
        subject_role = _safe_letter_subject_role(role_line or target)
        subtitle = f"Bewerbung als {subject_role}" + (f" bei {company}" if company else "")
        resume_model = None

    if section == "letter":
        subject_job = Job(title=_safe_letter_subject_role(role_line or job.title))
        subject_job.company_name = job.company_name
        subject_job.company_city = job.company_city
        cover_model = build_cover_letter_pdf_render_model(
            text=text,
            profile=profile,
            job=subject_job,
            job_contact=job_contact,
        )
        render_result = render_cover_letter_pdf_result(model=cover_model, title=title)
    else:
        render_result = render_draft_pdf_result(
            title=title,
            subtitle=subtitle,
            text=text,
            style=style,
            section=section,
            profile=profile,
            job_title=job.title or "",
            resume_model=resume_model,
            job_contact=job_contact,
        )
    content = bytes(render_result.get("content") or b"")
    quality = analyze_pdf_bytes(content)
    render_quality = analyze_pdf_render_bytes(content, max_pages=int(quality.get("pages") or 1))
    quality_summary = summarize_pdf_quality(quality=quality, render_quality=render_quality)
    return {
        **render_result,
        "content": content,
        "quality": quality,
        "render_quality": render_quality,
        "quality_summary": quality_summary,
        "pdf_ready": bool(quality_summary.get("ready")),
        "pages": int(quality.get("pages") or 0),
        "extract_chars": int(quality.get("extract_chars") or 0),
        "non_empty_pages": int(quality.get("non_empty_pages") or 0),
        "rendered_pages": int(render_quality.get("pages_rendered") or 0),
        "style": style,
        "filename": draft_pdf_filename(job=job, profile=profile, section=section),
    }
