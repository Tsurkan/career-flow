from __future__ import annotations

import json
import re
from json import JSONDecodeError
from typing import Optional

from app.models import ApplicationDraft, CandidateProfile, Job
from app.services.application_drafts_core import (
    RESUME_BUILDER_REQUIRED_MSG,
    deep_copy_payload,
    norm_text,
)
from app.services.application_drafts_llm import (
    parse_action_state_json,
    resolve_llm_review_payload,
)
from app.services.llm_review_contract import (
    apply_profile_memory_to_llm_payload,
    letter_output_payload,
    resume_output_payload,
)
from app.services.llm_review_render import render_letter_output_text, render_resume_output_text
from app.services.profile_evidence import profile_memory_payload, profile_memory_probe_keys
from app.services.profile_snapshot import profile_snapshot_value
from app.services.resume_builder import builder_payload_to_resume_model, load_resume_builder_text


def job_context_text(job: Job) -> str:
    return (
        (job.vacancy_full_text or "").strip()
        or (job.description_text or "").strip()
        or ""
    )


def profile_scalar(profile: Optional[CandidateProfile], field: str, *, profile_snapshot: Optional[dict] = None) -> str:
    value_from_snapshot = profile_snapshot_value(profile_snapshot, field)
    if value_from_snapshot:
        return value_from_snapshot
    if not profile:
        return ""
    value = getattr(profile, field, None)
    return str(value).strip() if value is not None else ""


def contains_target_role_line(text: str) -> bool:
    low = (text or "").lower()
    return "zielposition:" in low or "target role:" in low or "zielrolle:" in low


def require_resume_builder_baseline_text(db, candidate_profile: Optional[CandidateProfile]) -> str:
    text = (load_resume_builder_text(db, candidate_profile) or "").strip()
    if not text:
        raise ValueError(RESUME_BUILDER_REQUIRED_MSG)
    return text


def string_terms(*groups) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group or []:
            clean = str(raw or "").strip()
            if not clean:
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(clean)
    return out


def _copy_profile_memory(memory: dict | None) -> dict:
    copied = deep_copy_payload(memory if isinstance(memory, dict) else {})
    if copied:
        return copied
    return {"answers": {}, "technologies": {}, "documents": {}, "backlog": {}}


def _overlay_action_state_on_profile_memory(memory: dict, action_state: dict[str, dict] | None) -> dict:
    merged = _copy_profile_memory(memory)
    for bucket in ("answers", "technologies", "documents", "backlog"):
        if not isinstance(merged.get(bucket), dict):
            merged[bucket] = {}
    for row in (action_state or {}).values():
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        text = str(row.get("text") or "").strip()
        status = str(row.get("status") or "").strip().lower()
        question_id = str(row.get("question_id") or "").strip()
        subject_key = str(row.get("subject_key") or "").strip()
        updated_at = str(row.get("updated_at") or "").strip()
        if not kind or not text or not status:
            continue
        answer_row = {
            "kind": kind,
            "text": text,
            "status": status,
            **({"question_id": question_id} if question_id else {}),
            **({"subject_key": subject_key} if subject_key else {}),
            **({"updated_at": updated_at} if updated_at else {}),
        }
        probe_values = [text]
        if subject_key and subject_key.strip() and subject_key.strip() != text:
            probe_values.append(subject_key)
        for probe_text in probe_values:
            for key in profile_memory_probe_keys(kind, probe_text, question_id=question_id):
                merged["answers"][key] = dict(answer_row)
        if kind == "doc":
            merged["documents"][f"doc:{re.sub(r'[^a-z0-9]+', '-', norm_text(text)).strip('-')[:120] or 'entry'}"] = {
                "name": text,
                "status": status,
                **({"updated_at": updated_at} if updated_at else {}),
            }
            if subject_key:
                merged["documents"][f"doc:{re.sub(r'[^a-z0-9]+', '-', norm_text(subject_key)).strip('-')[:120] or 'entry'}"] = {
                    "name": subject_key,
                    "status": status,
                    **({"updated_at": updated_at} if updated_at else {}),
                }
        elif kind == "term":
            tech_name = subject_key or text
            merged["technologies"][f"tech:{re.sub(r'[^a-z0-9]+', '-', norm_text(tech_name)).strip('-')[:120] or 'entry'}"] = {
                "name": tech_name,
                "status": status,
                **({"updated_at": updated_at} if updated_at else {}),
            }
        elif kind == "backlog":
            merged["backlog"][f"backlog:{re.sub(r'[^a-z0-9]+', '-', norm_text(text)).strip('-')[:120] or 'entry'}"] = {
                "name": text,
                "status": status,
                **({"updated_at": updated_at} if updated_at else {}),
            }
    return merged


