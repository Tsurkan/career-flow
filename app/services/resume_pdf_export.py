from __future__ import annotations

from typing import Optional

from app.models import CandidateProfile
from app.services.resume_export import (
    SUPPORTED_RESUME_PDF_STYLES,
    build_resume_export_model,
    normalize_resume_pdf_style,
    prepare_resume_model_for_ats,
    resume_pdf_template_name,
)
from app.web.resume_document_pdf import render_resume_model_pdf_result_from_template


def resume_pdf_theme_templates() -> dict[str, str]:
    return {
        key: template
        for key in SUPPORTED_RESUME_PDF_STYLES
        if (template := resume_pdf_template_name(key))
    }


RESUME_PDF_THEME_TEMPLATES: dict[str, str] = resume_pdf_theme_templates()


def normalize_resume_pdf_render_model(
    *,
    model: dict,
    title: str,
    subtitle: str,
    profile: Optional[CandidateProfile],
    style: str,
) -> dict:
    clean_style = normalize_resume_pdf_style(style)
    prepared = dict(model or {})
    if title:
        prepared["name"] = title
    if subtitle:
        prepared["role"] = subtitle
    if clean_style == "ats":
        return prepare_resume_model_for_ats(model=prepared, profile=profile)
    raise ValueError(f"Unsupported resume PDF style: {clean_style}")


def build_resume_pdf_render_model(
    *,
    text: str,
    title: str,
    subtitle: str,
    profile: Optional[CandidateProfile],
    style: str,
    role_hint: str = "",
    resume_model: Optional[dict] = None,
) -> dict:
    model = dict(resume_model or {})
    if not model:
        model = build_resume_export_model(
            text=text,
            profile=profile,
            role_hint=subtitle or role_hint,
        )
    return normalize_resume_pdf_render_model(
        model=model,
        title=title,
        subtitle=subtitle,
        profile=profile,
        style=style,
    )


def render_resume_pdf(
    *,
    model: dict,
    title: str,
    style: str,
) -> bytes:
    return bytes(
        render_resume_pdf_result(
            model=model,
            title=title,
            style=style,
        ).get("content") or b""
    )


def render_resume_pdf_result(
    *,
    model: dict,
    title: str,
    style: str,
) -> dict:
    clean_style = normalize_resume_pdf_style(style)
    template_name = resume_pdf_template_name(clean_style)
    if not template_name:
        raise ValueError(f"Unsupported resume PDF style: {style}")
    render_model = prepare_resume_model_for_ats(model=model) if clean_style == "ats" else model
    return render_resume_model_pdf_result_from_template(
        model=render_model,
        document_title=title,
        template_name=template_name,
    )
