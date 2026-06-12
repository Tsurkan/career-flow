from __future__ import annotations

import re
from typing import Optional

from app.i18n import T
from app.models import ApplicationDraft, ApplicationPipeline, CandidateProfile, Job
from app.services.application_drafts_core import (
    draft_has_current_generated_resume,
    get_candidate_profile,
    norm_text,
    safe_json_dump,
    safe_json_load,
    section_text,
)
from app.services.application_drafts_generation import (
    contains_target_role_line,
    draft_generation_context,
    generate_resume_from_llm_review,
    job_context_text,
    profile_scalar,
)
from app.services.llm_review_contract import blocked_claim_items, documents_items
from app.services.document_requirements import required_doc_types_for_job
from app.services.resume_diff import build_resume_diff
from app.services.resume_export import (
    build_ats_preflight_report,
    build_resume_export_model,
    build_resume_export_model_from_output,
    extract_resume_text_role_line,
    strip_resume_export_header_duplicates,
    validate_resume_export_model_contract,
)

PREFLIGHT_REPORT_VERSION = "preflight_report_v1"
PREFLIGHT_RESUME_MAX_CHARS = 7000
PREFLIGHT_LETTER_MAX_CHARS = 2200

_ATS_PREFLIGHT_EMPTY_REPORT = {
    "ats_ready": False,
    "ats_blocks": [],
    "ats_warnings": [],
    "ats_estimated_lines": 0,
    "ats_estimated_pages": 0,
    "ats_overflow": False,
    "ats_has_role": False,
    "ats_contact_items_count": 0,
    "ats_primary_sections_missing": [],
    "ats_long_bullet_count": 0,
    "ats_long_paragraph_count": 0,
    "ats_duplicate_line_count": 0,
}

PREFLIGHT_REPORT_KEYS = (
    "contract_version",
    "contacts_ok",
    "has_links",
    "resume_chars",
    "letter_chars",
    "resume_empty",
    "letter_empty",
    "resume_too_long",
    "letter_too_long",
    "thresholds",
    "llm_review_present",
    "vacancy_signals",
    "llm_hints",
    *_ATS_PREFLIGHT_EMPTY_REPORT.keys(),
)


def _warning_message(code: str) -> str:
    return T[f"drafts.review_warning.{code}"]


def _resume_export_role_hint(
    draft: ApplicationDraft,
    *,
    candidate_profile: Optional[CandidateProfile],
) -> str:
    current_resume_text = section_text(draft, "resume")
    role_line = extract_resume_text_role_line(current_resume_text).strip()
    if role_line:
        return role_line
    effective_payload = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
    ).get("norm_for_generation") or {}
    return str(((effective_payload.get("resume_output") or {}).get("headline")) or "").strip()


def _resume_export_model_for_draft(
    draft: ApplicationDraft,
    *,
    candidate_profile: Optional[CandidateProfile],
) -> dict:
    resume_text = section_text(draft, "resume")
    if not resume_text:
        return {}
    person_name = profile_scalar(candidate_profile, "full_name") or "Candidate"
    role_hint = _resume_export_role_hint(
        draft,
        candidate_profile=candidate_profile,
    )
    cleaned_text = strip_resume_export_header_duplicates(
        resume_text,
        title=person_name,
        subtitle=role_hint,
    )
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
    )
    normalized_payload = context.get("normalized_payload") or {}
    norm_for_generation = context.get("norm_for_generation") or {}
    try:
        generated_text = generate_resume_from_llm_review(
            normalized_payload=normalized_payload,
            candidate_profile=candidate_profile,
            action_state=context.get("action_state") or {},
        ) if normalized_payload else ""
    except Exception:
        generated_text = ""
    if generated_text and norm_text(generated_text) == norm_text(resume_text):
        structured_output = norm_for_generation.get("resume_output") if isinstance(norm_for_generation, dict) else {}
        if isinstance(structured_output, dict) and structured_output:
            return build_resume_export_model_from_output(
                output=structured_output,
                profile=candidate_profile,
                role_hint=role_hint,
            )
    return build_resume_export_model(
        text=cleaned_text,
        profile=candidate_profile,
        role_hint=role_hint,
    )


