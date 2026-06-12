from __future__ import annotations

import re
from urllib.parse import urlparse

from app.services.text_clean import clean_html_text


def host_from_url(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _strip_noise_html(html: str) -> str:
    out = re.sub(r"(?is)<script\b[^>]*>.*?</script>", " ", html)
    out = re.sub(r"(?is)<style\b[^>]*>.*?</style>", " ", out)
    out = re.sub(r"(?is)<noscript\b[^>]*>.*?</noscript>", " ", out)
    out = re.sub(r"(?is)<svg\b[^>]*>.*?</svg>", " ", out)
    out = re.sub(r"(?is)<footer\b[^>]*>.*?</footer>", " ", out)
    out = re.sub(r"(?is)<header\b[^>]*>.*?</header>", " ", out)
    out = re.sub(r"(?is)<nav\b[^>]*>.*?</nav>", " ", out)
    return out


def _extract_body_html(html: str) -> str:
    m = re.search(r"(?is)<body\b[^>]*>(.*)</body>", html)
    if m:
        return m.group(1)
    return html


def _extract_element_inner_html(
    raw_html: str,
    *,
    tag_open_pattern: str,
) -> str:
    html = raw_html or ""
    if not html:
        return ""

    open_tag = re.search(tag_open_pattern, html)
    if not open_tag:
        return ""

    tag = (open_tag.group("tag") or "").lower()
    if not tag:
        return ""

    open_re = re.compile(rf"(?is)<{re.escape(tag)}\b[^>]*>")
    close_re = re.compile(rf"(?is)</{re.escape(tag)}\s*>")
    pos = open_tag.end()
    depth = 1
    while depth > 0:
        next_open = open_re.search(html, pos)
        next_close = close_re.search(html, pos)
        if not next_close:
            return ""
        if next_open and next_open.start() < next_close.start():
            depth += 1
            pos = next_open.end()
            continue
        depth -= 1
        if depth == 0:
            return html[open_tag.end() : next_close.start()].strip()
        pos = next_close.end()
    return ""


def _extract_element_inner_html_by_id(raw_html: str, element_id: str) -> str:
    if not element_id:
        return ""
    pattern = (
        rf'(?is)<(?P<tag>[a-z0-9:-]+)\b[^>]*\bid\s*=\s*(?:["\'])'
        rf"{re.escape(element_id)}"
        rf'(?:["\'])[^>]*>'
    )
    return _extract_element_inner_html(raw_html, tag_open_pattern=pattern)


def _extract_element_inner_html_by_itemprop(raw_html: str, value: str) -> str:
    if not value:
        return ""
    pattern = (
        rf'(?is)<(?P<tag>[a-z0-9:-]+)\b[^>]*\bitemprop\s*=\s*(?:["\'])'
        rf"{re.escape(value)}"
        rf'(?:["\'])[^>]*>'
    )
    return _extract_element_inner_html(raw_html, tag_open_pattern=pattern)


def _extract_element_inner_html_by_attr(raw_html: str, attr: str, value: str) -> str:
    if not attr or not value:
        return ""
    pattern = (
        rf'(?is)<(?P<tag>[a-z0-9:-]+)\b[^>]*\b{re.escape(attr)}\s*=\s*(?:["\'])'
        rf"{re.escape(value)}"
        rf'(?:["\'])[^>]*>'
    )
    return _extract_element_inner_html(raw_html, tag_open_pattern=pattern)


def _extract_candidate_blocks(html: str) -> list[str]:
    candidates: list[str] = []
    for pattern in (
        r"(?is)<main\b[^>]*>(.*?)</main>",
        r"(?is)<article\b[^>]*>(.*?)</article>",
        (
            r'(?is)<(?:section|div)\b[^>]*(?:id|class)\s*=\s*["\'][^"\']*'
            r"(job|vacancy|description|details|stellenbeschreibung|content)[^\"']*['\"][^>]*>(.*?)</(?:section|div)>"
        ),
    ):
        for m in re.finditer(pattern, html):
            if m.lastindex and m.lastindex >= 2:
                block = m.group(2) or ""
            else:
                block = m.group(1) or ""
            block = block.strip()
            if block:
                candidates.append(block)
    return candidates


def _pick_best_candidate_html(raw_html: str) -> tuple[str, str]:
    cleaned = _strip_noise_html(raw_html or "")
    body = _extract_body_html(cleaned)
    candidates = _extract_candidate_blocks(body)
    evaluated: list[tuple[str, str]] = []
    for block in candidates:
        txt = clean_html_text(block)
        if txt:
            evaluated.append((block.strip(), txt.strip()))

    if not evaluated:
        body_text = clean_html_text(body)
        if body_text:
            evaluated = [(body.strip(), body_text.strip())]

    best_html = ""
    best_text = ""
    best_len = -1
    for block_html, text in evaluated:
        size = len(text or "")
        if size > best_len:
            best_len = size
            best_html = block_html
            best_text = text
    return best_html.strip(), (best_text or "").strip()


def _extract_full_page_html_and_text(raw_html: str) -> tuple[str, str]:
    cleaned = _strip_noise_html(raw_html or "")
    body = _extract_body_html(cleaned).strip()
    if not body:
        return "", ""
    text = clean_html_text(body)
    return body, (text or "").strip()


def _extract_ba_description_html_and_text(raw_html: str) -> tuple[str, str]:
    block_html = _extract_element_inner_html_by_id(
        raw_html or "",
        "detail-beschreibung-text-container",
    )
    if not block_html:
        return "", ""
    text = clean_html_text(block_html)
    return block_html.strip(), (text or "").strip()


def _extract_arbeitnow_description_html_and_text(raw_html: str) -> tuple[str, str]:
    block_html = _extract_element_inner_html_by_itemprop(raw_html or "", "description")
    if not block_html:
        return "", ""
    text = clean_html_text(block_html)
    return block_html.strip(), (text or "").strip()


def _extract_kleinanzeigen_description_html_and_text(raw_html: str) -> tuple[str, str]:
    block_html = _extract_element_inner_html_by_itemprop(raw_html or "", "description")
    if not block_html:
        return "", ""
    text = clean_html_text(block_html)
    return block_html.strip(), (text or "").strip()


def _extract_stepstone_description_html_and_text(raw_html: str) -> tuple[str, str]:
    html = raw_html or ""
    block_html = _extract_element_inner_html_by_attr(
        html,
        "data-atx-component",
        "JobAdContent",
    )
    if not block_html:
        block_html = _extract_element_inner_html_by_attr(
            html,
            "data-at",
            "job-ad-content",
        )
    if not block_html:
        return "", ""
    cleaned_block = _strip_noise_html(block_html).strip()
    text = clean_html_text(cleaned_block)
    return cleaned_block, (text or "").strip()


def _extract_kleinanzeigen_contact_person(raw_html: str) -> str:
    block = _extract_element_inner_html_by_id(raw_html or "", "viewad-contact")
    if not block:
        return ""
    for pattern in (
        r'(?is)<span\b[^>]*class\s*=\s*(?:["\'])[^"\']*\biconlist-text\b[^"\']*(?:["\'])[^>]*>\s*<span\b[^>]*>([\s\S]*?)</span>',
        r"(?is)<li\b[^>]*>[\s\S]*?<span\b[^>]*>\s*<span\b[^>]*>([\s\S]*?)</span>",
    ):
        m = re.search(pattern, block)
        if not m:
            continue
        person = clean_html_text(m.group(1) or "")
        if person:
            return person
    return ""


def _extract_kleinanzeigen_company_name(raw_html: str) -> str:
    html = raw_html or ""
    m = re.search(
        r'(?is)<h2\b[^>]*\bid\s*=\s*(?:["\'])viewad-bizteaser--title(?:["\'])[^>]*>[\s\S]*?<a\b[^>]*>([\s\S]*?)</a>',
        html,
    )
    if m:
        company = clean_html_text(m.group(1) or "")
        if company:
            return company
    return _extract_kleinanzeigen_contact_person(html)


def _url_matches_known_source(source_name: str, url: str) -> bool:
    src = (source_name or "").strip().lower()
    host = host_from_url(url or "")
    if not src or not host:
        return False
    if src in ("ba", "ba_it_100km"):
        return host.endswith("arbeitsagentur.de")
    if src in ("stepstone", "stepstone_email"):
        return host.endswith("stepstone.de")
    if src == "arbeitnow":
        return host.endswith("arbeitnow.com")
    if src == "kleinanzeigen":
        return host.endswith("kleinanzeigen.de")
    if src == "jooble":
        return host.endswith("jooble.org")
    if src == "indeed_email":
        return host.endswith("indeed.com") or host.endswith("indeed.de")
    return False


def extract_for_source_html(source_name: str, raw_html: str, final_url: str = "") -> tuple[str, str, str]:
    parsed_company_name = ""
    src = (source_name or "").strip().lower()
    known_sources = {
        "ba",
        "ba_it_100km",
        "stepstone",
        "stepstone_email",
        "arbeitnow",
        "kleinanzeigen",
        "jooble",
        "indeed_email",
    }

    if src not in known_sources:
        html, text = _extract_full_page_html_and_text(raw_html)
        return html, text, parsed_company_name

    if final_url and not _url_matches_known_source(src, final_url):
        html, text = _extract_full_page_html_and_text(raw_html)
        return html, text, parsed_company_name

    if src in ("ba", "ba_it_100km"):
        html, text = _extract_ba_description_html_and_text(raw_html)
    elif src in ("stepstone", "stepstone_email"):
        html, text = _extract_stepstone_description_html_and_text(raw_html)
    elif src == "arbeitnow":
        html, text = _extract_arbeitnow_description_html_and_text(raw_html)
    elif src == "kleinanzeigen":
        html, text = _extract_kleinanzeigen_description_html_and_text(raw_html)
        parsed_company_name = _extract_kleinanzeigen_company_name(raw_html)
    else:
        html, text = _pick_best_candidate_html(raw_html)
    return html, text, parsed_company_name
