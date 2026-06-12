from __future__ import annotations

from pathlib import Path

from flask import render_template

from app.config import settings
from app.services.weasyprint_runtime import prepare_weasyprint_runtime, resume_pdf_font_face_css, suppress_native_stderr


def _pdf_result(content: bytes, *, renderer: str) -> dict:
    return {
        "content": content,
        "renderer": renderer,
    }


def render_resume_model_pdf_result_from_template(
    *,
    model: dict,
    document_title: str,
    template_name: str = "resume_document.html",
) -> dict:
    prepare_weasyprint_runtime()
    with suppress_native_stderr():
        from weasyprint import HTML

    html_doc = render_template(
        template_name,
        model=model,
        document_title=document_title,
        resume_pdf_font_face_css=resume_pdf_font_face_css(),
    )
    base_url = str(Path(settings.project_root))
    with suppress_native_stderr():
        return _pdf_result(
            HTML(string=html_doc, base_url=base_url).write_pdf(),
            renderer="weasyprint",
        )


def render_resume_model_pdf_from_template(
    *,
    model: dict,
    document_title: str,
    template_name: str = "resume_document.html",
) -> bytes:
    return bytes(
        render_resume_model_pdf_result_from_template(
            model=model,
            document_title=document_title,
            template_name=template_name,
        ).get("content") or b""
    )
