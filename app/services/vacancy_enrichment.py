from __future__ import annotations

import re
from datetime import datetime, timedelta

import requests

from app.models import Job, JobSource
from app.services.http_resilience import request_with_resilience
from app.services.job_scoring_sync import sync_job_score_fields
from app.services.public_links import ba_jobdetail_url
from app.services.text_clean import clean_html_text
from app.services.time_utils import utc_now_naive
from app.services.url_security import safe_external_http_url
from app.services.vacancy_extractors import extract_for_source_html, host_from_url


ENRICH_STATUS_OK = "ok"
ENRICH_STATUS_TOO_SHORT = "too_short"
ENRICH_STATUS_FAILED = "failed"
ENRICH_STATUS_BLOCKED = "blocked"
ENRICH_STATUS_AUTO_PAUSED = "auto_paused"
AVAILABILITY_STATUS_UNKNOWN = "unknown"
AVAILABILITY_STATUS_AVAILABLE = "available"
AVAILABILITY_STATUS_UNAVAILABLE = "unavailable"

_MIN_FULL_TEXT_LEN = 250
_HTTP_TIMEOUT_SEC = 15
_MIN_ALPHA_RATIO = 0.55
_MAX_REPEAT_LINE_RATIO = 0.60
_MIN_REPEAT_LINES = 6
_UNAVAILABLE_HTTP_CODES = {404, 410, 451}
_UNAVAILABLE_URL_MARKERS = (
    "/404",
    "not-found",
    "job-not-found",
    "stelle-nicht-gefunden",
    "anzeige-nicht-mehr-verfuegbar",
    "anzeige-nicht-mehr-verfugbar",
)
_UNAVAILABLE_PATTERNS_COMMON = (
    r"\b(?:job|stelle|anzeige|page)\s+(?:not\s+found|nicht\s+gefunden)\b",
    r"\b404\b",
    r"\b(?:nicht mehr verf(?:ue|u)gbar|no longer available|is no longer available)\b",
    r"\b(?:wurde gel(?:oe|o)scht|has been removed|was removed|position has been filled)\b",
    r"\b(?:not accepting applications|no longer accepting applications)\b",
    r"\bdiese anzeige (?:ist )?(?:leider )?nicht mehr verf(?:ue|u)gbar\b",
)
_UNAVAILABLE_SCAN_CHARS = 200000
_UNAVAILABLE_TEXT_CHARS = 8000
_BA_EMPTY_SHELL_MAX_TEXT_LEN = 180
_NOISE_PATTERNS = (
    r"\bcookie(?:s)?\b",
    r"\bdatenschutz\b",
    r"\bprivacy\b",
    r"\baccept all\b",
    r"\benable javascript\b",
    r"\bcloudflare\b",
    r"\bcaptcha\b",
    r"\baccess denied\b",
    r"\bverify you are human\b",
    r"\brobot check\b",
)
_NOISE_MIN_TOTAL_HITS = 3
_NOISE_MIN_UNIQUE_HITS = 2
_AUTO_ENRICH_FAIL_STATUSES = {ENRICH_STATUS_FAILED, ENRICH_STATUS_BLOCKED}
_AUTO_ENRICH_RETRY_COOLDOWN = timedelta(hours=24)
_AUTO_ENRICH_DISABLE_AFTER = timedelta(days=3)
MANUAL_DESCRIPTION_SOURCES = "*"
MANUAL_DESCRIPTION_ERROR_NOT_ALLOWED = "manual_description_not_allowed"
MANUAL_DESCRIPTION_ERROR_EMPTY = "manual_description_empty"


def is_manual_description_source_allowed(source: str | None) -> bool:
    _ = source
    return True


