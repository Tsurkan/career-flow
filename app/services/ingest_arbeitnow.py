from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import logging
from typing import Any, Dict, Optional, Tuple, List

from app.config import settings
from app.db import SessionLocal
from app.models import Job
from app.services.application_context import is_deleted
from app.services.errors import log_ingest_error, make_ingest_error
from app.services.http_resilience import request_with_resilience
from app.services.ingest_base import (
    apply_upsert_outcome_counts,
    upsert_with_savepoint_and_recovery,
)
from app.services.ingest_primitives import (
    to_float as _to_float,
    to_str as _to_str,
    utcnow_naive as _utcnow,
)
from app.services.ingest_upsert import (
    UPSERT_CREATED,
    UPSERT_SUPPRESSED,
    UPSERT_UPDATED,
    apply_common_existing_update,
    apply_default_detail_update,
    build_fingerprint,
    create_job_from_normalized,
    find_existing_job,
    is_job_tombstoned,
    sync_ingested_job_score_fields,
)
from app.services.ingest_run_finalize import finalize_source_run
from app.services.ingest_mapping_quality import (
    finalize_mapping_diagnostics,
    init_mapping_diagnostics,
    observe_mapping_row,
)
from app.services.source_run_state import (
    build_last_run_stats,
    mark_source_run_started,
    save_active_progress,
)
from app.services.source_run_control import (
    IngestCancelledError,
    raise_if_source_run_cancelled,
)
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.scoring import (
    extract_tags,
    guess_language,
    guess_seniority,
    is_excluded,
    score_job,
)
from app.services.term_parsing import split_or_terms
from app.services.text_clean import clean_html_text
from app.services.time_utils import utc_fromtimestamp_naive


ARBEITNOW_BASE = str(settings.arbeitnow_api_base or "").rstrip("/")
LOGGER = logging.getLogger(__name__)


def _params_hash(
    page_size: int,
    city: str,
    city_targets: List[str],
    radius_km: int,
    keywords: str,
    allow_remote_anywhere: bool,
) -> str:
    key = (
        f"{page_size}|{city}|{','.join(city_targets)}|"
        f"{radius_km}|{keywords}|{int(bool(allow_remote_anywhere))}"
    ).lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _parse_unix_ts(val: Any) -> Optional[datetime]:
    try:
        ts = int(val)
    except Exception:
        return None
    if ts <= 0:
        return None
    try:
        return utc_fromtimestamp_naive(ts)
    except Exception:
        return None


def _merge_tags(primary: List[str], extra: List[str], limit: int = 50) -> List[str]:
    merged: List[str] = []
    for t in (primary + extra):
        if not t:
            continue
        t2 = str(t).strip().lower()
        if not t2:
            continue
        if t2 not in merged:
            merged.append(t2)
        if len(merged) >= limit:
            break
    return merged


def _split_terms(query: str) -> List[str]:
    # Support user patterns like: "python OR backend, api"
    return split_or_terms(query, lowercase=True, min_len=2)


def _extract_city(location: Optional[str]) -> Optional[str]:
    if not location:
        return None
    loc = str(location).strip()
    if not loc:
        return None
    for sep in (",", "|", " - "):
        if sep in loc:
            loc = loc.split(sep, 1)[0].strip()
            break
    return _to_str(loc, 128)


def _contains_any(text: str, terms: List[str]) -> bool:
    if not terms:
        return True
    t = (text or "").lower()
    for x in terms:
        if x in t:
            return True
    return False


