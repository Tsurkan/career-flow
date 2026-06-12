from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from app.models import Application, ApplicationPipeline, Job


APPLY_CHANNEL_SOURCE_PORTAL = "source_portal"
APPLY_CHANNEL_COMPANY_SITE = "company_site"
APPLY_CHANNEL_EMAIL = "email"
APPLY_CHANNEL_GMAIL_DRAFT = "gmail_draft"
APPLY_CHANNEL_MANUAL_OTHER = "manual_other"

APPLY_CHANNELS = {
    APPLY_CHANNEL_SOURCE_PORTAL,
    APPLY_CHANNEL_COMPANY_SITE,
    APPLY_CHANNEL_EMAIL,
    APPLY_CHANNEL_GMAIL_DRAFT,
    APPLY_CHANNEL_MANUAL_OTHER,
}

PORTAL_SOURCE_DETAILS = {
    "ba": "ba",
    "stepstone": "stepstone",
    "jooble": "jooble",
    "arbeitnow": "arbeitnow",
    "kleinanzeigen": "kleinanzeigen",
}

PORTAL_HOST_DETAILS = {
    "arbeitsagentur.de": "ba",
    "jobboerse.arbeitsagentur.de": "ba",
    "stepstone.de": "stepstone",
    "indeed.com": "indeed",
    "indeed.de": "indeed",
    "jooble.org": "jooble",
    "arbeitnow.com": "arbeitnow",
    "kleinanzeigen.de": "kleinanzeigen",
}


@dataclass(frozen=True)
class ApplyMetadata:
    apply_channel: str
    apply_channel_detail: str
    user_note: str


def normalize_apply_channel(value: str | None) -> str:
    channel = (value or "").strip().lower()
    return channel if channel in APPLY_CHANNELS else APPLY_CHANNEL_MANUAL_OTHER


def compact_apply_text(value: str | None, *, limit: int = 255) -> str:
    clean = " ".join(str(value or "").strip().split())
    if limit <= 0:
        return clean
    return clean[:limit]


def _host_detail(url: str | None) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    host = (urlparse(raw).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    for known_host, detail in PORTAL_HOST_DETAILS.items():
        if host == known_host or host.endswith("." + known_host):
            return detail
    return host


def _looks_like_email(text: str | None) -> bool:
    clean = (text or "").strip()
    return "@" in clean and "." in clean.rsplit("@", 1)[-1]


def suggest_apply_metadata(job: Job | None, *, prepared_gmail: bool = False) -> ApplyMetadata:
    if prepared_gmail:
        return ApplyMetadata(APPLY_CHANNEL_GMAIL_DRAFT, "gmail", "")
    if not job:
        return ApplyMetadata(APPLY_CHANNEL_MANUAL_OTHER, "", "")

    source = (job.source or "").strip().lower()
    source_detail = PORTAL_SOURCE_DETAILS.get(source, source)
    url_detail = _host_detail(job.url)
    company_site_detail = _host_detail(job.company_site)

    contact_text = " ".join(
        str(value or "")
        for value in (
            getattr(job, "contact_email", None),
            getattr(job, "contact_text", None),
            getattr(job, "description_text", None),
        )
    )
    if source.endswith("_email") or source == "indeed_email" or _looks_like_email(contact_text):
        return ApplyMetadata(APPLY_CHANNEL_EMAIL, source_detail or "email", "")

    if source_detail and source in PORTAL_SOURCE_DETAILS:
        return ApplyMetadata(APPLY_CHANNEL_SOURCE_PORTAL, source_detail, "")
    if url_detail in set(PORTAL_HOST_DETAILS.values()):
        return ApplyMetadata(APPLY_CHANNEL_SOURCE_PORTAL, url_detail, "")

    if company_site_detail:
        return ApplyMetadata(APPLY_CHANNEL_COMPANY_SITE, company_site_detail, "")
    raw_url = (job.url or "").strip().lower()
    if url_detail and any(token in raw_url for token in ("career", "karriere", "jobs")):
        return ApplyMetadata(APPLY_CHANNEL_COMPANY_SITE, url_detail, "")

    return ApplyMetadata(APPLY_CHANNEL_MANUAL_OTHER, source_detail or url_detail, "")


def merge_apply_metadata(
    *,
    job: Job | None,
    apply_channel: str | None = None,
    apply_channel_detail: str | None = None,
    user_note: str | None = None,
    existing: ApplicationPipeline | Application | None = None,
    prepared_gmail: bool = False,
) -> ApplyMetadata:
    suggested = suggest_apply_metadata(job, prepared_gmail=prepared_gmail)
    existing_channel = getattr(existing, "apply_channel", None) if existing is not None else None
    existing_detail = getattr(existing, "apply_channel_detail", None) if existing is not None else None
    existing_note = getattr(existing, "user_note", None) if existing is not None else None
    channel = normalize_apply_channel(apply_channel or existing_channel or suggested.apply_channel)
    detail = compact_apply_text(apply_channel_detail or existing_detail or suggested.apply_channel_detail)
    note = compact_apply_text(user_note or existing_note, limit=1000)
    return ApplyMetadata(channel, detail, note)


def apply_metadata_to_row(row: ApplicationPipeline | Application, metadata: ApplyMetadata) -> None:
    row.apply_channel = metadata.apply_channel
    row.apply_channel_detail = metadata.apply_channel_detail or None
    row.user_note = metadata.user_note or None
