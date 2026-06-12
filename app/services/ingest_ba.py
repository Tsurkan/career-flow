from __future__ import annotations

from datetime import datetime
import json
import logging
from typing import Any, Dict, Optional, Tuple, List

from app.config import settings
from app.db import SessionLocal
from app.models import Job
from app.services.application_context import is_deleted
from app.services.ba_settings import params_hash
from app.services.errors import log_ingest_error, make_ingest_error
from app.services.ingest_base import (
    apply_upsert_outcome_counts,
    upsert_with_savepoint_and_recovery,
)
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

BA_BASE = str(settings.ba_api_base or "").rstrip("/")
BA_API_KEY = "jobboerse-jobsuche"
BA_MAX_RESULTS_HARD = 10000
BA_MAX_PAGES_HARD = 400

LOGGER = logging.getLogger(__name__)


def _safe_get(d: Dict[str, Any], *keys, default=None):
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def _parse_iso_maybe(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _split_search_terms(value: str) -> List[str]:
    return split_or_terms(value)


def ba_total_pages(max_results: Any, page_size: int) -> int:
    try:
        total = int(max_results)
    except Exception:
        return 0
    if total <= 0 or page_size <= 0:
        return 0
    capped_total = min(total, BA_MAX_RESULTS_HARD)
    pages = (capped_total + page_size - 1) // page_size
    return min(pages, BA_MAX_PAGES_HARD)


def _extract_ba_fertigkeiten(item: Dict[str, Any]) -> List[str]:
    fert = _safe_get(item, "fertigkeiten", default=None)
    tags: List[str] = []
    if not isinstance(fert, list):
        return tags

    for x in fert:
        s: Optional[str] = None
        if isinstance(x, str):
            s = _to_str(x, 64)
        elif isinstance(x, dict):
            s = _to_str(x.get("bezeichnung") or x.get("name") or x.get("fertigkeit"), 64)
            if not s:
                for k in ("text", "label", "value", "beschreibung"):
                    if k in x:
                        s = _to_str(x.get(k), 64)
                        if s:
                            break
        else:
            s = _to_str(x, 64)

        if not s:
            continue
        s = s.strip().lower()
        if len(s) < 2:
            continue
        if s not in tags:
            tags.append(s)
        if len(tags) >= 50:
            break

    return tags


def _merge_tags(ba_tags: List[str], text_tags: List[str], limit: int = 50) -> List[str]:
    merged: List[str] = []
    for t in (ba_tags + text_tags):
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


def _parse_ba_job(item: Dict[str, Any], *, source: str = "ba") -> Dict[str, Any]:
    title = _to_str(_safe_get(item, "titel", default=None), 255) or "Ohne Titel"

    employer_name = _safe_get(item, "arbeitgeber", "name", default=None)
    if employer_name is None:
        employer_name = _safe_get(item, "arbeitgeber", default=None)
    company_name = _to_str(employer_name, 255) or "Unbekannt"

    city = _to_str(_safe_get(item, "arbeitsort", "ort", default=None), 128)
    plz = _to_str(_safe_get(item, "arbeitsort", "plz", default=None), 32)

    location_text = None
    if plz and city:
        location_text = f"{plz} {city}"
    elif city:
        location_text = city
    elif plz:
        location_text = plz

    external_id = _to_str(_safe_get(item, "refnr", default=None), 128)

    homeoffice = _safe_get(item, "homeoffice", default=None)
    is_remote = 1 if str(homeoffice).lower() in ("true", "1", "yes") else 0

    url = _safe_get(item, "externeUrl", default=None) or _safe_get(item, "url", default=None)
    url = _to_str(url, 1024)

    description_parts = []
    for key in (
        "stellenbeschreibung",
        "taetigkeitsbeschreibung",
        "aufgaben",
        "anforderungen",
        "arbeitgeberdarstellung",
    ):
        val = _to_str(_safe_get(item, key, default=None), None)
        if val:
            description_parts.append(val)
    description_raw = "\n\n".join(description_parts).strip()
    description = clean_html_text(description_raw)

    employment_type = _to_str(
        _safe_get(item, "arbeitszeitmodell", default=None)
        or _safe_get(item, "arbeitszeit", default=None),
        32,
    )
    beruf = _to_str(_safe_get(item, "beruf", default=None), 128)
    entry_date = _to_str(_safe_get(item, "eintrittsdatum", default=None), 64)
    modified_at = _to_str(_safe_get(item, "modifikationsTimestamp", default=None), 64)

    published_at = _parse_iso_maybe(
        _safe_get(item, "aktuelleVeroeffentlichungsdatum", default=None)
        or _safe_get(item, "veroeffentlichungsdatum", default=None)
        or _safe_get(item, "ersteVeroeffentlichungsdatum", default=None)
    )

    blob = f"{title}\n{company_name}\n{location_text or ''}\n{beruf or ''}\n{description}"

    ba_tags = _extract_ba_fertigkeiten(item)
    text_tags = extract_tags(blob)
    tags = _merge_tags(ba_tags, text_tags, limit=50)

    lang = guess_language(blob)
    seniority = guess_seniority(title)
    excluded = 1 if is_excluded(title) else 0
    score = _to_float(score_job(blob), 0.0)

    source_meta = {
        "beruf": beruf,
        "entry_date": entry_date,
        "modified_at": modified_at,
        "plz": plz,
        "city": city,
    }

    return {
        "source": source,
        "external_id": external_id,
        "title": title,
        "company_name": company_name,
        "company_city": city,
        "location_text": location_text,
        "country": "DE",
        "is_remote": is_remote,
        "url": url,
        "description_text": description if description else None,
        "description_html": description_raw if description_raw else None,
        "salary_text": None,
        "source_meta": source_meta,
        "language_guess": lang,
        "seniority_guess": seniority,
        "employment_type_guess": employment_type,
        "tags_json": json.dumps(tags, ensure_ascii=False) if tags else None,
        "score": score,
        "published_at": published_at,
        "is_excluded": excluded,
        "is_recruiter_guess": 0,
        "is_zeitarbeit_guess": 0,
        "is_pav_guess": 0,
    }


def _ba_search(params: Dict[str, Any]) -> Dict[str, Any]:
    headers = {
        "X-API-Key": BA_API_KEY,
        "Accept": "application/json",
        "User-Agent": "jobhunt/0.1 (python requests)",
    }
    resp = request_with_resilience(
        "GET",
        BA_BASE,
        params=params,
        headers=headers,
        timeout=30,
        max_retries=3,
    )
    if resp.status_code == 401:
        raise RuntimeError("BA API returned 401 Unauthorized. Header X-API-Key must be 'jobboerse-jobsuche'.")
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
    apply_default_detail_update(job, data)
    sync_ingested_job_score_fields(job)
    return job, UPSERT_UPDATED


def run_ba_ingest(
    city: str,
    radius_km: int,
    page_size: int = 200,
    days: int = 100,
    keywords: str = "",
    error_samples_limit: int = 5,
    *,
    source: str = "ba",
    extra_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    db = SessionLocal()
    now = _utcnow()
    source_key = (source or "ba").strip().lower() or "ba"

    created = 0
    updated = 0
    errors = 0
    total_fetched = 0
    total_fetched_raw = 0
    max_ergebnisse: Optional[int] = None
    error_samples: List[str] = []
    mapping_diag = init_mapping_diagnostics()

    sr = mark_source_run_started(db, source_key, now)

    try:
        apply_runtime_filter_terms(db)

        keyword_terms = _split_search_terms(keywords)
        if not keyword_terms:
            keyword_terms = [""]

        seen_external_ids: set[str] = set()
        max_ergebnisse_sum = 0
        max_ergebnisse_known = False
        terms_total = max(1, len(keyword_terms))
        save_active_progress(
            db,
            sr,
            pct=0,
            detail="starting",
            terms_done=0,
            terms_total=terms_total,
        )

        for term_index, keyword_term in enumerate(keyword_terms, start=1):
            total_pages = 0
            page = 1
            while True:
                raise_if_source_run_cancelled(db, sr)
                params = {
                    "page": page,
                    "size": page_size,
                    # angebotsart: 1=ARBEIT; 2=SELBSTAENDIGKEIT; 4=AUSBILDUNG/Duales Studium; 34=Praktikum/Trainee
                    "angebotsart": 1,
                    "veroeffentlichtseit": max(0, min(int(days), 100)),
                    # "zeitarbeit": "false",
                }
                if city:
                    params["wo"] = city
                if radius_km and city:
                    params["umkreis"] = radius_km
                if keyword_term:
                    params["was"] = keyword_term
                if extra_params:
                    for extra_key, extra_value in extra_params.items():
                        key_name = str(extra_key or "").strip()
                        if not key_name or extra_value is None:
                            continue
                        params[key_name] = extra_value
                data = _ba_search(params)

                if page == 1:
                    try:
                        max_term = int(data.get("maxErgebnisse"))
                    except Exception:
                        max_term = None
                    if max_term is not None:
                        max_ergebnisse_known = True
                        max_ergebnisse_sum += max_term
                    total_pages = ba_total_pages(max_term, page_size)

                stellen = data.get("stellenangebote") or data.get("stellenAngebote") or []
                if not isinstance(stellen, list):
                    stellen = []

                if not stellen:
                    break

                total_fetched_raw += len(stellen)

                page_items_total = max(1, len(stellen))
                for item_index, item in enumerate(stellen, start=1):
                    if item_index == 1 or (item_index % 25) == 0:
                        raise_if_source_run_cancelled(db, sr)
                    try:
                        normalized = _parse_ba_job(item, source=source_key)

                        ext = (normalized.get("external_id") or "").strip()
                        if ext:
                            ext_key = ext.lower()
                            if ext_key in seen_external_ids:
                                continue
                            seen_external_ids.add(ext_key)
                        total_fetched += 1
                        observe_mapping_row(mapping_diag, normalized)
                        outcome = upsert_with_savepoint_and_recovery(
                            db,
                            normalized=normalized,
                            upsert_job_fn=_upsert_job,
                            now_fn=_utcnow,
                            source=source_key,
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
                                source=source_key,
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

                    if total_pages:
                        within_term_live = min(
                            1.0,
                            (float(page - 1) + (float(item_index) / float(page_items_total)))
                            / float(max(1, total_pages)),
                        )
                    elif total_fetched_raw > 0:
                        within_term_live = min(
                            0.95,
                            (float(page - 1) + (float(item_index) / float(page_items_total)))
                            / 10.0,
                        )
                    else:
                        within_term_live = 0.0
                    if item_index == 1 or item_index == page_items_total or (item_index % 25) == 0:
                        pct_live = int(
                            round(
                                100.0
                                * (
                                    (float(term_index - 1) + within_term_live)
                                    / float(max(1, terms_total))
                                )
                            )
                        )
                        detail_live = f"term {term_index}/{terms_total} page {page}"
                        if keyword_term:
                            detail_live += f": {keyword_term}"
                        save_active_progress(
                            db,
                            sr,
                            pct=pct_live,
                            detail=detail_live,
                            terms_done=term_index - 1,
                            terms_total=terms_total,
                        )

                db.commit()
                within_term = 0.0
                if total_pages:
                    within_term = min(1.0, float(page) / float(max(1, total_pages)))
                elif total_fetched_raw > 0:
                    within_term = min(0.95, float(page) / 10.0)
                pct = int(
                    round(
                        100.0
                        * (
                            (float(term_index - 1) + within_term)
                            / float(max(1, terms_total))
                        )
                    )
                )
                detail = f"term {term_index}/{terms_total} page {page}"
                if keyword_term:
                    detail += f": {keyword_term}"
                save_active_progress(
                    db,
                    sr,
                    pct=pct,
                    detail=detail,
                    terms_done=term_index - 1,
                    terms_total=terms_total,
                )
                if total_pages and page >= total_pages:
                    break
                if total_fetched_raw >= BA_MAX_RESULTS_HARD:
                    break
                page += 1

            save_active_progress(
                db,
                sr,
                pct=int(round(100.0 * term_index / float(max(1, terms_total)))),
                detail=f"term {term_index}/{terms_total} done",
                terms_done=term_index,
                terms_total=terms_total,
            )
            raise_if_source_run_cancelled(db, sr)

        max_ergebnisse = max_ergebnisse_sum if max_ergebnisse_known else None

        params_hash_value = params_hash(city, radius_km, keywords)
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
        stats["fetched_raw"] = int(total_fetched_raw)

        cursor_updates = {
            "city": city,
            "radius_km": radius_km,
            "page_size": page_size,
            "days": int(days),
            "keywords": keywords or "",
            "keyword_terms": keyword_terms,
            "max_ergebnisse": max_ergebnisse,
            "last_params_hash": params_hash_value,
        }
        if extra_params:
            cursor_updates["extra_params"] = dict(extra_params)
        if int(days) >= int(settings.ba_max_days):
            cursor_updates["last_full_scan_at"] = _utcnow().isoformat(timespec="seconds")

        finalize_source_run(
            db,
            sr=sr,
            source=source_key,
            started_at=now,
            finished_at=finished_at,
            ok=True,
            stats=stats,
            params={
                "city": city,
                "radius_km": radius_km,
                "page_size": page_size,
                "days": int(days),
                "keywords": keywords or "",
                "keyword_terms": keyword_terms,
                "extra_params": dict(extra_params or {}),
            },
            cursor_updates={**cursor_updates, "active_progress": None},
            last_error=None if errors == 0 else "; ".join(error_samples[:3]),
        )

        return {
            "source": source_key,
            "city": city,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "fetched_raw": total_fetched_raw,
            "created": created,
            "updated": updated,
            "errors": errors,
            "error_samples": error_samples,
            "maxErgebnisse": max_ergebnisse,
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
        stats["fetched_raw"] = int(total_fetched_raw)
        finalize_source_run(
            db,
            sr=sr,
            source=source_key,
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "city": city,
                "radius_km": radius_km,
                "page_size": page_size,
                "days": days,
                "keywords": keywords or "",
                "extra_params": dict(extra_params or {}),
            },
            cursor_updates={"active_progress": None},
            last_error=None,
        )
        return {
            "source": source_key,
            "city": city,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "fetched_raw": total_fetched_raw,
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
                source=source_key,
                stage="run_ba_ingest",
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
        stats["fetched_raw"] = int(total_fetched_raw)
        finalize_source_run(
            db,
            sr=sr,
            source=source_key,
            started_at=now,
            finished_at=finished_at,
            ok=False,
            stats=stats,
            params={
                "city": city,
                "radius_km": radius_km,
                "page_size": page_size,
                "days": int(days),
                "keywords": keywords or "",
                "keyword_terms": keyword_terms if 'keyword_terms' in locals() else _split_search_terms(keywords),
                "extra_params": dict(extra_params or {}),
            },
            cursor_updates={"active_progress": None},
            last_error=str(e),
        )
        return {
            "source": source_key,
            "city": city,
            "radius_km": radius_km,
            "fetched": total_fetched,
            "fetched_raw": total_fetched_raw,
            "created": created,
            "updated": updated,
            "errors": errors + 1,
            "error_samples": error_samples,
            "maxErgebnisse": max_ergebnisse,
            "ok": False,
            "error": str(e),
        }
    finally:
        db.close()
