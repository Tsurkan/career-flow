from __future__ import annotations

from typing import Callable

from app.services.document_requirements import resolve_document_requirement
from app.services.llm_review_contract import (
    apply_profile_memory_to_llm_payload,
    blocked_claim_items,
    growth_items,
    question_items,
)
from app.services.profile_evidence import known_profile_answer, normalize_doc_type


def llm_normalized_from_workbench_payload(payload: dict) -> dict:
    llm_review = payload.get("llm_review") if isinstance(payload, dict) else {}
    normalized = llm_review.get("normalized") if isinstance(llm_review, dict) else {}
    if not isinstance(normalized, dict) or not normalized:
        return {}
    return apply_profile_memory_to_llm_payload(
        normalized,
        profile_memory=payload.get("profile_memory") if isinstance(payload, dict) else {},
    )

def build_document_package_payload(payload: dict, *, normalized_payload: dict | None = None) -> dict:
    effective_norm = normalized_payload if isinstance(normalized_payload, dict) else llm_normalized_from_workbench_payload(payload)
    profile_documents = payload.get("profile_documents") if isinstance(payload, dict) else {}
    if not isinstance(profile_documents, dict):
        profile_documents = {}
    available_doc_types = {
        normalize_doc_type(doc_type)
        for doc_type, rows in profile_documents.items()
        if isinstance(rows, list) and rows
    }

    raw_required = [
        str((row or {}).get("short_label") or "").strip()
        for row in (effective_norm.get("documents_items") or [])
        if isinstance(row, dict) and bool(row.get("required"))
    ]
    raw_optional = [
        str((row or {}).get("short_label") or "").strip()
        for row in (effective_norm.get("documents_items") or [])
        if isinstance(row, dict) and not bool(row.get("required"))
    ]

    additional_items: dict[str, dict] = {}
    cover_letter_required = False
    for text in raw_required + raw_optional:
        doc_type, label = resolve_document_requirement(text)
        if not label:
            continue
        is_required = text in raw_required
        if doc_type == "cover_letter":
            cover_letter_required = cover_letter_required or is_required
            continue
        if doc_type == "cv":
            continue
        dedupe_key = doc_type if doc_type and doc_type != "other" else label.lower()
        if doc_type and doc_type != "other" and doc_type in available_doc_types:
            continue
        row = additional_items.get(dedupe_key)
        if not row:
            additional_items[dedupe_key] = {
                "text": label,
                "doc_type": doc_type,
                "required": bool(is_required),
            }
        elif is_required:
            row["required"] = True

    core_package = [
        {
            "text": "Lebenslauf",
            "status": "ready" if str(payload.get("resume_text") or "").strip() else "prepare",
        },
        {
            "text": "Anschreiben",
            "status": (
                "ready"
                if str(payload.get("letter_text") or "").strip()
                else "prepare"
                if cover_letter_required
                else "not_needed"
            ),
        },
    ]
    return {
        "core_package": core_package,
        "additional_required": [row["text"] for row in additional_items.values() if row.get("required")],
        "additional_optional": [row["text"] for row in additional_items.values() if not row.get("required")],
    }


def question_block_label(target_slot: str, *, translate: Callable[[str], str] | None = None) -> str:
    t = translate or (lambda key: key)
    mapping = {
        "resume.personal_data": "drafts.question_block.resume.personal_data",
        "resume.headline": "drafts.question_block.resume.headline",
        "resume.summary": "drafts.question_block.resume.summary",
        "resume.skills": "drafts.question_block.resume.skills",
        "resume.experience": "drafts.question_block.resume.experience",
        "resume.projects": "drafts.question_block.resume.projects",
        "resume.education": "drafts.question_block.resume.education",
        "resume.languages": "drafts.question_block.resume.languages",
        "resume.soft_skills": "drafts.question_block.resume.soft_skills",
        "resume.courses_certificates": "drafts.question_block.resume.courses_certificates",
        "resume.links": "drafts.question_block.resume.links",
        "letter.opening": "drafts.question_block.letter.opening",
        "letter.body_fit": "drafts.question_block.letter.body_fit",
        "letter.body_gap": "drafts.question_block.letter.body_gap",
        "letter.closing": "drafts.question_block.letter.closing",
    }
    key = mapping.get(str(target_slot or "").strip(), "drafts.question_block.generic")
    return t(key)