def _normalize_city_targets(city: str, city_targets: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    c = (city or "").strip()
    if c:
        out.append(c)
    for raw in city_targets or []:
        s = (raw or "").strip()
        if not s:
            continue
        if s not in out:
            out.append(s)
    return out


def _passes_local_filter(
    data: Dict[str, Any],
    city_targets: List[str],
    radius_km: int,
    keyword_terms: List[str],
    allow_remote_anywhere: bool = False,
) -> bool:
    # Arbeitnow API currently provides no reliable geo/radius filtering.
    # We apply best-effort local filtering on returned payload.
    blob = "\n".join(
        [
            data.get("title") or "",
            data.get("company_name") or "",
            data.get("company_city") or "",
            data.get("location_text") or "",
            data.get("description_text") or "",
            data.get("employment_type_guess") or "",
        ]
    ).lower()

    city_targets_norm = [x.lower() for x in city_targets if x]
    is_remote = int(data.get("is_remote") or 0) == 1
    if city_targets_norm:
        if not (allow_remote_anywhere and is_remote):
            loc = f"{data.get('company_city') or ''} {data.get('location_text') or ''}".lower()
            if not any(target in loc for target in city_targets_norm):
                return False

    # radius_km is accepted for common UI shape, but with Arbeitnow payload
    # we can only approximate by city match due missing coordinates.
    _ = radius_km

    if not _contains_any(blob, keyword_terms):
        return False
    return True


def _parse_arbeitnow_job(item: Dict[str, Any]) -> Dict[str, Any]:
    title = _to_str(item.get("title"), 255) or "Ohne Titel"
    company_name = _to_str(item.get("company_name"), 255) or "Unbekannt"
    location = _to_str(item.get("location"), 255)
    city = _extract_city(location)
    url = _to_str(item.get("url"), 1024)
    external_id = _to_str(item.get("slug"), 128)

    description_html = _to_str(item.get("description"), None)
    description = clean_html_text(description_html)

    is_remote = 1 if bool(item.get("remote")) else 0
    created_at = _parse_unix_ts(item.get("created_at"))

    api_tags = item.get("tags") or []
    if not isinstance(api_tags, list):
        api_tags = []
    api_tags = [str(x).strip() for x in api_tags if x]

    job_types = item.get("job_types") or []
    if not isinstance(job_types, list):
        job_types = []
    job_types = [str(x).strip() for x in job_types if x]
    employment_type = ", ".join(job_types) if job_types else None

    blob = f"{title}\n{company_name}\n{location or ''}\n{description}"
    text_tags = extract_tags(blob)
    tags = _merge_tags(api_tags, text_tags, limit=50)

    lang = guess_language(blob)
    seniority = guess_seniority(title)
    excluded = 1 if is_excluded(title) else 0
    score = _to_float(score_job(blob), 0.0)

    source_meta = {
        "job_types": job_types,
        "tags": api_tags,
        "remote": bool(item.get("remote")),
    }

    return {
        "source": "arbeitnow",
        "external_id": external_id,
        "title": title,
        "company_name": company_name,
        "company_city": city,
        "location_text": location,
        "country": "DE",
        "is_remote": is_remote,
        "url": url,
        "description_text": description if description else None,
        "description_html": description_html if description_html else None,
        "salary_text": None,
        "source_meta": source_meta,
        "language_guess": lang,
        "seniority_guess": seniority,
        "employment_type_guess": employment_type,
        "tags_json": json.dumps(tags, ensure_ascii=False) if tags else None,
        "score": score,
        "published_at": created_at,
        "is_excluded": excluded,
        "is_recruiter_guess": 0,
        "is_zeitarbeit_guess": 0,
        "is_pav_guess": 0,
    }


def _arbeitnow_search(params: Dict[str, Any]) -> Dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "jobhunt/0.1 (python requests)",
    }
    resp = request_with_resilience(
        "GET",
        ARBEITNOW_BASE,
        params=params,
        headers=headers,
        timeout=30,
        max_retries=4,
    )
    resp.raise_for_status()
    return resp.json()


def matches_arbeitnow_runtime_profile(
    *,
    title: str,
    company_name: str,
    company_city: str,
    location_text: str,
    description_text: str,
    employment_type_guess: str,
    is_remote: int,
    city_targets: List[str],
    radius_km: int,
    keywords: str,
    allow_remote_anywhere: bool = False,
) -> bool:
    return _passes_local_filter(
        {
            "title": title or "",
            "company_name": company_name or "",
            "company_city": company_city or "",
            "location_text": location_text or "",
            "description_text": description_text or "",
            "employment_type_guess": employment_type_guess or "",
            "is_remote": int(is_remote or 0),
        },
        city_targets=_normalize_city_targets("", city_targets),
        radius_km=int(radius_km or 0),
        keyword_terms=_split_terms(keywords or ""),
        allow_remote_anywhere=bool(allow_remote_anywhere),
    )


def _upsert_job(db, data: Dict[str, Any]) -> Tuple[Optional[Job], str]:
    now = _utcnow()
    is_remote = int(data.get("is_remote") or 0)
    fp = build_fingerprint(data)

    job = find_existing_job(db, data, fp=fp)

    if job is None:
        if is_job_tombstoned(db, data, fp=fp):
            return None, UPSERT_SUPPRESSED
        job = create_job_from_normalized(
            data,
            fp=fp,
            now=now,
            score=_to_float(data.get("score"), 0.0),
        )
        sync_ingested_job_score_fields(job)
        db.add(job)
        return job, UPSERT_CREATED

    if is_deleted(db, job.id):
        return job, UPSERT_SUPPRESSED

    apply_common_existing_update(
        job,
        data,
        is_remote=is_remote,
        score=_to_float(data.get("score"), float(job.score or 0.0)),
        now=now,
    )
    apply_default_detail_update(job, data)
    sync_ingested_job_score_fields(job)
    return job, UPSERT_UPDATED


