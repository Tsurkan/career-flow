from __future__ import annotations

import json
from json import JSONDecodeError
import uuid
from datetime import datetime, timezone
from typing import Optional

from app.db import SessionLocal
from app.models import CandidateProfile
from app.services.resume_builder_core import BuilderRevisionConflict


def _builder_profile(db, profile_or_id) -> Optional[CandidateProfile]:
    if isinstance(profile_or_id, CandidateProfile):
        return profile_or_id
    try:
        profile_id = int(profile_or_id or 0)
    except (TypeError, ValueError):
        return None
    if profile_id <= 0:
        return None
    return db.query(CandidateProfile).filter(CandidateProfile.id == profile_id).first()


def _profile_builder_revision(profile: CandidateProfile) -> int:
    try:
        return max(0, int(getattr(profile, "resume_builder_revision", 0) or 0))
    except (TypeError, ValueError):
        return 0


def load_builder_payload(profile_or_id, *, db=None) -> Optional[dict]:
    owns_session = db is None
    if owns_session:
        db = SessionLocal()
    try:
        profile = _builder_profile(db, profile_or_id)
        if not profile:
            return None
        raw = (profile.resume_builder_payload_json or "").strip()
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except (TypeError, JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        if not isinstance(payload.get("blocks"), list):
            return None
        payload["revision"] = _profile_builder_revision(profile)
        return payload
    finally:
        if owns_session:
            db.close()


def load_builder_backup_payload(profile_or_id, *, db=None) -> Optional[dict]:
    owns_session = db is None
    if owns_session:
        db = SessionLocal()
    try:
        profile = _builder_profile(db, profile_or_id)
        if not profile:
            return None
        raw = (profile.resume_builder_payload_backup_json or "").strip()
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except (TypeError, JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        if not isinstance(payload.get("blocks"), list):
            return None
        return payload
    finally:
        if owns_session:
            db.close()


def save_builder_payload(
    profile_or_id,
    payload: dict,
    *,
    db=None,
    source_doc_id: Optional[int] = None,
    expected_revision: Optional[int] = None,
) -> dict:
    owns_session = db is None
    if owns_session:
        db = SessionLocal()
    try:
        profile = _builder_profile(db, profile_or_id)
        if not profile:
            raise ValueError("candidate profile not found")
        current_revision = _profile_builder_revision(profile)
        if expected_revision is not None and int(expected_revision) != current_revision:
            raise BuilderRevisionConflict(
                f"stale builder revision {int(expected_revision)} != current {current_revision}"
            )

        out = payload if isinstance(payload, dict) else {}
        out["version"] = int(out.get("version") or 1)
        out["updated_at"] = datetime.now(timezone.utc).isoformat()

        blocks = out.get("blocks")
        if not isinstance(blocks, list):
            blocks = []

        normalized_blocks: list[dict] = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            normalized_blocks.append(
                {
                    "id": str(block.get("id") or uuid.uuid4().hex),
                    "section": str(block.get("section") or "custom"),
                    "title": str(block.get("title") or "Section"),
                    "kind": str(block.get("kind") or "list"),
                    "items": block.get("items") if isinstance(block.get("items"), list) else [],
                }
            )

        out["blocks"] = normalized_blocks
        next_revision = current_revision + 1
        out["revision"] = next_revision
        existing_raw = (profile.resume_builder_payload_json or "").strip()
        new_raw = json.dumps(out, ensure_ascii=False)
        if existing_raw and existing_raw != new_raw:
            profile.resume_builder_payload_backup_json = existing_raw
        profile.resume_builder_payload_json = new_raw
        profile.resume_builder_revision = next_revision
        if source_doc_id is not None:
            profile.resume_builder_source_doc_id = int(source_doc_id) if int(source_doc_id) > 0 else None
        if owns_session:
            db.commit()
            db.refresh(profile)
        return out
    finally:
        if owns_session:
            db.close()


def restore_builder_backup(profile_or_id, *, db=None) -> Optional[dict]:
    owns_session = db is None
    if owns_session:
        db = SessionLocal()
    try:
        profile = _builder_profile(db, profile_or_id)
        if not profile:
            return None

        current_raw = (profile.resume_builder_payload_json or "").strip()
        backup_raw = (profile.resume_builder_payload_backup_json or "").strip()
        if not backup_raw:
            return None

        try:
            payload = json.loads(backup_raw)
        except (TypeError, JSONDecodeError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("blocks"), list):
            return None

        restored_revision = int(payload.get("revision") or 0)
        if restored_revision <= 0:
            restored_revision = _profile_builder_revision(profile) + 1
        payload["revision"] = restored_revision
        profile.resume_builder_payload_json = json.dumps(payload, ensure_ascii=False)
        profile.resume_builder_payload_backup_json = current_raw or None
        profile.resume_builder_revision = restored_revision
        if owns_session:
            db.commit()
            db.refresh(profile)
        return payload
    finally:
        if owns_session:
            db.close()
