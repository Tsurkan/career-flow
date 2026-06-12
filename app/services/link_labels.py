from __future__ import annotations

from urllib.parse import urlparse

from app.services.url_security import safe_external_http_url


def public_link_label(raw_url: str | None, *, fallback: str = "Nachweis online") -> str:
    href = safe_external_http_url(raw_url)
    if not href:
        return ""
    host = (urlparse(href).hostname or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "github.com" or host.endswith(".github.com"):
        return "GitHub"
    if host == "gitlab.com" or host.endswith(".gitlab.com"):
        return "GitLab"
    if host == "bitbucket.org" or host.endswith(".bitbucket.org"):
        return "Bitbucket"
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "LinkedIn"
    if host in {"youtube.com", "youtu.be"} or host.endswith(".youtube.com"):
        return "Demo"
    if "portfolio" in host:
        return "Portfolio"
    return str(fallback or "Nachweis online").strip() or "Nachweis online"


def public_markdown_link(raw_url: str | None, *, fallback: str = "Nachweis online") -> str:
    href = safe_external_http_url(raw_url)
    label = public_link_label(href, fallback=fallback)
    if not href or not label:
        return ""
    return f"[{label}]({href})"
