from __future__ import annotations

from flask import render_template

from app.models import CandidateDocument
from app.services.application_drafts import (
    build_preflight_report,
    build_generated_resume_snapshot,
    get_candidate_profile,
    get_draft_text,
    llm_review_state,
    parse_action_state_json,
    resolve_resume_diff,
    sanitize_mailto_markdown,
)
from app.services.application_submit_gate import evaluate_pre_submit_gate
from app.services.draft_workbench_state import (
    build_action_center_payload,
    llm_normalized_from_workbench_payload,
)
from app.services.llm_review_contract import build_llm_review_preview
from app.services.llm_review_prompt import build_llm_review_prompt, vacancy_prompt_payload
from app.services.link_labels import public_markdown_link
from app.services.profile_evidence import (
    group_documents_by_type,
    load_profile_projects,
    load_profile_skills,
    profile_memory_payload,
)
from app.services.resume_builder import load_resume_builder_text
from app.services.resume_view_render import build_resume_view_state
from app.services.time_utils import format_dt_de_time


def _normalize_letter_signature_spacing(text: str) -> str:
    raw = str(text or "")
    if not raw.strip():
        return ""
    return raw.replace("Mit freundlichen Grüßen\n\n", "Mit freundlichen Grüßen\n")


def _profile_evidence_payload(db, profile) -> dict:
    if not profile:
        return {}
    skills = [
        {
            "skill_name": str(row.skill_name or "").strip(),
            "level": str(row.level or "").strip(),
        }
        for row in load_profile_skills(db, profile.id)
        if str(row.skill_name or "").strip()
    ]
    projects = []
    for row in load_profile_projects(db, profile.id):
        proof_url = str(row.evidence_link or "").strip()
        item = {
            "title": str(row.title or "").strip(),
            "stack": str(row.stack_text or "").strip(),
            "result": str(row.result_text or "").strip(),
            "proof": proof_url,
            "pdf_title_link": public_markdown_link(proof_url, fallback="Demo"),
        }
        projects.append({key: value for key, value in item.items() if value})
    return {
        "skills": skills,
        "projects": projects,
    }


def _document_inventory_payload(db, profile) -> dict:
    if not profile:
        return {}
    rows = (
        db.query(CandidateDocument)
        .filter(CandidateDocument.profile_id == profile.id)
        .order_by(CandidateDocument.created_at.desc(), CandidateDocument.id.desc())
        .all()
    )
    grouped = group_documents_by_type(rows)
    return {
        doc_type: [
            {
                "original_name": str(getattr(row, "original_name", "") or "").strip(),
                "mime_type": str(getattr(row, "mime_type", "") or "").strip(),
                "size_bytes": int(getattr(row, "size_bytes", 0) or 0),
                "public_link": str(getattr(row, "public_link", "") or "").strip(),
                "pdf_proof_link": public_markdown_link(getattr(row, "public_link", ""), fallback="Nachweis online"),
            }
            for row in items
        ]
        for doc_type, items in grouped.items()
        if items
    }


def _build_llm_review_payload(
    *,
    db,
    job,
    profile,
    draft,
    baseline_resume_text: str,
    profile_evidence: dict,
    document_inventory: dict,
    include_prompt: bool = True,
    include_preview: bool = True,
) -> dict:
    state = llm_review_state(draft, persist_payload=True, db=db)
    return {
        "prompt_text": (
            build_llm_review_prompt(
                vacancy_payload=vacancy_prompt_payload(job),
                baseline_resume_text=baseline_resume_text,
                profile_evidence=profile_evidence,
                document_inventory=document_inventory,
            )
            if include_prompt
            else ""
        ),
        "response_text": state["raw_text"],
        "parse_ok": bool(state["parse_ok"]),
        "updated_at": format_dt_de_time(getattr(draft, "llm_review_updated_at", None)) if draft else "",
        "validation_errors": list(state["validation_errors"] or []),
        "parsed": state["parsed"],
        "normalized": state["normalized_payload"],
        "preview": build_llm_review_preview(state["normalized_payload"]) if include_preview else {},
    }


def build_workbench_llm_payload(
    db,
    *,
    job,
    profile,
    draft,
    baseline_resume_text: str,
    profile_evidence: dict,
    document_inventory: dict,
    include_prompt: bool = True,
    include_preview: bool = True,
) -> dict:
    return _build_llm_review_payload(
        db=db,
        job=job,
        profile=profile,
        draft=draft,
        baseline_resume_text=baseline_resume_text,
        profile_evidence=profile_evidence,
        document_inventory=document_inventory,
        include_prompt=include_prompt,
        include_preview=include_preview,
    )


