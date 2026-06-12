from __future__ import annotations

import json
from json import JSONDecodeError
import re
from pathlib import Path

from app.config import settings
from app.models import (
    ApplicationDraft,
    ApplicationPipeline,
    CandidateDocument,
    Job,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
)
from app.services.application_drafts import (
    get_candidate_profile,
    parse_preflight_report_json,
    resolve_llm_review_payload,
)
from app.services.document_requirements import required_doc_types_for_job
from app.services.language_quality import evaluate_de_text_quality
from app.services.pdf_quality import analyze_pdf_path
from app.services.profile_evidence import group_documents_by_type, normalize_doc_type
from app.services.user_context import get_active_user_id
from app.services.user_jobs import is_job_assigned_to_active_user

_TRUTH_BLOCK_CODES = {
    "claim_evidence_low",
    "claim_evidence_missing_profile",
}

_FILES_DIR = settings.data_dir / "profile_docs"
_HARD_DOCUMENT_ERRORS = {"file_missing", "size_zero", "not_pdf"}
_GERMAN_HINTS = {
    "und",
    "mit",
    "fuer",
    "fur",
    "der",
    "die",
    "das",
    "nicht",
    "ich",
    "sie",
    "wir",
    "bei",
    "auf",
}


def _safe_json_load(raw: str | None):
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, JSONDecodeError):
        return None


def _review_warning_codes(draft: ApplicationDraft | None) -> set[str]:
    if not draft:
        return set()
    payload = _safe_json_load(draft.review_warnings_json)
    if not isinstance(payload, list):
        return set()
    out: set[str] = set()
    for row in payload:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip()
        if code:
            out.add(code)
    return out


def _generated_core_doc_types(draft: ApplicationDraft | None) -> set[str]:
    if not draft:
        return set()
    ready: set[str] = set()
    if (draft.resume_text or "").strip():
        ready.add("cv")
    if (draft.letter_text or "").strip():
        ready.add("cover_letter")
    return ready


def _file_path_for_doc(row: CandidateDocument) -> Path | None:
    stored_name = (row.stored_name or "").strip()
    if not stored_name:
        return None
    basename = Path(stored_name).name
    if basename != stored_name:
        return None
    return _FILES_DIR / basename


def _analyze_pdf(path: Path) -> dict:
    return analyze_pdf_path(path)


def _document_quality(row: CandidateDocument, *, doc_type: str) -> dict:
    result = {
        "ok": True,
        "exists": True,
        "size_ok": True,
        "pdf_ok": True,
        "parser_available": False,
        "pages": 0,
        "non_empty_pages": 0,
        "extract_chars": 0,
        "errors": [],
        "warnings": [],
    }
    path = _file_path_for_doc(row)
    if path is None:
        result["ok"] = False
        result["exists"] = False
        result["errors"].append("file_missing")
        return result
    if not path.exists():
        result["ok"] = False
        result["exists"] = False
        result["errors"].append("file_missing")
        return result

    size_bytes = int(row.size_bytes or 0)
    if size_bytes <= 0:
        result["ok"] = False
        result["size_ok"] = False
        result["errors"].append("size_zero")
        return result
    if size_bytes > 15 * 1024 * 1024:
        result["warnings"].append("size_large")

    if path.suffix.lower() != ".pdf":
        result["ok"] = False
        result["pdf_ok"] = False
        result["errors"].append("not_pdf")
        return result

    pdf = _analyze_pdf(path)
    result["parser_available"] = bool(pdf.get("parser_available"))
    result["pages"] = int(pdf.get("pages") or 0)
    result["non_empty_pages"] = int(pdf.get("non_empty_pages") or 0)
    result["extract_chars"] = int(pdf.get("extract_chars") or 0)
    if not bool(pdf.get("ok")):
        result["ok"] = False
        result["errors"].append(f"pdf_parse_failed:{pdf.get('parse_error')}")
        return result

    if doc_type in {"cv", "cover_letter"} and result["parser_available"]:
        if result["non_empty_pages"] <= 0 or result["extract_chars"] < 80:
            result["ok"] = False
            result["errors"].append("pdf_text_unreadable")
    elif result["parser_available"] and result["non_empty_pages"] <= 0:
        result["warnings"].append("pdf_no_extractable_text")
    return result


