from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from flask import Request


@dataclass
class ResumeBuilderPageDeps:
    SessionLocal: Callable[[], Any]
    get_or_create_profile: Callable[[Any], Any]
    load_builder_payload: Callable[..., dict]
    sync_profile_from_builder_payload: Callable[..., list[str]]
    load_or_build_payload: Callable[..., dict]
    load_builder_backup_payload: Callable[..., dict | None]
    resume_builder_source_doc: Callable[..., Any]
    load_pending_import: Callable[[Any], dict | None]
    builder_payload_to_text: Callable[[dict], str]
    builder_payload_to_resume_model: Callable[..., dict]
    build_pending_import_rows: Callable[..., list[dict]]
    render_template: Callable[..., Any]
    make_response: Callable[..., Any]
    url_for: Callable[..., str]
    payload_has_data: Callable[[dict | None], bool]
    format_builder_timestamp: Callable[[str | None], str]


def _with_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


def resume_builder_page(request: Request, *, deps: ResumeBuilderPageDeps):
    _ = request
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        persisted_payload = deps.load_builder_payload(profile, db=db)
        changed_fields = deps.sync_profile_from_builder_payload(db, profile, persisted_payload, overwrite=False)
        if changed_fields:
            db.commit()
        payload = deps.load_or_build_payload(db, profile)
        payload["revision"] = int(getattr(profile, "resume_builder_revision", 0) or 0)
        backup_payload = deps.load_builder_backup_payload(profile, db=db)
        source_doc = deps.resume_builder_source_doc(db, profile)
        pending_import = deps.load_pending_import(profile)
        preview_text = deps.builder_payload_to_text(payload)
        preview_model = deps.builder_payload_to_resume_model(payload, profile)
        preview_html = deps.render_template("resume_document_content.html", model=preview_model)
        response = deps.make_response(
            deps.render_template(
                "resume_builder.html",
                profile=profile,
                builder=payload,
                preview_text=preview_text,
                resume_preview_html=preview_html,
                import_url=deps.url_for("resume_builder_import_pdf"),
                import_review_url=deps.url_for("resume_builder_import_review"),
                restore_backup_url=deps.url_for("resume_builder_restore_backup"),
                source_doc=source_doc,
                builder_persisted=deps.payload_has_data(persisted_payload),
                builder_has_backup=deps.payload_has_data(backup_payload),
                builder_saved_at_raw=str(payload.get("updated_at") or "").strip(),
                builder_saved_at_text=deps.format_builder_timestamp(payload.get("updated_at")),
                builder_backup_at_raw=str((backup_payload or {}).get("updated_at") or "").strip(),
                builder_backup_at_text=deps.format_builder_timestamp((backup_payload or {}).get("updated_at")),
                pending_import=pending_import,
                pending_review_rows=deps.build_pending_import_rows(db, profile, pending_import),
                pending_preview_text=deps.builder_payload_to_text(pending_import.get("builder_payload") or {}) if pending_import else "",
                preview_fragment_url=deps.url_for("resume_builder_preview_fragment"),
                pdf_preview_url=deps.url_for("resume_builder_preview_pdf"),
            )
        )
        return _with_no_cache_headers(response)
    finally:
        db.close()
