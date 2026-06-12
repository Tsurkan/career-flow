from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from app.models import JobVariant
from app.services.normalize import norm_text
from app.services.time_utils import utc_now_naive


def _utcnow() -> datetime:
    return utc_now_naive()


def _norm_key(value: Optional[str]) -> str:
    return norm_text(value).lower()


def upsert_job_variant(
    db,
    *,
    job_id: int,
    source: str,
    external_id: Optional[str],
    city: Optional[str],
    location_text: Optional[str],
    url: Optional[str],
    payload: Optional[dict[str, Any]] = None,
) -> JobVariant:
    now = _utcnow()
    source_key = (source or "").strip().lower()
    city_key = _norm_key(city)
    url_key = _norm_key(url)

    variants = (
        db.query(JobVariant)
        .filter(JobVariant.job_id == job_id, JobVariant.source == source_key)
        .all()
    )
    for row in variants:
        # Prefer stable uniqueness by source+city; url can rotate between runs.
        if city_key and _norm_key(row.city) == city_key:
            if external_id and not row.external_id:
                row.external_id = external_id
            if location_text and (
                not row.location_text or len(location_text) > len(row.location_text or "")
            ):
                row.location_text = location_text
            if url and not row.url:
                row.url = url
            if payload:
                row.payload_json = json.dumps(payload, ensure_ascii=False)
            row.last_seen_at = now
            return row

    for row in variants:
        if _norm_key(row.city) != city_key:
            continue
        if _norm_key(row.url) != url_key:
            continue

        if external_id and not row.external_id:
            row.external_id = external_id
        if city and (not row.city or len(city) > len(row.city or "")):
            row.city = city
        if location_text and (
            not row.location_text or len(location_text) > len(row.location_text or "")
        ):
            row.location_text = location_text
        if url and not row.url:
            row.url = url
        if payload:
            row.payload_json = json.dumps(payload, ensure_ascii=False)
        row.last_seen_at = now
        return row

    created = JobVariant(
        job_id=job_id,
        source=source_key,
        external_id=external_id,
        city=city,
        location_text=location_text,
        url=url,
        payload_json=json.dumps(payload, ensure_ascii=False) if payload else None,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(created)
    return created
