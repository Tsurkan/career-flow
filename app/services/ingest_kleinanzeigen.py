from __future__ import annotations

from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import logging
import re
import time
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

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
from app.services.ingest_run_finalize import finalize_source_run
from app.services.ingest_mapping_quality import (
    finalize_mapping_diagnostics,
    init_mapping_diagnostics,
    observe_mapping_row,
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
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.scoring import (
    extract_tags,
    guess_language,
    guess_seniority,
    is_excluded,
    score_job,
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
from app.services.term_parsing import split_or_terms
from app.services.text_clean import clean_html_text


KLEINANZEIGEN_BASE = str(settings.kleinanzeigen_base_url or "").rstrip("/")
KLEINANZEIGEN_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:109.0) Gecko/20100101"
)
KLEINANZEIGEN_PAGE_DELAY_SEC = 1.0
KLEINANZEIGEN_FAIL_DELAY_SEC = 61.0
KLEINANZEIGEN_CONSECUTIVE_KNOWN_STOP = 5
KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT = max(
    1,
    int(getattr(settings, "kleinanzeigen_uncounted_page_limit", 100) or 100),
)
KLEINANZEIGEN_ALLOWED_RADIUS = [5, 10, 20, 30, 50, 100, 150, 200]
KLEINANZEIGEN_CATEGORY_CODE = 102
KLEINANZEIGEN_UNKNOWN_COMPANY = "NaN"
LOGGER = logging.getLogger(__name__)


def _strip_tags(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = unescape(text).replace("\u200b", "")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _norm_umlaut(s: str) -> str:
    out = (s or "")
    out = out.replace(chr(223), "ss")
    out = out.replace(chr(228), "ae")
    out = out.replace(chr(246), "oe")
    out = out.replace(chr(252), "ue")
    out = out.replace(chr(196), "ae")
    out = out.replace(chr(214), "oe")
    out = out.replace(chr(220), "ue")
    return out


def _slugify_segment(value: str) -> str:
    t = _norm_umlaut((value or "").strip().lower())
    t = re.sub(r"[^\w\s-]", " ", t)
    t = re.sub(r"\s+", "-", t).strip("-")
    return quote_plus(t, safe="-")


def _lookup_key(value: str) -> str:
    t = _norm_umlaut((value or "").strip().lower())
    t = re.sub(r"[^\w\s-]", " ", t)
    t = re.sub(r"[-\s]+", "", t)
    return t


def _load_city_code_index(cities_file: Optional[str]) -> dict[str, tuple[str, int]]:
    """
    Preferred format:
      { "bensheim": 4767, "frankfurt-am-main": 1178 }
    """
    if not cities_file:
        return {}
    path = Path(str(cities_file)).expanduser()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}

    out: dict[str, tuple[str, int]] = {}

    for raw_city, raw_code in payload.items():
        if isinstance(raw_code, (int, float)) or (
            isinstance(raw_code, str) and raw_code.strip().isdigit()
        ):
            city_slug = _slugify_segment(str(raw_city))
            if not city_slug:
                continue
            try:
                code = int(raw_code)
            except Exception:
                continue
            out[_lookup_key(str(raw_city))] = (city_slug, code)
    return out


def load_city_code_index(cities_file: Optional[str]) -> dict[str, tuple[str, int]]:
    return _load_city_code_index(cities_file)


def resolve_city_entry(
    city_name: str,
    city_code_index: dict[str, tuple[str, int]],
) -> Optional[tuple[str, int]]:
    key = _lookup_key(city_name)
    if key and key in city_code_index:
        return city_code_index[key]
    slug = _slugify_segment(city_name)
    if not slug:
        return None
    slug_key = _lookup_key(slug.replace("-", " "))
    if slug_key in city_code_index:
        return city_code_index[slug_key]
    return None


def normalize_radius(radius_km: int | None) -> Optional[int]:
    try:
        val = int(radius_km or 0)
    except Exception:
        return None
    if val <= 0:
        return None
    return min(KLEINANZEIGEN_ALLOWED_RADIUS, key=lambda x: abs(x - val))


