from __future__ import annotations

import re
import unicodedata

from app.models import CandidateProfile
from app.services.resume_builder_core import default_builder_payload
from app.services.resume_builder_persistence import load_builder_payload, save_builder_payload

_PROMOTABLE_KINDS = {"term", "confirm", "confirmation", "tech", "technology"}
_SKILLS_TITLE = "Fähigkeiten"


def _norm(text: str) -> str:
    clean = str(text or "").strip().lower()
    if not clean:
        return ""
    clean = unicodedata.normalize("NFKD", clean)
    clean = clean.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", clean)


def _clean_promoted_text(text: str) -> str:
    clean = re.sub(r"\s+", " ", str(text or "").strip())
    clean = re.sub(r"^[-*\u2022]\s*", "", clean)
    return clean[:120].strip()


def _skills_block(payload: dict) -> dict:
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        blocks = []
        payload["blocks"] = blocks
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if str(block.get("section") or "").strip().lower() == "skills":
            if not isinstance(block.get("items"), list):
                block["items"] = []
            block["kind"] = str(block.get("kind") or "list")
            block["title"] = str(block.get("title") or _SKILLS_TITLE)
            return block
    block = {
        "section": "skills",
        "title": _SKILLS_TITLE,
        "kind": "list",
        "items": [],
    }
    blocks.append(block)
    return block


def promote_profile_memory_fact_to_resume_builder(
    db,
    *,
    profile: CandidateProfile | None,
    kind: str,
    text: str,
) -> dict:
    clean_kind = str(kind or "").strip().lower()
    clean_text = _clean_promoted_text(text)
    if clean_kind not in _PROMOTABLE_KINDS or not clean_text:
        return {"ok": False, "changed": False, "reason": "not_promotable"}
    if not profile:
        return {"ok": False, "changed": False, "reason": "profile_missing"}

    payload = load_builder_payload(profile, db=db) or default_builder_payload()
    block = _skills_block(payload)
    items = block.get("items")
    if not isinstance(items, list):
        items = []
        block["items"] = items

    existing = {_norm(str(item or "")) for item in items}
    key = _norm(clean_text)
    if key in existing:
        return {"ok": True, "changed": False, "reason": "already_present", "section": "skills"}

    items.append(clean_text)
    saved = save_builder_payload(profile, payload, db=db)
    return {
        "ok": True,
        "changed": True,
        "reason": "promoted",
        "section": "skills",
        "revision": int(saved.get("revision") or 0),
    }