def _mark_filtered_out_existing(db, data: Dict[str, Any]) -> None:
    ext = (data.get("external_id") or "").strip()
    if not ext:
        return
    row = (
        db.query(Job)
        .filter(Job.source == "arbeitnow", Job.external_id == ext)
        .first()
    )
    if not row:
        return
    if is_deleted(db, row.id):
        return
    cutoff_dt = _utcnow() - timedelta(days=int(settings.inactive_hide_days) + 1)
    if (row.last_seen_at or _utcnow()) > cutoff_dt:
        row.last_seen_at = cutoff_dt


def _soft_hide_nonmatching_existing_rows(
    db,
    *,
    city_targets: List[str],
    radius_km: int,
    keyword_terms: List[str],
    allow_remote_anywhere: bool,
) -> int:
    cutoff_dt = _utcnow() - timedelta(days=int(settings.inactive_hide_days) + 1)
    rows = db.query(Job).filter(Job.source == "arbeitnow").yield_per(500)
    changed = 0
    for row in rows:
        if is_deleted(db, row.id):
            continue
        keep = _passes_local_filter(
            {
                "title": row.title or "",
                "company_name": row.company_name or "",
                "company_city": row.company_city or "",
                "location_text": row.location_text or "",
                "description_text": row.description_text or "",
                "employment_type_guess": row.employment_type_guess or "",
                "is_remote": int(row.is_remote or 0),
            },
            city_targets=city_targets,
            radius_km=radius_km,
            keyword_terms=keyword_terms,
            allow_remote_anywhere=allow_remote_anywhere,
        )
        if keep:
            continue
        if (row.last_seen_at or _utcnow()) > cutoff_dt:
            row.last_seen_at = cutoff_dt
            changed += 1
    return changed


