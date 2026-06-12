from __future__ import annotations

import uuid
from pathlib import Path

from flask import request

from app.config import settings
from app.db import SessionLocal
from app.models import (
    CandidateDocument,
    CandidateProfile,
    CandidateProject,
    CandidateSkill,
)
from app.services.profile_evidence import (
    normalize_doc_type,
    normalize_skill_level,
    pending_unclear_phrases,
    resolve_unclear_phrase,
    upsert_profile_skill,
)
from app.services.profile_snapshot import build_profile_snapshot, sync_profile_from_resume_builder
from app.services.resume_builder import load_builder_payload
from app.services.user_context import (
    get_or_create_profile_for_active_user,
    sync_active_user_from_profile,
)
from app.web.routes.common import _fmt_date_de
from app.web.routes.profile_deps import (
    build_profile_action_deps,
    build_profile_page_deps,
    clean_text,
    count_label,
    ensure_profile_docs_dir,
    format_size,
    next_skill_level,
    profile_redirect,
    t,
)
from app.web.routes.profile_actions_handlers import (
    ProfileActionDeps,
    profile_document_delete as _handle_profile_document_delete,
    profile_document_download as _handle_profile_document_download,
    profile_document_open as _handle_profile_document_open,
    profile_document_replace as _handle_profile_document_replace,
    profile_document_upload as _handle_profile_document_upload,
    profile_document_update as _handle_profile_document_update,
    profile_phrase_resolve as _handle_profile_phrase_resolve,
    profile_project_add as _handle_profile_project_add,
    profile_project_delete as _handle_profile_project_delete,
    profile_project_update as _handle_profile_project_update,
    profile_save as _handle_profile_save,
    profile_skill_add as _handle_profile_skill_add,
    profile_skill_cycle_level as _handle_profile_skill_cycle_level,
    profile_skill_delete as _handle_profile_skill_delete,
)
from app.web.routes.profile_page_handlers import (
    ProfilePageDeps,
    profile_page as _handle_profile_page,
)


PROFILE_DOC_TYPES: tuple[tuple[str, str], ...] = (
    ("diploma", "profile.doc_type.diploma"),
    ("diploma_translation", "profile.doc_type.diploma_translation"),
    ("anerkennung_zab", "profile.doc_type.anerkennung_zab"),
    ("certificate", "profile.doc_type.certificate"),
    ("zeugnis", "profile.doc_type.zeugnis"),
    ("other", "profile.doc_type.other"),
)
_PROFILE_DOC_TYPES_SET = {value for value, _label_key in PROFILE_DOC_TYPES}
_SKILLS_LABEL_FORMS = ("\u043d\u0430\u0432\u044b\u043a", "\u043d\u0430\u0432\u044b\u043a\u0430", "\u043d\u0430\u0432\u044b\u043a\u043e\u0432")
_PROJECTS_LABEL_FORMS = ("\u043f\u0440\u043e\u0435\u043a\u0442", "\u043f\u0440\u043e\u0435\u043a\u0442\u0430", "\u043f\u0440\u043e\u0435\u043a\u0442\u043e\u0432")
_DOCS_LABEL_FORMS = ("\u0444\u0430\u0439\u043b", "\u0444\u0430\u0439\u043b\u0430", "\u0444\u0430\u0439\u043b\u043e\u0432")
_PHRASES_LABEL_FORMS = ("\u044d\u043b\u0435\u043c\u0435\u043d\u0442", "\u044d\u043b\u0435\u043c\u0435\u043d\u0442\u0430", "\u044d\u043b\u0435\u043c\u0435\u043d\u0442\u043e\u0432")


def _t(key: str) -> str:
    return t(key)


def _profile_docs_dir() -> Path:
    return ensure_profile_docs_dir(data_dir=settings.data_dir)


def _clean_text(val: str | None) -> str | None:
    return clean_text(val)


def _format_size(size_bytes: int) -> str:
    return format_size(size_bytes)


def _get_or_create_profile(db) -> CandidateProfile:
    return get_or_create_profile_for_active_user(db)


def _builder_dashboard_payload(db, profile: CandidateProfile) -> dict:
    payload = load_builder_payload(profile, db=db) or {}
    return {
        "present": bool(payload),
    }


def _profile_redirect(anchor: str = "overview"):
    return profile_redirect(anchor)


def _count_label(count: int, forms: tuple[str, str, str]) -> str:
    return count_label(count, forms)


def _next_skill_level(level: str) -> str:
    return next_skill_level(level, normalize_skill_level=normalize_skill_level)


def _skill_level_labels() -> dict[str, str]:
    return {
        "have": _t("profile.skills.level.have"),
        "learning": _t("profile.skills.level.learning"),
        "none": _t("profile.skills.level.none"),
    }