def _resume_builder_model(profile: Optional[CandidateProfile]) -> dict:
    raw = str(getattr(profile, "resume_builder_payload_json", "") or "").strip() if profile else ""
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    try:
        return builder_payload_to_resume_model(payload, profile=profile)
    except Exception:
        return {}


def _resume_builder_language_lines(model: dict) -> list[str]:
    if not isinstance(model, dict):
        return []

    out: list[str] = []
    for block in model.get("sidebar_blocks") or []:
        if not isinstance(block, dict):
            continue
        if str(block.get("section") or "").strip() != "languages":
            continue
        for row in block.get("language_items") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            level = str(row.get("level") or "").strip()
            if not name:
                continue
            out.append(f"{name} ({level})" if level else name)
        break
    return out


def _resume_builder_personal_data_lines(model: dict, profile: Optional[CandidateProfile]) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()

    def add(label: str, value: str) -> None:
        clean_label = str(label or "").strip()
        clean_value = str(value or "").strip()
        if not clean_value:
            return
        low_label = clean_label.lower()
        if low_label in {"zielposition", "target role", "zielrolle"}:
            return
        if "://" in clean_value or "www." in clean_value or "linkedin.com/" in clean_value or "github.com/" in clean_value:
            return
        line = f"{clean_label}: {clean_value}" if clean_label else clean_value
        key = norm_text(line)
        if not key or key in seen:
            return
        seen.add(key)
        lines.append(line)

    if isinstance(model, dict):
        for block in model.get("sidebar_blocks") or []:
            if not isinstance(block, dict):
                continue
            if str(block.get("section") or "").strip() != "personal":
                continue
            for row in block.get("personal_items") or []:
                if not isinstance(row, dict):
                    continue
                add(str(row.get("label") or ""), str(row.get("value") or ""))
            break

    fallback_fields = (
        ("Name", "full_name"),
        ("Telefon", "phone"),
        ("E-Mail", "email"),
        ("Standort", "city"),
    )
    for label, field in fallback_fields:
        if any(norm_text(line).startswith(norm_text(label) + ":") for line in lines):
            continue
        add(label, profile_scalar(profile, field))
    return lines


def _resume_builder_link_lines(model: dict, profile: Optional[CandidateProfile]) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        clean = str(value or "").strip()
        if not clean:
            return
        if not ("://" in clean or "www." in clean or "linkedin.com/" in clean or "github.com/" in clean):
            return
        key = norm_text(clean)
        if not key or key in seen:
            return
        seen.add(key)
        links.append(clean)

    if isinstance(model, dict):
        for block in model.get("sidebar_blocks") or []:
            if not isinstance(block, dict):
                continue
            if str(block.get("section") or "").strip() != "personal":
                continue
            for row in block.get("personal_items") or []:
                if not isinstance(row, dict):
                    continue
                add(str(row.get("value") or ""))
            break
        for block in [*(model.get("sidebar_blocks") or []), *(model.get("main_blocks") or [])]:
            if not isinstance(block, dict):
                continue
            if str(block.get("section") or "").strip() != "links":
                continue
            for item in block.get("list_items") or []:
                add(str(item or ""))

    for raw in re.split(r"[,;\n]+", profile_scalar(profile, "links_text")):
        add(raw)
    return links


