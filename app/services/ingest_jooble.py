from __future__ import annotations

from datetime import datetime
import hashlib
import json
import logging
import re
from typing import Any, Dict, Optional, Tuple, List

from app.config import settings
from app.db import SessionLocal
from app.models import Job
from app.services.application_context import is_deleted
from app.services.errors import log_ingest_error, make_ingest_error
from app.services.ingest_base import (
    apply_upsert_outcome_counts,
    upsert_with_savepoint_and_recovery,
)
from app.services.source_meta import merge_source_meta_json
from app.services.http_resilience import request_with_resilience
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
from app.services.text_clean import clean_html_text


JOOBLE_ALLOWED_RADIUS_KM = [0, 4, 8, 16, 26, 40, 80]
LOGGER = logging.getLogger(__name__)


def _jooble_base_url() -> str:
    base = _to_str(getattr(settings, "jooble_api_base", None), 512)
    if not base:
        return "https://de.jooble.org/api"
    return base.rstrip("/")


def _params_hash(keywords: str, location: str, radius_km: int, page_size: int) -> str:
    key = f"{keywords}|{location}|{radius_km}|{page_size}".lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _parse_iso_any(s: Any) -> Optional[datetime]:
    if not s:
        return None
    text = str(s).strip()
    if not text:
        return None

    if text.endswith("Z"):
        text = text[:-1]

    # Drop timezone, keep naive UTC-ish timestamp
    for sep in ("+", "-"):
        if sep in text[10:]:
            text = text.split(sep, 1)[0]
            break

    if "." in text:
        date_part, frac = text.split(".", 1)
        frac = re.match(r"\d+", frac or "")
        frac_digits = frac.group(0) if frac else ""
        frac_digits = (frac_digits + "000000")[:6]
        text = f"{date_part}.{frac_digits}"

    try:
        return datetime.fromisoformat(text)
    except Exception:
        return None


def _normalize_radius_km(radius_km: int) -> int:
    if radius_km in JOOBLE_ALLOWED_RADIUS_KM:
        return radius_km
    try:
        val = int(radius_km)
    except Exception:
        return 0
    return min(JOOBLE_ALLOWED_RADIUS_KM, key=lambda x: abs(x - val))


def _guess_remote(*parts: Optional[str]) -> int:
    text = " ".join([p or "" for p in parts]).lower()
    if re.search(r"\b(remote|home\s*office|homeoffice|work\s*from\s*home)\b", text):
        return 1
    return 0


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


def _is_probably_truncated(text: Optional[str]) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    tail = s[-6:].lower()
    return s.endswith("...") or s.endswith("…") or ("-..." in tail)


def _parse_jooble_job(item: Dict[str, Any]) -> Dict[str, Any]:
    title = _to_str(item.get("title"), 255) or "Ohne Titel"
    company_name = _to_str(item.get("company"), 255) or "Unbekannt"
    location = _to_str(item.get("location"), 255)
    city = _extract_city(location)
    snippet_raw = _to_str(item.get("snippet"), None) or ""
    snippet = clean_html_text(snippet_raw)
    url = _to_str(item.get("link"), 1024)
    external_id = _to_str(item.get("id"), 128)
    updated = _parse_iso_any(item.get("updated"))
    employment_type = _to_str(item.get("type"), 32)
    salary_text = _to_str(item.get("salary"), 255)
    source_site = _to_str(item.get("source"), 255)
    is_remote = _guess_remote(location, snippet, employment_type)

    blob = f"{title}\n{company_name}\n{location or ''}\n{snippet}"
    tags = extract_tags(blob)

    lang = guess_language(blob)
    seniority = guess_seniority(title)
    excluded = 1 if is_excluded(title) else 0
    score = _to_float(score_job(blob), 0.0)

    source_meta = {}
    if salary_text:
        source_meta["salary_text"] = salary_text
    if source_site:
        source_meta["source_site"] = source_site

    return {
        "source": "jooble",
        "external_id": external_id,
        "title": title,
        "company_name": company_name,
        "company_city": city,
        "location_text": location,
        "country": "DE",
        "is_remote": is_remote,
        "url": url,
        "description_text": snippet if snippet else None,
        "description_html": snippet_raw if snippet_raw else None,
        "salary_text": salary_text,
        "source_meta": source_meta or None,
        "language_guess": lang,
        "seniority_guess": seniority,
        "employment_type_guess": employment_type,
        "tags_json": json.dumps(tags, ensure_ascii=False) if tags else None,
        "score": score,
        "published_at": updated,
        "is_excluded": excluded,
        "is_recruiter_guess": 0,
        "is_zeitarbeit_guess": 0,
        "is_pav_guess": 0,
    }


def _jooble_search(api_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_jooble_base_url()}/{api_key}"
    headers = {
        "Accept": "application/json",
        "User-Agent": "jobhunt/0.1 (python requests)",
    }
    resp = request_with_resilience(
        "POST",
        url,
        json_body=payload,
        headers=headers,
        timeout=30,
        max_retries=3,
    )
    if resp.status_code in (401, 403):
        details = (resp.text or "").strip().replace("\n", " ")
        if len(details) > 240:
            details = details[:240] + "..."
        if details:
            raise RuntimeError(f"Jooble API access denied ({resp.status_code}): {details}")
        raise RuntimeError("Jooble API access denied. Check API key.")
    resp.raise_for_status()
    return resp.json()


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

    new_desc = data.get("description_text")
    if new_desc:
        old_desc = job.description_text or ""
        if not old_desc:
            job.description_text = new_desc
        else:
            old_trunc = _is_probably_truncated(old_desc)
            new_trunc = _is_probably_truncated(new_desc)
            if (not new_trunc and old_trunc) or (
                len(new_desc) > len(old_desc) and (not new_trunc or old_trunc)
            ):
                job.description_text = new_desc

    new_html = data.get("description_html")
    if new_html:
        old_html = job.description_html or ""
        if not old_html or len(new_html) > len(old_html):
            job.description_html = new_html
    if data.get("salary_text"):
        job.salary_text = data["salary_text"]
    if data.get("source_meta"):
        job.source_meta_json = merge_source_meta_json(
            job.source_meta_json,
            data["source"],
            data.get("source_meta"),
        )
    sync_ingested_job_score_fields(job)
    return job, UPSERT_UPDATED


