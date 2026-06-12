from __future__ import annotations

from datetime import datetime
import json
from json import JSONDecodeError
from pathlib import Path
import uuid

from flask import Response, jsonify, make_response, redirect, render_template, request, url_for

from app.config import settings
from app.db import SessionLocal
from app.models import CandidateDocument, CandidateProfile
from app.services.profile_evidence import load_profile_skills, upsert_profile_skill
from app.services.profile_snapshot import sync_profile_from_builder_payload
from app.services.profile_resume_import import extract_pdf_text, parse_resume_text
from app.services.resume_builder import (
    BuilderRevisionConflict,
    builder_payload_with_profile_facts,
    builder_payload_to_resume_model,
    builder_payload_to_text,
    default_builder_payload,
    load_builder_backup_payload,
    load_builder_payload,
    parse_cv_text_to_builder_payload,
    resume_builder_source_doc,
    restore_builder_backup,
    save_builder_payload,
)
from app.services.user_context import get_or_create_profile_for_active_user
from app.i18n import T
from app.web.resume_document_pdf import render_resume_model_pdf_from_template
from app.web.routes.resume_builder_actions_handlers import (
    ResumeBuilderActionDeps,
    resume_builder_export_pdf as _handle_resume_builder_export_pdf,
    resume_builder_import_pdf as _handle_resume_builder_import_pdf,
    resume_builder_import_review as _handle_resume_builder_import_review,
    resume_builder_preview_fragment as _handle_resume_builder_preview_fragment,
    resume_builder_preview_pdf as _handle_resume_builder_preview_pdf,
    resume_builder_restore_backup as _handle_resume_builder_restore_backup,
    resume_builder_save as _handle_resume_builder_save,
)
from app.web.routes.resume_builder_page_handlers import (
    ResumeBuilderPageDeps,
    resume_builder_page as _handle_resume_builder_page,
)


def _t(key: str, **kwargs) -> str:
    text = T.get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def _get_or_create_profile(db) -> CandidateProfile:
    return get_or_create_profile_for_active_user(db)


def _payload_has_data(payload: dict | None) -> bool:
    if not isinstance(payload, dict):
        return False
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        return False
    return any(isinstance(block, dict) and isinstance(block.get("items"), list) and block.get("items") for block in blocks)


def _profile_docs_dir() -> Path:
    path = settings.data_dir / "profile_docs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _load_or_build_payload(db, profile: CandidateProfile) -> dict:
    payload = load_builder_payload(profile, db=db)
    if _payload_has_data(payload):
        return builder_payload_with_profile_facts(payload, profile=profile)
    return builder_payload_with_profile_facts(default_builder_payload(), profile=profile)


def _format_builder_timestamp(raw_value: str | None) -> str:
    raw = str(raw_value or "").strip()
    if not raw:
        return ""
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    try:
        value = value.astimezone()
    except ValueError:
        pass
    return value.strftime("%d.%m.%Y %H:%M")


_PENDING_IMPORT_FIELDS: tuple[tuple[str, str], ...] = (
    ("full_name", "resume_builder.import.field.full_name"),
    ("email", "resume_builder.import.field.email"),
    ("phone", "resume_builder.import.field.phone"),
    ("city", "resume_builder.import.field.city"),
    ("skills_text", "resume_builder.import.field.skills_text"),
)
_PROFILE_PENDING_IMPORT_FIELDS: tuple[str, ...] = tuple(
    field for field, _label in _PENDING_IMPORT_FIELDS if field != "skills_text"
)


def _profile_text(db, profile: CandidateProfile, field: str) -> str:
    if field == "skills_text":
        parts: list[str] = []
        for row in load_profile_skills(db, profile.id):
            clean = str(getattr(row, "skill_name", "") or "").strip()
            if clean:
                parts.append(clean)
        return ", ".join(parts)
    value = getattr(profile, field, None)
    return str(value or "").strip()


def _pending_import_file_path(stored_name: str) -> Path:
    return _profile_docs_dir() / Path(str(stored_name or "")).name