def _document_manifest_rows(docs_by_type: dict[str, list[CandidateDocument]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for doc_type in sorted(docs_by_type):
        for row in sorted(docs_by_type.get(doc_type) or [], key=lambda item: int(item.id or 0), reverse=True):
            stored_name = (row.stored_name or "").strip()
            if not stored_name or Path(stored_name).name != stored_name:
                continue
            rows.append(
                {
                    "kind": "profile_document",
                    "doc_type": doc_type,
                    "id": int(row.id),
                    "label": row.original_name or row.stored_name or doc_type,
                    "url": f"/profile/documents/{int(row.id)}/open",
                    "size_bytes": int(row.size_bytes or 0),
                }
            )
    return rows


def _document_has_hard_error(result: dict) -> bool:
    for error in result.get("errors") or []:
        clean = str(error or "").split(":", 1)[0].strip().lower()
        if clean in _HARD_DOCUMENT_ERRORS:
            return True
    return False


def _is_probably_german(text: str) -> bool:
    source = (text or "").strip().lower()
    if not source:
        return True
    tokens = re.findall(r"[a-zäöüß]{2,}", source)
    if not tokens:
        return True
    hits = sum(1 for token in tokens if token in _GERMAN_HINTS)
    ratio = hits / max(1, min(len(tokens), 40))
    return ratio >= 0.04 or any(ch in source for ch in "äöüß")


def _preflight_blocks_and_warnings(
    draft: ApplicationDraft | None,
    *,
    required_docs: list[str],
) -> tuple[list[str], list[str]]:
    blocks: list[str] = []
    warnings: list[str] = []
    if not draft:
        warnings.append("Draft not found. Apply continues without stored draft.")
        return blocks, warnings

    preflight = parse_preflight_report_json(draft.preflight_report_json)
    if not preflight:
        warnings.append("Preflight report is missing.")
        return blocks, warnings

    if bool(preflight.get("resume_empty")):
        blocks.append("Resume draft is empty.")
    if "cover_letter" in required_docs and bool(preflight.get("letter_empty")):
        blocks.append("Cover letter is required but draft is empty.")
    if bool(preflight.get("resume_too_long")):
        warnings.append("Resume is too long.")
    if bool(preflight.get("letter_too_long")):
        warnings.append("Cover letter is too long.")
    if not bool(preflight.get("contacts_ok", True)):
        blocks.append("Preflight: missing contact data.")
    if not bool(preflight.get("has_links", True)):
        warnings.append("Preflight: profile links are missing.")
    for text in list(preflight.get("ats_blocks") or []):
        clean = str(text or "").strip()
        if clean:
            blocks.append(clean)
    for text in list(preflight.get("ats_warnings") or []):
        clean = str(text or "").strip()
        if clean:
            warnings.append(clean)
    return blocks, warnings


def evaluate_pre_submit_gate(
    db,
    *,
    job_id: int,
    is_manual_apply: bool,
    override_reason: str = "",
) -> dict:
    reason = (override_reason or "").strip()
    user_id = get_active_user_id(db)
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=job_id):
        return {
            "ok": False,
            "blocks": ["Job not found."],
            "warnings": [],
            "required_docs": [],
            "recommended_docs": [],
            "minimum_docs": [],
            "extended_docs": [],
            "present_doc_types": [],
            "missing_required_docs": [],
            "missing_recommended_docs": [],
            "quality_report": {},
            "truth_blocked_codes": [],
        }
    pipeline_item = (
        db.query(ApplicationPipeline)
        .filter(ApplicationPipeline.job_id == job_id, ApplicationPipeline.user_id == user_id)
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )
    draft = (
        db.query(ApplicationDraft)
        .filter(ApplicationDraft.job_id == job_id, ApplicationDraft.user_id == user_id)
        .order_by(ApplicationDraft.id.desc())
        .first()
    )
    profile = get_candidate_profile(db)

    profile_docs = []
    if profile:
        profile_docs = db.query(CandidateDocument).filter(CandidateDocument.profile_id == profile.id).all()
    docs_by_type = group_documents_by_type(profile_docs)

    normalized_payload = resolve_llm_review_payload(draft)
    generated_core_docs = _generated_core_doc_types(draft)
    minimum_docs, required_extended_docs, recommended_docs = required_doc_types_for_job(
        job,
        normalized_payload=normalized_payload,
    )
    required_docs = sorted(set(minimum_docs + required_extended_docs))
    missing_required = [
        doc_type
        for doc_type in required_docs
        if doc_type not in generated_core_docs and not docs_by_type.get(normalize_doc_type(doc_type))
    ]
    missing_recommended = [
        doc_type
        for doc_type in recommended_docs
        if not docs_by_type.get(normalize_doc_type(doc_type))
    ]

    warnings: list[str] = []
    blocks: list[str] = []

    if not profile:
        blocks.append("Candidate profile is not filled.")
    elif not (profile.full_name or "").strip() or not (profile.email or "").strip():
        blocks.append("Profile requires full name and email.")

    if missing_required:
        blocks.append(f"Missing required documents: {', '.join(missing_required)}.")
    if missing_recommended:
        warnings.append(f"Recommended documents are missing: {', '.join(missing_recommended)}.")

    unreadable_required: list[str] = []
    quality_report: dict[str, list[dict]] = {}
    for doc_type in required_docs:
        if doc_type in generated_core_docs:
            quality_report[doc_type] = [
                {
                    "ok": True,
                    "generated": True,
                    "exists": True,
                    "size_ok": True,
                    "pdf_ok": True,
                    "parser_available": False,
                    "pages": 0,
                    "non_empty_pages": 0,
                    "extract_chars": 0,
                    "errors": [],
                    "warnings": [],
                }
            ]
            continue
        rows = docs_by_type.get(normalize_doc_type(doc_type), [])
        if not rows:
            continue
        analyzed_rows = [_document_quality(row, doc_type=doc_type) for row in rows]
        quality_report[doc_type] = analyzed_rows
        if not any(not _document_has_hard_error(row_result) for row_result in analyzed_rows):
            unreadable_required.append(doc_type)
        for row_result in analyzed_rows:
            for error_code in row_result.get("errors") or []:
                if _document_has_hard_error({"errors": [error_code]}):
                    continue
                warnings.append(f"{doc_type}: {error_code}")
            for warning_code in row_result.get("warnings") or []:
                warnings.append(f"{doc_type}: {warning_code}")
            if not row_result.get("parser_available"):
                warnings.append(f"{doc_type}: pdf parser unavailable, deep checks skipped")
    if unreadable_required:
        blocks.append(f"Required documents are unreadable: {', '.join(sorted(set(unreadable_required)))}.")

    if draft:
        resume_text = (draft.resume_text or "").strip()
        letter_text = (draft.letter_text or "").strip()
        if resume_text and not _is_probably_german(resume_text):
            warnings.append("Resume text may not be in German.")
        if letter_text and not _is_probably_german(letter_text):
            warnings.append("Cover letter text may not be in German.")
        for label, text in (("Resume", resume_text), ("Cover letter", letter_text)):
            quality = evaluate_de_text_quality(text)
            for issue in quality.get("issues") or []:
                message = str((issue or {}).get("message") or "").strip()
                if message:
                    warnings.append(f"{label}: {message}")

    warning_codes = _review_warning_codes(draft)
    truth_blocked_codes = sorted(code for code in warning_codes if code in _TRUTH_BLOCK_CODES)
    if truth_blocked_codes and not reason:
        blocks.append("High-risk claims without evidence detected. Provide override reason or edit draft.")
    elif truth_blocked_codes and reason:
        warnings.append(f"Override used with truth-policy warnings: {', '.join(truth_blocked_codes)}.")

    preflight_blocks, preflight_warnings = _preflight_blocks_and_warnings(
        draft,
        required_docs=required_docs,
    )
    blocks.extend(preflight_blocks)
    warnings.extend(preflight_warnings)

    pipeline_status = (pipeline_item.status or "").strip().lower() if pipeline_item else ""
    if pipeline_item and pipeline_status != PIPELINE_STATUS_APPLY_IN_PROGRESS:
        if not reason:
            if is_manual_apply:
                warnings.append(f"External send confirmation recorded while pipeline status is '{pipeline_status or 'unknown'}'.")
            else:
                blocks.append("Apply requires pipeline status 'apply_in_progress' or an override reason.")
        else:
            kind = "External confirmation" if is_manual_apply else "Regular"
            warnings.append(f"{kind} apply used override while pipeline status is '{pipeline_status or 'unknown'}'.")

    blocks = list(dict.fromkeys(blocks))
    warnings = list(dict.fromkeys(warnings))
    if is_manual_apply and blocks:
        warnings.extend(f"External send confirmation bypassed block: {text}" for text in blocks if str(text).strip())
        warnings = list(dict.fromkeys(warnings))
        blocks = []

    package_minimum = sorted(set(minimum_docs))
    package_extended = sorted(set(minimum_docs + required_extended_docs))
    present_types = sorted(set(docs_by_type.keys()) | generated_core_docs)
    return {
        "ok": len(blocks) == 0,
        "blocks": blocks,
        "warnings": warnings,
        "required_docs": required_docs,
        "recommended_docs": recommended_docs,
        "minimum_docs": package_minimum,
        "extended_docs": package_extended,
        "present_doc_types": present_types,
        "document_manifest": _document_manifest_rows(docs_by_type),
        "missing_required_docs": missing_required,
        "missing_recommended_docs": missing_recommended,
        "quality_report": quality_report,
        "truth_blocked_codes": truth_blocked_codes,
    }


def apply_gate_payload(
    gate: dict,
    *,
    override_reason: str = "",
) -> str:
    payload = {
        "ok": bool(gate.get("ok")),
        "required_docs": list(gate.get("required_docs") or []),
        "recommended_docs": list(gate.get("recommended_docs") or []),
        "present_doc_types": list(gate.get("present_doc_types") or []),
        "document_manifest": list(gate.get("document_manifest") or []),
        "missing_required_docs": list(gate.get("missing_required_docs") or []),
        "missing_recommended_docs": list(gate.get("missing_recommended_docs") or []),
        "warnings": list(gate.get("warnings") or []),
        "truth_blocked_codes": list(gate.get("truth_blocked_codes") or []),
        "override_reason": (override_reason or "").strip() or None,
    }
    return json.dumps(payload, ensure_ascii=False)
