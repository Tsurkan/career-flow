from __future__ import annotations

from typing import Optional

from app.i18n import T
from app.models import ApplicationDraft, ApplicationPipeline, CandidateProfile, Job
from app.services.application_drafts_core import (
    DRAFT_SECTIONS,
    RESUME_BUILDER_REQUIRED_MSG as _RESUME_BUILDER_REQUIRED_MSG,
    action_item_key,
    draft_llm_review_applied_hash,
    draft_llm_review_current_hash,
    draft_prev_text_field,
    draft_text_field,
    get_candidate_profile,
    get_draft_by_job,
    get_draft_text,
    get_job_and_pipeline,
    get_or_create_draft,
    llm_review_payload_hash as _llm_review_payload_hash,
    require_job_and_pipeline as _require_job_and_pipeline,
    sanitize_mailto_markdown,
    safe_json_dump as _safe_json_dump,
    section_text as _section_text,
    set_draft_text as _set_draft_text,
    validate_section as _validate_section,
)
from app.services.llm_review_contract import (
    normalize_llm_review_payload,
    resume_output_payload,
)
from app.services.application_drafts_llm import (
    inspect_llm_review_response,
    llm_review_state,
    parse_action_state_json,
    resolve_llm_review_payload,
)
from app.services.application_drafts_generation import (
    draft_generation_context,
    generate_letter_from_llm_review as _generate_letter_from_llm_review,
    generate_resume_from_llm_review as _generate_resume_from_llm_review,
    require_resume_builder_baseline_text as _require_resume_builder_baseline_text,
)
from app.services.application_drafts_resume import (
    PREFLIGHT_LETTER_MAX_CHARS,
    PREFLIGHT_REPORT_KEYS,
    PREFLIGHT_REPORT_VERSION,
    PREFLIGHT_RESUME_MAX_CHARS,
    build_generated_resume_snapshot,
    build_preflight_report,
    build_review_warnings,
    parse_preflight_report_json,
    refresh_resume_export_model as _refresh_resume_export_model,
    resolve_resume_diff,
)
from app.services.application_drafts_pdf import build_draft_pdf_export
from app.services.time_utils import utc_now_naive
from app.services.profile_snapshot import build_profile_snapshot
from app.services.resume_diff import build_resume_diff


def _llm_review_required_msg() -> str:
    return T["drafts.error.llm_review_required"]

__all__ = [
    "DRAFT_SECTIONS",
    "action_item_key",
    "draft_llm_review_applied_hash",
    "draft_llm_review_current_hash",
    "draft_prev_text_field",
    "draft_text_field",
    "get_candidate_profile",
    "get_draft_by_job",
    "get_draft_text",
    "get_job_and_pipeline",
    "normalize_llm_review_payload",
    "resume_output_payload",
    "inspect_llm_review_response",
    "llm_review_state",
    "parse_action_state_json",
    "resolve_llm_review_payload",
    "PREFLIGHT_LETTER_MAX_CHARS",
    "PREFLIGHT_REPORT_KEYS",
    "PREFLIGHT_REPORT_VERSION",
    "PREFLIGHT_RESUME_MAX_CHARS",
    "build_generated_resume_snapshot",
    "build_preflight_report",
    "build_review_warnings",
    "build_draft_pdf_export",
    "parse_preflight_report_json",
    "sanitize_mailto_markdown",
    "resolve_resume_diff",
    "create_initial_drafts",
    "save_draft_text",
    "regenerate_draft_text",
    "save_action_decision",
    "restore_previous_draft_text",
    "draft_needs_llm_refresh",
    "apply_llm_review_to_draft",
    "ensure_llm_review_applied",
    "save_llm_review_response",
]


def _finalize_draft_mutation(
    db,
    draft: ApplicationDraft,
    *,
    job: Job,
    pipeline_item: Optional[ApplicationPipeline],
    candidate_profile: Optional[CandidateProfile],
    refresh_sections: tuple[str, ...] = (),
    update_generated_at: bool = False,
    update_reviewed_at: bool = False,
) -> ApplicationDraft:
    _ = (job, pipeline_item, refresh_sections)
    profile_snapshot = build_profile_snapshot(db, candidate_profile)
    _refresh_resume_export_model(draft, candidate_profile=candidate_profile)
    draft.review_warnings_json = _safe_json_dump(
        build_review_warnings(
            job,
            pipeline_item,
            draft,
            candidate_profile=candidate_profile,
            profile_snapshot=profile_snapshot,
        )
    )
    draft.preflight_report_json = _safe_json_dump(
        build_preflight_report(
            draft=draft,
            candidate_profile=candidate_profile,
            job=job,
            profile_snapshot=profile_snapshot,
        )
    )
    if update_generated_at:
        draft.last_generated_at = utc_now_naive()
    if update_reviewed_at:
        draft.last_reviewed_at = utc_now_naive()
    db.commit()
    db.refresh(draft)
    return draft