def save_manual_description_for_job(job: Job, raw_text: str) -> tuple[bool, str]:
    source = (job.source or "").strip().lower()
    if not is_manual_description_source_allowed(source):
        return False, MANUAL_DESCRIPTION_ERROR_NOT_ALLOWED

    text = (raw_text or "").strip()
    if not text:
        return False, MANUAL_DESCRIPTION_ERROR_EMPTY

    changed = False
    now = utc_now_naive()
    if (job.vacancy_full_text or "").strip() != text:
        job.vacancy_full_text = text
        changed = True
    if (job.enrichment_source or "") != "manual_input":
        job.enrichment_source = "manual_input"
        changed = True
    if (job.enrichment_status or "") != "ok":
        job.enrichment_status = "ok"
        changed = True
    if job.enrichment_error:
        job.enrichment_error = None
        changed = True
    if (job.availability_status or "") != AVAILABILITY_STATUS_AVAILABLE:
        job.availability_status = AVAILABILITY_STATUS_AVAILABLE
        changed = True
    if changed or job.availability_checked_at is None:
        job.availability_checked_at = now
    if job.availability_error:
        job.availability_error = None
        changed = True
    if reset_auto_enrich_retry_state(job):
        changed = True
    if sync_job_score_fields(job):
        changed = True

    if changed:
        job.availability_checked_at = now
        job.enriched_at = now
    return changed, ""


def _source_snapshot_text(job: Job) -> tuple[str, str]:
    text = (job.description_text or "").strip()
    html = (job.description_html or "").strip()
    if not text and html:
        text = clean_html_text(html)
    return (html or ""), (text or "")


def _resolve_job_url(db, job: Job) -> str:
    direct = safe_external_http_url(job.url or "")
    if direct:
        return direct

    if (job.source or "").strip().lower() in {"ba", "ba_it_100km"}:
        ba_url = ba_jobdetail_url(job.external_id or "")
        if ba_url:
            return ba_url

    sources = (
        db.query(JobSource)
        .filter(JobSource.job_id == job.id)
        .order_by(JobSource.last_seen_at.desc())
        .all()
    )
    for source_row in sources:
        candidate = safe_external_http_url(source_row.url or "")
        if candidate:
            return candidate
        if (source_row.source or "").strip().lower() in {"ba", "ba_it_100km"}:
            ba_url = ba_jobdetail_url(source_row.external_id or "")
            if ba_url:
                return ba_url

    return ""


def _prefer_source_snapshot_for_short_text(
    source_name: str,
    job: Job,
    html: str,
    text: str,
    selected_source: str,
) -> tuple[str, str, str]:
    if source_name in ("ba", "ba_it_100km", "arbeitnow", "kleinanzeigen") and len(text) < _MIN_FULL_TEXT_LEN:
        snap_html, snap_text = _source_snapshot_text(job)
        if len(snap_text) > len(text):
            html = snap_html or html
            text = snap_text
            selected_source = "source_snapshot"
    return html, text, selected_source


def _detect_unavailable_reason(
    source_name: str,
    final_url: str,
    status_code: int | None,
    raw_html: str,
) -> str:
    if status_code is not None and int(status_code) in _UNAVAILABLE_HTTP_CODES:
        return f"vacancy unavailable (http {int(status_code)})"

    url_l = (final_url or "").strip().lower()
    for marker in _UNAVAILABLE_URL_MARKERS:
        if marker in url_l:
            return "vacancy unavailable (url marker)"

    if not raw_html:
        return ""
    text = clean_html_text((raw_html or "")[:_UNAVAILABLE_SCAN_CHARS]).lower()
    if not text:
        return ""
    text = text[:_UNAVAILABLE_TEXT_CHARS]

    src = (source_name or "").strip().lower()
    if src in {"ba", "ba_it_100km"} and int(status_code or 0) == 200 and _is_ba_empty_shell_page(raw_html):
        return "vacancy unavailable (ba empty shell page)"

    source_patterns: tuple[str, ...] = ()
    if src in {"ba", "ba_it_100km"}:
        source_patterns = (
            r"\bdieses stellenangebot gibt es nicht oder nicht mehr\b",
        )
    elif src in ("stepstone", "stepstone_email"):
        # Stepstone offline/expired page marker (can appear even with HTTP 200).
        source_patterns = (
            r"\bthis listing went offline\b",
        )
    patterns = _UNAVAILABLE_PATTERNS_COMMON + source_patterns
    for pattern in patterns:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return "vacancy unavailable (page marker)"
    return ""


def _is_ba_empty_shell_page(raw_html: str) -> bool:
    html = (raw_html or "").strip()
    if not html:
        return False
    low = html.lower()
    if "<jb-root" not in low:
        return False
    if not re.search(r'<base\b[^>]*\bhref\s*=\s*(["\'])/jobsuche/\1', low, flags=re.IGNORECASE):
        return False
    if "detail-beschreibung-text-container" in low:
        return False
    short_text = clean_html_text(html[:12000])
    return len((short_text or "").strip()) <= _BA_EMPTY_SHELL_MAX_TEXT_LEN