def build_workbench_draft_payload(
    db,
    *,
    job,
    pipeline_item,
    draft,
    translate,
    action_key_builder,
    include_llm_prompt: bool = True,
    include_llm_preview: bool = True,
) -> dict:
    _ = pipeline_item
    profile = get_candidate_profile(db)
    baseline_resume_text = load_resume_builder_text(db, profile)

    profile_evidence = _profile_evidence_payload(db, profile)
    document_inventory = _document_inventory_payload(db, profile)
    generated_snapshot = build_generated_resume_snapshot(
        draft,
        db=db,
        candidate_profile=profile,
    ) if draft else {}

    if not draft:
        payload = {
            "resume_text": "",
            "letter_text": "",
            "resume_diff": {},
            "resume_prev_text": "",
            "can_undo": {"resume": False, "letter": False},
            "action_state": {},
            "profile_memory": {},
            "action_center": {"sections": []},
            "preflight_report": {},
            "has_draft": False,
            "last_generated_at": "",
            "last_reviewed_at": "",
        }
    else:
        payload = {
            "resume_text": get_draft_text(draft, "resume"),
            "letter_text": _normalize_letter_signature_spacing(get_draft_text(draft, "letter")),
            "resume_diff": {},
            "resume_prev_text": sanitize_mailto_markdown(str(getattr(draft, "prev_resume_text", "") or "").strip()),
            "can_undo": {
                "resume": bool(str(getattr(draft, "prev_resume_text", "") or "").strip()),
                "letter": bool(str(getattr(draft, "prev_letter_text", "") or "").strip()),
            },
            "action_state": parse_action_state_json(draft.action_state_json),
            "profile_memory": {},
            "action_center": {"sections": []},
            "preflight_report": {},
            "has_draft": True,
            "last_generated_at": format_dt_de_time(draft.last_generated_at),
            "last_reviewed_at": format_dt_de_time(draft.last_reviewed_at),
        }

    payload["llm_review"] = build_workbench_llm_payload(
        db=db,
        job=job,
        profile=profile,
        draft=draft,
        baseline_resume_text=baseline_resume_text or "",
        profile_evidence=profile_evidence,
        document_inventory=document_inventory,
        include_prompt=include_llm_prompt,
        include_preview=include_llm_preview,
    )
    payload["profile_memory"] = profile_memory_payload(profile)
    payload["profile_documents"] = document_inventory
    payload["resume_baseline_text"] = baseline_resume_text or ""
    payload["resume_generated_text"] = str(generated_snapshot.get("resume_text") or "")
    payload["resume_generated_diff"] = (
        generated_snapshot.get("resume_diff")
        if isinstance(generated_snapshot.get("resume_diff"), dict)
        else {}
    )
    payload["resume_diff"] = resolve_resume_diff(
        draft,
        db=db,
        candidate_profile=profile,
        persist=True,
        generated_snapshot=generated_snapshot,
    )
    payload["preflight_report"] = (
        build_preflight_report(
            draft=draft,
            candidate_profile=profile,
            job=job,
        )
        if draft
        else {}
    )
    payload["submit_gate"] = evaluate_pre_submit_gate(
        db,
        job_id=job.id,
        is_manual_apply=False,
        override_reason="",
    )
    payload["pipeline_status"] = str(getattr(pipeline_item, "status", "") or "").strip().lower() if pipeline_item else ""
    effective_llm_payload = llm_normalized_from_workbench_payload(payload)
    payload["action_center"] = build_action_center_payload(
        payload,
        translate=translate,
        action_key_builder=action_key_builder,
        normalized_payload=effective_llm_payload,
    )
    return payload


def build_workbench_fragments(payload: dict, *, active_section: str, translate) -> dict:
    _ = active_section
    resume_text = str(payload.get("resume_text") or "")
    resume_diff = payload.get("resume_diff") if isinstance(payload, dict) else {}
    resume_prev_text = str(payload.get("resume_prev_text") or "")
    generated_resume_text = str(payload.get("resume_generated_text") or "")
    generated_resume_diff = payload.get("resume_generated_diff") if isinstance(payload, dict) else {}
    resume_view = build_resume_view_state(
        resume_text,
        previous_text=resume_prev_text,
        generated_text=generated_resume_text,
        resume_diff=resume_diff if isinstance(resume_diff, dict) else {},
        generated_resume_diff=generated_resume_diff if isinstance(generated_resume_diff, dict) else {},
    )
    payload["resume_view_builder_highlights"] = bool(resume_view.get("has_builder_highlights"))
    payload["resume_view_manual_highlights"] = bool(resume_view.get("has_manual_highlights"))
    llm_review = payload.get("llm_review") if isinstance(payload, dict) else {}
    updated_at = str((llm_review or {}).get("updated_at") or "").strip() if isinstance(llm_review, dict) else ""
    meta: list[str] = []
    if updated_at:
        meta.append(f"{translate('drafts.js.llm.meta.saved_at')}: {updated_at}")
    meta.append(
        translate("drafts.js.llm.meta.parsed")
        if (llm_review or {}).get("parse_ok")
        else translate("drafts.js.llm.meta.not_parsed")
    )
    errors = list((llm_review or {}).get("validation_errors") or []) if isinstance(llm_review, dict) else []
    if errors:
        meta.append(f"{translate('drafts.js.llm.meta.errors')}: {len(errors)}")
    return {
        "llm_review_meta_text": " | ".join(meta),
        "llm_review_preview_html": render_template("_draft_workbench_llm_preview.html", draft=payload),
        "action_center_html": render_template("_draft_workbench_action_center.html", draft=payload),
        "resume_view_html": render_template(
            "_draft_workbench_resume_view.html",
            draft=payload,
            resume_view_html=str(resume_view.get("html") or ""),
        ),
    }


def decorate_workbench_payload(payload: dict, *, active_section: str, translate) -> dict:
    payload["fragments"] = build_workbench_fragments(
        payload,
        active_section=active_section,
        translate=translate,
    )
    return payload


def client_workbench_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    llm_review = payload.get("llm_review") if isinstance(payload.get("llm_review"), dict) else {}
    return {
        "resume_text": str(payload.get("resume_text") or ""),
        "letter_text": str(payload.get("letter_text") or ""),
        "can_undo": dict(payload.get("can_undo") or {}),
        "has_draft": bool(payload.get("has_draft")),
        "llm_review": {
            "prompt_text": str(llm_review.get("prompt_text") or ""),
            "response_text": str(llm_review.get("response_text") or ""),
            "parse_ok": bool(llm_review.get("parse_ok")),
            "updated_at": str(llm_review.get("updated_at") or ""),
            "validation_errors": list(llm_review.get("validation_errors") or []),
        },
        "fragments": dict(payload.get("fragments") or {}),
    }