def create_initial_drafts(
    db,
    job_id: int,
) -> ApplicationDraft:
    job, _pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=True,
    )
    candidate_profile = get_candidate_profile(db)
    _require_resume_builder_baseline_text(db, candidate_profile)

    draft, _ = get_or_create_draft(db, job_id)
    if not (draft.llm_review_json or "").strip():
        _set_draft_text(draft, "resume", "")
        _set_draft_text(draft, "letter", "")
    draft.resume_diff_json = None
    return _finalize_draft_mutation(
        db,
        draft,
        job=job,
        pipeline_item=None,
        candidate_profile=candidate_profile,
    )

def save_draft_text(
    db,
    job_id: int,
    *,
    section: str,
    text: str,
) -> ApplicationDraft:
    sec = _validate_section(section)
    job, pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=False,
    )
    candidate_profile = get_candidate_profile(db)
    draft, _ = get_or_create_draft(db, job_id)
    _set_draft_text(draft, sec, text or "")
    if sec == "resume":
        draft.resume_diff_json = None
    return _finalize_draft_mutation(
        db,
        draft,
        job=job,
        pipeline_item=pipeline_item,
        candidate_profile=candidate_profile,
        refresh_sections=(sec,),
    )

def regenerate_draft_text(
    db,
    job_id: int,
    *,
    section: str,
) -> ApplicationDraft:
    sec = _validate_section(section)
    job, pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=True,
    )
    candidate_profile = get_candidate_profile(db)
    draft, _ = get_or_create_draft(db, job_id)
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
        persist_payload=True,
        db=db,
    )
    normalized_payload = context.get("normalized_payload") or {}
    if not normalized_payload:
        raise ValueError(_llm_review_required_msg())
    norm_for_generation = context.get("norm_for_generation") or {}
    if sec == "resume":
        resume_output = _resume_output(norm_for_generation)
        if not resume_output:
            raise ValueError(_RESUME_BUILDER_REQUIRED_MSG)
        _set_draft_text(
            draft,
            "resume",
            _generate_resume_from_llm_review(
                normalized_payload=normalized_payload,
                candidate_profile=candidate_profile,
                action_state=context.get("action_state") or {},
            ),
        )
        draft.resume_diff_json = _safe_json_dump(
            build_resume_diff(
                db=db,
                profile=candidate_profile,
                normalized_payload=norm_for_generation,
            )
        )
    else:
        _set_draft_text(
            draft,
            "letter",
            _generate_letter_from_llm_review(
                normalized_payload=normalized_payload,
                candidate_profile=candidate_profile,
                action_state=context.get("action_state") or {},
            ),
        )
    return _finalize_draft_mutation(
        db,
        draft,
        job=job,
        pipeline_item=pipeline_item,
        candidate_profile=candidate_profile,
        refresh_sections=(sec,),
        update_generated_at=True,
    )

def save_action_decision(
    db,
    job_id: int,
    *,
    action_key: str,
    status: str,
    kind: str = "",
    text: str = "",
    question_id: str = "",
    subject_key: str = "",
) -> ApplicationDraft:
    _job, _pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=False,
    )
    draft, _ = get_or_create_draft(db, job_id)
    key = str(action_key or "").strip()
    clean_status = str(status or "").strip().lower()
    if not key:
        raise ValueError("action key is required")
    state = parse_action_state_json(draft.action_state_json)
    if not clean_status:
        state.pop(key, None)
    else:
        row = {
            "status": clean_status,
            "updated_at": utc_now_naive().isoformat(timespec="seconds"),
        }
        clean_kind = str(kind or "").strip().lower()
        clean_text = str(text or "").strip()
        clean_question_id = str(question_id or "").strip()
        clean_subject_key = str(subject_key or "").strip()
        if clean_kind:
            row["kind"] = clean_kind
        if clean_text:
            row["text"] = clean_text
        if clean_question_id:
            row["question_id"] = clean_question_id
        if clean_subject_key:
            row["subject_key"] = clean_subject_key
        state[key] = row
    draft.action_state_json = _safe_json_dump(state) if state else None
    db.commit()
    db.refresh(draft)
    return draft