def _load_pending_import(profile: CandidateProfile) -> dict | None:
    raw = str(getattr(profile, "resume_builder_pending_import_json", "") or "").strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except (TypeError, JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _delete_pending_import_file(payload: dict | None) -> None:
    if not isinstance(payload, dict):
        return
    stored_name = str(payload.get("stored_name") or "").strip()
    if not stored_name:
        return
    try:
        _pending_import_file_path(stored_name).unlink(missing_ok=True)
    except OSError:
        pass


def _clear_pending_import(profile: CandidateProfile, pending_payload: dict | None, *, delete_file: bool) -> None:
    if delete_file:
        _delete_pending_import_file(pending_payload)
    profile.resume_builder_pending_import_json = None


def _build_pending_import_rows(db, profile: CandidateProfile, pending_payload: dict | None) -> list[dict]:
    pending_fields = pending_payload.get("fields") if isinstance(pending_payload, dict) else {}
    if not isinstance(pending_fields, dict):
        pending_fields = {}

    rows: list[dict] = []
    for field, label_key in _PENDING_IMPORT_FIELDS:
        current_value = _profile_text(db, profile, field)
        imported_value = str(pending_fields.get(field) or "").strip()
        different = current_value != imported_value
        can_import = bool(imported_value)
        rows.append(
            {
                "field": field,
                "label": _t(label_key),
                "current_value": current_value,
                "imported_value": imported_value,
                "different": different,
                "can_import": can_import,
                "default_decision": "keep" if different else "same",
            }
        )
    return rows


def _payload_from_resume_text(raw_text: str, full_name: str) -> dict:
    payload = parse_cv_text_to_builder_payload(raw_text)
    if full_name:
        personal = next((b for b in payload.get("blocks", []) if b.get("section") == "personal"), None)
        if personal:
            lines = list(personal.get("items") or [])
            if not any(str(line).strip().lower().startswith("name:") for line in lines):
                lines.insert(0, f"Name: {full_name}")
            personal["items"] = lines
    return payload


def _render_builder_pdf_from_template(*, profile: CandidateProfile, payload: dict) -> bytes:
    model = builder_payload_to_resume_model(payload, profile)
    document_title = (profile.full_name or "Resume").strip() or "Resume"
    return render_resume_model_pdf_from_template(model=model, document_title=document_title)


def _resume_builder_action_deps() -> ResumeBuilderActionDeps:
    return ResumeBuilderActionDeps(
        SessionLocal=SessionLocal,
        CandidateDocument=CandidateDocument,
        get_or_create_profile=_get_or_create_profile,
        load_pending_import=_load_pending_import,
        clear_pending_import=lambda profile, pending_payload, delete_file: _clear_pending_import(
            profile,
            pending_payload,
            delete_file=delete_file,
        ),
        pending_import_file_path=_pending_import_file_path,
        profile_pending_import_fields=_PROFILE_PENDING_IMPORT_FIELDS,
        upsert_profile_skill=upsert_profile_skill,
        save_builder_payload=save_builder_payload,
        sync_profile_from_builder_payload=sync_profile_from_builder_payload,
        default_builder_payload=default_builder_payload,
        load_builder_payload=load_builder_payload,
        restore_builder_backup=restore_builder_backup,
        load_or_build_payload=_load_or_build_payload,
        builder_payload_to_resume_model=builder_payload_to_resume_model,
        builder_payload_to_text=builder_payload_to_text,
        payload_from_resume_text=_payload_from_resume_text,
        profile_docs_dir=_profile_docs_dir,
        render_builder_pdf_from_template=_render_builder_pdf_from_template,
        extract_pdf_text=extract_pdf_text,
        parse_resume_text=parse_resume_text,
        BuilderRevisionConflict=BuilderRevisionConflict,
        render_template=render_template,
        make_response=make_response,
        jsonify=jsonify,
        redirect=redirect,
        url_for=url_for,
        Response=Response,
        request_t=_t,
        uuid4_hex=lambda: uuid.uuid4().hex,
        max_pdf_upload_bytes=settings.max_pdf_upload_bytes,
    )


def _resume_builder_page_deps() -> ResumeBuilderPageDeps:
    return ResumeBuilderPageDeps(
        SessionLocal=SessionLocal,
        get_or_create_profile=_get_or_create_profile,
        load_builder_payload=load_builder_payload,
        sync_profile_from_builder_payload=sync_profile_from_builder_payload,
        load_or_build_payload=_load_or_build_payload,
        load_builder_backup_payload=load_builder_backup_payload,
        resume_builder_source_doc=resume_builder_source_doc,
        load_pending_import=_load_pending_import,
        builder_payload_to_text=builder_payload_to_text,
        builder_payload_to_resume_model=builder_payload_to_resume_model,
        build_pending_import_rows=_build_pending_import_rows,
        render_template=render_template,
        make_response=make_response,
        url_for=url_for,
        payload_has_data=_payload_has_data,
        format_builder_timestamp=_format_builder_timestamp,
    )


def register(app):
    @app.get("/resume-builder")
    def resume_builder_page():
        return _handle_resume_builder_page(request, deps=_resume_builder_page_deps())

    @app.post("/resume-builder/import-pdf")
    def resume_builder_import_pdf():
        return _handle_resume_builder_import_pdf(request, deps=_resume_builder_action_deps())

    @app.post("/resume-builder/import-review")
    def resume_builder_import_review():
        return _handle_resume_builder_import_review(request, deps=_resume_builder_action_deps())

    @app.get("/resume-builder/preview-fragment")
    def resume_builder_preview_fragment():
        return _handle_resume_builder_preview_fragment(deps=_resume_builder_action_deps())

    @app.post("/resume-builder/save")
    def resume_builder_save():
        return _handle_resume_builder_save(request, deps=_resume_builder_action_deps())

    @app.post("/resume-builder/restore-backup")
    def resume_builder_restore_backup():
        return _handle_resume_builder_restore_backup(deps=_resume_builder_action_deps())

    @app.get("/resume-builder/preview.pdf")
    def resume_builder_preview_pdf():
        return _handle_resume_builder_preview_pdf(deps=_resume_builder_action_deps())

    @app.get("/resume-builder/export.pdf")
    def resume_builder_export_pdf():
        return _handle_resume_builder_export_pdf(deps=_resume_builder_action_deps())

