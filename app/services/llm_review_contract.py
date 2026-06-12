from __future__ import annotations

import json
from json import JSONDecodeError
import re
from typing import Any

from app.services.profile_evidence import profile_memory_probe_keys

LLM_REVIEW_SCHEMA_VERSION = "llm_prompt_contract_v1"


def _safe_json_load(raw: Any, default):
    text = (raw or "").strip() if isinstance(raw, str) else raw
    if text in ("", None):
        return default
    try:
        return json.loads(text) if isinstance(text, str) else text
    except JSONDecodeError:
        return default


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            text = str(item or "")
            if text.strip():
                out.append(text)
        return out
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def extract_json_object_from_text(raw: str) -> dict:
    text = _clean(raw)
    if not text:
        return {}
    direct = _safe_json_load(text, {})
    if isinstance(direct, dict):
        return direct

    fenced = re.findall(r"```(?:json)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    for chunk in fenced:
        payload = _safe_json_load(chunk.strip(), {})
        if isinstance(payload, dict):
            return payload

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        payload = _safe_json_load(text[start : end + 1], {})
        if isinstance(payload, dict):
            return payload
    return {}


def _normalized_status(value: Any) -> str:
    clean = _clean(value).lower()
    aliases = {
        "**unanswered**": "unanswered",
        "__unanswered__": "unanswered",
        "yes": "confirmed",
        "no": "rejected",
        "have": "confirmed",
    }
    return aliases.get(clean, clean)


def _normalize_resume_timeline(rows: Any) -> list[dict]:
    out: list[dict] = []
    for row in _list(rows):
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "")
        subtitle = str(row.get("subtitle") or row.get("company") or "")
        date = str(row.get("date") or "")
        bullets = _string_list(row.get("bullets"))
        if not title.strip() and not subtitle.strip() and not date.strip() and not bullets:
            continue
        out.append(
            {
                "date": date,
                "title": title,
                "subtitle": subtitle,
                "bullets": bullets,
            }
        )
    return out


def _normalize_resume_output(payload: dict) -> dict:
    value = _dict(payload.get("resume_output"))
    return {
        "headline": str(value.get("headline") or ""),
        "personal_data": _string_list(value.get("personal_data")),
        "summary": _string_list(value.get("summary")),
        "skills": _string_list(value.get("skills")),
        "experience": _normalize_resume_timeline(value.get("experience")),
        "current_development": _normalize_resume_timeline(value.get("current_development")),
        "projects": _normalize_resume_timeline(value.get("projects")),
        "education": _normalize_resume_timeline(value.get("education")),
        "languages": _string_list(value.get("languages")),
        "soft_skills": _string_list(value.get("soft_skills")),
        "courses_certificates": _string_list(value.get("courses_certificates")),
        "links": _string_list(value.get("links")),
    }


def _normalize_letter_output(payload: dict) -> dict:
    value = _dict(payload.get("letter_output"))
    return {
        "opening": _string_list(value.get("opening")),
        "body_fit": _string_list(value.get("body_fit")),
        "body_gap": _string_list(value.get("body_gap")),
        "closing": _string_list(value.get("closing")),
    }


