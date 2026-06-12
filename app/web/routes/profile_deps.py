from __future__ import annotations

from pathlib import Path

from flask import redirect, render_template, send_file, url_for

from app.config import settings
from app.i18n import T
from app.web.routes.profile_actions_handlers import ProfileActionDeps
from app.web.routes.profile_page_handlers import ProfilePageDeps


def t(key: str) -> str:
    return T.get(key, key)


def clean_text(val: str | None) -> str | None:
    text = (val or "").strip()
    return text or None


def format_size(size_bytes: int) -> str:
    value = int(size_bytes or 0)
    if value < 1024:
        return f"{value} B"
    kb = value / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    return f"{mb:.1f} MB"


def profile_redirect(anchor: str = "overview"):
    base = url_for("profile_page")
    anchor_clean = str(anchor or "").strip().lstrip("#")
    return redirect(f"{base}#{anchor_clean}" if anchor_clean else base)


def count_label(count: int, forms: tuple[str, str, str]) -> str:
    value = int(count or 0)
    last_two = value % 100
    last_one = value % 10
    if 11 <= last_two <= 14:
        form = forms[2]
    elif last_one == 1:
        form = forms[0]
    elif 2 <= last_one <= 4:
        form = forms[1]
    else:
        form = forms[2]
    return f"{value} {form}"


def next_skill_level(level: str, *, normalize_skill_level) -> str:
    clean = normalize_skill_level(level)
    cycle = ("none", "learning", "have")
    try:
        index = cycle.index(clean)
    except ValueError:
        return cycle[0]
    return cycle[(index + 1) % len(cycle)]


def builder_dashboard_payload(db, profile, *, load_builder_payload) -> dict:
    payload = load_builder_payload(profile, db=db) or {}
    return {
        "present": bool(payload),
    }


def build_profile_action_deps(
    *,
    SessionLocal,
    CandidateSkill,
    CandidateProject,
    CandidateDocument,
    get_or_create_profile,
    profile_docs_dir,
    normalize_skill_level,
    upsert_profile_skill,
    resolve_unclear_phrase,
    normalize_doc_type,
    profile_doc_types_set,
    uuid4_hex,
    sync_active_user_from_profile,
) -> ProfileActionDeps:
    return ProfileActionDeps(
        SessionLocal=SessionLocal,
        CandidateSkill=CandidateSkill,
        CandidateProject=CandidateProject,
        CandidateDocument=CandidateDocument,
        get_or_create_profile=get_or_create_profile,
        clean_text=clean_text,
        next_skill_level=lambda level: next_skill_level(level, normalize_skill_level=normalize_skill_level),
        profile_redirect=profile_redirect,
        profile_docs_dir=profile_docs_dir,
        t=t,
        normalize_skill_level=normalize_skill_level,
        upsert_profile_skill=upsert_profile_skill,
        resolve_unclear_phrase=resolve_unclear_phrase,
        normalize_doc_type=normalize_doc_type,
        profile_doc_types_set=profile_doc_types_set,
        uuid4_hex=uuid4_hex,
        max_pdf_upload_bytes=settings.max_pdf_upload_bytes,
        send_file=send_file,
        sync_active_user_from_profile=sync_active_user_from_profile,
    )


def build_profile_page_deps(
    *,
    SessionLocal,
    get_or_create_profile,
    sync_profile_from_resume_builder,
    build_profile_snapshot,
    load_builder_payload,
    CandidateDocument,
    CandidateSkill,
    CandidateProject,
    pending_unclear_phrases,
    normalize_doc_type,
    profile_doc_types_set,
    profile_doc_types,
    fmt_date_de,
    normalize_skill_level,
    skill_level_labels,
    skills_label_forms,
    projects_label_forms,
    docs_label_forms,
    phrases_label_forms,
) -> ProfilePageDeps:
    return ProfilePageDeps(
        SessionLocal=SessionLocal,
        get_or_create_profile=get_or_create_profile,
        sync_profile_from_resume_builder=sync_profile_from_resume_builder,
        build_profile_snapshot=build_profile_snapshot,
        builder_dashboard_payload=lambda db, profile: builder_dashboard_payload(
            db,
            profile,
            load_builder_payload=load_builder_payload,
        ),
        CandidateDocument=CandidateDocument,
        CandidateSkill=CandidateSkill,
        CandidateProject=CandidateProject,
        pending_unclear_phrases=pending_unclear_phrases,
        normalize_doc_type=normalize_doc_type,
        profile_doc_types_set=profile_doc_types_set,
        profile_doc_types=profile_doc_types,
        t=t,
        format_size=format_size,
        fmt_date_de=fmt_date_de,
        next_skill_level=lambda level: next_skill_level(level, normalize_skill_level=normalize_skill_level),
        skill_level_labels=skill_level_labels,
        count_label=count_label,
        skills_label_forms=skills_label_forms,
        projects_label_forms=projects_label_forms,
        docs_label_forms=docs_label_forms,
        phrases_label_forms=phrases_label_forms,
        render_template=render_template,
    )


def ensure_profile_docs_dir(*, data_dir: Path) -> Path:
    path = data_dir / "profile_docs"
    path.mkdir(parents=True, exist_ok=True)
    return path