def _status_from_text(text: str) -> tuple[str, str]:
    text = (text or "").strip()
    if len(text) < _MIN_FULL_TEXT_LEN:
        if text:
            return ENRICH_STATUS_TOO_SHORT, f"text too short ({len(text)})"
        return ENRICH_STATUS_FAILED, "empty extracted text"

    quality_issues = _collect_quality_issues(text)
    if quality_issues:
        return ENRICH_STATUS_FAILED, "low quality extracted text: " + "; ".join(quality_issues)

    return ENRICH_STATUS_OK, ""


def _prefer_existing_full_text_for_short_result(
    job: Job,
    *,
    status: str,
    error_text: str,
    html: str,
    text: str,
    selected_source: str,
) -> tuple[str, str, str, str, str]:
    """
    Keep longer previously saved full text when fresh extraction is too short.
    """
    if status != ENRICH_STATUS_TOO_SHORT:
        return status, error_text, html, text, selected_source

    current_text = (job.vacancy_full_text or "").strip()
    new_text = (text or "").strip()
    if len(current_text) <= len(new_text):
        return status, error_text, html, text, selected_source

    text = current_text
    current_html = (job.vacancy_full_html or "").strip()
    if current_html and len(current_html) > len((html or "").strip()):
        html = current_html
    selected_source = (job.enrichment_source or selected_source or "existing_full_text")
    status, error_text = _status_from_text(text)
    return status, error_text, html, text, selected_source


def _is_unavailable_failed(status: str, error_text: str) -> bool:
    if status != ENRICH_STATUS_FAILED:
        return False
    return (error_text or "").strip().lower().startswith("vacancy unavailable")


def reset_auto_enrich_retry_state(job: Job) -> bool:
    changed = False
    if int(job.enrichment_auto_fail_count or 0) != 0:
        job.enrichment_auto_fail_count = 0
        changed = True
    if job.enrichment_auto_first_failed_at is not None:
        job.enrichment_auto_first_failed_at = None
        changed = True
    if job.enrichment_auto_last_failed_at is not None:
        job.enrichment_auto_last_failed_at = None
        changed = True
    if job.enrichment_auto_disabled_at is not None:
        job.enrichment_auto_disabled_at = None
        changed = True
    return changed


def auto_enrich_pause_reason(job: Job, *, now: datetime | None = None) -> str:
    ref = now or utc_now_naive()
    if getattr(job, "enrichment_auto_disabled_at", None):
        return "disabled"
    last_failed_at = getattr(job, "enrichment_auto_last_failed_at", None)
    if last_failed_at and (last_failed_at + _AUTO_ENRICH_RETRY_COOLDOWN) > ref:
        return "cooldown"
    return ""


def is_auto_enrich_allowed(job: Job, *, now: datetime | None = None) -> bool:
    return not bool(auto_enrich_pause_reason(job, now=now))


def is_job_unavailable(job: Job) -> bool:
    return (job.availability_status or "").strip().lower() == AVAILABILITY_STATUS_UNAVAILABLE


def _update_auto_enrich_retry_state(job: Job, *, status: str, now: datetime) -> bool:
    clean_status = (status or "").strip().lower()
    if clean_status not in _AUTO_ENRICH_FAIL_STATUSES:
        return reset_auto_enrich_retry_state(job)

    changed = False
    if not job.enrichment_auto_first_failed_at:
        job.enrichment_auto_first_failed_at = now
        changed = True
    if job.enrichment_auto_last_failed_at != now:
        job.enrichment_auto_last_failed_at = now
        changed = True
    next_fail_count = int(job.enrichment_auto_fail_count or 0) + 1
    if int(job.enrichment_auto_fail_count or 0) != next_fail_count:
        job.enrichment_auto_fail_count = next_fail_count
        changed = True

    first_failed_at = job.enrichment_auto_first_failed_at or now
    should_disable = (first_failed_at + _AUTO_ENRICH_DISABLE_AFTER) <= now
    if should_disable:
        if job.enrichment_auto_disabled_at != now:
            job.enrichment_auto_disabled_at = now
            changed = True
    elif job.enrichment_auto_disabled_at is not None:
        job.enrichment_auto_disabled_at = None
        changed = True

    return changed