def _normalize_snippet(raw: dict, *, default_target: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    action = _clean(raw.get("action")).lower()
    target_slot = _clean(raw.get("target_slot") or default_target)
    text = _clean(raw.get("text"))
    target_entry_title = _clean(raw.get("target_entry_title"))
    match_text = _clean(raw.get("match_text"))
    if action not in {"insert", "replace", "append", "nothing"}:
        return None
    if action == "nothing" and not target_slot:
        return None
    if action in {"insert", "append"} and (not target_slot or not text):
        return None
    if action == "replace" and not target_slot:
        return None
    return {
        "action": action,
        "target_slot": target_slot,
        "text": text,
        "target_entry_title": target_entry_title,
        "match_text": match_text,
    }


def _normalize_question_options(row: dict) -> list[dict]:
    out: list[dict] = []
    default_resume_slot = _clean(row.get("target_slot"))
    default_letter_slot = _clean(row.get("target_slot_letter"))
    for option in _list(row.get("options")):
        if not isinstance(option, dict):
            continue
        value = _clean(option.get("value")).lower()
        label = _clean(option.get("label"))
        if not value or not label:
            continue
        resume_snippets = [
            snippet
            for snippet in (
                _normalize_snippet(item, default_target=default_resume_slot)
                for item in _list(option.get("resume_snippets"))
            )
            if snippet
        ]
        letter_snippets = [
            snippet
            for snippet in (
                _normalize_snippet(item, default_target=default_letter_slot)
                for item in _list(option.get("letter_snippets"))
            )
            if snippet
        ]
        out.append(
            {
                "value": value,
                "label": label,
                "resume_snippets": resume_snippets,
                "letter_snippets": letter_snippets,
            }
        )
    return out


def _normalize_questions(payload: dict) -> list[dict]:
    out: list[dict] = []
    for row in _list(payload.get("questions")):
        if not isinstance(row, dict):
            continue
        qid = _clean(row.get("id"))
        question = _clean(row.get("question"))
        if not qid or not question:
            continue
        options = _normalize_question_options(row)
        if not options:
            continue
        out.append(
            {
                "id": qid,
                "short_label": _clean(row.get("short_label") or row.get("subject_key") or qid),
                "subject_key": _clean(row.get("subject_key") or row.get("short_label") or qid).lower(),
                "question": question,
                "target_slot": _clean(row.get("target_slot")),
                "target_slot_letter": _clean(row.get("target_slot_letter")),
                "save_to_profile": bool(row.get("save_to_profile")),
                "options": options,
            }
        )
    return out


def _normalize_blocked_claims(payload: dict) -> list[dict]:
    out: list[dict] = []
    for row in _list(payload.get("blocked_claims")):
        if not isinstance(row, dict):
            continue
        short_label = _clean(row.get("short_label") or row.get("subject_key"))
        if not short_label:
            continue
        out.append(
            {
                "subject_key": _clean(row.get("subject_key") or short_label).lower(),
                "short_label": short_label,
                "reason": _clean(row.get("reason")),
            }
        )
    return out


def _normalize_documents_plan(payload: dict) -> list[dict]:
    out: list[dict] = []
    for row in _list(payload.get("documents_plan")):
        if not isinstance(row, dict):
            continue
        short_label = _clean(row.get("short_label") or row.get("subject_key"))
        if not short_label:
            continue
        out.append(
            {
                "subject_key": _clean(row.get("subject_key") or short_label).lower(),
                "short_label": short_label,
                "required": bool(row.get("required")),
            }
        )
    return out


def _normalize_growth_plan(payload: dict) -> list[dict]:
    out: list[dict] = []
    for row in _list(payload.get("growth_plan")):
        if not isinstance(row, dict):
            continue
        short_label = _clean(row.get("short_label") or row.get("subject_key"))
        item_type = _clean(row.get("type")).lower()
        if not short_label or item_type not in {"technology", "proof_project", "certificate"}:
            continue
        out.append(
            {
                "type": item_type,
                "subject_key": _clean(row.get("subject_key") or short_label).lower(),
                "short_label": short_label,
                "detail": _clean(row.get("detail")),
            }
        )
    return out


def validate_llm_review_payload(payload: dict) -> list[str]:
    if not isinstance(payload, dict):
        return ["payload is not an object"]
    errors: list[str] = []
    if _clean(payload.get("schema_version")) != LLM_REVIEW_SCHEMA_VERSION:
        errors.append("schema_version mismatch")
    if not isinstance(payload.get("resume_output"), dict):
        errors.append("resume_output must be an object")
    if not isinstance(payload.get("letter_output"), dict):
        errors.append("letter_output must be an object")
    if not isinstance(payload.get("questions"), list):
        errors.append("questions must be a list")
    if not isinstance(payload.get("blocked_claims"), list):
        errors.append("blocked_claims must be a list")
    if not isinstance(payload.get("growth_plan"), list):
        errors.append("growth_plan must be a list")
    if not isinstance(payload.get("documents_plan"), list):
        errors.append("documents_plan must be a list")
    return errors


def parse_llm_review_json(raw: str | None) -> dict:
    payload = _safe_json_load(raw, {})
    if not isinstance(payload, dict):
        return {}
    if validate_llm_review_payload(payload):
        return {}
    return payload


def _find_option(question: dict, status: str) -> dict:
    clean = _normalized_status(status)
    for row in question.get("options") or []:
        if _normalized_status(row.get("value")) == clean:
            return row
    return {}


def _fold_text(value: Any) -> str:
    raw = _clean(value).lower()
    if not raw:
        return ""
    ascii_text = raw.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9#+.]+", " ", ascii_text).strip()


def _text_matches_hint(text: Any, hint: Any) -> bool:
    folded_text = _fold_text(text)
    folded_hint = _fold_text(hint)
    if not folded_text or not folded_hint:
        return False
    if folded_text == folded_hint:
        return True
    if f" {folded_hint} " in f" {folded_text} ":
        return True
    hint_tokens = [token for token in folded_hint.split() if token]
    text_tokens = set(folded_text.split())
    if not hint_tokens or not text_tokens:
        return False
    if len(hint_tokens) == 1:
        return hint_tokens[0] in text_tokens
    return all(token in text_tokens for token in hint_tokens if len(token) > 2)


def _dedupe_items(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        clean = _clean(raw)
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def _replace_in_list(items: list[str], *, match_text: str, new_text: str) -> list[str]:
    out: list[str] = []
    replaced = False
    match_key = _clean(match_text)
    for raw in items:
        clean = _clean(raw)
        if not clean:
            continue
        if match_key and not replaced and _text_matches_hint(clean, match_key):
            if new_text:
                out.append(new_text)
            replaced = True
            continue
        out.append(clean)
    if not replaced and new_text:
        out.append(new_text)
    return _dedupe_items(out)


def _apply_list_snippet(items: list[str], snippet: dict) -> list[str]:
    action = snippet.get("action")
    text = _clean(snippet.get("text"))
    if action == "nothing":
        return list(items)
    if action == "replace":
        return _replace_in_list(items, match_text=snippet.get("match_text") or "", new_text=text)
    if not text:
        return list(items)
    if action == "insert":
        return _dedupe_items([text] + list(items))
    if action == "append":
        return _dedupe_items(list(items) + [text])
    return list(items)


def _timeline_row_matches(row: dict, anchor: str) -> bool:
    clean_anchor = _clean(anchor).lower()
    if not clean_anchor:
        return False
    hay = " ".join(
        [
            _clean(row.get("title")),
            _clean(row.get("subtitle")),
            _clean(row.get("date")),
        ]
    ).lower()
    return clean_anchor in hay


def _apply_timeline_snippet(rows: list[dict], snippet: dict) -> list[dict]:
    text = _clean(snippet.get("text"))
    action = snippet.get("action")
    if action == "nothing":
        return list(rows)
    anchor = _clean(snippet.get("target_entry_title"))
    match_text = _clean(snippet.get("match_text"))
    out = [dict(row) for row in rows]
    idx = 0
    if anchor:
        for pos, row in enumerate(out):
            if _timeline_row_matches(row, anchor):
                idx = pos
                break
    if not out:
        if not text:
            return list(rows)
        out.append({"date": "", "title": "", "subtitle": "", "bullets": [text]})
        return out
    bullets = _string_list(out[idx].get("bullets"))
    if action == "replace":
        bullets = _replace_in_list(bullets, match_text=match_text, new_text=text)
    elif action == "insert":
        if not text:
            return out
        bullets = [text] + bullets
    elif action == "append":
        if not text:
            return out
        bullets = bullets + [text]
    out[idx]["bullets"] = _dedupe_items(bullets)
    return out


def _contextualized_snippet(snippet: dict, *, subject_key: str = "") -> dict:
    out = dict(snippet or {})
    if not _clean(out.get("match_text")) and _clean(subject_key):
        out["match_text"] = _clean(subject_key)
    return out


def _apply_resume_snippet(output: dict, snippet: dict, *, subject_key: str = "") -> None:
    snippet = _contextualized_snippet(snippet, subject_key=subject_key)
    target = _clean(snippet.get("target_slot"))
    if target == "resume.headline":
        if snippet.get("action") in {"replace", "insert", "append"} and _clean(snippet.get("text")):
            output["headline"] = _clean(snippet.get("text"))
        return
    list_slots = {
        "resume.personal_data": "personal_data",
        "resume.summary": "summary",
        "resume.skills": "skills",
        "resume.languages": "languages",
        "resume.soft_skills": "soft_skills",
        "resume.courses_certificates": "courses_certificates",
        "resume.links": "links",
    }
    timeline_slots = {
        "resume.experience": "experience",
        "resume.current_development": "current_development",
        "resume.projects": "projects",
        "resume.education": "education",
    }
    if target in list_slots:
        key = list_slots[target]
        output[key] = _apply_list_snippet(list(output.get(key) or []), snippet)
    elif target in timeline_slots:
        key = timeline_slots[target]
        output[key] = _apply_timeline_snippet(list(output.get(key) or []), snippet)


def _apply_letter_snippet(output: dict, snippet: dict, *, subject_key: str = "") -> None:
    snippet = _contextualized_snippet(snippet, subject_key=subject_key)
    target = _clean(snippet.get("target_slot"))
    mapping = {
        "letter.opening": "opening",
        "letter.body_fit": "body_fit",
        "letter.body_gap": "body_gap",
        "letter.closing": "closing",
    }
    key = mapping.get(target)
    if not key:
        return
    output[key] = _apply_list_snippet(list(output.get(key) or []), snippet)


def _option_targets_slot(snippets: list[dict], target_slot: str) -> bool:
    clean_target = _clean(target_slot)
    if not clean_target:
        return False
    for snippet in snippets:
        if _clean((snippet or {}).get("target_slot")) == clean_target and _clean((snippet or {}).get("action")) != "nothing":
            return True
    return False


def _status_is_negative(status: str) -> bool:
    return _normalized_status(status) in {"none", "no", "rejected"}


def _apply_negative_answer_cleanup(out: dict, question: dict, *, status: str, option: dict) -> None:
    if not _status_is_negative(status):
        return
    subject_key = _clean(question.get("subject_key") or question.get("short_label") or question.get("question"))
    if not subject_key:
        return
    resume_target = _clean(question.get("target_slot"))
    letter_target = _clean(question.get("target_slot_letter"))
    resume_snippets = [row for row in (option.get("resume_snippets") or []) if isinstance(row, dict)]
    letter_snippets = [row for row in (option.get("letter_snippets") or []) if isinstance(row, dict)]
    if resume_target and not _option_targets_slot(resume_snippets, resume_target):
        _apply_resume_snippet(
            out["resume_output"],
            {"action": "replace", "target_slot": resume_target, "text": ""},
            subject_key=subject_key,
        )
    if letter_target and not _option_targets_slot(letter_snippets, letter_target):
        _apply_letter_snippet(
            out["letter_output"],
            {"action": "replace", "target_slot": letter_target, "text": ""},
            subject_key=subject_key,
        )


def _should_clear_blocked_claim(status: str, option: dict) -> bool:
    clean = _normalized_status(status)
    if clean in {"", "unanswered"} or _status_is_negative(clean):
        return False
    snippets = [
        row
        for row in list(option.get("resume_snippets") or []) + list(option.get("letter_snippets") or [])
        if isinstance(row, dict)
    ]
    if not snippets:
        return True
    return any(_clean(row.get("action")) != "nothing" for row in snippets)


def normalize_llm_review_payload(payload: dict) -> dict:
    if validate_llm_review_payload(payload):
        return {}
    return {
        "resume_output": _normalize_resume_output(payload),
        "letter_output": _normalize_letter_output(payload),
        "question_items": _normalize_questions(payload),
        "blocked_claim_items": _normalize_blocked_claims(payload),
        "documents_items": _normalize_documents_plan(payload),
        "growth_items": _normalize_growth_plan(payload),
    }


def resume_output_payload(normalized: dict) -> dict:
    value = normalized.get("resume_output") if isinstance(normalized, dict) else {}
    return value if isinstance(value, dict) else {}


def letter_output_payload(normalized: dict) -> dict:
    value = normalized.get("letter_output") if isinstance(normalized, dict) else {}
    return value if isinstance(value, dict) else {}


def question_items(normalized: dict) -> list[dict]:
    return [row for row in (normalized.get("question_items") or []) if isinstance(row, dict)]


def blocked_claim_items(normalized: dict) -> list[dict]:
    return [row for row in (normalized.get("blocked_claim_items") or []) if isinstance(row, dict)]


def documents_items(normalized: dict) -> list[dict]:
    return [row for row in (normalized.get("documents_items") or []) if isinstance(row, dict)]


def growth_items(normalized: dict) -> list[dict]:
    return [row for row in (normalized.get("growth_items") or []) if isinstance(row, dict)]


def build_llm_review_preview(normalized: dict) -> dict:
    if not isinstance(normalized, dict) or not normalized:
        return {}
    resume_output = resume_output_payload(normalized)

    def _dedupe_keep_order(values: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in values:
            clean = str(raw or "").strip()
            if not clean:
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(clean)
        return out

    return {
        "headline": str(resume_output.get("headline") or "").strip(),
        "blocked_claims": _dedupe_keep_order(
            [str((row or {}).get("short_label") or (row or {}).get("subject_key") or "").strip() for row in blocked_claim_items(normalized)]
        ),
        "questions": _dedupe_keep_order(
            [str((row or {}).get("question") or "").strip() for row in question_items(normalized) if str((row or {}).get("question") or "").strip()]
        ),
        "growth_plan": _dedupe_keep_order(
            [str((row or {}).get("short_label") or "").strip() for row in growth_items(normalized)]
        ),
        "documents_plan": _dedupe_keep_order(
            [str((row or {}).get("short_label") or "").strip() for row in documents_items(normalized)]
        ),
    }


def apply_profile_memory_to_llm_payload(
    normalized: dict,
    *,
    profile_memory: dict | None = None,
) -> dict:
    if not isinstance(normalized, dict):
        return {}
    memory = profile_memory if isinstance(profile_memory, dict) else {}
    answers = memory.get("answers") if isinstance(memory.get("answers"), dict) else {}
    technologies = memory.get("technologies") if isinstance(memory.get("technologies"), dict) else {}
    documents = memory.get("documents") if isinstance(memory.get("documents"), dict) else {}

    out = json.loads(json.dumps(normalized, ensure_ascii=False))
    question_items: list[dict] = []

    def _find_answer(question: dict) -> dict:
        qid = _clean(question.get("id"))
        subject = _clean(question.get("subject_key") or question.get("short_label") or question.get("question"))
        probe_kind = "term" if "resume." in _clean(question.get("target_slot")) or "letter." in _clean(question.get("target_slot_letter")) else "confirm"
        for key in profile_memory_probe_keys(probe_kind, subject, question_id=qid):
            row = answers.get(key)
            if isinstance(row, dict) and _clean(row.get("status")):
                return row
        for key in profile_memory_probe_keys("tech", subject, question_id=qid):
            row = technologies.get(key)
            if isinstance(row, dict) and _clean(row.get("status")):
                return row
        for key in profile_memory_probe_keys("doc", subject, question_id=qid):
            row = documents.get(key)
            if isinstance(row, dict) and _clean(row.get("status")):
                return row
        return {}

    for question in list(out.get("question_items") or []):
        if not isinstance(question, dict):
            continue
        answer = _find_answer(question)
        if not answer:
            question_items.append(question)
            continue
        status = _normalized_status(answer.get("status"))
        option = _find_option(question, status)
        if not option:
            question_items.append(question)
            continue
        subject_key = _clean(question.get("subject_key") or question.get("short_label") or question.get("question"))
        for snippet in option.get("resume_snippets") or []:
            _apply_resume_snippet(out["resume_output"], snippet, subject_key=subject_key)
        for snippet in option.get("letter_snippets") or []:
            _apply_letter_snippet(out["letter_output"], snippet, subject_key=subject_key)
        _apply_negative_answer_cleanup(out, question, status=status, option=option)
        blocked_subject_key = _clean(question.get("subject_key"))
        if _should_clear_blocked_claim(status, option) and blocked_subject_key:
            out["blocked_claim_items"] = [
                row for row in list(out.get("blocked_claim_items") or [])
                if _clean((row or {}).get("subject_key")) != blocked_subject_key
            ]
    out["question_items"] = question_items
    return out