def build_search_url(
    *,
    keyword: Optional[str],
    city_slug: Optional[str],
    city_code: Optional[int],
    radius_km: Optional[int],
    page: int,
) -> str:
    """
    URL contract agreed for jobs:
    - city + no keyword: /s-jobs/{city_slug}/c102l{city_code}[r{radius}]
    - city + keyword:    /s-jobs/{city_slug}/{keyword_slug}/k0c102l{city_code}[r{radius}]
    - DE + no keyword:   /s-jobs/c102
    - DE + keyword:      /s-jobs/{keyword_slug}/k0c102
    """
    keyword_slug = _slugify_segment(keyword or "")
    city_slug_norm = _slugify_segment(city_slug or "")

    if city_slug_norm and city_code:
        tail = (
            f"{city_slug_norm}/{keyword_slug}/k0c{KLEINANZEIGEN_CATEGORY_CODE}l{int(city_code)}"
            if keyword_slug
            else f"{city_slug_norm}/c{KLEINANZEIGEN_CATEGORY_CODE}l{int(city_code)}"
        )
        if radius_km:
            tail += f"r{int(radius_km)}"
    else:
        tail = (
            f"{keyword_slug}/k0c{KLEINANZEIGEN_CATEGORY_CODE}"
            if keyword_slug
            else f"c{KLEINANZEIGEN_CATEGORY_CODE}"
        )

    if page <= 1:
        return f"{KLEINANZEIGEN_BASE}/s-jobs/{tail}"
    return f"{KLEINANZEIGEN_BASE}/s-jobs/seite:{int(page)}/{tail}"


def _extract_city(location: Optional[str]) -> Optional[str]:
    text = _to_str(location, 255) or ""
    if not text:
        return None
    text = unescape(text).replace("\u200b", "").replace("\xad", "")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^\d{4,5}\s+", "", text)
    return _to_str(text, 128) if text else None


def _parse_posted_at(text: str, now: datetime) -> Optional[datetime]:
    value = (text or "").strip()
    if not value:
        return None

    low = value.lower()
    tm = re.search(r"(\d{1,2}):(\d{2})", value)
    hour = int(tm.group(1)) if tm else 0
    minute = int(tm.group(2)) if tm else 0

    if "heute" in low:
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if "gestern" in low:
        base = now - timedelta(days=1)
        return base.replace(hour=hour, minute=minute, second=0, microsecond=0)

    dm = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", value)
    if not dm:
        return None
    try:
        return datetime(
            year=int(dm.group(3)),
            month=int(dm.group(2)),
            day=int(dm.group(1)),
            hour=hour,
            minute=minute,
        )
    except Exception:
        return None


def _extract_articles(html: str) -> list[str]:
    text = html or ""
    spans: list[tuple[int, str]] = []
    for pattern in (
        r"<article\b[^>]*\bclass\s*=\s*([\"'])[^\"']*\baditem\b[^\"']*\1[^>]*>[\s\S]*?</article>",
        r"<article\b[^>]*\bdata-adid\s*=\s*([\"'])?\d+\1?[^>]*>[\s\S]*?</article>",
    ):
        for m in re.finditer(pattern, text, flags=re.IGNORECASE):
            spans.append((int(m.start()), m.group(0)))
    if not spans:
        return []
    spans.sort(key=lambda item: item[0])
    out: list[str] = []
    seen: set[str] = set()
    for _, block in spans:
        if block in seen:
            continue
        seen.add(block)
        out.append(block)
    return out