def run_jooble_ingest(
    keywords: str,
    location: str,
    radius_km: int,
    page_size: int,
    max_pages: int,
    api_key: Optional[str] = None,
    error_samples_limit: int = 5,
) -> Dict[str, Any]:
    db = SessionLocal()
    now = _utcnow()

    created = 0
    updated = 0
    errors = 0
    total_fetched = 0
    total_count: Optional[int] = None
    error_samples: List[str] = []
    mapping_diag = init_mapping_diagnostics()

    sr = mark_source_run_started(db, "jooble", now)

    api_key = api_key or settings.jooble_api_key
    api_key = _to_str(api_key, 256) or ""
    if not api_key:
        missing_key_error = "Jooble API key missing (set JOOBLE_API_KEY)."
        finished_at = _utcnow()
        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=0,
            created=0,
            updated=0,
            skipped=0,
            errors=1,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        finalize_source_run(
            db,
            sr=sr,
            source="jooble",
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "keywords": keywords or "",
                "location": location or "",
                "radius_km": radius_km,
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={"active_progress": None},
            last_error=missing_key_error,
        )
        db.close()
        return {
            "source": "jooble",
            "keywords": keywords,
            "location": location,
            "radius_km": radius_km,
            "fetched": 0,
            "created": 0,
            "updated": 0,
            "errors": 1,
            "error_samples": [missing_key_error],
            "totalCount": 0,
            "ok": False,
            "error": missing_key_error,
        }

    radius_km = _normalize_radius_km(radius_km)

    try:
        apply_runtime_filter_terms(db)
        save_active_progress(db, sr, pct=0, detail="starting")

        total_pages = 0
        page = 1
        while True:
            raise_if_source_run_cancelled(db, sr)
            payload: Dict[str, Any] = {
                "keywords": keywords or "",
                "location": location or "",
                "radius": str(radius_km),
                "page": str(page),
                "ResultOnPage": int(page_size),
            }

            data = _jooble_search(api_key, payload)
            if total_count is None:
                try:
                    total_count = int(data.get("totalCount") or 0)
                except Exception:
                    total_count = None
                if total_count is not None and page_size > 0:
                    total_pages = (total_count + page_size - 1) // page_size
                else:
                    total_pages = 0

            jobs = data.get("jobs") or []
            if not isinstance(jobs, list):
                jobs = []
            if not jobs:
                break

            total_fetched += len(jobs)

            page_items_total = max(1, len(jobs))
            progress_total = max(1, total_pages or max_pages or (page + 1))
            for item_index, item in enumerate(jobs, start=1):
                try:
                    normalized = _parse_jooble_job(item)
                    observe_mapping_row(mapping_diag, normalized)
                    outcome = upsert_with_savepoint_and_recovery(
                        db,
                        normalized=normalized,
                        upsert_job_fn=_upsert_job,
                        now_fn=_utcnow,
                        source="jooble",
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
                            source="jooble",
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
            if total_pages and page >= total_pages:
                break
            if max_pages and page >= max_pages:
                break
            page += 1

        finished_at = _utcnow()
        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=total_fetched,
            created=created,
            updated=updated,
            skipped=0,
            errors=errors,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        finalize_source_run(
            db,
            sr=sr,
            source="jooble",
            started_at=now,
            finished_at=finished_at,
            ok=True,
            stats=stats,
            params={
                "keywords": keywords or "",
                "location": location or "",
                "radius_km": radius_km,
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={
                "keywords": keywords or "",
                "location": location or "",
                "radius_km": radius_km,
                "page_size": int(page_size),
                "max_pages": int(max_pages),
                "total_count": total_count,
                "active_progress": None,
                "last_params_hash": _params_hash(
                    keywords or "",
                    location or "",
                    radius_km,
                    int(page_size),
                ),
            },
            last_error=None if errors == 0 else "; ".join(error_samples[:3]),
        )

        return {
            "source": "jooble",
            "keywords": keywords,
            "location": location,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "created": created,
            "updated": updated,
            "errors": errors,
            "error_samples": error_samples,
            "totalCount": total_count,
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
            skipped=0,
            errors=errors,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        finalize_source_run(
            db,
            sr=sr,
            source="jooble",
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "keywords": keywords or "",
                "location": location or "",
                "radius_km": radius_km,
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={"active_progress": None},
            last_error=None,
        )
        return {
            "source": "jooble",
            "keywords": keywords,
            "location": location,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "created": created,
            "updated": updated,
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
                source="jooble",
                stage="run_jooble_ingest",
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
            skipped=0,
            errors=errors + 1,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag))
        finalize_source_run(
            db,
            sr=sr,
            source="jooble",
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "keywords": keywords or "",
                "location": location or "",
                "radius_km": radius_km,
                "page_size": int(page_size),
                "max_pages": int(max_pages),
            },
            cursor_updates={"active_progress": None},
            last_error=str(e),
        )
        return {
            "source": "jooble",
            "keywords": keywords,
            "location": location,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "created": created,
            "updated": updated,
            "errors": errors + 1,
            "error_samples": error_samples,
            "totalCount": total_count,
            "ok": False,
            "error": str(e),
        }
    finally:
        db.close()
