from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _form_text(form: Mapping[str, Any], name: str) -> str:
    value = form.get(name, "")
    return value if isinstance(value, str) else str(value or "")


def _form_bool(form: Mapping[str, Any], name: str) -> bool:
    return _form_text(form, name).strip().lower() in {"1", "true", "yes", "on"}


def collect_draft_text_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {"text": _form_text(form, "text")}


def collect_draft_llm_review_form(form: Mapping[str, Any]) -> dict[str, str]:
    return {"response_text": _form_text(form, "response_text")}


def collect_draft_action_decision_form(form: Mapping[str, Any]) -> dict[str, str | bool]:
    return {
        "action_key": _form_text(form, "action_key"),
        "status": _form_text(form, "status"),
        "kind": _form_text(form, "kind"),
        "text": _form_text(form, "text"),
        "question_id": _form_text(form, "question_id"),
        "subject_key": _form_text(form, "subject_key"),
        "save_to_profile": _form_bool(form, "save_to_profile"),
    }