def _collect_quality_issues(text: str) -> list[str]:
    issues: list[str] = []
    alpha_ratio = _alpha_ratio(text)
    if alpha_ratio < _MIN_ALPHA_RATIO:
        issues.append(f"alpha_ratio={int(round(alpha_ratio * 100))}%")

    repeat_ratio, total_lines = _repeat_line_ratio(text)
    if total_lines >= _MIN_REPEAT_LINES and repeat_ratio > _MAX_REPEAT_LINE_RATIO:
        issues.append(
            f"repeated_lines={int(round(repeat_ratio * 100))}%({total_lines} lines)"
        )

    noise_total, noise_unique = _noise_marker_hits(text)
    if noise_total >= _NOISE_MIN_TOTAL_HITS and noise_unique >= _NOISE_MIN_UNIQUE_HITS:
        issues.append(f"noise_markers={noise_total}/{noise_unique}")
    return issues


def _alpha_ratio(text: str) -> float:
    visible_chars = [ch for ch in text if not ch.isspace()]
    if not visible_chars:
        return 0.0
    alpha_chars = sum(1 for ch in visible_chars if ch.isalpha())
    return float(alpha_chars) / float(len(visible_chars))


def _repeat_line_ratio(text: str) -> tuple[float, int]:
    lines = [_normalize_quality_line(p) for p in re.split(r"[\r\n]+", text)]
    lines = [line for line in lines if line]
    total = len(lines)
    if total <= 1:
        return 0.0, total

    counts: dict[str, int] = {}
    for line in lines:
        counts[line] = counts.get(line, 0) + 1

    repeated = sum(cnt for cnt in counts.values() if cnt > 1)
    if repeated <= 1:
        return 0.0, total
    return float(repeated) / float(total), total


def _normalize_quality_line(line: str) -> str:
    out = (line or "").strip().lower()
    out = re.sub(r"\s+", " ", out)
    out = re.sub(r"^[\-\*\d\.\)\(]+\s*", "", out)
    return out.strip()


def _noise_marker_hits(text: str) -> tuple[int, int]:
    haystack = (text or "").lower()
    total_hits = 0
    unique_hits = 0
    for pattern in _NOISE_PATTERNS:
        matches = re.findall(pattern, haystack, flags=re.IGNORECASE)
        if matches:
            unique_hits += 1
            total_hits += len(matches)
    return total_hits, unique_hits


