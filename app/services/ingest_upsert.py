from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import func

from app.models import Job, JobTombstone
from app.services.application_context import is_deleted
from app.services.job_variants import upsert_job_variant
from app.services.job_sources import upsert_job_source
from app.services.job_scoring_sync import sync_job_score_fields
from app.services.normalize import make_fingerprint, norm_text
from app.services.source_meta import merge_source_meta_json
from app.services.user_jobs import assign_job_to_ingest_user

UPSERT_CREATED = "created"
UPSERT_UPDATED = "updated"
UPSERT_SUPPRESSED = "suppressed"


def build_fingerprint(data: Dict[str, Any]) -> str:
    return make_fingerprint(
        data["company_name"],
        data["title"],
    )


def is_job_tombstoned(db, data: Dict[str, Any], *, fp: Optional[str] = None) -> bool:
    if not fp:
        fp = build_fingerprint(data)
    fp = (fp or "").strip()
    if fp and db.query(JobTombstone.id).filter(JobTombstone.fingerprint == fp).first():
        return True

    source = (data.get("source") or "").strip()
    external_id = (data.get("external_id") or "").strip()
    if not source or not external_id:
        return False
    return (
        db.query(JobTombstone.id)
        .filter(
            JobTombstone.source == source,
            JobTombstone.external_id == external_id,
        )
        .first()
        is not None
    )


def _find_by_fp(db, fp: str) -> Optional[Job]:
    return db.query(Job).filter(Job.fingerprint == fp).first()


def _find_by_identity(
    db,
    company: str,
    title: str,
) -> Optional[Job]:
    company_norm = norm_text(company).lower()
    title_norm = norm_text(title).lower()

    def norm_col(col):
        return func.lower(func.trim(func.coalesce(col, "")))

    return (
        db.query(Job)
        .filter(
            norm_col(Job.company_name) == company_norm,
            norm_col(Job.title) == title_norm,
        )
        .order_by(Job.last_seen_at.desc())
        .first()
    )


def _normalize_url_for_match(url: Optional[str]) -> str:
    if not url:
        return ""
    try:
        parsed = urlsplit(str(url).strip())
    except Exception:
        return ""
    host = (parsed.netloc or "").strip().lower()
    path = (parsed.path or "").strip().rstrip("/")
    if path:
        path = "/" + path.lstrip("/")
    else:
        path = ""
    if not host and not path:
        return ""
    return urlunsplit(("", host, path, "", ""))


def _find_by_url(
    db,
    url: Optional[str],
    company: str,
    title: str,
) -> Optional[Job]:
    key = _normalize_url_for_match(url)
    if not key:
        return None

    company_norm = norm_text(company).lower()
    title_norm = norm_text(title).lower()

    def norm_col(col):
        return func.lower(func.trim(func.coalesce(col, "")))

    candidates = (
        db.query(Job)
        .filter(
            norm_col(Job.company_name) == company_norm,
            norm_col(Job.title) == title_norm,
            Job.url.isnot(None),
        )
        .order_by(Job.last_seen_at.desc())
        .limit(100)
        .all()
    )
    for row in candidates:
        if _normalize_url_for_match(row.url) == key:
            return row
    return None


def _find_by_identity_relaxed(
    db,
    company: str,
    title: str,
    city: Optional[str],
) -> Optional[Job]:
    company_norm = norm_text(company).lower()
    title_norm = norm_text(title).lower()
    _ = city

    def norm_col(col):
        return func.lower(func.trim(func.coalesce(col, "")))

    return (
        db.query(Job)
        .filter(
            norm_col(Job.company_name) == company_norm,
            norm_col(Job.title) == title_norm,
        )
        .order_by(Job.last_seen_at.desc())
        .first()
    )


def find_existing_job(
    db,
    data: Dict[str, Any],
    *,
    fp: Optional[str] = None,
    include_external_lookup: bool = True,
) -> Optional[Job]:
    if include_external_lookup and data.get("external_id"):
        row = (
            db.query(Job)
            .filter(
                Job.source == data["source"],
                Job.external_id == data["external_id"],
            )
            .first()
        )
        if row is not None:
            return row

    if not fp:
        fp = build_fingerprint(data)

    row = _find_by_fp(db, fp)
    if row is not None:
        return row

    row = _find_by_identity(
        db,
        data["company_name"],
        data["title"],
    )
    if row is not None:
        return row

    row = _find_by_url(
        db,
        data.get("url"),
        data["company_name"],
        data["title"],
    )
    if row is not None:
        return row

    return _find_by_identity_relaxed(
        db,
        data["company_name"],
        data["title"],
        data.get("company_city"),
    )