def refresh_resume_export_model(
    draft: ApplicationDraft,
    *,
    candidate_profile: Optional[CandidateProfile],
) -> None:
    model = _resume_export_model_for_draft(
        draft,
        candidate_profile=candidate_profile,
    )
    draft.resume_export_model_json = safe_json_dump(model) if model else None


def parse_preflight_report_json(raw: Optional[str]) -> dict:
    payload = safe_json_load(raw, {})
    if not isinstance(payload, dict):
        return {}
    if not payload:
        return {}
    payload.setdefault("contract_version", PREFLIGHT_REPORT_VERSION)
    payload.setdefault(
        "thresholds",
        {
            "resume_max_chars": PREFLIGHT_RESUME_MAX_CHARS,
            "letter_max_chars": PREFLIGHT_LETTER_MAX_CHARS,
        },
    )
    payload.setdefault("vacancy_signals", {})
    payload.setdefault("llm_hints", {})
    for key, value in _ATS_PREFLIGHT_EMPTY_REPORT.items():
        payload.setdefault(key, list(value) if isinstance(value, list) else value)
    return payload


def parse_resume_diff_json(raw: Optional[str]) -> dict:
    payload = safe_json_load(raw, {})
    if not isinstance(payload, dict):
        return {}
    return payload


def parse_resume_export_model_json(raw: Optional[str]) -> dict:
    payload = safe_json_load(raw, {})
    if not isinstance(payload, dict):
        return {}
    return payload


def draft_resume_export_bundle(
    draft: Optional[ApplicationDraft],
    *,
    candidate_profile: Optional[CandidateProfile],
) -> dict:
    if not draft:
        return {"role_line": "", "cleaned_text": "", "model": {}}
    resume_text = section_text(draft, "resume")
    if not resume_text:
        return {"role_line": "", "cleaned_text": "", "model": {}}
    person_name = profile_scalar(candidate_profile, "full_name") or "Candidate"
    role_line = _resume_export_role_hint(
        draft,
        candidate_profile=candidate_profile,
    )
    cleaned_text = strip_resume_export_header_duplicates(
        resume_text,
        title=person_name,
        subtitle=role_line,
    )
    model = parse_resume_export_model_json(getattr(draft, "resume_export_model_json", None))
    contract = validate_resume_export_model_contract(model) if model else {"ok": False}
    if not model or not contract.get("ok"):
        model = build_resume_export_model(
            text=cleaned_text,
            profile=candidate_profile,
            role_hint=role_line,
        )
    return {
        "role_line": role_line,
        "cleaned_text": cleaned_text,
        "model": model if isinstance(model, dict) else {},
    }


