from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
import re
from html import unescape
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse, urlunparse

from app.config import settings
from app.db import SessionLocal
from app.models import Job, ProcessedMessage
from app.services.application_context import is_deleted
from app.services.errors import log_ingest_error, make_ingest_error
from app.services.ingest_base import append_error_sample, upsert_with_savepoint_and_recovery
from app.services.ingest_primitives import (
    to_float as _to_float,
    to_str as _to_str,
    utcnow_naive as _utcnow,
)
from app.services.ingest_run_finalize import finalize_source_run
from app.services.ingest_runtime_context import get_current_ingest_user_id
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
from app.services.source_run_state import (
    build_last_run_stats,
    load_source_cursor,
    mark_source_run_started,
    save_active_progress,
)
from app.services.source_run_control import (
    IngestCancelledError,
    raise_if_source_run_cancelled,
)
from app.services.gmail_job_normalization import (
    detect_provider as _detect_provider_impl,
    normalize_gmail_job as _normalize_gmail_job_impl,
    parse_title_company_location as _parse_title_company_location_impl,
)
from app.services import gmail_stepstone as _stepstone_helpers
from app.services import gmail_indeed as _indeed_helpers
from app.services.user_context import get_active_user_id


GMAIL_SOURCES = ("stepstone_email", "indeed_email")
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
LOGGER = logging.getLogger(__name__)


def _import_gmail_sdk():
    try:
        from google.oauth2.credentials import Credentials  # type: ignore
        from google.auth.transport.requests import Request  # type: ignore
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
        from googleapiclient.discovery import build  # type: ignore
    except Exception:
        raise RuntimeError(
            "Google Gmail SDK not installed. Run: "
            "pip install google-api-python-client google-auth google-auth-oauthlib"
        )
    return Credentials, Request, InstalledAppFlow, build


def _delete_gmail_token_file(token_path: Path) -> None:
    try:
        token_path.unlink(missing_ok=True)
    except Exception:
        pass


def _should_reset_gmail_token(exc: Exception) -> bool:
    text = " ".join(
        part
        for part in (
            str(exc or ""),
            repr(getattr(exc, "args", ()) or ""),
        )
        if part
    ).lower()
    return any(
        token in text
        for token in (
            "invalid_grant",
            "expired or revoked",
            "token has been expired",
            "token has been revoked",
            "reauth",
        )
    )


def _build_gmail_service(
    *,
    credentials_file: str | None = None,
    token_file: str | None = None,
):
    Credentials, Request, InstalledAppFlow, build = _import_gmail_sdk()

    token_file_value = str(token_file or "").strip()
    credentials_file_value = str(credentials_file or "").strip()
    if not token_file_value:
        raise RuntimeError("Gmail token path is not configured. Set it in /settings/search.")
    if not credentials_file_value:
        raise RuntimeError("Gmail OAuth credentials path is not configured. Set it in /settings/search.")

    token_path = Path(token_file_value).expanduser()
    credentials_path = Path(credentials_file_value).expanduser()

    creds = None
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), GMAIL_SCOPES)
        except Exception:
            _delete_gmail_token_file(token_path)
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:
                if not _should_reset_gmail_token(exc):
                    raise
                _delete_gmail_token_file(token_path)
                creds = None

        if not creds or not creds.valid:
            if token_path.exists() and (not creds or not creds.refresh_token):
                _delete_gmail_token_file(token_path)
            if not credentials_path.exists():
                raise RuntimeError(
                    f"Gmail OAuth credentials not found: {credentials_path}. "
                    "Create OAuth desktop credentials JSON and configure its path in /settings/search."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(credentials_path),
                GMAIL_SCOPES,
            )
            creds = flow.run_local_server(port=0)

        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _compose_gmail_query(base_query: str, after_unix: int) -> str:
    base = (base_query or "").strip()
    if after_unix > 0:
        # Small overlap to avoid missing boundary messages.
        after_clause = f"after:{max(0, int(after_unix) - 5)}"
        return f"{base} {after_clause}".strip() if base else after_clause
    return base