def create_job_from_normalized(
    data: Dict[str, Any],
    *,
    fp: str,
    now: datetime,
    score: float,
) -> Job:
    return Job(
        source=data["source"],
        external_id=data.get("external_id"),
        fingerprint=fp,
        title=data["title"],
        company_name=data["company_name"],
        company_city=data.get("company_city"),
        company_site=None,
        location_text=data.get("location_text"),
        country=data.get("country") or "DE",
        is_remote=int(data.get("is_remote") or 0),
        distance_km=None,
        url=data.get("url"),
        description_text=data.get("description_text"),
        description_html=data.get("description_html"),
        salary_text=data.get("salary_text"),
        source_meta_json=merge_source_meta_json(
            None,
            data["source"],
            data.get("source_meta"),
        ),
        language_guess=data.get("language_guess"),
        seniority_guess=data.get("seniority_guess"),
        employment_type_guess=data.get("employment_type_guess"),
        tags_json=data.get("tags_json"),
        score=score,
        published_at=data.get("published_at"),
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=int(data.get("is_excluded") or 0),
        is_recruiter_guess=int(data.get("is_recruiter_guess") or 0),
        is_zeitarbeit_guess=int(data.get("is_zeitarbeit_guess") or 0),
        is_pav_guess=int(data.get("is_pav_guess") or 0),
    )


def apply_common_existing_update(
    job: Job,
    data: Dict[str, Any],
    *,
    is_remote: int,
    score: float,
    now: datetime,
) -> None:
    job.title = data["title"] or job.title
    job.company_name = data["company_name"] or job.company_name
    job.company_city = data.get("company_city") or job.company_city
    job.location_text = data.get("location_text") or job.location_text
    job.is_remote = is_remote
    job.url = data.get("url") or job.url

    if data.get("published_at") and (
        job.published_at is None or data["published_at"] > job.published_at
    ):
        job.published_at = data["published_at"]
        job.relisted_count = (job.relisted_count or 0) + 1

    job.language_guess = data.get("language_guess") or job.language_guess
    job.seniority_guess = data.get("seniority_guess") or job.seniority_guess
    job.tags_json = data.get("tags_json") or job.tags_json
    job.score = score
    job.is_excluded = int(data.get("is_excluded") or 0)
    job.last_seen_at = now
    if (job.availability_status or "").strip().lower() == "unavailable":
        job.availability_status = None
        job.availability_checked_at = now
        job.availability_error = None


def apply_default_detail_update(job: Job, data: Dict[str, Any]) -> None:
    if data.get("description_text"):
        job.description_text = data["description_text"]
    if data.get("description_html"):
        job.description_html = data["description_html"]
    if data.get("salary_text"):
        job.salary_text = data["salary_text"]
    if data.get("source_meta"):
        job.source_meta_json = merge_source_meta_json(
            job.source_meta_json,
            data["source"],
            data.get("source_meta"),
        )


def sync_ingested_job_score_fields(job: Job) -> None:
    sync_job_score_fields(job)


def recover_after_integrity_conflict(
    db,
    data: Dict[str, Any],
    *,
    now: datetime,
) -> str:
    existing = find_existing_job(
        db,
        data,
        include_external_lookup=False,
    )
    if not existing:
        if is_job_tombstoned(db, data, fp=build_fingerprint(data)):
            return UPSERT_SUPPRESSED
        return ""
    if is_deleted(db, existing.id):
        return UPSERT_SUPPRESSED

    if not existing.external_id and data.get("external_id"):
        existing.external_id = data["external_id"]
    existing.last_seen_at = now
    if (existing.availability_status or "").strip().lower() == "unavailable":
        existing.availability_status = None
        existing.availability_checked_at = now
        existing.availability_error = None

    if data.get("description_text") and not existing.description_text:
        existing.description_text = data["description_text"]
    if data.get("description_html") and not existing.description_html:
        existing.description_html = data["description_html"]
    if data.get("salary_text") and not existing.salary_text:
        existing.salary_text = data["salary_text"]
    if data.get("source_meta"):
        existing.source_meta_json = merge_source_meta_json(
            existing.source_meta_json,
            data["source"],
            data.get("source_meta"),
        )
    if not existing.tags_json and data.get("tags_json"):
        existing.tags_json = data["tags_json"]

    sync_ingested_job_score_fields(existing)
    upsert_job_relations(db, job_id=existing.id, data=data)
    return UPSERT_UPDATED


def _build_variant_payload(data: Dict[str, Any]) -> Optional[dict[str, Any]]:
    payload: dict[str, Any] = {}
    for key in (
        "salary_text",
        "employment_type_guess",
        "published_at",
        "source_meta",
    ):
        val = data.get(key)
        if val is None:
            continue
        if key == "published_at" and isinstance(val, datetime):
            payload[key] = val.isoformat(timespec="seconds")
        else:
            payload[key] = val
    return payload or None


def upsert_job_relations(
    db,
    *,
    job_id: int,
    data: Dict[str, Any],
) -> None:
    assign_job_to_ingest_user(db, job_id=job_id)
    upsert_job_source(
        db,
        job_id=job_id,
        source=data["source"],
        external_id=data.get("external_id"),
        url=data.get("url"),
    )
    upsert_job_variant(
        db,
        job_id=job_id,
        source=data["source"],
        external_id=data.get("external_id"),
        city=data.get("company_city"),
        location_text=data.get("location_text"),
        url=data.get("url"),
        payload=_build_variant_payload(data),
    )
