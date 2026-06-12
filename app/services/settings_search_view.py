from __future__ import annotations

import json
from urllib.parse import urlencode

from app.config import settings
from app.services.ba_settings import (
    compute_max_pages,
)
from app.services.filter_profiles import terms_to_inline_text, weighted_terms_to_text
from app.services.ingest_arbeitnow import ARBEITNOW_BASE
from app.services.ingest_ba import BA_BASE
from app.services.ingest_kleinanzeigen import (
    build_search_url as _kleinanzeigen_build_search_url,
    load_city_code_index as _kleinanzeigen_load_city_code_index,
    normalize_radius as _kleinanzeigen_normalize_radius,
    resolve_city_entry as _kleinanzeigen_resolve_city_entry,
)
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.source_catalog import INGEST_ALL_TASK_ORDER, SOURCE_LABELS
from app.services.term_parsing import split_or_terms
from app.services.user_search_settings import load_active_user_search_settings


def build_search_settings_context(
    db,
    *,
    form_values: dict[str, str] | None = None,
    notice: str = "",
) -> dict[str, object]:
    active_terms = apply_runtime_filter_terms(db)
    cfg = load_active_user_search_settings(db)
    city = str(cfg.get("city") or "")
    radius_km = int(cfg.get("radius_km") or 0)
    keywords_raw = str(cfg.get("keywords") or "")
    arbeitnow_targets = str(cfg.get("arbeitnow_city_targets_csv") or "")
    ba_branche = cfg.get("ba_branche")
    ba_it_enabled = ba_branche is not None
    gmail_label = str(cfg.get("gmail_label") or "")
    gmail_query = str(cfg.get("gmail_query") or "")
    gmail_max_messages = int(
        cfg.get("gmail_max_messages") or settings.gmail_max_messages or 50
    )
    gmail_credentials_file = str(cfg.get("gmail_credentials_file") or "")
    gmail_configured = bool(cfg.get("gmail_configured"))
    gmail_enabled = bool(cfg.get("gmail_enabled"))
    gmail_errors = list(cfg.get("gmail_errors") or [])
    enabled_sources = set(str(source) for source in (cfg.get("enabled_sources") or []))
    days = int(settings.ba_max_days)
    shared_keywords = keywords_raw

    page_size = int(settings.ba_page_size)
    total_pages = compute_max_pages(None, page_size)
    req_base_params = {
        "page": total_pages if total_pages > 0 else 1,
        "size": page_size,
        "angebotsart": 1,
        "veroeffentlichtseit": days,
    }
    if city:
        req_base_params["wo"] = city
    if radius_km and city:
        req_base_params["umkreis"] = radius_km

    ba_keyword_terms = split_or_terms(keywords_raw)
    if not ba_keyword_terms:
        ba_keyword_terms = [""]
    ba_sample_term = ba_keyword_terms[0] if ba_keyword_terms else ""
    ba_req_params = dict(req_base_params)
    if ba_sample_term:
        ba_req_params["was"] = ba_sample_term
    if ba_branche is not None:
        ba_req_params["branche"] = int(ba_branche)
    ba_sample_url = f"{BA_BASE}?{urlencode(ba_req_params)}"
    keywords_display = ", ".join(ba_keyword_terms)

    jooble_sample_payload = {
        "keywords": shared_keywords or "",
        "location": city or "",
        "radius": str(radius_km or 0),
        "page": "1",
        "ResultOnPage": int(settings.jooble_page_size),
    }
    jooble_sample_url = f"{settings.jooble_api_base.rstrip('/')}/<JOOBLE_API_KEY>"
    jooble_sample_body = json.dumps(jooble_sample_payload, ensure_ascii=False, indent=2)

    arbeitnow_params = {
        "page": 1,
        "limit": int(settings.arbeitnow_page_size),
    }
    arbeitnow_sample_url = f"{ARBEITNOW_BASE}?{urlencode(arbeitnow_params)}"

    kleinanzeigen_terms = []
    for term in split_or_terms(keywords_raw):
        clean = (term or "").strip()
        if clean and clean not in kleinanzeigen_terms:
            kleinanzeigen_terms.append(clean)
    if not kleinanzeigen_terms:
        kleinanzeigen_terms = [None]
    kleinanzeigen_sample_keyword = kleinanzeigen_terms[0]

    klein_city_slug = None
    klein_city_code = None
    if city.strip():
        city_index = _kleinanzeigen_load_city_code_index(
            str(settings.kleinanzeigen_cities_file)
        )
        entry = _kleinanzeigen_resolve_city_entry(
            city,
            city_index,
        )
        if entry:
            klein_city_slug, klein_city_code = entry
    klein_radius = _kleinanzeigen_normalize_radius(radius_km or 0)
    kleinanzeigen_sample_url = _kleinanzeigen_build_search_url(
        keyword=kleinanzeigen_sample_keyword,
        city_slug=klein_city_slug,
        city_code=klein_city_code,
        radius_km=klein_radius,
        page=1,
    )

    form_values = form_values or {}
    return {
        "city": city,
        "radius_km": radius_km,
        "keywords": keywords_display,
        "ba_branche": (str(ba_branche) if ba_branche is not None else ""),
        "ba_it_100_enabled": ba_it_enabled,
        "arbeitnow_city_targets": arbeitnow_targets,
        "ba_sample_url": ba_sample_url,
        "jooble_sample_url": jooble_sample_url,
        "jooble_sample_body": jooble_sample_body,
        "arbeitnow_sample_url": arbeitnow_sample_url,
        "kleinanzeigen_sample_url": kleinanzeigen_sample_url,
        "gmail_label": gmail_label,
        "gmail_query": gmail_query,
        "gmail_max_messages": gmail_max_messages,
        "gmail_credentials_file": gmail_credentials_file,
        "gmail_configured": gmail_configured,
        "gmail_enabled": gmail_enabled,
        "gmail_errors": gmail_errors,
        "available_ingest_sources": [
            {
                "key": source,
                "label": SOURCE_LABELS.get(
                    "stepstone_email" if source == "gmail" else source,
                    source,
                ),
                "label_key": "jobs.sources.gmail_group" if source == "gmail" else "",
                "enabled": source in enabled_sources,
            }
            for source in INGEST_ALL_TASK_ORDER
            if source != "gmail" or gmail_enabled
        ],
        "exclude_terms": form_values.get(
            "exclude_terms",
            terms_to_inline_text(list(active_terms.get("exclude_terms") or [])),
        ),
        "exclude_partial_terms": form_values.get(
            "exclude_partial_terms",
            terms_to_inline_text(list(active_terms.get("exclude_partial_terms") or [])),
        ),
        "score_bonus_terms": form_values.get(
            "score_bonus_terms",
            weighted_terms_to_text(list(active_terms.get("score_bonus_terms") or [])),
        ),
        "score_penalty_terms": form_values.get(
            "score_penalty_terms",
            weighted_terms_to_text(list(active_terms.get("score_penalty_terms") or [])),
        ),
        "notice": notice,
    }