def run_arbeitnow_ingest(
    page_size: int,
    max_pages: int,
    city: str = "",
    city_targets: Optional[List[str]] = None,
    radius_km: int = 0,
    keywords: str = "",
    allow_remote_anywhere: bool = False,
    error_samples_limit: int = 5,
) -> Dict[str, Any]:
    db = SessionLocal()
    now = _utcnow()

    created = 0
    updated = 0
    skipped = 0
    soft_hidden = 0
    errors = 0
    total_fetched = 0
    error_samples: List[str] = []
    mapping_diag = init_mapping_diagnostics()

    sr = mark_source_run_started(db, "arbeitnow", now)

    city_targets_list = _normalize_city_targets(city, city_targets)
    keyword_terms = _split_terms(keywords)

    try:
        apply_runtime_filter_terms(db)
        save_active_progress(db, sr, pct=0, detail="starting")

        page = 1
        while True:
            raise_if_source_run_cancelled(db, sr)
            params: Dict[str, Any] = {
                "page": page,
                "limit": int(page_size),
            }

            data = _arbeitnow_search(params)
            jobs = data.get("data") or []
            if not isinstance(jobs, list):
                jobs = []
            if not jobs:
                break

            total_fetched += len(jobs)

            page_items_total = max(1, len(jobs))
            progress_total = max(1, int(max_pages or (page + 1)))
            for item_index, item in enumerate(jobs, start=1):
                try:
                    normalized = _parse_arbeitnow_job(item)
                    if not _passes_local_filter(
                        normalized,
                        city_targets=city_targets_list,
                        radius_km=radius_km,
                        keyword_terms=keyword_terms,
                        allow_remote_anywhere=allow_remote_anywhere,
                    ):
                        skipped += 1
                        _mark_filtered_out_existing(db, normalized)
                        continue

                    observe_mapping_row(mapping_diag, normalized)
                    outcome = upsert_with_savepoint_and_recovery(
                        db,
                        normalized=normalized,
                        upsert_job_fn=_upsert_job,
                        now_fn=_utcnow,
                        source="arbeitnow",
                        run_id=getattr(sr, "id", ""),
                        stage="item_upsert",
                        rollback_on_integrity=True,
                        rollback_on_exception=True,
                        commit_on_recovered_update=True,
                    )
                    created, updated, errors = apply_upsert_outcome_counts(
                        outcome,
                        created=created,
                        updated=updated,
                        errors=errors,
                        error_samples=error_samples,
                        error_samples_limit=error_samples_limit,
                    )

                except Exception as e:
                    db.rollback()
                    log_ingest_error(
                        LOGGER,
                        make_ingest_error(
                            e,
                            source="arbeitnow",
                            stage="item_loop",
                            run_id=getattr(sr, "id", ""),
                            job_id=(normalized.get("external_id") if "normalized" in locals() and isinstance(normalized, dict) else ""),
                        ),
                        include_traceback=False,
                        level=logging.WARNING,
                    )
                    errors += 1
                    if len(error_samples) < error_samples_limit:
                        error_samples.append(f"{type(e).__name__}: {e}")

                if item_index == 1 or item_index == page_items_total or (item_index % 10) == 0:
                    page_progress = (float(page - 1) + (float(item_index) / float(page_items_total))) / float(max(1, progress_total))
                    pct_live = int(round(100.0 * min(1.0, page_progress)))
                    save_active_progress(
                        db,
                        sr,
                        pct=pct_live,
                        detail=f"page {page}",
                        pages_total=int(progress_total),
                    )

            db.commit()
            pct = int(
                round(
                    100.0
                    * min(1.0, float(page) / float(max(1, progress_total)))
                )
            )
            save_active_progress(
                db,
                sr,
                pct=pct,
                detail=f"page {page}",
                pages_total=int(progress_total),
            )

            links = data.get("links") or {}
            next_url = links.get("next")
            if not next_url:
                break
            if max_pages and page >= max_pages:
                break
            page += 1

        soft_hidden = _soft_hide_nonmatching_existing_rows(
            db,
            city_targets=city_targets_list,
            radius_km=int(radius_km or 0),
            keyword_terms=keyword_terms,
            allow_remote_anywhere=allow_remote_anywhere,
        )

        finished_at = _utcnow()
        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=total_fetched,
            created=created,
            updated=updated,
            skipped=skipped,
            errors=errors,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        stats["soft_hidden"] = int(soft_hidden)

        finalize_source_run(
            db,
            sr=sr,
            source="arbeitnow",
            started_at=now,
            finished_at=finished_at,
            ok=True,
            stats=stats,
            params={
                "city": city,
                "city_targets_count": len(city_targets_list),
                "radius_km": int(radius_km or 0),
                "keywords": keywords or "",
                "allow_remote_anywhere": bool(allow_remote_anywhere),
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={
                "city": city,
                "city_targets": city_targets_list,
                "radius_km": int(radius_km or 0),
                "keywords": keywords or "",
                "allow_remote_anywhere": bool(allow_remote_anywhere),
                "page_size": int(page_size),
                "max_pages": int(max_pages),
                "active_progress": None,
                "last_params_hash": _params_hash(
                    int(page_size),
                    city or "",
                    city_targets_list,
                    int(radius_km or 0),
                    keywords or "",
                    bool(allow_remote_anywhere),
                ),
            },
            last_error=None if errors == 0 else "; ".join(error_samples[:3]),
        )

        return {
            "source": "arbeitnow",
            "city": city,
            "city_targets": city_targets_list,
            "radius_km": int(radius_km or 0),
            "keywords": keywords or "",
            "allow_remote_anywhere": bool(allow_remote_anywhere),
            "fetched": total_fetched,
            "skipped": skipped,
            "created": created,
            "updated": updated,
            "errors": errors,
            "soft_hidden": soft_hidden,
            "error_samples": error_samples,
            "ok": True,
        }

    except IngestCancelledError:
        db.rollback()
        finished_at = _utcnow()
        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=total_fetched,
            created=created,
            updated=updated,
            skipped=skipped,
            errors=errors,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        stats["soft_hidden"] = 0
        finalize_source_run(
            db,
            sr=sr,
            source="arbeitnow",
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "city": city,
                "city_targets_count": len(city_targets_list),
                "radius_km": int(radius_km or 0),
                "keywords": keywords or "",
                "allow_remote_anywhere": bool(allow_remote_anywhere),
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={"active_progress": None},
            last_error=None,
        )
        return {
            "source": "arbeitnow",
            "city": city,
            "city_targets": city_targets_list,
            "radius_km": int(radius_km or 0),
            "fetched": total_fetched,
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "errors": errors,
            "error_samples": error_samples,
            "ok": False,
            "cancelled": True,
        }
    except Exception as e:
        db.rollback()
        log_ingest_error(
            LOGGER,
            make_ingest_error(
                e,
                source="arbeitnow",
                stage="run_arbeitnow_ingest",
                run_id=getattr(sr, "id", ""),
            ),
        )
        finished_at = _utcnow()
        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=total_fetched,
            created=created,
            updated=updated,
            skipped=skipped,
            errors=errors + 1,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        stats["soft_hidden"] = int(soft_hidden)
        finalize_source_run(
            db,
            sr=sr,
            source="arbeitnow",
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "city": city,
                "city_targets_count": len(city_targets_list),
                "radius_km": int(radius_km or 0),
                "keywords": keywords or "",
                "allow_remote_anywhere": bool(allow_remote_anywhere),
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={"active_progress": None},
            last_error=str(e),
        )
        return {
            "source": "arbeitnow",
            "city": city,
            "city_targets": city_targets_list,
            "radius_km": int(radius_km or 0),
            "keywords": keywords or "",
            "allow_remote_anywhere": bool(allow_remote_anywhere),
            "fetched": total_fetched,
            "skipped": skipped,
            "created": created,
            "updated": updated,
            "errors": errors + 1,
            "soft_hidden": soft_hidden,
            "error_samples": error_samples,
            "ok": False,
            "error": str(e),
        }
    finally:
        db.close()
