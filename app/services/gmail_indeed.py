from __future__ import annotations

import re
from typing import Any, Callable, Optional


_INDEED_JOB_URL_RE = re.compile(
    r"^https?://(?:[a-z]{2}\.)?indeed\.[^/]+/(?:rc/clk/dl|pagead/clk/dl|(?:m/)?viewjob)\b",
    re.IGNORECASE,
)

_POSTED_AT_RE = re.compile(
    r"\b(vor\s+\d+\s+tag(?:en)?|gerade geschaltet|heute|seit gestern)\b",
    re.IGNORECASE,
)

_SALARY_RE = re.compile(
    r"(\b\d[\d\.\,]*\s*€\b|/jahr|pro jahr|/stunde|pro stunde)",
    re.IGNORECASE,
)


def is_indeed_job_link(url: str) -> bool:
    return bool(_INDEED_JOB_URL_RE.match((url or "").strip()))


def _split_company_location(company_line: str) -> tuple[str, str]:
    raw = (company_line or "").strip()
    if not raw:
        return "", ""
    parts = [p.strip() for p in raw.split(" - ") if p.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return raw, ""


def _is_title_candidate(text: str, *, is_noise_label: Callable[[str], bool]) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if raw.lower().startswith("http"):
        return False
    if is_noise_label(raw):
        return False
    if _POSTED_AT_RE.search(raw):
        return False
    if raw.lower() == "jetzt direkt bewerben":
        return False
    return True


def extract_indeed_plain_cards(
    meta: dict,
    *,
    to_str: Callable[[Any, Optional[int]], Optional[str]],
    normalize_link: Callable[[str], str],
    is_noise_label: Callable[[str], bool],
) -> list[dict[str, Any]]:
    plain = to_str(meta.get("plain_text"), None) or ""
    if not plain:
        return []

    lines = [ln.strip() for ln in plain.splitlines() if (ln or "").strip()]
    if not lines:
        return []

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, line in enumerate(lines):
        if not is_indeed_job_link(line):
            continue
        url = normalize_link(line)
        if not url or url in seen or not is_indeed_job_link(url):
            continue
        seen.add(url)

        posted_age = ""
        salary_text = ""
        snippet = ""
        company_line = ""
        title = ""

        j = i - 1
        while j >= 0 and (lines[j].lower() == "jetzt direkt bewerben" or not lines[j]):
            j -= 1

        if j >= 0 and _POSTED_AT_RE.search(lines[j]):
            posted_age = lines[j]
            j -= 1

        while j >= 0 and lines[j].lower() == "jetzt direkt bewerben":
            j -= 1

        if j >= 0 and _SALARY_RE.search(lines[j]):
            salary_text = lines[j]
            j -= 1

        if j >= 0 and " - " not in lines[j] and not _POSTED_AT_RE.search(lines[j]):
            if not is_noise_label(lines[j]):
                snippet = lines[j]
            j -= 1

        if j >= 0 and " - " in lines[j]:
            company_line = lines[j]
            j -= 1

        if j >= 0:
            title = lines[j]

        if not company_line:
            continue
        if not _is_title_candidate(title, is_noise_label=is_noise_label):
            continue

        company, location = _split_company_location(company_line)
        remote_hint = "\n".join([title, location, snippet])
        out.append(
            {
                "url": url,
                "label": title,
                "title": title,
                "company": company or "Indeed",
                "location": location or None,
                "salary_text": salary_text or None,
                "employment_type_guess": None,
                "is_remote": 1
                if re.search(
                    r"\b(remote|homeoffice|home office|hybrid)\b",
                    remote_hint,
                    flags=re.IGNORECASE,
                )
                else 0,
                "snippet": snippet or None,
                "posted_age_text": posted_age or None,
            }
        )
    return out
