from __future__ import annotations

from email.utils import parseaddr


GENERATED_ATTACHMENT_TYPES = ("cv", "cover_letter")


def normalize_recipient_email(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    _name, email = parseaddr(raw)
    email = email.strip()
    if not email or email != raw:
        return ""
    if any(ch.isspace() for ch in email):
        return ""
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        return ""
    return email.lower()


def build_gmail_draft_payload(review: dict) -> dict[str, object]:
    contact = review.get("contact") if isinstance(review, dict) else {}
    draft = review.get("draft") if isinstance(review, dict) else None
    gate = review.get("gate") if isinstance(review, dict) else {}
    recipient = normalize_recipient_email(contact.get("email") if isinstance(contact, dict) else "")
    subject = str(review.get("subject") or "").strip() if isinstance(review, dict) else ""
    body_text = str(getattr(draft, "letter_text", "") or "").strip()

    blocks: list[str] = []
    if (not isinstance(review, dict)) or review.get("hard_blocks"):
        blocks.append("final_review_not_ready")
    if not recipient:
        blocks.append("recipient_missing")
    if not subject:
        blocks.append("subject_missing")
    if not body_text:
        blocks.append("body_missing")

    attachments = [
        {
            "kind": "generated_pdf",
            "doc_type": "cv",
            "label": "resume_pdf",
            "url": str(review.get("resume_pdf_url") or ""),
            "required": True,
        },
        {
            "kind": "generated_pdf",
            "doc_type": "cover_letter",
            "label": "letter_pdf",
            "url": str(review.get("letter_pdf_url") or ""),
            "required": True,
        },
    ]
    required_doc_types = set(gate.get("required_docs") or []) if isinstance(gate, dict) else set()
    document_manifest = gate.get("document_manifest") if isinstance(gate, dict) else []
    for item in document_manifest or []:
        if not isinstance(item, dict):
            continue
        doc_type = str(item.get("doc_type") or "").strip()
        if doc_type in GENERATED_ATTACHMENT_TYPES:
            continue
        attachments.append(
            {
                "kind": "profile_document",
                "doc_type": doc_type,
                "label": str(item.get("label") or doc_type),
                "url": str(item.get("url") or ""),
                "required": doc_type in required_doc_types,
            }
        )

    return {
        "ok": not blocks,
        "status": "ready" if not blocks else "blocked",
        "recipient": recipient,
        "subject": subject,
        "body_text": body_text,
        "attachments": attachments,
        "blocks": blocks,
        "warnings": list(review.get("warnings") or []) if isinstance(review, dict) else [],
        "provider": "gmail",
        "send_mode": "draft_only",
    }
