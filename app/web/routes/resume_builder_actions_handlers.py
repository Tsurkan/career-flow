from __future__ import annotations

import json
from json import JSONDecodeError
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from flask import Request

from app.services.errors import structured_error_fields

LOGGER = logging.getLogger(__name__)


@dataclass
class ResumeBuilderActionDeps:
    SessionLocal: Callable[[], Any]
    CandidateDocument: Any
    get_or_create_profile: Callable[[Any], Any]
    load_pending_import: Callable[[Any], dict | None]
    clear_pending_import: Callable[[Any, dict | None, bool], None]
    pending_import_file_path: Callable[[str], Path]
    profile_pending_import_fields: tuple[str, ...]
    upsert_profile_skill: Callable[..., Any]
    save_builder_payload: Callable[..., dict]
    sync_profile_from_builder_payload: Callable[..., list[str]]
    default_builder_payload: Callable[[], dict]
    load_builder_payload: Callable[..., dict]
    restore_builder_backup: Callable[..., dict | None]
    load_or_build_payload: Callable[..., dict]
    builder_payload_to_resume_model: Callable[..., dict]
    builder_payload_to_text: Callable[[dict], str]
    payload_from_resume_text: Callable[[str, str], dict]
    profile_docs_dir: Callable[[], Path]
    render_builder_pdf_from_template: Callable[..., bytes]
    extract_pdf_text: Callable[[str], str]
    parse_resume_text: Callable[[str], Any]
    BuilderRevisionConflict: Any
    render_template: Callable[..., str]
    make_response: Callable[..., Any]
    jsonify: Callable[..., Any]
    redirect: Callable[..., Any]
    url_for: Callable[..., str]
    Response: Any
    request_t: Callable[[str], str]
    uuid4_hex: Callable[[], str]
    max_pdf_upload_bytes: int


