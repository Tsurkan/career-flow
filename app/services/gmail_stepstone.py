from __future__ import annotations

import re
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests

from app.services.http_resilience import request_with_resilience


def is_stepstone_section_label(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low:
        return True
    for token in (
        "picked for you",
        "strongfit",
        "stand out:",
        "manage all your subscriptions",
        "unsubscribe from this email",
        "terms of use",
        "privacy policy",
        "contact us",
        "facebook",
        "instagram",
        "youtube",
        "twitter",
        "blog",
    ):
        if token in low:
            return True
    return False


def is_stepstone_title_candidate(text: str) -> bool:
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return False
    if raw.startswith("http"):
        return False
    if low == "more":
        return False
    if is_stepstone_section_label(raw):
        return False
    if re.search(r"\b\d+\s+day[s]?\s+ago\b", low):
        return False
    if "employees" in low:
        return False
    return True


def extract_stepstone_plain_cards(
    meta: dict,
    *,
    to_str: Callable[[Any, Optional[int]], Optional[str]],
    normalize_link: Callable[[str], str],
) -> list[dict[str, Any]]:
    plain = to_str(meta.get("plain_text"), None) or ""
    if not plain:
        return []

    lines = [ln.strip() for ln in plain.splitlines() if (ln or "").strip()]
    if not lines:
        return []

    url_re = re.compile(r"^https?://click\.stepstone\.de/f/a/", re.IGNORECASE)
    cards: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for i, line in enumerate(lines):
        if not url_re.match(line):
            continue

        title = lines[i - 1] if i > 0 else ""
        if not is_stepstone_title_candidate(title):
            continue

        url = normalize_link(line)
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)

        j = i + 1
        if j >= len(lines):
            continue
        company = lines[j]
        if (
            not company
            or company.startswith("http")
            or is_stepstone_section_label(company)
            or re.search(r"\b\d+\s+day[s]?\s+ago\b", company.lower())
        ):
            continue
        j += 1

        location = ""
        if j < len(lines) and not lines[j].startswith("http"):
            location = lines[j]
            j += 1

        contract = ""
        mode = ""
        salary = ""
        posted_age = ""
        snippets: list[str] = []
        while j < len(lines):
            cur = lines[j]
            if url_re.match(cur):
                break

            low = cur.lower()
            if cur.startswith("http"):
                break
            if low == "more":
                j += 1
                continue
            if is_stepstone_section_label(cur):
                break
            if re.search(r"\b\d+\s+day[s]?\s+ago\b", low):
                posted_age = cur
                j += 1
                continue
            if ("/jahr" in low) or ("/year" in low):
                if not salary:
                    salary = cur
                j += 1
                continue
            if any(
                token in low
                for token in (
                    "feste anstellung",
                    "anstellung",
                    "vertrag",
                    "praktikum",
                    "freelance",
                    "befristet",
                    "unbefristet",
                )
            ):
                if not contract:
                    contract = cur
                j += 1
                continue
            if any(
                token in low
                for token in (
                    "vollzeit",
                    "teilzeit",
                    "homeoffice",
                    "home office",
                    "hybrid",
                    "remote",
                )
            ):
                if not mode:
                    mode = cur
                j += 1
                continue

            if len(snippets) < 2:
                snippets.append(cur)
            j += 1

        cards.append(
            {
                "url": url,
                "label": title,
                "title": title,
                "company": company,
                "location": location,
                "salary_text": salary or None,
                "employment_type_guess": contract or mode or None,
                "is_remote": 1
                if re.search(
                    r"\b(remote|homeoffice|home office|hybrid)\b",
                    f"{mode}\n{location}",
                    flags=re.IGNORECASE,
                )
                else 0,
                "snippet": " ".join(snippets).strip() or None,
                "posted_age_text": posted_age or None,
            }
        )

    return cards


def resolve_stepstone_return_url(
    raw_url: str,
    *,
    normalize_link: Callable[[str], str],
    to_str: Callable[[Any, Optional[int]], Optional[str]],
) -> str:
    normalized = normalize_link(raw_url)
    if not normalized:
        return ""

    parsed = urlparse(normalized)
    host = (parsed.netloc or "").strip().lower()
    if host != "click.stepstone.de":
        return normalized

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    }
    try:
        resp = request_with_resilience(
            "GET",
            normalized,
            headers=headers,
            timeout=20,
            allow_redirects=False,
            request_fn=requests.get,
        )
    except Exception:
        return normalized

    location = to_str(resp.headers.get("Location"), None) or ""
    if not location:
        return normalized

    loc = urlparse(location)
    loc_host = (loc.netloc or "").strip().lower()
    if not loc_host.endswith("stepstone.de"):
        return normalized

    # click.stepstone.de usually redirects to stepstone magiclink with returnUrl=/jobs----... .
    query = parse_qs(loc.query or "")
    return_url = to_str((query.get("returnUrl") or query.get("returnurl") or [""])[0], None) or ""
    if return_url:
        decoded = unquote(return_url)
        if decoded.startswith("/"):
            decoded_path = decoded.split("?", 1)[0]
            if re.search(r"/jobs----[^/?#]+-inline\.html$", decoded_path, flags=re.IGNORECASE):
                return f"https://www.stepstone.de{decoded_path}"

    loc_path = (loc.path or "").strip()
    if re.search(r"/jobs----[^/?#]+-inline\.html$", loc_path, flags=re.IGNORECASE):
        return f"https://www.stepstone.de{loc_path}"

    return normalized