def _resume_builder_timeline_items(model: dict, *, section: str) -> list[dict]:
    if not isinstance(model, dict):
        return []
    out: list[dict] = []
    for group in ("main_blocks", "sidebar_blocks"):
        for block in model.get(group) or []:
            if not isinstance(block, dict):
                continue
            if str(block.get("section") or "").strip() != section:
                continue
            for row in block.get("timeline_items") or []:
                if not isinstance(row, dict):
                    continue
                item = {
                    "date": str(row.get("date") or "").strip(),
                    "title": str(row.get("title") or "").strip(),
                    "subtitle": str(row.get("subtitle") or "").strip(),
                    "bullets": [str(b or "").strip() for b in (row.get("bullets") or []) if str(b or "").strip()],
                }
                if item["date"] or item["title"] or item["subtitle"] or item["bullets"]:
                    out.append(item)
            return out
    return out


def _apply_resume_builder_canonical_baseline(payload: dict, profile: Optional[CandidateProfile]) -> dict:
    model = _resume_builder_model(profile)
    if not model:
        return payload
    resume_output = payload.get("resume_output")
    if not isinstance(resume_output, dict):
        return payload

    personal_data = _resume_builder_personal_data_lines(model, profile)
    if personal_data:
        resume_output["personal_data"] = personal_data

    link_lines = _resume_builder_link_lines(model, profile)
    resume_output["links"] = link_lines

    language_lines = _resume_builder_language_lines(model)
    if not language_lines:
        pass
    else:
        resume_output["languages"] = language_lines

    education_items = _resume_builder_timeline_items(model, section="education")
    if education_items:
        resume_output["education"] = education_items
    return payload


def generation_norm(
    normalized_payload: dict,
    *,
    candidate_profile: Optional[CandidateProfile],
    action_state: Optional[dict[str, dict]] = None,
) -> dict:
    profile_memory = _overlay_action_state_on_profile_memory(
        profile_memory_payload(candidate_profile),
        action_state or {},
    )
    payload = apply_profile_memory_to_llm_payload(
        normalized_payload if isinstance(normalized_payload, dict) else {},
        profile_memory=profile_memory,
    )
    return _apply_resume_builder_canonical_baseline(payload, candidate_profile)


def draft_generation_context(
    draft: Optional[ApplicationDraft],
    *,
    candidate_profile: Optional[CandidateProfile],
    persist_payload: bool = False,
    db=None,
) -> dict:
    if not draft:
        return {
            "normalized_payload": {},
            "action_state": {},
            "norm_for_generation": {},
        }
    normalized_payload = resolve_llm_review_payload(draft, persist=persist_payload, db=db)
    if not normalized_payload:
        return {
            "normalized_payload": {},
            "action_state": {},
            "norm_for_generation": {},
        }
    action_state = parse_action_state_json(getattr(draft, "action_state_json", None))
    norm_for_generation = generation_norm(
        normalized_payload,
        candidate_profile=candidate_profile,
        action_state=action_state,
    )
    return {
        "normalized_payload": normalized_payload,
        "action_state": action_state,
        "norm_for_generation": norm_for_generation,
    }


def resume_output(norm: dict) -> dict:
    return resume_output_payload(norm)


def letter_output(norm: dict) -> dict:
    return letter_output_payload(norm)


def generate_resume_from_llm_review(
    *,
    normalized_payload: dict,
    candidate_profile: Optional[CandidateProfile],
    action_state: Optional[dict[str, dict]] = None,
) -> str:
    norm = generation_norm(normalized_payload, candidate_profile=candidate_profile, action_state=action_state)
    output = resume_output(norm)
    if not output:
        raise ValueError(RESUME_BUILDER_REQUIRED_MSG)
    return render_resume_output_text(output)


def generate_letter_from_llm_review(
    *,
    normalized_payload: dict,
    candidate_profile: Optional[CandidateProfile],
    action_state: Optional[dict[str, dict]] = None,
) -> str:
    norm = generation_norm(normalized_payload, candidate_profile=candidate_profile, action_state=action_state)
    output = letter_output(norm)
    if not output:
        return ""
    return render_letter_output_text(
        output,
        signature_name=profile_scalar(candidate_profile, "full_name"),
    )