def _no_cache_response(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


def resume_builder_import_pdf(request: Request, *, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    file_path: Path | None = None
    try:
        profile = deps.get_or_create_profile(db)
        uploaded = request.files.get("file")
        if not uploaded or not uploaded.filename:
            return deps.request_t("resume_builder.error.file_required"), 400

        original_name = Path(str(uploaded.filename)).name.strip()
        if Path(original_name).suffix.lower() != ".pdf" or not _uploaded_file_looks_like_pdf(uploaded):
            return deps.request_t("resume_builder.error.only_pdf"), 400

        pending_import = deps.load_pending_import(profile)
        if pending_import:
            deps.clear_pending_import(profile, pending_import, True)

        stored_name = f"pending_{deps.uuid4_hex()}.pdf"
        file_path = deps.profile_docs_dir() / stored_name
        uploaded.save(file_path)
        try:
            size_bytes = int(file_path.stat().st_size)
        except (OSError, TypeError, ValueError):
            size_bytes = 0
        max_upload_bytes = int(deps.max_pdf_upload_bytes or 0)
        if max_upload_bytes > 0 and size_bytes > max_upload_bytes:
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass
            return deps.request_t("resume_builder.error.file_too_large"), 400

        try:
            raw_text = deps.extract_pdf_text(str(file_path))
        except (RuntimeError, ValueError, OSError):
            LOGGER.warning(
                "resume_builder_import_pdf_read_failed",
                extra=structured_error_fields(
                    source="resume_builder",
                    stage="import_pdf_read",
                    error_code="resume_pdf_read_error",
                ),
            )
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass
            return deps.request_t("resume_builder.error.pdf_read"), 400

        parsed = deps.parse_resume_text(raw_text)
        skill_candidates = [str(x).strip() for x in (parsed.skill_candidates or []) if str(x).strip()][:20]
        profile.resume_builder_pending_import_json = json.dumps(
            {
                "stored_name": stored_name,
                "original_name": original_name or None,
                "mime_type": "application/pdf",
                "size_bytes": size_bytes,
                "fields": {
                    "full_name": parsed.full_name,
                    "email": parsed.email,
                    "phone": parsed.phone,
                    "city": parsed.city,
                    "skills_text": ", ".join(skill_candidates),
                },
                "skill_candidates": skill_candidates,
                "builder_payload": deps.payload_from_resume_text(raw_text, parsed.full_name),
            },
            ensure_ascii=False,
        )
        db.commit()
        return deps.redirect(deps.url_for("resume_builder_page"))
    finally:
        db.close()


def resume_builder_import_review(request: Request, *, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        pending_import = deps.load_pending_import(profile)
        if not pending_import:
            return deps.redirect(deps.url_for("resume_builder_page"))

        action = (request.form.get("action") or "apply").strip().lower()
        if action == "discard":
            deps.clear_pending_import(profile, pending_import, True)
            db.commit()
            return deps.redirect(deps.url_for("resume_builder_page"))

        stored_name = str(pending_import.get("stored_name") or "").strip()
        if not stored_name:
            deps.clear_pending_import(profile, pending_import, False)
            db.commit()
            return deps.redirect(deps.url_for("resume_builder_page"))

        file_path = deps.pending_import_file_path(stored_name)
        if not file_path.exists():
            deps.clear_pending_import(profile, pending_import, False)
            db.commit()
            return deps.redirect(deps.url_for("resume_builder_page"))

        pending_fields = pending_import.get("fields") or {}
        if not isinstance(pending_fields, dict):
            pending_fields = {}

        for field in deps.profile_pending_import_fields:
            imported_value = str(pending_fields.get(field) or "").strip()
            decision = (request.form.get(f"decision_{field}") or "keep").strip().lower()
            if decision == "import" and imported_value:
                setattr(profile, field, imported_value)

        skill_candidates = [str(x).strip() for x in (pending_import.get("skill_candidates") or []) if str(x).strip()][:20]
        if (request.form.get("decision_skills_text") or "keep").strip().lower() == "import" and skill_candidates:
            for term in skill_candidates:
                deps.upsert_profile_skill(db, profile_id=profile.id, skill_name=term, level="have")

        row = deps.CandidateDocument(
            profile_id=profile.id,
            doc_type="cv",
            original_name=str(pending_import.get("original_name") or "").strip() or None,
            stored_name=stored_name,
            mime_type=str(pending_import.get("mime_type") or "application/pdf").strip() or "application/pdf",
            size_bytes=int(pending_import.get("size_bytes") or 0),
        )
        db.add(row)
        db.flush()

        saved_builder = deps.save_builder_payload(
            profile,
            pending_import.get("builder_payload") or deps.default_builder_payload(),
            db=db,
            source_doc_id=row.id,
        )
        deps.sync_profile_from_builder_payload(db, profile, saved_builder, overwrite=True)
        deps.clear_pending_import(profile, pending_import, False)
        db.commit()
        return deps.redirect(deps.url_for("resume_builder_page"))
    finally:
        db.close()


def resume_builder_preview_fragment(*, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        payload = deps.load_or_build_payload(db, profile)
        model = deps.builder_payload_to_resume_model(payload, profile)
        return _no_cache_response(
            deps.make_response(deps.render_template("resume_document_content.html", model=model))
        )
    finally:
        db.close()


def resume_builder_save(request: Request, *, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        payload = request.get_json(silent=True)
        if payload is None:
            raw = (request.form.get("payload") or "").strip()
            if not raw:
                return deps.jsonify({"ok": False, "error": deps.request_t("resume_builder.error.payload_required")}), 400
            try:
                payload = json.loads(raw)
            except (TypeError, JSONDecodeError):
                return deps.jsonify({"ok": False, "error": deps.request_t("resume_builder.error.invalid_json")}), 400

        if not isinstance(payload, dict):
            return deps.jsonify({"ok": False, "error": deps.request_t("resume_builder.error.invalid_payload")}), 400

        expected_revision = int(payload.get("revision") or 0)
        try:
            saved = deps.save_builder_payload(profile, payload, db=db, expected_revision=expected_revision)
        except deps.BuilderRevisionConflict:
            current_payload = deps.load_builder_payload(profile, db=db) or {}
            return (
                deps.jsonify(
                    {
                        "ok": False,
                        "error": deps.request_t("resume_builder.error.revision_conflict"),
                        "message": deps.request_t("resume_builder.error.revision_conflict_message"),
                        "current_revision": int(getattr(profile, "resume_builder_revision", 0) or 0),
                        "current_builder": current_payload,
                    }
                ),
                409,
            )
        deps.sync_profile_from_builder_payload(db, profile, saved, overwrite=True)
        db.commit()
        return deps.jsonify(
            {
                "ok": True,
                "builder": saved,
                "preview_text": deps.builder_payload_to_text(saved),
            }
        )
    finally:
        db.close()


def resume_builder_restore_backup(*, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        restored = deps.restore_builder_backup(profile, db=db)
        if restored:
            deps.sync_profile_from_builder_payload(db, profile, restored, overwrite=True)
            db.commit()
        return deps.redirect(deps.url_for("resume_builder_page"))
    finally:
        db.close()


def resume_builder_preview_pdf(*, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        payload = deps.load_or_build_payload(db, profile)
        try:
            pdf_bytes = deps.render_builder_pdf_from_template(profile=profile, payload=payload)
        except RuntimeError:
            return deps.request_t("resume_builder.error.render_pdf"), 500
        return deps.Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="resume_preview.pdf"',
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    finally:
        db.close()


def resume_builder_export_pdf(*, deps: ResumeBuilderActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        payload = deps.load_or_build_payload(db, profile)
        try:
            pdf_bytes = deps.render_builder_pdf_from_template(profile=profile, payload=payload)
        except RuntimeError:
            return deps.request_t("resume_builder.error.render_pdf"), 500
        return deps.Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="resume_builder.pdf"',
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    finally:
        db.close()


def _uploaded_file_looks_like_pdf(uploaded: Any) -> bool:
    try:
        stream = uploaded.stream
        position = stream.tell()
        prefix = stream.read(5)
        stream.seek(position)
    except (AttributeError, OSError, ValueError):
        return False
    return bytes(prefix or b"").startswith(b"%PDF-")