def _has_next_page(html: str) -> bool:
    text = html or ""
    if re.search(
        r"<a\b[^>]*\brel\s*=\s*([\"'])next\1[^>]*\bhref\s*=\s*([\"'])[^\"']+\2",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    if re.search(
        r"<a\b[^>]*\bhref\s*=\s*([\"'])[^\"']+\1[^>]*\brel\s*=\s*([\"'])next\2",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    if re.search(
        r"<a\b[^>]*\bclass\s*=\s*([\"'])[^\"']*pagination-next[^\"']*\1[^>]*\bhref\s*=\s*([\"'])[^\"']+\2",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    if re.search(
        r"<a\b[^>]*\baria-label\s*=\s*([\"'])[^\"']*(next|weiter|naechste)[^\"']*\1[^>]*\bhref\s*=\s*([\"'])[^\"']+\3",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    return False


def _extract_total_pages(html: str) -> Optional[int]:
    """
    Parse counters like "1 - 25 von 46 Jobs".
    """
    text = re.sub(r"\s+", " ", unescape(html or "")).replace("–", "-")
    m = re.search(
        r"\b(\d{1,3})\s*-\s*(\d{1,3})\s*von\s*([\d\.\s]+)\s+jobs?\b",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        try:
            start_n = int(m.group(1))
            end_n = int(m.group(2))
            total_n = int(re.sub(r"[^\d]", "", m.group(3)))
        except Exception:
            return None
        if total_n <= 0:
            return None
        per_page = max(1, (end_n - start_n + 1))
        return max(1, int(math.ceil(total_n / float(per_page))))

    m2 = re.search(r"\bseite\s+\d{1,3}\s+von\s+(\d{1,4})\b", text, flags=re.IGNORECASE)
    if m2:
        try:
            return max(1, int(m2.group(1)))
        except Exception:
            return None

    page_nums = re.findall(r"/s-jobs/seite:(\d{1,4})/", html or "", flags=re.IGNORECASE)
    if page_nums:
        try:
            return max(int(x) for x in page_nums)
        except Exception:
            return None
    return None


def _fetch_search_html(url: str) -> str:
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "User-Agent": KLEINANZEIGEN_USER_AGENT,
    }
    try:
        resp = request_with_resilience(
            "GET",
            url,
            headers=headers,
            timeout=25,
            max_retries=0,
        )
        resp.raise_for_status()
        return resp.text or ""
    except Exception:
        time.sleep(KLEINANZEIGEN_FAIL_DELAY_SEC)
        resp = request_with_resilience(
            "GET",
            url,
            headers=headers,
            timeout=25,
            max_retries=0,
        )
        resp.raise_for_status()
        return resp.text or ""


def _parse_article(article_html: str, now: datetime) -> Optional[dict[str, Any]]:
    def _first_group(patterns: list[str], max_len: int = 1024) -> str:
        for pattern in patterns:
            m = re.search(pattern, article_html, flags=re.IGNORECASE | re.DOTALL)
            if m:
                value = _to_str(m.group(m.lastindex or 1), max_len) or ""
                if value:
                    return value
        return ""

    adid = _to_str(
        _first_group(
            [
                r"\bdata-adid\s*=\s*(?:[\"'])(\d+)(?:[\"'])",
                r"\bdata-adid\s*=\s*(\d+)",
                r"\bid\s*=\s*(?:[\"'])aditem[_-](\d+)(?:[\"'])",
                r"/(\d{6,})(?:[-/?#]|$)",
            ],
            max_len=128,
        ),
        128,
    )
    href = _to_str(
        _first_group(
            [
                r"\bdata-href\s*=\s*(?:[\"'])([^\"']+)(?:[\"'])",
                r"<h2[^>]*>\s*<a[^>]*\bhref\s*=\s*(?:[\"'])([^\"']+)(?:[\"'])",
                r"<a[^>]*\bhref\s*=\s*(?:[\"'])(/s-anzeige/[^\"']+)(?:[\"'])",
            ],
        ),
        1024,
    )
    title = _strip_tags(
        _first_group(
            [
                r"<h2[^>]*>\s*<a[^>]*>([\s\S]*?)</a>",
                r"<a[^>]*class\s*=\s*(?:[\"'])[^\"']*aditem-main--middle--title[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</a>",
            ],
        )
    )
    location_text = _strip_tags(
        _first_group(
            [
                r"icon-pin-gray[\s\S]*?</i>\s*([^<\n]+)",
                r"<div[^>]*class\s*=\s*(?:[\"'])[^\"']*aditem-main--top--left[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</div>",
            ],
        )
    )
    posted_text = _strip_tags(
        _first_group(
            [
                r"icon-calendar-open[\s\S]*?</i>\s*([^<\n]+)",
                r"<div[^>]*class\s*=\s*(?:[\"'])[^\"']*(?:aditem-main--top--right|date)[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</div>",
            ],
        )
    )
    description_raw = _strip_tags(
        _first_group(
            [
                r"<p[^>]*class\s*=\s*(?:[\"'])[^\"']*aditem-main--middle--description[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</p>",
                r"<p[^>]*class\s*=\s*(?:[\"'])[^\"']*description[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</p>",
            ],
        )
    )
    seller = _strip_tags(
        _first_group(
            [
                r"<div[^>]*class\s*=\s*(?:[\"'])[^\"']*text-module-oneline[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</div>",
                r"<div[^>]*class\s*=\s*(?:[\"'])[^\"']*(?:aditem-main--info|aditem-main--bottom)[^\"']*(?:[\"'])[^>]*>([\s\S]*?)</div>",
            ],
        )
    )
    seller = re.sub(r"\bPRO\b", "", seller, flags=re.IGNORECASE)
    seller = re.sub(r"\s+", " ", seller).strip()

    if not adid or not href or not title:
        return None

    url = href if href.startswith("http") else f"{KLEINANZEIGEN_BASE}{href}"
    city = _extract_city(location_text)
    # Keep company unknown at ingest stage; reliable company/contact comes from detail enrich.
    company_name = KLEINANZEIGEN_UNKNOWN_COMPANY
    description = clean_html_text(description_raw)
    blob_company = _to_str(seller, 255) or company_name
    blob = f"{title}\n{blob_company}\n{location_text}\n{description}"
    tags = extract_tags(blob)
    published_at = _parse_posted_at(posted_text, now)
    is_remote = (
        1
        if re.search(
            r"\b(remote|homeoffice|home office|hybrid)\b",
            blob,
            flags=re.IGNORECASE,
        )
        else 0
    )

    source_meta: dict[str, Any] = {
        "ad_id": adid,
        "posted_text": posted_text,
    }
    if seller:
        source_meta["seller"] = seller
    else:
        source_meta["company_missing"] = True

    return {
        "source": "kleinanzeigen",
        "external_id": adid,
        "title": _to_str(title, 255) or "Ohne Titel",
        "company_name": company_name,
        "company_city": city,
        "location_text": _to_str(location_text, 255),
        "country": "DE",
        "is_remote": is_remote,
        "url": _to_str(url, 1024),
        "description_text": description or None,
        "description_html": description_raw or None,
        "salary_text": None,
        "source_meta": source_meta,
        "language_guess": guess_language(blob),
        "seniority_guess": guess_seniority(title),
        "employment_type_guess": None,
        "tags_json": json.dumps(tags, ensure_ascii=False) if tags else None,
        "score": _to_float(score_job(blob), 0.0),
        "published_at": published_at,
        "is_excluded": 1 if is_excluded(title) else 0,
        "is_recruiter_guess": 0,
        "is_zeitarbeit_guess": 0,
        "is_pav_guess": 0,
    }


def _upsert_job(db, data: Dict[str, Any]) -> Tuple[Optional[Job], str]:
    now = _utcnow()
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
        is_remote=int(data.get("is_remote") or 0),
        score=_to_float(data.get("score"), float(job.score or 0.0)),
        now=now,
    )
    apply_default_detail_update(job, data)
    sync_ingested_job_score_fields(job)
    return job, UPSERT_UPDATED


def run_kleinanzeigen_ingest(
    *,
    keywords: str,
    city: str,
    radius_km: int = 0,
    cities_file: Optional[str] = None,
    allow_remote_anywhere: bool = True,
    error_samples_limit: int = 5,
) -> Dict[str, Any]:
    db = SessionLocal()
    now = _utcnow()
    sr = mark_source_run_started(db, "kleinanzeigen", now)

    created = 0
    updated = 0
    errors = 0
    total_fetched = 0
    error_samples: List[str] = []
    mapping_diag = init_mapping_diagnostics()

    city_raw = (city or "").strip()

    keyword_terms = split_or_terms(keywords or "", lowercase=True, min_len=2)
    query_terms: list[Optional[str]] = []
    for t in keyword_terms:
        term = (t or "").strip()
        if term and term not in query_terms:
            query_terms.append(term)
    if not query_terms:
        query_terms = [None]

    city_code_index: dict[str, tuple[str, int]] = {}
    scan_specs: list[tuple[Optional[str], Optional[str], Optional[int], Optional[int]]] = []
    rounded_radius: Optional[int] = normalize_radius(radius_km)
    city_resolution = "de"
    if city_raw:
        city_code_index = _load_city_code_index(cities_file)
        resolved_city_entry = resolve_city_entry(city_raw, city_code_index)
        if resolved_city_entry:
            city_resolution = "city"
            for term in query_terms:
                city_slug, city_code = resolved_city_entry
                scan_specs.append((term, city_slug, city_code, rounded_radius))
        else:
            for term in query_terms:
                scan_specs.append((term, None, None, None))
    else:
        for term in query_terms:
            scan_specs.append((term, None, None, None))

    if not scan_specs:
        scan_specs.append((None, None, None, None))

    ok = True
    fatal_error = ""
    seen_external_ids: set[str] = set()
    scopes_total = len(scan_specs)
    scopes_done = 0

    try:
        apply_runtime_filter_terms(db)
        save_active_progress(
            db,
            sr,
            pct=0,
            detail="starting",
            scopes_done=scopes_done,
            scopes_total=scopes_total,
        )

        for keyword, city_slug, city_code, radius in scan_specs:
            page = 1
            pages_from_counter: Optional[int] = None
            consecutive_known = 0

            while True:
                raise_if_source_run_cancelled(db, sr)
                if pages_from_counter is None and page > KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT:
                    break

                search_url = build_search_url(
                    keyword=keyword,
                    city_slug=city_slug,
                    city_code=city_code,
                    radius_km=radius,
                    page=page,
                )
                try:
                    html = _fetch_search_html(search_url)
                except Exception as e:
                    errors += 1
                    if len(error_samples) < error_samples_limit:
                        error_samples.append(f"fetch {search_url}: {type(e).__name__}: {e}")
                    break

                articles = _extract_articles(html)
                has_next = _has_next_page(html)
                if page == 1:
                    pages_from_counter = _extract_total_pages(html)
                if not articles:
                    break

                page_created = 0
                page_updated = 0

                page_items_total = max(1, len(articles))
                for item_index, art in enumerate(articles, start=1):
                    parsed = _parse_article(art, now)
                    if not parsed:
                        continue

                    ext = _to_str(parsed.get("external_id"), 128) or ""
                    if ext and ext in seen_external_ids:
                        continue
                    if ext:
                        seen_external_ids.add(ext)
                    observe_mapping_row(mapping_diag, parsed)

                    total_fetched += 1

                    try:
                        outcome = upsert_with_savepoint_and_recovery(
                            db,
                            normalized=parsed,
                            upsert_job_fn=_upsert_job,
                            now_fn=_utcnow,
                            source="kleinanzeigen",
                            run_id=getattr(sr, "id", ""),
                            stage="item_upsert",
                            rollback_on_integrity=False,
                            rollback_on_exception=False,
                            commit_on_recovered_update=False,
                        )
                        prev_created, prev_updated = created, updated
                        created, updated, errors = apply_upsert_outcome_counts(
                            outcome,
                            created=created,
                            updated=updated,
                            errors=errors,
                            error_samples=error_samples,
                            error_samples_limit=error_samples_limit,
                        )
                        if created > prev_created:
                            page_created += 1
                        if updated > prev_updated:
                            page_updated += 1
                    except Exception as e:
                        log_ingest_error(
                            LOGGER,
                            make_ingest_error(
                                e,
                                source="kleinanzeigen",
                                stage="item_loop",
                                run_id=getattr(sr, "id", ""),
                                job_id=(parsed.get("external_id") if isinstance(parsed, dict) else ""),
                            ),
                            include_traceback=False,
                            level=logging.WARNING,
                        )
                        errors += 1
                        if len(error_samples) < error_samples_limit:
                            error_samples.append(f"{type(e).__name__}: {e}")

                    if pages_from_counter and pages_from_counter > 0:
                        within_scope_live = min(
                            1.0,
                            (float(page - 1) + (float(item_index) / float(page_items_total)))
                            / float(pages_from_counter),
                        )
                    else:
                        within_scope_live = min(
                            1.0,
                            (float(page - 1) + (float(item_index) / float(page_items_total)))
                            / float(KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT),
                        )
                    if item_index == 1 or item_index == page_items_total or (item_index % 10) == 0:
                        pct_live = int(
                            round(
                                100.0
                                * (
                                    (float(scopes_done) + float(within_scope_live))
                                    / float(max(1, scopes_total))
                                )
                            )
                        )
                        save_active_progress(
                            db,
                            sr,
                            pct=pct_live,
                            detail=f"page {page}",
                            scopes_done=scopes_done,
                            scopes_total=scopes_total,
                        )

                if page_created == 0 and page_updated == 0:
                    consecutive_known += 1
                else:
                    consecutive_known = 0

                if pages_from_counter and pages_from_counter > 0:
                    within_scope = min(1.0, page / float(pages_from_counter))
                else:
                    within_scope = min(
                        1.0, page / float(KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT)
                    )
                pct = int(
                    round(
                        100.0
                        * (
                            (float(scopes_done) + float(within_scope))
                            / float(max(1, scopes_total))
                        )
                    )
                )
                db.commit()
                save_active_progress(
                    db,
                    sr,
                    pct=pct,
                    detail=f"page {page}",
                    scopes_done=scopes_done,
                    scopes_total=scopes_total,
                )

                if consecutive_known >= KLEINANZEIGEN_CONSECUTIVE_KNOWN_STOP:
                    break
                if pages_from_counter is not None and page >= pages_from_counter:
                    break
                if pages_from_counter is None and (
                    (not has_next) or page >= KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT
                ):
                    break

                time.sleep(KLEINANZEIGEN_PAGE_DELAY_SEC)
                page += 1

            scopes_done += 1
            pct_done = int(round(100.0 * scopes_done / float(max(1, scopes_total))))
            save_active_progress(
                db,
                sr,
                pct=pct_done,
                detail="scope done",
                scopes_done=scopes_done,
                scopes_total=scopes_total,
            )
            raise_if_source_run_cancelled(db, sr)

        db.commit()

    except IngestCancelledError:
        db.rollback()
        ok = False
        fatal_error = ""
    except Exception as e:
        db.rollback()
        log_ingest_error(
            LOGGER,
            make_ingest_error(
                e,
                source="kleinanzeigen",
                stage="run_kleinanzeigen_ingest",
                run_id=getattr(sr, "id", ""),
            ),
        )
        ok = False
        fatal_error = str(e)

    finished_at = _utcnow()
    stats = build_last_run_stats(
        started_at=now,
        finished_at=finished_at,
        fetched=total_fetched,
        created=created,
        updated=updated,
        skipped=0,
        errors=errors + (0 if ok else 1),
    )
    stats.update(finalize_mapping_diagnostics(mapping_diag))
    finalize_source_run(
        db,
        sr=sr,
        source="kleinanzeigen",
        started_at=now,
        finished_at=finished_at,
        ok=ok,
        stats=stats,
        params={
            "keywords": keywords or "",
            "city": city or "",
            "radius_km_requested": int(radius_km or 0),
            "radius_km_used": int(rounded_radius or 0),
            "city_resolution": city_resolution,
            "cities_file": str(cities_file or ""),
            "cities_index_size": int(len(city_code_index)),
            "scan_specs": int(len(scan_specs)),
            "delay_sec": KLEINANZEIGEN_PAGE_DELAY_SEC,
            "fail_delay_sec": KLEINANZEIGEN_FAIL_DELAY_SEC,
            "consecutive_known_stop": KLEINANZEIGEN_CONSECUTIVE_KNOWN_STOP,
            "uncounted_page_limit": KLEINANZEIGEN_UNCOUNTED_PAGE_LIMIT,
            "allow_remote_anywhere": bool(allow_remote_anywhere),
        },
        cursor_updates={"active_progress": None},
        last_error=(fatal_error if (not ok) else None),
    )
    db.close()

    return {
        "source": "kleinanzeigen",
        "ok": bool(ok),
        "fetched": int(total_fetched),
        "created": int(created),
        "updated": int(updated),
        "errors": int(errors + (0 if ok else 1)),
        "error_samples": error_samples[:error_samples_limit],
        "error": (fatal_error if (not ok) else None),
        "keywords_terms": [t for t in query_terms if t],
        "cancelled": bool((not ok) and (not fatal_error)),
    }
