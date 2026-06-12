from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Callable

from flask import Request

from app.services.list_defaults import LIST_DEFAULTS
from app.services.link_labels import public_link_label
from app.services.url_security import safe_external_http_url


@dataclass
class ProfilePageDeps:
    SessionLocal: Callable[[], Any]
    get_or_create_profile: Callable[[Any], Any]
    sync_profile_from_resume_builder: Callable[..., Any]
    build_profile_snapshot: Callable[..., dict]
    builder_dashboard_payload: Callable[..., dict]
    CandidateDocument: Any
    CandidateSkill: Any
    CandidateProject: Any
    pending_unclear_phrases: Callable[..., list[Any]]
    normalize_doc_type: Callable[[str], str]
    profile_doc_types_set: set[str]
    profile_doc_types: tuple[tuple[str, str], ...]
    t: Callable[[str], str]
    format_size: Callable[[int], str]
    fmt_date_de: Callable[[Any], str]
    next_skill_level: Callable[[str], str]
    skill_level_labels: dict[str, str]
    count_label: Callable[[int, tuple[str, str, str]], str]
    skills_label_forms: tuple[str, str, str]
    projects_label_forms: tuple[str, str, str]
    docs_label_forms: tuple[str, str, str]
    phrases_label_forms: tuple[str, str, str]
    render_template: Callable[..., Any]


def profile_page(request: Request, *, deps: ProfilePageDeps):
    _ = request
    db = deps.SessionLocal()
    try:
        profile = deps.get_or_create_profile(db)
        deps.sync_profile_from_resume_builder(db, profile, overwrite=False)
        db.commit()
        profile_view = deps.build_profile_snapshot(db, profile)
        builder = deps.builder_dashboard_payload(db, profile)
        links_out = _links_out(profile_view.get("links_text", ""))
        docs = (
            db.query(deps.CandidateDocument)
            .filter(deps.CandidateDocument.profile_id == profile.id)
            .order_by(deps.CandidateDocument.created_at.desc(), deps.CandidateDocument.id.desc())
            .all()
        )
        skills = (
            db.query(deps.CandidateSkill)
            .filter(deps.CandidateSkill.profile_id == profile.id)
            .order_by(deps.CandidateSkill.skill_name.asc(), deps.CandidateSkill.id.asc())
            .all()
        )
        projects = (
            db.query(deps.CandidateProject)
            .filter(deps.CandidateProject.profile_id == profile.id)
            .order_by(deps.CandidateProject.updated_at.desc(), deps.CandidateProject.id.desc())
            .all()
        )
        phrases = deps.pending_unclear_phrases(
            db,
            limit=LIST_DEFAULTS.profile_unclear_phrases_limit,
        )

        doc_type_labels = {key: deps.t(label_key) for key, label_key in deps.profile_doc_types}
        docs_out = [
            {
                "id": row.id,
                "doc_type": deps.normalize_doc_type(row.doc_type),
                "doc_type_label": doc_type_labels.get(deps.normalize_doc_type(row.doc_type), row.doc_type),
                "original_name": row.original_name or row.stored_name,
                "display_name": _document_display_name(row.original_name or row.stored_name),
                "size_label": deps.format_size(row.size_bytes),
                "created_at_label": deps.fmt_date_de(row.created_at),
                "public_link": str(getattr(row, "public_link", "") or "").strip(),
                "public_href": safe_external_http_url(getattr(row, "public_link", "")),
                "public_label": public_link_label(getattr(row, "public_link", ""), fallback="Nachweis online"),
            }
            for row in docs
            if deps.normalize_doc_type(row.doc_type) in deps.profile_doc_types_set
        ]
        skills_out = [
            {
                "id": row.id,
                "skill_name": row.skill_name,
                "level": row.level,
                "level_label": deps.skill_level_labels.get(row.level, row.level),
                "next_level": deps.next_skill_level(row.level),
                "next_level_label": deps.skill_level_labels.get(
                    deps.next_skill_level(row.level),
                    deps.next_skill_level(row.level),
                ),
            }
            for row in skills
        ]
        projects_out = [
            {
                "id": row.id,
                "title": row.title,
                "summary_text": row.summary_text or "",
                "stack_text": row.stack_text or "",
                "result_text": row.result_text or "",
                "evidence_link": row.evidence_link or "",
                "evidence_href": safe_external_http_url(row.evidence_link),
                "evidence_label": public_link_label(row.evidence_link, fallback="Demo"),
                "updated_at_label": deps.fmt_date_de(row.updated_at),
            }
            for row in projects
        ]
        phrases_out = [
            {
                "id": row.id,
                "phrase": row.phrase,
                "context_text": row.context_text or "",
                "seen_count": int(row.seen_count or 0),
                "last_seen_at": deps.fmt_date_de(row.last_seen_at),
            }
            for row in phrases
        ]

        return deps.render_template(
            "profile.html",
            profile=profile,
            profile_view=profile_view,
            builder=builder,
            links=links_out,
            docs=docs_out,
            doc_types=tuple((value, deps.t(label_key)) for value, label_key in deps.profile_doc_types),
            skills=skills_out,
            skill_levels=tuple(deps.skill_level_labels.items()),
            projects=projects_out,
            phrases=phrases_out,
            stats={
                "core_facts_total": 6,
                "core_facts_filled": sum(
                    1
                    for field in (
                        "full_name",
                        "email",
                        "phone",
                        "city",
                        "preferred_work_mode",
                        "jobcenter_aktenzeichen",
                    )
                    if str((profile_view or {}).get(field, "") or "").strip()
                ),
                "skills": len(skills_out),
                "projects": len(projects_out),
                "docs": len(docs_out),
                "phrases": len(phrases_out),
                "builder_linked": 1 if builder.get("present") else 0,
                "links": len(links_out),
                "skills_label": deps.count_label(len(skills_out), deps.skills_label_forms),
                "projects_label": deps.count_label(len(projects_out), deps.projects_label_forms),
                "docs_label": deps.count_label(len(docs_out), deps.docs_label_forms),
                "phrases_label": deps.count_label(len(phrases_out), deps.phrases_label_forms),
            },
        )
    finally:
        db.close()


def _document_display_name(value: str | None) -> str:
    clean = str(value or "").strip()
    if not clean:
        return ""
    if Path(clean).suffix.lower() == ".pdf":
        return Path(clean).stem
    return clean


def _links_out(raw: str | None) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for value in re.split(r"[,;\n]+", str(raw or "")):
        clean = value.strip()
        if not clean:
            continue
        href = safe_external_http_url(clean)
        rows.append(
            {
                "text": clean,
                "href": href,
                "label": public_link_label(clean, fallback="Link"),
            }
        )
    return rows