def build_review_warnings(
    job: Job,
    pipeline_item: Optional[ApplicationPipeline],
    draft: ApplicationDraft,
    candidate_profile: Optional[CandidateProfile] = None,
    profile_snapshot: Optional[dict] = None,
    *,
    requirements_override: Optional[dict] = None,
    profile_text_override: str = "",
    alias_to_canon_extra: Optional[dict[str, str]] = None,
) -> list[dict]:
    _ = (pipeline_item, requirements_override, profile_text_override, alias_to_canon_extra)
    warnings: list[dict] = []
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
    )
    normalized_payload = context.get("normalized_payload") or {}
    norm = context.get("norm_for_generation") or {}
    resume_text = section_text(draft, "resume")
    letter_text = section_text(draft, "letter")
    resume_any = bool(resume_text)
    letter_any = bool(letter_text)

    if not resume_any:
        warnings.append(
            {
                "code": "resume_empty",
                "message": _warning_message("resume_empty"),
            }
        )
    if not letter_any:
        warnings.append(
            {
                "code": "letter_empty",
                "message": _warning_message("letter_empty"),
            }
        )
    if not (job.url or "").strip():
        warnings.append(
            {
                "code": "job_url_missing",
                "message": _warning_message("job_url_missing"),
            }
        )
    if not job_context_text(job):
        warnings.append(
            {
                "code": "job_text_missing",
                "message": _warning_message("job_text_missing"),
            }
        )
    if resume_any and not contains_target_role_line(resume_text):
        warnings.append(
            {
                "code": "resume_target_role_missing",
                "message": _warning_message("resume_target_role_missing"),
            }
        )

    if not normalized_payload:
        warnings.append(
            {
                "code": "llm_review_missing",
                "message": _warning_message("llm_review_missing"),
            }
        )
    else:
        for item in [str(row.get("short_label") or row.get("subject_key") or "").strip() for row in blocked_claim_items(norm)][:4]:
            warnings.append(
                {
                    "code": "llm_cannot_claim_now",
                    "message": f"Do not claim without proof: {item}.",
                }
            )
        required_docs = [str(row.get("short_label") or "").strip() for row in documents_items(norm) if bool(row.get("required"))]
        if required_docs:
            warnings.append(
                {
                    "code": "llm_required_documents",
                    "message": f"Prepare required documents: {', '.join(required_docs[:4])}.",
                }
            )

    if not profile_scalar(candidate_profile, "full_name", profile_snapshot=profile_snapshot) or not profile_scalar(candidate_profile, "email", profile_snapshot=profile_snapshot):
        warnings.append(
            {
                "code": "profile_contact_incomplete",
                "message": _warning_message("profile_contact_incomplete"),
            }
        )
    return warnings


def build_preflight_report(
    *,
    draft: ApplicationDraft,
    candidate_profile: Optional[CandidateProfile],
    job: Optional[Job] = None,
    profile_snapshot: Optional[dict] = None,
    requirements_override: Optional[dict] = None,
    alias_to_canon_extra: Optional[dict[str, str]] = None,
) -> dict:
    _ = (requirements_override, alias_to_canon_extra)
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
    )
    normalized_payload = context.get("normalized_payload") or {}
    resume_text = section_text(draft, "resume")
    letter_text = section_text(draft, "letter")
    full_name = profile_scalar(candidate_profile, "full_name", profile_snapshot=profile_snapshot)
    email = profile_scalar(candidate_profile, "email", profile_snapshot=profile_snapshot)
    links = profile_scalar(candidate_profile, "links_text", profile_snapshot=profile_snapshot)
    links_count = len([p for p in re.split(r"[,\n; ]+", links) if p.strip()]) if links else 0
    export_model_payload = draft_resume_export_bundle(
        draft,
        candidate_profile=candidate_profile,
    ).get("model") or {}
    ats_preflight = (
        build_ats_preflight_report(export_model_payload)
        if isinstance(export_model_payload, dict) and export_model_payload
        else dict(_ATS_PREFLIGHT_EMPTY_REPORT)
    )
    resume_too_long = len(resume_text) > PREFLIGHT_RESUME_MAX_CHARS or bool(ats_preflight.get("ats_overflow"))
    minimum_docs, required_extended_docs, recommended_docs = (
        required_doc_types_for_job(job, normalized_payload={})
        if job
        else ([], [], [])
    )
    required_doc_hints = [
        str(row.get("short_label") or "").strip()
        for row in documents_items(normalized_payload)
        if bool(row.get("required")) and str(row.get("short_label") or "").strip()
    ]
    optional_doc_hints = [
        str(row.get("short_label") or "").strip()
        for row in documents_items(normalized_payload)
        if not bool(row.get("required")) and str(row.get("short_label") or "").strip()
    ]
    return {
        "contract_version": PREFLIGHT_REPORT_VERSION,
        "contacts_ok": bool(full_name and email),
        "has_links": links_count > 0,
        "resume_chars": len(resume_text),
        "letter_chars": len(letter_text),
        "resume_empty": not bool(resume_text),
        "letter_empty": not bool(letter_text),
        "resume_too_long": resume_too_long,
        "letter_too_long": len(letter_text) > PREFLIGHT_LETTER_MAX_CHARS,
        "thresholds": {
            "resume_max_chars": PREFLIGHT_RESUME_MAX_CHARS,
            "letter_max_chars": PREFLIGHT_LETTER_MAX_CHARS,
        },
        "llm_review_present": bool(normalized_payload),
        "vacancy_signals": {
            "requires_cover_letter": "cover_letter" in set(minimum_docs + required_extended_docs),
            "required_documents": sorted(set(minimum_docs + required_extended_docs)),
            "recommended_documents": sorted(set(recommended_docs)),
        },
        "llm_hints": {
            "required_documents": required_doc_hints,
            "optional_documents": optional_doc_hints,
        },
        **ats_preflight,
    }


