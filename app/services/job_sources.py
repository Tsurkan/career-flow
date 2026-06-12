from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.models import JobSource
from app.services.time_utils import utc_now_naive


def _utcnow() -> datetime:
    return utc_now_naive()


def upsert_job_source(
    db,
    job_id: int,
    source: str,
    external_id: Optional[str],
    url: Optional[str],
) -> JobSource:
    now = _utcnow()
    source_key = (source or "").strip().lower()

    # Handle rows staged in the current transaction but not flushed yet.
    for obj in db.new:
        if not isinstance(obj, JobSource):
            continue
        if int(obj.job_id or 0) != int(job_id):
            continue
        if (obj.source or "").strip().lower() != source_key:
            continue
        if external_id and not obj.external_id:
            obj.external_id = external_id
        if url:
            obj.url = url
        obj.last_seen_at = now
        return obj

    js = (
        db.query(JobSource)
        .filter(JobSource.job_id == job_id, JobSource.source == source_key)
        .first()
    )
    if js:
        if external_id and not js.external_id:
            js.external_id = external_id
        if url:
            js.url = url
        js.last_seen_at = now
        return js

    js = JobSource(
        job_id=job_id,
        source=source_key,
        external_id=external_id,
        url=url,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(js)
    return js
