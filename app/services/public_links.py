from __future__ import annotations

from typing import Optional
from urllib.parse import quote, quote_plus, urlparse

from app.services.url_security import safe_external_http_url


def _stepstone_search_url(
    *,
    title: Optional[str],
    company: Optional[str],
    city: Optional[str],
) -> str:
    query_parts = []
    if (title or "").strip():
        query_parts.append((title or "").strip())
    if (company or "").strip():
        query_parts.append((company or "").strip())
    if (city or "").strip():
        query_parts.append((city or "").strip())
    query = " ".join(query_parts).strip()
    if not query:
        return "https://www.stepstone.de/jobs"
    return f"https://www.stepstone.de/jobs?ke={quote_plus(query)}"


def ba_jobdetail_url(external_id: Optional[str]) -> str:
    ext = (external_id or "").strip()
    if not ext:
        return ""
    return f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{quote(ext, safe='-_/')}"


def public_job_url(
    *,
    source: Optional[str],
    url: Optional[str],
    title: Optional[str] = None,
    company: Optional[str] = None,
    city: Optional[str] = None,
) -> str:
    src = (source or "").strip().lower()
    raw = safe_external_http_url(url)
    if not raw:
        if src == "stepstone_email":
            return _stepstone_search_url(title=title, company=company, city=city)
        return ""

    host = (urlparse(raw).netloc or "").strip().lower()
    if src == "stepstone_email":
        # Keep original Stepstone tracked link; many of them still resolve
        # correctly when complete. Fall back only for known broken Google sink.
        if host in ("www.google.com", "google.com"):
            return _stepstone_search_url(title=title, company=company, city=city)

    return raw