def build_generated_resume_snapshot(
    draft: Optional[ApplicationDraft],
    *,
    db,
    candidate_profile: Optional[CandidateProfile],
) -> dict:
    if not draft or not draft_has_current_generated_resume(draft):
        return {
            "resume_text": "",
            "resume_diff": {},
            "normalized_payload": {},
            "norm_for_generation": {},
            "action_state": {},
        }
    context = draft_generation_context(
        draft,
        candidate_profile=candidate_profile,
        persist_payload=True,
        db=db,
    )
    normalized_payload = context.get("normalized_payload") or {}
    if not normalized_payload:
        return {
            "resume_text": "",
            "resume_diff": {},
            "normalized_payload": {},
            "norm_for_generation": {},
            "action_state": {},
        }
    try:
        resume_text = generate_resume_from_llm_review(
            normalized_payload=normalized_payload,
            candidate_profile=candidate_profile,
            action_state=context.get("action_state") or {},
        )
        resume_diff = build_resume_diff(
            db=db,
            profile=candidate_profile,
            normalized_payload=context.get("norm_for_generation") or {},
        )
    except Exception:
        return {
            "resume_text": "",
            "resume_diff": {},
            "normalized_payload": normalized_payload,
            "norm_for_generation": context.get("norm_for_generation") or {},
            "action_state": context.get("action_state") or {},
        }
    return {
        "resume_text": resume_text,
        "resume_diff": resume_diff,
        "normalized_payload": normalized_payload,
        "norm_for_generation": context.get("norm_for_generation") or {},
        "action_state": context.get("action_state") or {},
    }


def resolve_resume_diff(
    draft: Optional[ApplicationDraft],
    *,
    db=None,
    candidate_profile: Optional[CandidateProfile] = None,
    persist: bool = False,
    generated_snapshot: Optional[dict] = None,
) -> dict:
    if not draft:
        return {}
    existing = parse_resume_diff_json(getattr(draft, "resume_diff_json", None))
    if existing:
        return existing
    if db is None:
        return {}
    current_resume_text = section_text(draft, "resume")
    if not current_resume_text:
        return {}
    if not draft_has_current_generated_resume(draft):
        return {}
    profile = candidate_profile if candidate_profile is not None else get_candidate_profile(db)
    snapshot = generated_snapshot if isinstance(generated_snapshot, dict) else {}
    if not snapshot:
        snapshot = build_generated_resume_snapshot(
            draft,
            db=db,
            candidate_profile=profile,
        )
    normalized_payload = snapshot.get("normalized_payload") or {}
    if not normalized_payload:
        return {}
    generated_resume_text = str(snapshot.get("resume_text") or "")
    if norm_text(generated_resume_text) != norm_text(current_resume_text):
        return {}
    diff_payload = snapshot.get("resume_diff") or {}
    if persist and diff_payload:
        draft.resume_diff_json = safe_json_dump(diff_payload)
        db.commit()
        db.refresh(draft)
    return diff_payload