def _profile_action_deps() -> ProfileActionDeps:
    return build_profile_action_deps(
        SessionLocal=SessionLocal,
        CandidateSkill=CandidateSkill,
        CandidateProject=CandidateProject,
        CandidateDocument=CandidateDocument,
        get_or_create_profile=_get_or_create_profile,
        profile_docs_dir=_profile_docs_dir,
        normalize_skill_level=normalize_skill_level,
        upsert_profile_skill=upsert_profile_skill,
        resolve_unclear_phrase=resolve_unclear_phrase,
        normalize_doc_type=normalize_doc_type,
        profile_doc_types_set=_PROFILE_DOC_TYPES_SET,
        uuid4_hex=lambda: uuid.uuid4().hex,
        sync_active_user_from_profile=sync_active_user_from_profile,
    )


def _profile_page_deps() -> ProfilePageDeps:
    return build_profile_page_deps(
        SessionLocal=SessionLocal,
        get_or_create_profile=_get_or_create_profile,
        sync_profile_from_resume_builder=sync_profile_from_resume_builder,
        build_profile_snapshot=build_profile_snapshot,
        load_builder_payload=load_builder_payload,
        CandidateDocument=CandidateDocument,
        CandidateSkill=CandidateSkill,
        CandidateProject=CandidateProject,
        pending_unclear_phrases=pending_unclear_phrases,
        normalize_doc_type=normalize_doc_type,
        profile_doc_types_set=_PROFILE_DOC_TYPES_SET,
        profile_doc_types=PROFILE_DOC_TYPES,
        fmt_date_de=_fmt_date_de,
        normalize_skill_level=normalize_skill_level,
        skill_level_labels=_skill_level_labels(),
        skills_label_forms=_SKILLS_LABEL_FORMS,
        projects_label_forms=_PROJECTS_LABEL_FORMS,
        docs_label_forms=_DOCS_LABEL_FORMS,
        phrases_label_forms=_PHRASES_LABEL_FORMS,
    )


def register(app):
    @app.get("/profile")
    def profile_page():
        return _handle_profile_page(request, deps=_profile_page_deps())

    @app.post("/profile/save")
    def profile_save():
        return _handle_profile_save(request, deps=_profile_action_deps())

    @app.post("/profile/skills/add")
    def profile_skill_add():
        return _handle_profile_skill_add(request, deps=_profile_action_deps())

    @app.post("/profile/skills/<int:skill_id>/delete")
    def profile_skill_delete(skill_id: int):
        return _handle_profile_skill_delete(deps=_profile_action_deps(), skill_id=skill_id)

    @app.post("/profile/skills/<int:skill_id>/cycle-level")
    def profile_skill_cycle_level(skill_id: int):
        return _handle_profile_skill_cycle_level(deps=_profile_action_deps(), skill_id=skill_id)

    @app.post("/profile/projects/add")
    def profile_project_add():
        return _handle_profile_project_add(request, deps=_profile_action_deps())

    @app.post("/profile/projects/<int:project_id>/delete")
    def profile_project_delete(project_id: int):
        return _handle_profile_project_delete(deps=_profile_action_deps(), project_id=project_id)

    @app.post("/profile/projects/<int:project_id>/update")
    def profile_project_update(project_id: int):
        return _handle_profile_project_update(
            request,
            deps=_profile_action_deps(),
            project_id=project_id,
        )

    @app.post("/profile/phrases/<int:phrase_id>/resolve")
    def profile_phrase_resolve(phrase_id: int):
        return _handle_profile_phrase_resolve(
            request,
            deps=_profile_action_deps(),
            phrase_id=phrase_id,
        )

    @app.post("/profile/documents/upload")
    def profile_document_upload():
        return _handle_profile_document_upload(request, deps=_profile_action_deps())

    @app.post("/profile/documents/<int:doc_id>/update")
    def profile_document_update(doc_id: int):
        return _handle_profile_document_update(request, deps=_profile_action_deps(), doc_id=doc_id)

    @app.post("/profile/documents/<int:doc_id>/replace")
    def profile_document_replace(doc_id: int):
        return _handle_profile_document_replace(request, deps=_profile_action_deps(), doc_id=doc_id)

    @app.get("/profile/documents/<int:doc_id>/download")
    def profile_document_download(doc_id: int):
        return _handle_profile_document_download(deps=_profile_action_deps(), doc_id=doc_id)

    @app.get("/profile/documents/<int:doc_id>/open")
    def profile_document_open(doc_id: int):
        return _handle_profile_document_open(deps=_profile_action_deps(), doc_id=doc_id)

    @app.post("/profile/documents/<int:doc_id>/delete")
    def profile_document_delete(doc_id: int):
        return _handle_profile_document_delete(deps=_profile_action_deps(), doc_id=doc_id)

