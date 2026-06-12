from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Optional

from app.i18n import T
from app.models import ApplicationDraft
from app.services.llm_review_contract import (
    extract_json_object_from_text as extract_llm_json_object_from_text,
    normalize_llm_review_payload,
    parse_llm_review_json as parse_llm_review_contract_json,
    validate_llm_review_payload,
)


def _safe_json_load(raw: Optional[str], default):
    text = (raw or "").strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, JSONDecodeError):
        return default


def _humanize_llm_review_validation_error(error: str) -> str:
    clean = str(error or "").strip()
    if not clean:
        return T["drafts.llm.validation.invalid"]
    if clean == "payload is not an object":
        return T["drafts.llm.validation.root_object"]
    if clean == "schema_version mismatch":
        return T["drafts.llm.validation.schema_version"]
    if clean.endswith(" must be an object"):
        field = clean[: -len(" must be an object")].strip()
        return T["drafts.llm.validation.field_object"].format(field=field)
    if clean.endswith(" must be a list"):
        field = clean[: -len(" must be a list")].strip()
        return T["drafts.llm.validation.field_list"].format(field=field)
    return clean


def parse_llm_review_json(raw: Optional[str]) -> dict:
    return parse_llm_review_contract_json(raw)


def parse_llm_review_payload_json(raw: Optional[str]) -> dict:
    payload = _safe_json_load(raw, {})
    return payload if isinstance(payload, dict) else {}


def _normalized_payload_looks_stale(payload: dict, parsed: dict) -> bool:
    if not isinstance(parsed, dict) or not parsed:
        return False
    if not isinstance(payload, dict) or not payload:
        return True
    checks = (
        ("questions", "question_items"),
        ("blocked_claims", "blocked_claim_items"),
        ("documents_plan", "documents_items"),
        ("growth_plan", "growth_items"),
    )
    for raw_key, normalized_key in checks:
        raw_rows = parsed.get(raw_key)
        norm_rows = payload.get(normalized_key)
        if isinstance(raw_rows, list) and raw_rows and (not isinstance(norm_rows, list) or not norm_rows):
            return True
    return False


def resolve_llm_review_payload(draft: Optional[ApplicationDraft], *, persist: bool = False, db=None) -> dict:
    if not draft:
        return {}
    parsed = parse_llm_review_json(getattr(draft, "llm_review_json", None))
    payload = parse_llm_review_payload_json(getattr(draft, "llm_review_payload_json", None))
    if not _normalized_payload_looks_stale(payload, parsed):
        return payload
    rebuilt = normalize_llm_review_payload(parsed) if parsed else {}
    if persist and db is not None:
        draft.llm_review_payload_json = json.dumps(rebuilt, ensure_ascii=False) if rebuilt else None
        db.commit()
        db.refresh(draft)
    return rebuilt


def llm_review_state(draft: Optional[ApplicationDraft], *, persist_payload: bool = False, db=None) -> dict:
    if not draft:
        return {
            "raw_text": "",
            "clean_text": "",
            "parsed": {},
            "normalized_payload": {},
            "validation_errors": [],
            "parse_ok": False,
        }
    raw_text = str(getattr(draft, "llm_review_raw_text", None) or "")
    parsed = parse_llm_review_json(getattr(draft, "llm_review_json", None))
    normalized_payload = (
        resolve_llm_review_payload(draft, persist=persist_payload, db=db)
        if parsed
        else {}
    )
    validation_errors: list[str] = []
    if raw_text and not parsed:
        validation_errors = list(inspect_llm_review_response(raw_text).get("validation_errors") or [])
    return {
        "raw_text": raw_text,
        "clean_text": raw_text.strip(),
        "parsed": parsed,
        "normalized_payload": normalized_payload,
        "validation_errors": validation_errors,
        "parse_ok": bool(parsed),
    }


def inspect_llm_review_response(raw_text: Optional[str]) -> dict:
    clean = (raw_text or "").strip()
    if not clean:
        return {
            "clean_text": "",
            "parsed": {},
            "validation_errors": [],
        }
    candidate = extract_llm_json_object_from_text(clean)
    if not candidate:
        return {
            "clean_text": clean,
            "parsed": {},
            "validation_errors": [
                T["drafts.llm.validation.json_object_not_found"],
            ],
        }
    errors = [_humanize_llm_review_validation_error(item) for item in validate_llm_review_payload(candidate)]
    return {
        "clean_text": clean,
        "parsed": candidate if not errors else {},
        "validation_errors": errors,
    }


def parse_action_state_json(raw: Optional[str]) -> dict[str, dict]:
    payload = _safe_json_load(raw, {})
    if not isinstance(payload, dict):
        return {}
    out: dict[str, dict] = {}
    for raw_key, raw_value in payload.items():
        key = str(raw_key or "").strip()
        if not key or not isinstance(raw_value, dict):
            continue
        status = str(raw_value.get("status") or "").strip().lower()
        if not status:
            continue
        item: dict[str, str] = {"status": status}
        text = str(raw_value.get("text") or "").strip()
        kind = str(raw_value.get("kind") or "").strip().lower()
        question_id = str(raw_value.get("question_id") or "").strip()
        subject_key = str(raw_value.get("subject_key") or "").strip()
        updated_at = str(raw_value.get("updated_at") or "").strip()
        if text:
            item["text"] = text
        if kind:
            item["kind"] = kind
        if question_id:
            item["question_id"] = question_id
        if subject_key:
            item["subject_key"] = subject_key
        if updated_at:
            item["updated_at"] = updated_at
        out[key] = item
    return out