def action_requires_regeneration(*, kind: str, status: str, question_id: str) -> bool:
    clean_kind = str(kind or "").strip().lower()
    clean_status = str(status or "").strip().lower()
    clean_question_id = str(question_id or "").strip()
    if not clean_status or clean_status in {"builder", "later", "unknown"}:
        return False
    if clean_question_id:
        return True
    return clean_kind in {"confirm", "term"}


def preflight_action_texts(preflight_report: dict) -> list[str]:
    if not isinstance(preflight_report, dict):
        return []
    texts: list[str] = []
    seen: set[str] = set()
    for field in ("ats_blocks", "ats_warnings"):
        for raw in preflight_report.get(field) or []:
            clean = str(raw or "").strip()
            if not clean or clean in seen:
                continue
            seen.add(clean)
            texts.append(clean)
    return texts


def build_action_center_payload(
    payload: dict,
    *,
    translate: Callable[[str], str],
    action_key_builder: Callable[[str, str], str],
    normalized_payload: dict | None = None,
) -> dict:
    effective_norm = normalized_payload if isinstance(normalized_payload, dict) else llm_normalized_from_workbench_payload(payload)
    if not effective_norm:
        sections: list[dict] = []
    else:
        sections = []
    document_package = build_document_package_payload(payload, normalized_payload=effective_norm)

    def action_status(payload: dict, *, kind: str, text: str, question_id: str = "") -> str:
        state = payload.get("action_state") if isinstance(payload, dict) else {}
        if not isinstance(state, dict):
            state = {}
        probe_key = action_key_builder(kind, question_id or text)
        row = state.get(probe_key)
        if isinstance(row, dict):
            return str(row.get("status") or "").strip().lower()
        memory = payload.get("profile_memory") if isinstance(payload, dict) else {}
        mem_row = known_profile_answer(memory, kind=kind, text=text)
        if isinstance(mem_row, dict):
            return str(mem_row.get("status") or "").strip().lower()
        return ""

    def action_status_label(status: str) -> str:
        mapping = {
            "confirmed": translate("drafts.actions.state.confirmed"),
            "yes": translate("drafts.actions.state.yes"),
            "rejected": translate("drafts.actions.state.rejected"),
            "no": translate("drafts.actions.state.no"),
            "do_not_use": translate("drafts.actions.state.do_not_use"),
            "later": translate("drafts.actions.state.later"),
            "none": translate("drafts.actions.state.none"),
            "basic": translate("drafts.actions.state.basic"),
            "builder": translate("drafts.actions.state.builder"),
            "project": translate("drafts.actions.state.project"),
            "work": translate("drafts.actions.state.work"),
            "strong_claim": translate("drafts.actions.state.strong_claim"),
            "learning": translate("drafts.actions.state.learning"),
            "queued": translate("drafts.actions.state.queued"),
            "irrelevant": translate("drafts.actions.state.irrelevant"),
            "ready": translate("drafts.actions.state.ready"),
            "prepare": translate("drafts.actions.state.prepare"),
            "missing": translate("drafts.actions.state.missing"),
            "unknown": translate("drafts.actions.state.unknown"),
            "profile": translate("drafts.actions.state.profile"),
            "skip": translate("drafts.actions.state.skip"),
        }
        clean = str(status or "").strip().lower()
        return mapping.get(clean, str(status or "").strip())

    def build_action_item(
        payload: dict,
        *,
        kind: str,
        text: str,
        hint: str = "",
        recommended_status: str = "",
        options: list[dict] | None = None,
        question_id: str = "",
        save_to_profile: bool = False,
        subject_key: str = "",
    ) -> dict:
        clean_text = str(text or "").strip()
        status = action_status(payload, kind=kind, text=clean_text, question_id=question_id)
        action_key_text = str(question_id or clean_text)
        clean_options = list(options or [])
        if kind == "term" and save_to_profile:
            builder_label = translate("drafts.actions.btn.builder")
            if not any(str(option.get("status") or "").strip().lower() == "builder" for option in clean_options):
                clean_options.append({"status": "builder", "label": builder_label})
        return {
            "key": action_key_builder(kind, action_key_text),
            "kind": kind,
            "text": clean_text,
            "hint": str(hint or "").strip(),
            "recommended_status": str(recommended_status or "").strip().lower(),
            "recommended_status_label": action_status_label(recommended_status),
            "status": status,
            "status_label": action_status_label(status),
            "is_done": bool(str(status or "").strip().lower()),
            "options": clean_options,
            "question_id": str(question_id or "").strip(),
            "save_to_profile": bool(save_to_profile),
            "subject_key": str(subject_key or "").strip(),
        }

    seen: set[tuple[str, str]] = set()

    def add_items(section_key: str, title: str, rows: list[dict], *, empty_text: str) -> None:
        visible = [dict(row) for row in rows if row.get("text") and not row.get("is_done")]
        if visible or empty_text:
            sections.append(
                {
                    "key": section_key,
                    "title": title,
                    "items": visible,
                    "empty_text": empty_text,
                    "pending_count": len(visible),
                }
            )

    def build_info_item(text: str, *, hint: str = "") -> dict:
        clean_text = str(text or "").strip()
        return {
            "key": action_key_builder("info", clean_text),
            "kind": "info",
            "text": clean_text,
            "hint": str(hint or "").strip(),
            "recommended_status": "",
            "recommended_status_label": "",
            "status": "",
            "status_label": "",
            "is_done": False,
            "options": [],
            "question_id": "",
            "save_to_profile": False,
            "subject_key": "",
        }

    submit_gate = payload.get("submit_gate") if isinstance(payload, dict) else {}
    readiness_rows: list[dict] = []
    if isinstance(submit_gate, dict):
        pipeline_status = str(payload.get("pipeline_status") or "").strip().lower() if isinstance(payload, dict) else ""
        if pipeline_status != "apply_in_progress":
            readiness_rows.append(
                build_info_item(
                    translate("drafts.actions.submit.stage_pending"),
                    hint=translate("drafts.actions.submit.stage_pending_hint"),
                )
            )
        for text in list(submit_gate.get("blocks") or []):
            clean = str(text or "").strip()
            if not clean:
                continue
            if clean.startswith("Apply requires pipeline status"):
                continue
            readiness_rows.append(build_info_item(clean))
        for text in list(submit_gate.get("warnings") or []):
            clean = str(text or "").strip()
            if not clean:
                continue
            readiness_rows.append(build_info_item(clean))

    question_sections: dict[str, list[dict]] = {}
    ordered_question_items = sorted(
        question_items(effective_norm),
        key=lambda row: (
            question_block_label(row.get("target_slot") or "", translate=translate),
            str(row.get("short_label") or row.get("question") or ""),
        ),
    )
    for row in ordered_question_items:
        text = str(row.get("short_label") or row.get("question") or "").strip()
        if not text or ("question", str(row.get("id") or "")) in seen:
            continue
        seen.add(("question", str(row.get("id") or "")))
        target_slot = str(row.get("target_slot") or "").strip().lower()
        kind = "term" if target_slot in {"resume.skills", "resume.languages", "resume.courses_certificates"} else "confirm"
        options = [
            {"status": str(opt.get("value") or "").strip().lower(), "label": str(opt.get("label") or "").strip()}
            for opt in (row.get("options") or [])
            if str(opt.get("value") or "").strip() and str(opt.get("label") or "").strip()
        ]
        item = build_action_item(
            payload,
            kind=kind,
            text=text,
            hint=str(row.get("question") or "").strip(),
            options=options,
            question_id=str(row.get("id") or "").strip(),
            save_to_profile=bool(row.get("save_to_profile")),
            subject_key=str(row.get("subject_key") or "").strip().lower(),
        )
        block_title = question_block_label(row.get("target_slot") or "", translate=translate)
        question_sections.setdefault(block_title, []).append(item)

    for title, rows in question_sections.items():
        add_items(f"questions:{title}", title, rows, empty_text="")

    blocked_rows: list[dict] = []
    for row in blocked_claim_items(effective_norm):
        text = str(row.get("short_label") or row.get("subject_key") or "").strip()
        if not text or ("blocked", text) in seen:
            continue
        seen.add(("blocked", text))
        blocked_rows.append(
            build_action_item(
                payload,
                kind="term",
                text=text,
                hint=str(row.get("reason") or "").strip(),
                options=[
                    {"status": "confirmed", "label": translate("drafts.actions.btn.know")},
                    {"status": "basic", "label": translate("drafts.actions.btn.basic")},
                    {"status": "skip", "label": translate("drafts.actions.btn.skip_term")},
                ],
                save_to_profile=True,
                subject_key=str(row.get("subject_key") or "").strip().lower(),
            )
        )
    add_items("blocked", translate("drafts.actions.section.terms"), blocked_rows, empty_text="")

    doc_rows: list[dict] = []
    required_docs = list(document_package.get("additional_required") or [])
    optional_docs = list(document_package.get("additional_optional") or [])
    deduped_doc_texts: list[str] = []
    doc_seen: set[str] = set()
    for raw in required_docs + optional_docs:
        clean = str(raw or "").strip()
        if not clean:
            continue
        key = clean.lower()
        if key in doc_seen:
            continue
        doc_seen.add(key)
        deduped_doc_texts.append(clean)
    for text in deduped_doc_texts:
        if ("doc", text) in seen:
            continue
        seen.add(("doc", text))
        recommended = "prepare" if text in required_docs else ""
        doc_rows.append(
            build_action_item(
                payload,
                kind="doc",
                text=text,
                recommended_status=recommended,
                options=[
                    {"status": "ready", "label": translate("drafts.actions.btn.ready")},
                    {"status": "prepare", "label": translate("drafts.actions.btn.prepare")},
                    {"status": "missing", "label": translate("drafts.actions.btn.missing")},
                ],
                save_to_profile=True,
            )
        )
    add_items(
        "documents",
        translate("drafts.actions.section.documents"),
        doc_rows,
        empty_text="",
    )

    backlog_rows: list[dict] = []
    backlog_candidates = [
        row for row in growth_items(effective_norm) if isinstance(row, dict) and str(row.get("short_label") or "").strip()
    ]
    backlog_candidates = sorted(
        backlog_candidates,
        key=lambda row: (
            str(row.get("type") or ""),
            str(row.get("short_label") or ""),
        ),
    )
    backlog_seen: set[str] = set()
    for row in backlog_candidates:
        text = str(row.get("short_label") or "").strip()
        if not text:
            continue
        dedupe_key = str(row.get("subject_key") or "").strip().lower() or text.lower()
        if dedupe_key in backlog_seen:
            continue
        backlog_seen.add(dedupe_key)
        if ("backlog", text) in seen:
            continue
        seen.add(("backlog", text))
        backlog_rows.append(
            build_action_item(
                payload,
                kind="backlog",
                text=text,
                hint=str(row.get("detail") or "").strip(),
                options=[
                    {"status": "profile", "label": translate("drafts.actions.btn.profile")},
                    {"status": "skip", "label": translate("drafts.actions.btn.skip_term")},
                ],
                save_to_profile=True,
                subject_key=str(row.get("subject_key") or "").strip().lower(),
            )
        )
    add_items(
        "backlog",
        translate("drafts.actions.section.backlog"),
        backlog_rows,
        empty_text="",
    )
    preflight = payload.get("preflight_report") if isinstance(payload, dict) else {}
    if isinstance(preflight, dict):
        ats_rows = [build_info_item(text) for text in preflight_action_texts(preflight)]
        add_items(
            "ats-preflight",
            translate("drafts.actions.section.ats"),
            ats_rows,
            empty_text="",
        )
    add_items(
        "submit-readiness",
        translate("drafts.actions.section.submit_ready"),
        readiness_rows,
        empty_text=translate("drafts.actions.empty.submit_ready"),
    )
    return {"sections": sections}