def _resolve_gmail_label_id(service, label_value: str) -> str:
    value = (label_value or "").strip()
    if not value:
        return ""

    data = service.users().labels().list(userId="me").execute()
    labels = data.get("labels") or []
    by_name: dict[str, str] = {}
    by_id: dict[str, str] = {}
    for row in labels:
        lid = _to_str(row.get("id"), 128) or ""
        name = _to_str(row.get("name"), 256) or ""
        if lid:
            by_id[lid.lower()] = lid
        if name and lid:
            by_name[name.lower()] = lid

    # Allow passing either a user-visible name or a raw label id.
    key = value.lower()
    if key in by_id:
        return by_id[key]
    if key in by_name:
        return by_name[key]

    raise RuntimeError(
        f"Invalid Gmail label '{value}'. Create the label in Gmail and configure it in /settings/search."
    )


def _list_gmail_messages(
    service,
    *,
    label_id: str,
    query: str,
    max_messages: Optional[int],
) -> list[dict]:
    out: list[dict] = []
    page_token: Optional[str] = None
    limit: Optional[int]
    if max_messages is None:
        limit = None
    else:
        try:
            val = int(max_messages)
        except Exception:
            val = 0
        limit = None if val <= 0 else val

    while True:
        if limit is not None and len(out) >= limit:
            break
        kwargs: dict[str, Any] = {
            "userId": "me",
            "maxResults": 100 if limit is None else max(1, min(100, limit - len(out))),
        }
        if label_id:
            kwargs["labelIds"] = [label_id]
        if query:
            kwargs["q"] = query
        if page_token:
            kwargs["pageToken"] = page_token

        data = service.users().messages().list(**kwargs).execute()
        batch = data.get("messages") or []
        if isinstance(batch, list):
            out.extend(batch)
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return out if limit is None else out[:limit]


def _fetch_gmail_message(service, message_id: str) -> dict:
    return service.users().messages().get(
        userId="me",
        id=message_id,
        format="full",
    ).execute()


def _iter_payload_parts(payload: dict) -> list[dict]:
    parts: list[dict] = [payload]
    for child in payload.get("parts") or []:
        if isinstance(child, dict):
            parts.extend(_iter_payload_parts(child))
    return parts


