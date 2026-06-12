from __future__ import annotations

import hashlib
import json
from json import JSONDecodeError
import re
from typing import Optional

from app.i18n import T
from app.models import (
    ApplicationDraft,
    ApplicationPipeline,
    CandidateProfile,
    Job,
)
from app.services.user_context import get_active_user_id, get_or_create_profile_for_active_user
from app.services.user_jobs import is_job_assigned_to_active_user


DRAFT_SECTIONS = ("resume", "letter")
RESUME_BUILDER_REQUIRED_MSG = T["drafts.error.resume_builder_required"]

_DRAFT_TEXT_FIELDS = {
    "resume": "resume_text",
    "letter": "letter_text",
}
_DRAFT_PREV_TEXT_FIELDS = {
    "resume": "prev_resume_text",
    "letter": "prev_letter_text",
}


def sanitize_mailto_markdown(text: str) -> str:
    clean = str(text or "")
    if not clean:
        return ""
    return re.sub(
        r"\[([^\]]+)\]\(mailto:[^)]+\)",
        lambda match: (match.group(1) or "").strip(),
        clean,
        flags=re.IGNORECASE,
    )


def safe_json_load(raw: Optional[str], default):
    text = (raw or "").strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, JSONDecodeError):
        return default


def safe_json_dump(payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def llm_review_payload_hash(raw: Optional[str]) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def draft_llm_review_current_hash(draft: Optional[ApplicationDraft]) -> str:
    if not draft:
        return ""
    return llm_review_payload_hash(getattr(draft, "llm_review_json", None))


def draft_llm_review_applied_hash(draft: Optional[ApplicationDraft]) -> str:
    if not draft:
        return ""
    return str(getattr(draft, "last_applied_llm_review_hash", "") or "").strip()


def draft_has_current_generated_resume(draft: Optional[ApplicationDraft]) -> bool:
    current_hash = draft_llm_review_current_hash(draft)
    applied_hash = draft_llm_review_applied_hash(draft)
    return bool(current_hash and applied_hash and current_hash == applied_hash)


def action_item_key(kind: str, text: str) -> str:
    prefix = re.sub(r"[^a-z0-9]+", "-", str(kind or "").strip().lower()).strip("-") or "item"
    norm = re.sub(r"[^a-z0-9]+", "-", norm_text(str(text or ""))).strip("-")[:96] or "entry"
    return f"{prefix}:{norm}"


def validate_section(section: str) -> str:
    sec = (section or "").strip().lower()
    if sec not in DRAFT_SECTIONS:
        raise ValueError("invalid section")
    return sec


def draft_text_field(section: str) -> str:
    return _DRAFT_TEXT_FIELDS[validate_section(section)]


def draft_prev_text_field(section: str) -> str:
    return _DRAFT_PREV_TEXT_FIELDS[validate_section(section)]


def deep_copy_payload(payload: dict) -> dict:
    try:
        return json.loads(json.dumps(payload, ensure_ascii=False))
    except (TypeError, JSONDecodeError):
        return {}


def norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def get_job_and_pipeline(db, job_id: int) -> tuple[Optional[Job], Optional[ApplicationPipeline]]:
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=job_id):
        return None, None
    pipeline_item = (
        db.query(ApplicationPipeline)
        .filter(ApplicationPipeline.job_id == job_id, ApplicationPipeline.user_id == user_id)
        .order_by(
            ApplicationPipeline.id.desc(),
        )
        .first()
    )
    return job, pipeline_item


def get_candidate_profile(db) -> Optional[CandidateProfile]:
    return get_or_create_profile_for_active_user(db)


def require_job_and_pipeline(
    db,
    *,
    job_id: int,
    require_pipeline: bool,
) -> tuple[Job, Optional[ApplicationPipeline]]:
    job, pipeline_item = get_job_and_pipeline(db, job_id)
    if not job:
        raise ValueError("job not found")
    if require_pipeline and not pipeline_item:
        raise ValueError("pipeline item not found")
    return job, pipeline_item


def get_draft_by_job(db, job_id: int) -> Optional[ApplicationDraft]:
    user_id = get_active_user_id(db)
    return (
        db.query(ApplicationDraft)
        .filter(ApplicationDraft.job_id == job_id, ApplicationDraft.user_id == user_id)
        .order_by(
            ApplicationDraft.id.desc(),
        )
        .first()
    )


def get_or_create_draft(db, job_id: int) -> tuple[ApplicationDraft, bool]:
    user_id = get_active_user_id(db)
    job = db.query(Job.id).filter(Job.id == job_id).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=job_id):
        raise ValueError("job not found")
    existing = get_draft_by_job(db, job_id)
    if existing:
        return existing, False
    draft = ApplicationDraft(job_id=job_id, user_id=user_id)
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft, True


def section_text(draft: ApplicationDraft, section: str) -> str:
    sec = validate_section(section)
    return str(getattr(draft, _DRAFT_TEXT_FIELDS[sec], "") or "").strip()


def get_draft_text(draft: ApplicationDraft, section: str) -> str:
    text = section_text(draft, section)
    if validate_section(section) == "resume":
        return sanitize_mailto_markdown(text)
    return text


def set_draft_text(draft: ApplicationDraft, section: str, text: str) -> None:
    sec = validate_section(section)
    source_text = sanitize_mailto_markdown(text) if sec == "resume" else (text or "")
    cleaned = source_text.strip() or None
    cur_field = _DRAFT_TEXT_FIELDS[sec]
    prev_field = _DRAFT_PREV_TEXT_FIELDS[sec]
    current_value = sanitize_mailto_markdown(section_text(draft, sec)) if sec == "resume" else section_text(draft, sec)
    setattr(draft, prev_field, current_value or None)
    setattr(draft, cur_field, cleaned)
