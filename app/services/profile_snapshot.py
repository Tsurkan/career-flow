from __future__ import annotations

from app.models import CandidateProfile
import re

from app.services.profile_evidence import (
    load_profile_skills,
    normalize_skill_name,
    upsert_profile_skill,
)
from app.services.resume_builder import builder_payload_profile_facts, load_builder_payload


PROFILE_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "full_name",
    "email",
    "phone",
    "city",
    "links_text",
    "preferred_work_mode",
    "jobcenter_aktenzeichen",
)


def _clean(value) -> str:
    return str(value or "").strip()


def _builder_skill_items(payload: dict | None) -> list[str]:
    blocks = payload.get("blocks") if isinstance(payload, dict) else []
    if not isinstance(blocks, list):
        return []

    seen: set[str] = set()
    items: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        section = _clean(block.get("section")).lower()
        if section != "skills":
            continue
        raw_items = block.get("items")
        if not isinstance(raw_items, list):
            continue
        for raw in raw_items:
            if isinstance(raw, dict):
                candidate = _clean(raw.get("text") or raw.get("value") or raw.get("label"))
            else:
                candidate = _clean(raw)
            candidate = normalize_skill_name(candidate)
            if not candidate:
                continue
            if len(candidate) > 64:
                continue
            if len([part for part in candidate.split(" ") if part]) > 4:
                continue
            if candidate.startswith(("http://", "https://", "www.", "+")):
                continue
            if re.search(r"\d{2,}", candidate):
                continue
            key = candidate.casefold()
            if key in seen:
                continue
            seen.add(key)
            items.append(candidate)
    return items


def sync_profile_skills_from_builder_payload(
    db,
    profile: CandidateProfile | None,
    payload: dict | None,
) -> list[str]:
    if not profile or not isinstance(payload, dict):
        return []

    existing = {
        _clean(getattr(row, "skill_name", "")).casefold()
        for row in load_profile_skills(db, profile.id)
        if _clean(getattr(row, "skill_name", ""))
    }
    added: list[str] = []
    for skill_name in _builder_skill_items(payload):
        key = skill_name.casefold()
        if key in existing:
            continue
        upsert_profile_skill(
            db,
            profile_id=profile.id,
            skill_name=skill_name,
            level="have",
        )
        existing.add(key)
        added.append(skill_name)
    return added


def build_profile_snapshot(db, profile: CandidateProfile | None) -> dict[str, str]:
    snapshot = {field: "" for field in PROFILE_SNAPSHOT_FIELDS}
    if not profile:
        return snapshot

    for field in PROFILE_SNAPSHOT_FIELDS:
        snapshot[field] = _clean(getattr(profile, field, None))

    payload = load_builder_payload(profile, db=db)
    builder_facts = builder_payload_profile_facts(payload or {})
    for field in (
        "full_name",
        "email",
        "phone",
        "city",
        "links_text",
    ):
        if not snapshot.get(field):
            snapshot[field] = _clean(builder_facts.get(field))
    return snapshot


def profile_snapshot_value(snapshot: dict | None, field: str) -> str:
    if not isinstance(snapshot, dict):
        return ""
    return _clean(snapshot.get(field))


def sync_profile_from_builder_payload(
    db,
    profile: CandidateProfile | None,
    payload: dict | None,
    *,
    overwrite: bool = False,
) -> list[str]:
    if not profile or not isinstance(payload, dict):
        return []
    facts = builder_payload_profile_facts(payload)
    changed: list[str] = []
    for field in (
        "full_name",
        "email",
        "phone",
        "city",
    ):
        incoming = _clean(facts.get(field))
        if not incoming:
            continue
        current = _clean(getattr(profile, field, None))
        if current and not overwrite:
            continue
        if current == incoming:
            continue
        setattr(profile, field, incoming)
        changed.append(field)
    if sync_profile_skills_from_builder_payload(db, profile, payload):
        changed.append("skills")
    return changed


def sync_profile_from_resume_builder(
    db,
    profile: CandidateProfile | None,
    *,
    overwrite: bool = False,
) -> list[str]:
    if not profile:
        return []
    payload = load_builder_payload(profile, db=db)
    return sync_profile_from_builder_payload(db, profile, payload, overwrite=overwrite)