def _decode_b64url(data: Optional[str]) -> str:
    if not data:
        return ""
    try:
        import base64

        padded = data + "=" * (-len(data) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _parse_date_header(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _extract_links_from_html(html: str) -> list[tuple[str, str]]:
    if not html:
        return []
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.IGNORECASE | re.DOTALL):
        href = (m.group(1) or "").strip()
        text = re.sub(r"<[^>]+>", " ", m.group(2) or "")
        text = re.sub(r"\s+", " ", unescape(text)).strip()
        out.append((href, text))
    return out


def _unwrap_tracking_url(url: str) -> str:
    current = (url or "").strip()
    if not current:
        return current

    for _ in range(3):
        parsed = urlparse(current)
        query = parse_qs(parsed.query)
        nested = None
        for key in ("url", "u", "q", "target", "redirect", "redirect_url", "dest", "destination"):
            value = (query.get(key) or [None])[0]
            if value and str(value).startswith(("http://", "https://")):
                nested = str(value)
                break
        if not nested:
            break
        current = unquote(nested)
    return current


def _normalize_link(url: str) -> str:
    raw = unescape((url or "").strip()).strip("<> \t\r\n")
    if not raw:
        return ""
    raw = _unwrap_tracking_url(raw)
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return ""
    if not parsed.netloc:
        return ""
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", parsed.query, ""))


def _is_noise_link(url: str) -> bool:
    low = (url or "").lower()
    if not low:
        return True
    for token in (
        "unsubscribe",
        "abmelden",
        "privacy",
        "datenschutz",
        "impressum",
        "terms",
        "preferences",
        "einstellungen",
        "help",
        "support",
    ):
        if token in low:
            return True
    return False


def _is_noise_label(label: str) -> bool:
    low = (label or "").strip().lower()
    if not low:
        return False
    for token in (
        "unsubscribe",
        "abmelden",
        "privacy",
        "datenschutz",
        "impressum",
        "terms",
        "contact us",
        "kontakt",
        "support",
        "hilfe",
        "read in browser",
        "alle jobs ansehen",
        "diese job-e-mail bearbeiten",
        "e-mail-einstellungen verwalten",
        "seit gestern",
        "der letzten 7 tage",
        "diese e-mail abbestellen",
        "nutzungsbedingungen",
        "datenschutzerklärung",
        "datenschutzerklarung",
    ):
        if token in low:
            return True
    return False


def _is_job_like_link(url: str) -> bool:
    low = (url or "").lower()
    if not low:
        return False
    if _is_noise_link(low):
        return False
    return (
        "stepstone" in low
        or "indeed" in low
        or "/job" in low
        or "/jobs/" in low
        or "viewjob" in low
        or "stellen" in low
    )


def _detect_provider(sender: str, subject: str, links: list[str]) -> str:
    return _detect_provider_impl(sender, subject, links)


def _parse_title_company_location(
    text: str,
    *,
    subject_hint: str,
    provider: str,
) -> tuple[str, str, Optional[str]]:
    return _parse_title_company_location_impl(
        text,
        subject_hint=subject_hint,
        provider=provider,
    )


def _extract_message_payload(message: dict) -> dict:
    payload = message.get("payload") or {}
    headers = {}
    for h in payload.get("headers") or []:
        name = (h.get("name") or "").strip().lower()
        if name:
            headers[name] = h.get("value") or ""

    plain_chunks: list[str] = []
    html_chunks: list[str] = []
    for part in _iter_payload_parts(payload):
        mime = (part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        text = _decode_b64url(body.get("data"))
        if not text:
            continue
        if mime == "text/plain":
            plain_chunks.append(text)
        elif mime == "text/html":
            html_chunks.append(text)

    plain_text = "\n\n".join(plain_chunks).strip()
    html_text = "\n".join(html_chunks).strip()

    links: list[str] = []
    anchor_pairs = _extract_links_from_html(html_text)
    for href, _label in anchor_pairs:
        url = _normalize_link(href)
        if url and url not in links:
            links.append(url)

    for m in re.finditer(r"https?://[^\s<>'\"()]+", plain_text):
        url = _normalize_link(m.group(0))
        if url and url not in links:
            links.append(url)

    internal_date_ms = int(message.get("internalDate") or 0)
    internal_unix = int(internal_date_ms / 1000) if internal_date_ms > 0 else 0

    message_id = _to_str(headers.get("message-id"), 255) or _to_str(message.get("id"), 255) or ""
    date_header = _to_str(headers.get("date"), 255) or ""
    parsed_date = _parse_date_header(date_header)
    if not parsed_date and internal_unix > 0:
        parsed_date = datetime.fromtimestamp(internal_unix, tz=timezone.utc).replace(tzinfo=None)

    return {
        "gmail_message_id": _to_str(message.get("id"), 255) or "",
        "gmail_thread_id": _to_str(message.get("threadId"), 255) or "",
        "message_id": message_id,
        "sender": _to_str(headers.get("from"), 512) or "",
        "subject": _to_str(headers.get("subject"), 512) or "",
        "date_header": date_header,
        "date_dt": parsed_date,
        "internal_unix": internal_unix,
        "plain_text": plain_text,
        "html_text": html_text,
        "anchor_pairs": anchor_pairs,
        "links": links,
    }


def _is_stepstone_section_label(text: str) -> bool:
    return _stepstone_helpers.is_stepstone_section_label(text)


def _is_stepstone_title_candidate(text: str) -> bool:
    return _stepstone_helpers.is_stepstone_title_candidate(text)


def _extract_stepstone_plain_cards(meta: dict) -> list[dict[str, Any]]:
    return _stepstone_helpers.extract_stepstone_plain_cards(
        meta,
        to_str=_to_str,
        normalize_link=_normalize_link,
    )


def _extract_indeed_plain_cards(meta: dict) -> list[dict[str, Any]]:
    return _indeed_helpers.extract_indeed_plain_cards(
        meta,
        to_str=_to_str,
        normalize_link=_normalize_link,
        is_noise_label=_is_noise_label,
    )


def _extract_candidates(meta: dict, provider: str) -> list[dict[str, Any]]:
    if provider == "stepstone_email":
        stepstone_cards = _extract_stepstone_plain_cards(meta)
        if stepstone_cards:
            return stepstone_cards[:60]
    if provider == "indeed_email":
        indeed_cards = _extract_indeed_plain_cards(meta)
        if indeed_cards:
            return indeed_cards[:60]

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    for href, label in meta.get("anchor_pairs") or []:
        url = _normalize_link(href)
        if not url or url in seen:
            continue
        if _is_noise_label(label):
            continue
        if provider == "indeed_email":
            if not _indeed_helpers.is_indeed_job_link(url):
                continue
        else:
            if not _is_job_like_link(url):
                continue
        seen.add(url)
        candidates.append({"url": url, "label": label})

    if not candidates:
        for url in meta.get("links") or []:
            if not url or url in seen:
                continue
            if provider == "indeed_email":
                if not _indeed_helpers.is_indeed_job_link(url):
                    continue
            else:
                if not _is_job_like_link(url):
                    continue
            seen.add(url)
            candidates.append({"url": url, "label": ""})

    return candidates[:30]


def _resolve_stepstone_return_url(raw_url: str) -> str:
    return _stepstone_helpers.resolve_stepstone_return_url(
        raw_url,
        normalize_link=_normalize_link,
        to_str=_to_str,
    )


def _normalize_gmail_job(provider: str, meta: dict, candidate: dict[str, Any]) -> dict:
    return _normalize_gmail_job_impl(provider, meta, candidate)


def upsert_gmail_job(db, data: Dict[str, Any]) -> Tuple[Optional[Job], str]:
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


def load_processed_message(
    db,
    *,
    user_id: int,
    gmail_message_id: str,
) -> Optional[ProcessedMessage]:
    msg_id = (gmail_message_id or "").strip()
    if not msg_id:
        return None
    return (
        db.query(ProcessedMessage)
        .filter(
            ProcessedMessage.user_id == int(user_id),
            ProcessedMessage.gmail_message_id == msg_id,
        )
        .first()
    )


def mark_processed_message(
    db,
    *,
    user_id: int,
    gmail_message_id: str,
    gmail_thread_id: str,
    provider: str,
    label: str,
    internal_unix: int,
    status: str,
    error_text: Optional[str],
    jobs_created: int,
    jobs_updated: int,
    variants_upserted: int,
) -> ProcessedMessage:
    now = _utcnow()
    row = load_processed_message(
        db,
        user_id=int(user_id),
        gmail_message_id=gmail_message_id,
    )
    if row is None:
        row = ProcessedMessage(
            user_id=int(user_id),
            gmail_message_id=gmail_message_id,
            gmail_thread_id=gmail_thread_id or None,
            provider=provider or None,
            label=label or None,
            internal_unix=int(internal_unix or 0),
            processed_at=now,
            status=(status or "ok")[:16],
            error_text=error_text or None,
            jobs_created=int(jobs_created or 0),
            jobs_updated=int(jobs_updated or 0),
            variants_upserted=int(variants_upserted or 0),
        )
        db.add(row)
        return row

    row.gmail_thread_id = gmail_thread_id or row.gmail_thread_id
    row.provider = provider or row.provider
    row.label = label or row.label
    row.internal_unix = int(internal_unix or row.internal_unix or 0)
    row.processed_at = now
    row.status = (status or "ok")[:16]
    row.error_text = error_text or None
    row.jobs_created = int(jobs_created or 0)
    row.jobs_updated = int(jobs_updated or 0)
    row.variants_upserted = int(variants_upserted or 0)
    return row


def run_gmail_ingest(
    *,
    label: Optional[str] = None,
    query: Optional[str] = None,
    providers: Optional[list[str] | tuple[str, ...]] = None,
    max_messages: Optional[int] = None,
    backfill: bool = False,
    force_reprocess: bool = False,
    error_samples_limit: int = 5,
    credentials_file: str | None = None,
    token_file: str | None = None,
) -> Dict[str, Any]:
    db = SessionLocal()
    now = _utcnow()
    ingest_user_id = get_current_ingest_user_id()
    if ingest_user_id is None:
        try:
            ingest_user_id = get_active_user_id(db)
        except Exception:
            ingest_user_id = None
    try:
        resolved_user_id = int(ingest_user_id or 0)
    except Exception:
        resolved_user_id = 0
    if resolved_user_id <= 0:
        raise RuntimeError("Active user is required for Gmail ingest")
    user_cursor_key = f"user:{resolved_user_id}"

    if providers:
        requested_sources = [
            source
            for source in GMAIL_SOURCES
            if str(source) in {str(item).strip().lower() for item in providers}
        ]
    else:
        requested_sources = list(GMAIL_SOURCES)
    if not requested_sources:
        requested_sources = list(GMAIL_SOURCES)

    source_runs = {
        source: mark_source_run_started(db, source, now)
        for source in requested_sources
    }
    stats_by_source: dict[str, dict[str, int]] = {
        source: {"fetched": 0, "created": 0, "updated": 0, "skipped": 0, "errors": 0}
        for source in requested_sources
    }
    mapping_diag_by_source: dict[str, dict] = {
        source: init_mapping_diagnostics()
        for source in requested_sources
    }
    error_samples_by_source: dict[str, list[str]] = {source: [] for source in requested_sources}

    if label is None:
        label_value = "jobhunt_ingest"
    else:
        label_value = _to_str(label, 128) or "jobhunt_ingest"
    # Explicit empty query is allowed and means "no extra Gmail query filter".
    query_value = _to_str(query, 1024) or ""
    try:
        limit_raw = int(max_messages) if max_messages is not None else int(settings.gmail_max_messages or 50)
    except Exception:
        limit_raw = int(settings.gmail_max_messages or 50)

    if limit_raw <= 0:
        list_limit: Optional[int] = None
        limit_reported = 0
    else:
        list_limit = int(limit_raw)
        limit_reported = int(limit_raw)

    previous_after = 0
    for sr in source_runs.values():
        cursor = load_source_cursor(sr)
        val = 0
        after_by_user = cursor.get("gmail_after_unix_by_user")
        if isinstance(after_by_user, dict):
            try:
                val = int(after_by_user.get(user_cursor_key) or 0)
            except Exception:
                val = 0
        try:
            if val <= 0:
                val = int(cursor.get("gmail_after_unix") or 0)
        except Exception:
            val = 0
        if val > previous_after:
            previous_after = val

    messages_seen = 0
    messages_skipped_processed = 0
    max_seen_after = previous_after
    ok = True
    fatal_error = ""
    resolved_url_cache: dict[str, str] = {}
    try:
        apply_runtime_filter_terms(db)
        for source in requested_sources:
            save_active_progress(db, source_runs[source], pct=0, detail="starting")

        service = _build_gmail_service(
            credentials_file=credentials_file,
            token_file=token_file,
        )
        label_id = _resolve_gmail_label_id(service, label_value)
        effective_query = query_value if backfill else _compose_gmail_query(query_value, previous_after)
        raise_if_source_run_cancelled(db, source_runs[requested_sources[0]])
        refs = _list_gmail_messages(
            service,
            label_id=label_id,
            query=effective_query,
            max_messages=list_limit,
        )
        refs_total = max(1, len(refs))

        for idx, ref in enumerate(refs, start=1):
            raise_if_source_run_cancelled(db, source_runs[requested_sources[0]])
            message_id = _to_str(ref.get("id"), 255)
            if not message_id:
                for source in requested_sources:
                    save_active_progress(
                        db,
                        source_runs[source],
                        pct=int(round(100.0 * float(idx) / float(refs_total))),
                        detail=f"message {idx}/{refs_total}",
                        messages_total=int(refs_total),
                    )
                continue

            already = load_processed_message(
                db,
                user_id=resolved_user_id,
                gmail_message_id=message_id,
            )
            if already and already.status == "ok" and (not force_reprocess):
                messages_skipped_processed += 1
                provider_skip = (already.provider or "").strip().lower()
                if provider_skip in stats_by_source:
                    stats_by_source[provider_skip]["skipped"] += 1
                if int(already.internal_unix or 0) > max_seen_after:
                    max_seen_after = int(already.internal_unix or 0)
                continue

            msg_created = 0
            msg_updated = 0
            msg_variants = 0
            msg_status = "ok"
            msg_error = ""
            provider = ""
            internal_unix = 0
            thread_id = ""

            try:
                msg = _fetch_gmail_message(service, message_id)
                meta = _extract_message_payload(msg)
                messages_seen += 1
                internal_unix = int(meta.get("internal_unix") or 0)
                thread_id = _to_str(meta.get("gmail_thread_id"), 255) or ""
                if internal_unix > max_seen_after:
                    max_seen_after = internal_unix

                provider = _detect_provider(
                    meta.get("sender") or "",
                    meta.get("subject") or "",
                    meta.get("links") or [],
                )
                if provider not in stats_by_source:
                    mark_processed_message(
                        db,
                        user_id=resolved_user_id,
                        gmail_message_id=message_id,
                        gmail_thread_id=thread_id,
                        provider=provider,
                        label=label_value,
                        internal_unix=internal_unix,
                        status="ok",
                        error_text=None,
                        jobs_created=0,
                        jobs_updated=0,
                        variants_upserted=0,
                    )
                    db.commit()
                    continue

                candidates = _extract_candidates(meta, provider)
                stats_by_source[provider]["fetched"] += len(candidates)

                for candidate in candidates:
                    if provider == "stepstone_email":
                        src_url = _to_str(candidate.get("url"), None) or ""
                        if src_url:
                            cached = resolved_url_cache.get(src_url)
                            if cached is None:
                                cached = _resolve_stepstone_return_url(src_url)
                                resolved_url_cache[src_url] = cached
                            if cached:
                                candidate = dict(candidate)
                                candidate["resolved_url"] = cached

                    normalized = _normalize_gmail_job(provider, meta, candidate)
                    observe_mapping_row(mapping_diag_by_source[provider], normalized)
                    try:
                        outcome = upsert_with_savepoint_and_recovery(
                            db,
                            normalized=normalized,
                            upsert_job_fn=upsert_gmail_job,
                            now_fn=_utcnow,
                            source=provider or "gmail",
                            run_id=getattr(source_runs.get(provider or ""), "id", ""),
                            stage="item_upsert",
                            rollback_on_integrity=False,
                            rollback_on_exception=False,
                            commit_on_recovered_update=False,
                        )
                        if outcome.status == UPSERT_CREATED:
                            msg_created += 1
                            msg_variants += 1
                            stats_by_source[provider]["created"] += 1
                        elif outcome.status == UPSERT_UPDATED:
                            msg_updated += 1
                            msg_variants += 1
                            stats_by_source[provider]["updated"] += 1
                        elif outcome.error:
                            msg_status = "error"
                            stats_by_source[provider]["errors"] += 1
                            append_error_sample(
                                error_samples_by_source[provider],
                                limit=error_samples_limit,
                                message=outcome.error,
                            )

                    except Exception as e:
                        msg_status = "error"
                        stats_by_source[provider]["errors"] += 1
                        log_ingest_error(
                            LOGGER,
                            make_ingest_error(
                                e,
                                source=provider or "gmail",
                                stage="item_loop",
                                run_id=getattr(source_runs.get(provider or ""), "id", ""),
                                job_id=(normalized.get("external_id") if "normalized" in locals() and isinstance(normalized, dict) else ""),
                            ),
                            include_traceback=False,
                            level=logging.WARNING,
                        )
                        append_error_sample(
                            error_samples_by_source[provider],
                            limit=error_samples_limit,
                            message=f"{type(e).__name__}: {e}",
                        )

            except Exception as msg_e:
                msg_status = "error"
                msg_error = f"{type(msg_e).__name__}: {msg_e}"
                log_ingest_error(
                    LOGGER,
                    make_ingest_error(
                        msg_e,
                        source=provider or "gmail",
                        stage="message_processing",
                        run_id=getattr(source_runs.get(provider or ""), "id", ""),
                        job_id=message_id,
                    ),
                    include_traceback=False,
                    level=logging.WARNING,
                )
                if provider in stats_by_source:
                    stats_by_source[provider]["errors"] += 1
                    if len(error_samples_by_source[provider]) < error_samples_limit:
                        error_samples_by_source[provider].append(msg_error)
                else:
                    # Unknown provider errors are accounted globally by the processed row.
                    pass

            mark_processed_message(
                db,
                user_id=resolved_user_id,
                gmail_message_id=message_id,
                gmail_thread_id=thread_id,
                provider=provider,
                label=label_value,
                internal_unix=internal_unix,
                status=msg_status,
                error_text=msg_error or None,
                jobs_created=msg_created,
                jobs_updated=msg_updated,
                variants_upserted=msg_variants,
            )
            db.commit()
            for source in requested_sources:
                save_active_progress(
                    db,
                    source_runs[source],
                    pct=int(round(100.0 * float(idx) / float(refs_total))),
                    detail=f"message {idx}/{refs_total}",
                    messages_total=int(refs_total),
                )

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
                source="gmail",
                stage="run_gmail_ingest",
                run_id=",".join(str(getattr(x, "id", "")) for x in source_runs.values()),
            ),
        )
        ok = False
        fatal_error = str(e)

    finished_at = _utcnow()
    total_fetched = 0
    total_created = 0
    total_updated = 0
    total_skipped = 0
    total_errors = 0

    for source in requested_sources:
        source_stats = stats_by_source[source]
        fetched = int(source_stats.get("fetched") or 0)
        created = int(source_stats.get("created") or 0)
        updated = int(source_stats.get("updated") or 0)
        skipped = int(source_stats.get("skipped") or 0)
        errors = int(source_stats.get("errors") or 0)
        if not ok:
            errors += 1

        stats = build_last_run_stats(
            started_at=now,
            finished_at=finished_at,
            fetched=fetched,
            created=created,
            updated=updated,
            skipped=skipped,
            errors=errors,
        )
        stats.update(finalize_mapping_diagnostics(mapping_diag_by_source[source]))
        existing_cursor = load_source_cursor(source_runs[source])
        after_by_user = (
            dict(existing_cursor.get("gmail_after_unix_by_user"))
            if isinstance(existing_cursor.get("gmail_after_unix_by_user"), dict)
            else {}
        )
        after_by_user[user_cursor_key] = int(max_seen_after)

        cursor_updates = {
            "gmail_label": label_value,
            "gmail_query": query_value,
            "gmail_max_messages": limit_reported,
            "gmail_backfill": int(bool(backfill)),
            "gmail_force_reprocess": int(bool(force_reprocess)),
            "gmail_after_unix": max_seen_after,
            "gmail_after_unix_by_user": after_by_user,
            "gmail_messages_seen": messages_seen,
            "gmail_messages_skipped_processed": messages_skipped_processed,
            "active_progress": None,
        }

        last_error = None
        if not ok:
            last_error = fatal_error
        elif error_samples_by_source[source]:
            last_error = "; ".join(error_samples_by_source[source][:3])

        finalize_source_run(
            db,
            sr=source_runs[source],
            source=source,
            started_at=now,
            finished_at=finished_at,
            ok=ok,
            stats=stats,
            params={
                "provider": source,
                "gmail_label": label_value,
                "gmail_query": query_value,
                "gmail_max_messages": limit_reported,
                "gmail_backfill": bool(backfill),
                "gmail_force_reprocess": bool(force_reprocess),
                "gmail_after_unix_before": previous_after,
                "gmail_after_unix_after": max_seen_after,
                "gmail_credentials_file": str(credentials_file or ""),
                "gmail_token_file": str(token_file or ""),
                "user_id": int(resolved_user_id),
            },
            cursor_updates=cursor_updates,
            last_error=last_error,
        )

        total_fetched += fetched
        total_created += created
        total_updated += updated
        total_skipped += skipped
        total_errors += errors

    return {
        "source": "gmail",
        "label": label_value,
        "query": query_value,
        "max_messages": limit_reported,
        "backfill": bool(backfill),
        "force_reprocess": bool(force_reprocess),
        "messages_seen": messages_seen,
        "messages_skipped_processed": messages_skipped_processed,
        "fetched": total_fetched,
        "created": total_created,
        "updated": total_updated,
        "skipped": total_skipped,
        "errors": total_errors,
        "sources": stats_by_source,
        "error_samples": error_samples_by_source,
        "ok": ok,
        "error": fatal_error if not ok else None,
        "cancelled": bool((not ok) and (not fatal_error)),
    }

