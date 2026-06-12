from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from flask import Request


@dataclass
class ProfileActionDeps:
    SessionLocal: Callable[[], Any]
    CandidateSkill: Any
    CandidateProject: Any
    CandidateDocument: Any
    get_or_create_profile: Callable[[Any], Any]
    clean_text: Callable[[str | None], str | None]
    next_skill_level: Callable[[str], str]
    profile_redirect: Callable[[str], Any]
    profile_docs_dir: Callable[[], Path]
    t: Callable[[str], str]
    normalize_skill_level: Callable[[str], str]
    upsert_profile_skill: Callable[..., Any]
    resolve_unclear_phrase: Callable[..., bool]
    normalize_doc_type: Callable[[str], str]
    profile_doc_types_set: set[str]
    uuid4_hex: Callable[[], str]
    max_pdf_upload_bytes: int
    send_file: Callable[..., Any]
    sync_active_user_from_profile: Callable[[Any, Any], None]


def profile_save(request: Request, *, deps: ProfileActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        text_fields = (
            "full_name",
            "email",
            "phone",
            "city",
            "links_text",
            "preferred_work_mode",
            "jobcenter_aktenzeichen",
        )
        for field in text_fields:
            if field not in request.form:
                continue
            setattr(profile, field, deps.clean_text(request.form.get(field)))
        deps.sync_active_user_from_profile(db, profile)
        db.commit()
        return deps.profile_redirect("core")
    finally:
        db.close()


def profile_skill_add(request: Request, *, deps: ProfileActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        skill_name = deps.clean_text(request.form.get("skill_name")) or ""
        if not skill_name:
            return deps.t("profile.errors.skill_name_required"), 400
        level = deps.normalize_skill_level(request.form.get("skill_level"))
        _ = deps.upsert_profile_skill(
            db,
            profile_id=profile.id,
            skill_name=skill_name,
            level=level,
        )
        db.commit()
        return deps.profile_redirect("skills")
    finally:
        db.close()


def profile_skill_delete(*, deps: ProfileActionDeps, skill_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateSkill)
            .filter(deps.CandidateSkill.id == skill_id, deps.CandidateSkill.profile_id == profile.id)
            .first()
        )
        if row:
            db.delete(row)
            db.flush()
        db.commit()
        return deps.profile_redirect("skills")
    finally:
        db.close()


def profile_skill_cycle_level(*, deps: ProfileActionDeps, skill_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateSkill)
            .filter(deps.CandidateSkill.id == skill_id, deps.CandidateSkill.profile_id == profile.id)
            .first()
        )
        if row:
            row.level = deps.next_skill_level(row.level)
            db.flush()
        db.commit()
        return deps.profile_redirect("skills")
    finally:
        db.close()


def profile_project_add(request: Request, *, deps: ProfileActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        title = deps.clean_text(request.form.get("title"))
        if not title:
            return deps.t("profile.errors.project_title_required"), 400
        db.add(
            deps.CandidateProject(
                profile_id=profile.id,
                title=title,
                summary_text=deps.clean_text(request.form.get("summary_text")),
                stack_text=deps.clean_text(request.form.get("stack_text")),
                result_text=deps.clean_text(request.form.get("result_text")),
                evidence_link=deps.clean_text(request.form.get("evidence_link")),
            )
        )
        db.commit()
        return deps.profile_redirect("projects")
    finally:
        db.close()


def profile_project_delete(*, deps: ProfileActionDeps, project_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateProject)
            .filter(deps.CandidateProject.id == project_id, deps.CandidateProject.profile_id == profile.id)
            .first()
        )
        if row:
            db.delete(row)
            db.commit()
        else:
            db.rollback()
        return deps.profile_redirect("projects")
    finally:
        db.close()