def _resume_output(norm: dict) -> dict:
    return resume_output_payload(norm)


def restore_previous_draft_text(
    db,
    job_id: int,
    *,
    section: str,
) -> ApplicationDraft:
    sec = _validate_section(section)
    job, pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=False,
    )
    candidate_profile = get_candidate_profile(db)
    draft, _ = get_or_create_draft(db, job_id)
    prev_field = draft_prev_text_field(sec)
    cur_field = draft_text_field(sec)
    previous_value = str(getattr(draft, prev_field, "") or "").strip()
    current_value = str(getattr(draft, cur_field, "") or "").strip()
    if not previous_value:
        raise ValueError("no previous draft snapshot available")
    setattr(draft, cur_field, previous_value)
    setattr(draft, prev_field, current_value or None)
    if sec == "resume":
        draft.resume_diff_json = None
    return _finalize_draft_mutation(
        db,
        draft,
        job=job,
        pipeline_item=pipeline_item,
        candidate_profile=candidate_profile,
        refresh_sections=(sec,),
    )


def draft_needs_llm_refresh(draft: Optional[ApplicationDraft]) -> bool:
    if not draft:
        return False
    payload = resolve_llm_review_payload(draft)
    if not payload:
        return False
    current_hash = draft_llm_review_current_hash(draft)
    applied_hash = draft_llm_review_applied_hash(draft)
    if not _section_text(draft, "resume") or not _section_text(draft, "letter"):
        return True
    return bool(current_hash and current_hash != applied_hash)


def apply_llm_review_to_draft(db, job_id: int) -> ApplicationDraft:
    job, pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=False,
    )
    candidate_profile = get_candidate_profile(db)
    draft, _ = get_or_create_draft(db, job_id)
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
        persist_payload=True,
        db=db,
    )
    normalized_payload = context.get("normalized_payload") or {}
    if not normalized_payload:
        raise ValueError(_llm_review_required_msg())
    norm_for_generation = context.get("norm_for_generation") or {}
    resume_output = _resume_output(norm_for_generation)
    if not resume_output:
        raise ValueError(_RESUME_BUILDER_REQUIRED_MSG)

    _set_draft_text(
        draft,
        "resume",
        _generate_resume_from_llm_review(
            normalized_payload=normalized_payload,
            candidate_profile=candidate_profile,
            action_state=context.get("action_state") or {},
        ),
    )
    draft.resume_diff_json = _safe_json_dump(
        build_resume_diff(
            db=db,
            profile=candidate_profile,
            normalized_payload=norm_for_generation,
        )
    )
    _set_draft_text(
        draft,
        "letter",
        _generate_letter_from_llm_review(
            normalized_payload=normalized_payload,
            candidate_profile=candidate_profile,
            action_state=context.get("action_state") or {},
        ),
    )
    draft.last_applied_llm_review_hash = _llm_review_payload_hash(draft.llm_review_json)
    return _finalize_draft_mutation(
        db,
        draft,
        job=job,
        pipeline_item=pipeline_item,
        candidate_profile=candidate_profile,
        refresh_sections=("resume", "letter"),
        update_generated_at=True,
    )


def ensure_llm_review_applied(db, job_id: int) -> Optional[ApplicationDraft]:
    draft = get_draft_by_job(db, job_id)
    if not draft or not draft_needs_llm_refresh(draft):
        return draft
    return apply_llm_review_to_draft(db, job_id)


def save_llm_review_response(
    db,
    job_id: int,
    *,
    raw_text: str,
) -> ApplicationDraft:
    _job, _pipeline_item = _require_job_and_pipeline(
        db,
        job_id=job_id,
        require_pipeline=False,
    )
    draft, _ = get_or_create_draft(db, job_id)
    inspection = inspect_llm_review_response(raw_text)
    clean = inspection.get("clean_text") or ""
    parsed = inspection.get("parsed") or {}
    normalized_payload = normalize_llm_review_payload(parsed) if parsed else {}
    draft.llm_review_raw_text = clean or None
    draft.llm_review_json = _safe_json_dump(parsed) if parsed else None
    draft.llm_review_payload_json = _safe_json_dump(normalized_payload) if normalized_payload else None
    draft.llm_review_updated_at = utc_now_naive() if clean else None
    db.commit()
    db.refresh(draft)
    return draft