def enrich_job_from_url(
    db,
    job_id: int,
    *,
    is_auto: bool = False,
    reset_auto_state: bool = False,
) -> dict:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return {
            "ok": False,
            "status": ENRICH_STATUS_FAILED,
            "error": "job not found",
            "job_id": job_id,
            "url": "",
            "final_url": "",
            "mode": "http",
            "timeout_sec": None,
        }

    pre_changed = False
    if reset_auto_state:
        pre_changed = reset_auto_enrich_retry_state(job)

    if is_auto:
        pause_reason = auto_enrich_pause_reason(job)
        if pause_reason:
            return {
                "ok": False,
                "status": ENRICH_STATUS_AUTO_PAUSED,
                "error": f"auto enrichment paused: {pause_reason}",
                "job_id": job_id,
                "url": (job.url or "").strip(),
                "final_url": (job.url or "").strip(),
                "mode": "http",
                "timeout_sec": None,
                "changed": False,
            }

    url = _resolve_job_url(db, job)
    if not url:
        job.enrichment_status = ENRICH_STATUS_FAILED
        job.enrichment_error = "job url is empty"
        job.enrichment_source = None
        if pre_changed:
            job.enriched_at = utc_now_naive()
        else:
            job.enriched_at = utc_now_naive()
        db.commit()
        return {
            "ok": False,
            "status": ENRICH_STATUS_FAILED,
            "error": "job url is empty",
            "job_id": job_id,
            "url": "",
            "final_url": "",
            "mode": "http",
            "timeout_sec": None,
        }

    source_name = (job.source or "").strip().lower()
    final_url = url
    selected_source = "http"
    mode = "http"
    timeout_sec: int | None = None
    parsed_company_name = ""
    try:
        resp = request_with_resilience(
            "GET",
            url,
            timeout=_HTTP_TIMEOUT_SEC,
            allow_redirects=True,
            request_fn=requests.get,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                )
            },
        )
        final_url = (resp.url or url).strip() or url
        content_type = (resp.headers.get("content-type") or "").lower()
        if resp.status_code in (401, 403, 429):
            status = ENRICH_STATUS_BLOCKED
            error_text = f"http {resp.status_code}"
            text = ""
            html = ""
        elif resp.status_code in _UNAVAILABLE_HTTP_CODES:
            status = ENRICH_STATUS_FAILED
            error_text = f"vacancy unavailable (http {resp.status_code})"
            text = ""
            html = ""
        elif resp.status_code >= 400:
            status = ENRICH_STATUS_FAILED
            error_text = f"http {resp.status_code}"
            text = ""
            html = ""
        elif "html" not in content_type and "xml" not in content_type:
            status = ENRICH_STATUS_FAILED
            error_text = f"unsupported content-type: {content_type or 'unknown'}"
            text = ""
            html = ""
        else:
            unavailable_reason = _detect_unavailable_reason(
                source_name,
                final_url,
                resp.status_code,
                resp.text or "",
            )
            if unavailable_reason:
                status = ENRICH_STATUS_FAILED
                error_text = unavailable_reason
                text = ""
                html = ""
            else:
                html, text, parsed_company_name = extract_for_source_html(
                    source_name,
                    resp.text or "",
                    final_url,
                )
                html, text, selected_source = _prefer_source_snapshot_for_short_text(
                    source_name,
                    job,
                    html,
                    text,
                    selected_source,
                )
                status, error_text = _status_from_text(text)
    except requests.Timeout:
        status = ENRICH_STATUS_FAILED
        error_text = "timeout"
        text = ""
        html = ""
    except Exception as e:
        status = ENRICH_STATUS_FAILED
        error_text = str(e)
        text = ""
        html = ""

    status, error_text, html, text, selected_source = _prefer_existing_full_text_for_short_result(
        job,
        status=status,
        error_text=error_text,
        html=html,
        text=text,
        selected_source=selected_source,
    )

    new_text = (text or "").strip() or None
    new_html = (html or "").strip() or None
    new_error = (error_text or "").strip() or None
    new_url = (final_url or "").strip() or url

    changed = bool(pre_changed)
    now = utc_now_naive()
    if new_url != (job.url or ""):
        job.url = new_url
        changed = True
    if new_text is not None and new_text != (job.vacancy_full_text or None):
        job.vacancy_full_text = new_text
        changed = True
    if new_html is not None and new_html != (job.vacancy_full_html or None):
        job.vacancy_full_html = new_html
        changed = True
    if parsed_company_name and parsed_company_name != (job.company_name or ""):
        job.company_name = parsed_company_name
        changed = True
    if selected_source != (job.enrichment_source or None):
        job.enrichment_source = selected_source
        changed = True
    if status != (job.enrichment_status or None):
        job.enrichment_status = status
        changed = True
    if new_error != (job.enrichment_error or None):
        job.enrichment_error = new_error
        changed = True
    if _is_unavailable_failed(status, new_error or ""):
        availability_status = AVAILABILITY_STATUS_UNAVAILABLE
    elif status in {ENRICH_STATUS_OK, ENRICH_STATUS_TOO_SHORT}:
        availability_status = AVAILABILITY_STATUS_AVAILABLE
    else:
        availability_status = AVAILABILITY_STATUS_UNKNOWN
    if availability_status != (job.availability_status or None):
        job.availability_status = availability_status
        changed = True
    if job.availability_checked_at != now:
        job.availability_checked_at = now
        changed = True
    availability_error = (
        new_error if availability_status == AVAILABILITY_STATUS_UNAVAILABLE else None
    )
    if availability_error != (job.availability_error or None):
        job.availability_error = availability_error
        changed = True

    # Keep stored score/flags in sync with the same blob used in UI breakdown.
    if sync_job_score_fields(job):
        changed = True

    if is_auto and _update_auto_enrich_retry_state(job, status=status, now=now):
        changed = True

    if changed:
        job.enriched_at = now
        db.commit()

    return {
        "ok": status == ENRICH_STATUS_OK,
        "status": status,
        "error": new_error,
        "job_id": job_id,
        "host": host_from_url(new_url),
        "text_len": len(new_text or ""),
        "url": new_url,
        "final_url": new_url,
        "mode": mode,
        "timeout_sec": timeout_sec,
        "changed": changed,
    }