def profile_project_update(request: Request, *, deps: ProfileActionDeps, project_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateProject)
            .filter(deps.CandidateProject.id == project_id, deps.CandidateProject.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.project_not_found"), 404
        title = deps.clean_text(request.form.get("title"))
        if not title:
            return deps.t("profile.errors.project_title_required"), 400
        row.title = title
        row.summary_text = deps.clean_text(request.form.get("summary_text"))
        row.stack_text = deps.clean_text(request.form.get("stack_text"))
        row.result_text = deps.clean_text(request.form.get("result_text"))
        row.evidence_link = deps.clean_text(request.form.get("evidence_link"))
        db.commit()
        return deps.profile_redirect("projects")
    finally:
        db.close()


def profile_phrase_resolve(request: Request, *, deps: ProfileActionDeps, phrase_id: int):
    db = deps.SessionLocal()
    try:
        decision_type = (request.form.get("decision_type") or "ignore").strip().lower()
        decision_value = (request.form.get("decision_value") or "").strip().lower()
        ok = deps.resolve_unclear_phrase(
            db,
            phrase_id=phrase_id,
            decision_type=decision_type,
            decision_value=decision_value,
            decision_source="profile_ui",
            decision_note=(request.form.get("decision_note") or "").strip(),
        )
        if not ok:
            return deps.t("profile.errors.phrase_not_found"), 404
        db.commit()
        return deps.profile_redirect("phrases")
    finally:
        db.close()


def profile_document_upload(request: Request, *, deps: ProfileActionDeps):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        raw_doc_type = (request.form.get("doc_type") or "").strip().lower()
        if raw_doc_type not in deps.profile_doc_types_set:
            return deps.t("profile.errors.invalid_doc_type"), 400
        doc_type = deps.normalize_doc_type(raw_doc_type)

        uploaded = request.files.get("file")
        if not uploaded or not uploaded.filename:
            return deps.t("profile.errors.file_required"), 400

        original_name = Path(str(uploaded.filename)).name.strip()
        if Path(original_name).suffix.lower() != ".pdf" or not _uploaded_file_looks_like_pdf(uploaded):
            return deps.t("profile.errors.only_pdf"), 400

        stored_name = f"{deps.uuid4_hex()}.pdf"
        file_path = deps.profile_docs_dir() / stored_name
        uploaded.save(file_path)

        size_bytes = 0
        try:
            size_bytes = int(file_path.stat().st_size)
        except (OSError, TypeError, ValueError):
            size_bytes = 0
        max_upload_bytes = int(deps.max_pdf_upload_bytes or 0)
        if max_upload_bytes > 0 and size_bytes > max_upload_bytes:
            _delete_file_quietly(file_path)
            return deps.t("profile.errors.file_too_large"), 400

        db.add(
            deps.CandidateDocument(
                profile_id=profile.id,
                doc_type=doc_type,
                original_name=original_name or None,
                stored_name=stored_name,
                mime_type="application/pdf",
                size_bytes=size_bytes,
                public_link=deps.clean_text(request.form.get("public_link")),
            )
        )
        db.commit()
        return deps.profile_redirect("documents")
    finally:
        db.close()


def profile_document_update(request: Request, *, deps: ProfileActionDeps, doc_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.id == doc_id, deps.CandidateDocument.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.document_not_found"), 404
        raw_doc_type = (request.form.get("doc_type") or "").strip().lower()
        if raw_doc_type not in deps.profile_doc_types_set:
            return deps.t("profile.errors.invalid_doc_type"), 400
        row.doc_type = deps.normalize_doc_type(raw_doc_type)
        title = deps.clean_text(request.form.get("title"))
        if title:
            row.original_name = _pdf_display_name(title)
        row.public_link = deps.clean_text(request.form.get("public_link"))
        db.commit()
        return deps.profile_redirect("documents")
    finally:
        db.close()


def profile_document_replace(request: Request, *, deps: ProfileActionDeps, doc_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.id == doc_id, deps.CandidateDocument.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.document_not_found"), 404

        uploaded = request.files.get("file")
        if not uploaded or not uploaded.filename:
            return deps.t("profile.errors.file_required"), 400

        original_name = Path(str(uploaded.filename)).name.strip()
        if Path(original_name).suffix.lower() != ".pdf" or not _uploaded_file_looks_like_pdf(uploaded):
            return deps.t("profile.errors.only_pdf"), 400

        old_file_path = _stored_document_file_path(deps, row)
        stored_name = f"{deps.uuid4_hex()}.pdf"
        file_path = deps.profile_docs_dir() / stored_name
        uploaded.save(file_path)

        try:
            row.size_bytes = int(file_path.stat().st_size)
        except (OSError, TypeError, ValueError):
            row.size_bytes = 0
        max_upload_bytes = int(deps.max_pdf_upload_bytes or 0)
        if max_upload_bytes > 0 and int(row.size_bytes or 0) > max_upload_bytes:
            _delete_file_quietly(file_path)
            return deps.t("profile.errors.file_too_large"), 400
        row.stored_name = stored_name
        row.original_name = original_name or row.original_name
        row.mime_type = "application/pdf"
        db.commit()

        if old_file_path is not None and old_file_path != file_path:
            try:
                old_file_path.unlink(missing_ok=True)
            except OSError:
                pass
        return deps.profile_redirect("documents")
    finally:
        db.close()


def profile_document_download(*, deps: ProfileActionDeps, doc_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.id == doc_id, deps.CandidateDocument.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.document_not_found"), 404
        file_path = _stored_document_file_path(deps, row)
        if file_path is None:
            return deps.t("profile.errors.document_file_not_found"), 404
        if not file_path.exists():
            return deps.t("profile.errors.document_file_not_found"), 404
        return deps.send_file(
            str(file_path),
            mimetype=row.mime_type or "application/pdf",
            as_attachment=True,
            download_name=_pdf_display_name(row.original_name or row.stored_name),
        )
    finally:
        db.close()


def profile_document_open(*, deps: ProfileActionDeps, doc_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.id == doc_id, deps.CandidateDocument.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.document_not_found"), 404
        file_path = _stored_document_file_path(deps, row)
        if file_path is None:
            return deps.t("profile.errors.document_file_not_found"), 404
        if not file_path.exists():
            return deps.t("profile.errors.document_file_not_found"), 404
        return deps.send_file(
            str(file_path),
            mimetype=row.mime_type or "application/pdf",
            as_attachment=False,
            download_name=_pdf_display_name(row.original_name or row.stored_name),
        )
    finally:
        db.close()


def profile_document_delete(*, deps: ProfileActionDeps, doc_id: int):
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        row = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.id == doc_id, deps.CandidateDocument.profile_id == profile.id)
            .first()
        )
        if not row:
            return deps.t("profile.errors.document_not_found"), 404

        file_path = _stored_document_file_path(deps, row)
        if file_path is not None:
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass

        if int(profile.resume_builder_source_doc_id or 0) == int(row.id):
            profile.resume_builder_source_doc_id = None

        db.delete(row)
        db.commit()
        return deps.profile_redirect("documents")
    finally:
        db.close()


def _stored_document_file_path(deps: ProfileActionDeps, row: Any) -> Path | None:
    stored_name = str(getattr(row, "stored_name", "") or "").strip()
    if not stored_name:
        return None
    basename = Path(stored_name).name
    if basename != stored_name:
        return None
    return deps.profile_docs_dir() / basename


def _uploaded_file_looks_like_pdf(uploaded: Any) -> bool:
    try:
        stream = uploaded.stream
        position = stream.tell()
        prefix = stream.read(5)
        stream.seek(position)
    except (AttributeError, OSError, ValueError):
        return False
    return bytes(prefix or b"").startswith(b"%PDF-")


def _delete_file_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _pdf_display_name(value: str | None) -> str:
    clean = str(value or "").strip()
    if not clean:
        return "document.pdf"
    if Path(clean).suffix.lower() == ".pdf":
        return clean
    return f"{clean}.pdf"
