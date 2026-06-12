from __future__ import annotations

import re

from app.models import (
    ApplicationDraft,
    ApplicationPipeline,
    Job,
    JobSource,
    JobVariant,
    PIPELINE_STATUS_APPLIED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_REVIEWED,
    UserJob,
)
from app.services.application_pipeline import (
    PIPELINE_STATUS_LABELS,
    can_enrich_pipeline_status,
    is_enrichment_disabled_for_source,
    requires_manual_description_before_pipeline,
)
from app.services.application_apply_metadata import APPLY_CHANNELS, merge_apply_metadata
from app.services.application_submit_gate import evaluate_pre_submit_gate
from app.services.company_application_history import list_company_application_history
from app.services.company_profiles import load_company_profile_payload
from app.services.job_contacts import get_user_job_contact, job_contact_payload
from app.services.public_links import ba_jobdetail_url, public_job_url
from app.services.url_security import safe_external_http_url
from app.services.user_context import get_active_user_id
from app.i18n import T


def _t(key: str) -> str:
    return T.get(key, key)


def split_city_tokens(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    ellipsis_match = re.search(r"(?:\.{3}|…)", text)
    if ellipsis_match:
        cut_at = text.rfind(",", 0, ellipsis_match.start())
        if cut_at >= 0:
            text = text[:cut_at]
        else:
            text = text[:ellipsis_match.start()]
        text = text.strip(" ,;")
        if not text:
            return []
    parts = re.split(r",|;|\||/|\bund\b|&", text, flags=re.IGNORECASE)
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        token = re.sub(r"\s+", " ", (part or "").strip()).strip(". ")
        if len(token) < 2:
            continue
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(token)
    return out


def job_public_url(job: Job) -> str:
    return public_job_url(
        source=job.source,
        url=job.url or "",
        title=job.title,
        company=job.company_name,
        city=job.company_city or "",
    )


def build_job_sources_out(db, job: Job) -> list[dict[str, str]]:
    sources = db.query(JobSource).filter(JobSource.job_id == job.id).order_by(JobSource.source.asc()).all()
    out: list[dict[str, str]] = []
    for source_row in sources:
        link = public_job_url(
            source=source_row.source,
            url=source_row.url or "",
            title=job.title,
            company=job.company_name,
            city=job.company_city or "",
        )
        if not link and (source_row.source or "").strip().lower() == "ba":
            link = ba_jobdetail_url(source_row.external_id)
        out.append(
            {
                "source": source_row.source,
                "url": link,
                "external_id": source_row.external_id or "",
            }
        )
    if out:
        return out
    effective_link = job_public_url(job)
    if not effective_link and (job.source or "").strip().lower() == "ba":
        effective_link = ba_jobdetail_url(job.external_id)
    return [{"source": job.source, "url": effective_link, "external_id": job.external_id or ""}]


def _variant_city_tokens(variant: JobVariant) -> list[str]:
    city = (variant.city or "").strip()
    if city:
        return [city]
    return split_city_tokens(variant.location_text or "")


def _variant_public_url(job: Job, variant: JobVariant) -> str:
    link = public_job_url(
        source=variant.source,
        url=variant.url or "",
        title=job.title,
        company=job.company_name,
        city=variant.city or job.company_city or "",
    )
    if not link and (variant.source or "").strip().lower() == "ba":
        link = ba_jobdetail_url(variant.external_id)
    return link


def collect_related_city_variants(db, job: Job) -> list[dict[str, str]]:
    variants = (
        db.query(JobVariant)
        .filter(JobVariant.job_id == job.id)
        .order_by(JobVariant.city.asc().nullslast(), JobVariant.source.asc(), JobVariant.last_seen_at.desc())
        .all()
    )
    related_cities: list[dict[str, str]] = []
    seen_index: dict[str, int] = {}
    for variant in variants:
        source = (variant.source or "").strip().lower()
        link = _variant_public_url(job, variant)
        for token in _variant_city_tokens(variant):
            key = token.lower()
            if key in seen_index:
                current = related_cities[seen_index[key]]
                if link and not current.get("url"):
                    current["url"] = link
                    current["source"] = source
                continue
            seen_index[key] = len(related_cities)
            related_cities.append(
                {
                    "city": token,
                    "source": source,
                    "url": link,
                }
            )
    return related_cities


def pick_enrichment_url(job: Job, sources_out: list[dict[str, str]]) -> str:
    enrichment_url = safe_external_http_url(job.url or "")
    if enrichment_url:
        return enrichment_url
    for source_row in sources_out:
        candidate = (source_row.get("url") or "").strip()
        if candidate:
            return candidate
    return ""


def manual_description_meta(job: Job) -> dict[str, bool]:
    from app.services.vacancy_enrichment import is_manual_description_source_allowed

    return {
        "manual_desc_allowed": is_manual_description_source_allowed(job.source),
        "manual_desc_has_full": bool((job.vacancy_full_text or "").strip()),
    }


def enrichment_summary_meta(job: Job) -> dict[str, str]:
    status = (job.enrichment_status or "").strip().lower()
    source = (job.enrichment_source or "").strip().lower()
    error = (job.enrichment_error or "").strip()
    has_full_text = bool((job.vacancy_full_text or "").strip())

    if source == "manual_input":
        return {"key": "manual", "tone": "ok"}
    if error or status in {"failed", "blocked"}:
        return {"key": "failed", "tone": "bad"}
    if status == "too_short":
        return {"key": "too_short", "tone": "warn"}
    if status == "ok":
        return {"key": "ok", "tone": "ok"}
    if status == "skipped_full_source" or has_full_text:
        return {"key": "ready", "tone": "ok"}
    return {"key": "empty", "tone": "muted"}


def can_job_detail_create_draft(status: str) -> bool:
    cur = (status or "").strip().lower()
    if not cur:
        return False
    flow = [
        PIPELINE_STATUS_NEW,
        PIPELINE_STATUS_ENRICHED,
        PIPELINE_STATUS_DRAFT_READY,
        PIPELINE_STATUS_REVIEWED,
        PIPELINE_STATUS_APPLY_IN_PROGRESS,
        PIPELINE_STATUS_APPLIED,
    ]
    if cur not in flow:
        return False
    return flow.index(cur) < flow.index(PIPELINE_STATUS_DRAFT_READY)


def job_detail_pipeline_meta(db, job: Job, enrichment_url: str) -> dict[str, object]:
    user_id = get_active_user_id(db)
    pipeline_item = (
        db.query(ApplicationPipeline)
        .join(UserJob, UserJob.job_id == ApplicationPipeline.job_id)
        .filter(
            ApplicationPipeline.job_id == job.id,
            ApplicationPipeline.user_id == user_id,
            UserJob.user_id == user_id,
        )
        .order_by(ApplicationPipeline.id.desc())
        .first()
    )
    pipeline_status = pipeline_item.status if pipeline_item else ""
    apply_metadata = merge_apply_metadata(job=job, existing=pipeline_item)

    pipeline_has_draft = False
    job_can_enrich = bool((enrichment_url or "").strip())
    pipeline_can_enrich = False
    pipeline_item_id = None
    if pipeline_item:
        pipeline_item_id = pipeline_item.id
        pipeline_has_draft = (
            db.query(ApplicationDraft.id)
            .filter(
                ApplicationDraft.job_id == job.id,
                ApplicationDraft.user_id == user_id,
            )
            .order_by(ApplicationDraft.id.desc())
            .first()
            is not None
        )
        pipeline_enrich_disabled_source = is_enrichment_disabled_for_source(job.source)
        pipeline_can_enrich = (
            bool((enrichment_url or "").strip())
            and can_enrich_pipeline_status(pipeline_item.status)
            and (not pipeline_enrich_disabled_source)
        )

    return {
        "pipeline_status": pipeline_status,
        "pipeline_status_label": (
            PIPELINE_STATUS_LABELS.get(pipeline_item.status, pipeline_item.status) if pipeline_item else ""
        ),
        "pipeline_status_reason": (pipeline_item.status_reason or "") if pipeline_item else "",
        "apply_channel": apply_metadata.apply_channel,
        "apply_channel_detail": apply_metadata.apply_channel_detail,
        "user_note": apply_metadata.user_note,
        "apply_channel_options": sorted(APPLY_CHANNELS),
        "pipeline_can_draft_ready": can_job_detail_create_draft(pipeline_status),
        "pipeline_has_draft": pipeline_has_draft,
        "pipeline_item_id": pipeline_item_id,
        "pipeline_can_enrich": pipeline_can_enrich,
        "job_can_enrich": job_can_enrich,
    }


def job_detail_submit_meta(
    db,
    *,
    job: Job,
    pipeline_status: str,
    pipeline_has_draft: bool,
) -> dict[str, object]:
    visible = bool((pipeline_status or "").strip()) or bool(pipeline_has_draft)
    if not visible:
        return {
            "submit_readiness_visible": False,
            "submit_stage_pending": False,
            "submit_ready": False,
            "submit_blocks": [],
            "submit_warnings": [],
        }
    gate = evaluate_pre_submit_gate(db, job_id=job.id, is_manual_apply=False, override_reason="")
    blocks = [
        str(text).strip()
        for text in (gate.get("blocks") or [])
        if str(text).strip() and not str(text).strip().startswith("Apply requires pipeline status")
    ]
    warnings = [str(text).strip() for text in (gate.get("warnings") or []) if str(text).strip()]
    stage_pending = (pipeline_status or "").strip().lower() != PIPELINE_STATUS_APPLY_IN_PROGRESS
    return {
        "submit_readiness_visible": True,
        "submit_stage_pending": stage_pending,
        "submit_ready": (not stage_pending) and not blocks,
        "submit_blocks": blocks,
        "submit_warnings": warnings,
    }


def job_detail_next_action_meta(*, job: Job, pipeline_status: str, pipeline_has_draft: bool) -> dict[str, str]:
    status = (pipeline_status or "").strip().lower()
    if not status:
        if requires_manual_description_before_pipeline(job):
            return {
                "next_action_title": _t("job.detail.next_action.manual_desc.title"),
                "next_action_hint": _t("job.detail.next_action.manual_desc.hint"),
            }
        return {
            "next_action_title": _t("job.detail.next_action.add_pipeline.title"),
            "next_action_hint": _t("job.detail.next_action.add_pipeline.hint"),
        }
    if status in {PIPELINE_STATUS_NEW, PIPELINE_STATUS_ENRICHED} and not pipeline_has_draft:
        return {
            "next_action_title": _t("job.detail.next_action.create_draft.title"),
            "next_action_hint": _t("job.detail.next_action.create_draft.hint"),
        }
    if pipeline_has_draft and status in {
        PIPELINE_STATUS_NEW,
        PIPELINE_STATUS_ENRICHED,
        PIPELINE_STATUS_DRAFT_READY,
    }:
        return {
            "next_action_title": _t("job.detail.next_action.review_draft.title"),
            "next_action_hint": _t("job.detail.next_action.review_draft.hint"),
        }
    if status == PIPELINE_STATUS_REVIEWED:
        return {
            "next_action_title": _t("job.detail.next_action.finish_apply.title"),
            "next_action_hint": _t("job.detail.next_action.finish_apply.hint"),
        }
    if status == PIPELINE_STATUS_APPLY_IN_PROGRESS:
        return {
            "next_action_title": _t("job.detail.next_action.confirm_apply.title"),
            "next_action_hint": _t("job.detail.next_action.confirm_apply.hint"),
        }
    if status == PIPELINE_STATUS_APPLIED:
        return {
            "next_action_title": _t("job.detail.next_action.wait_response.title"),
            "next_action_hint": _t("job.detail.next_action.wait_response.hint"),
        }
    return {
        "next_action_title": _t("job.detail.next_action.check_status.title"),
        "next_action_hint": _t("job.detail.next_action.check_status.hint"),
    }


def build_job_detail_payload(db, job: Job, *, tags: list[str], applied: bool) -> tuple[dict[str, object], list[dict[str, str]]]:
    sources_out = build_job_sources_out(db, job)
    related_cities = collect_related_city_variants(db, job)
    enrichment_url = pick_enrichment_url(job, sources_out)
    pipeline_meta = job_detail_pipeline_meta(db, job, enrichment_url)
    contact = get_user_job_contact(db, job_id=int(job.id))
    company_history = list_company_application_history(
        db,
        company_name=job.company_name,
        exclude_job_id=int(job.id),
        limit=10,
    )
    company_profile = load_company_profile_payload(db, company_name=job.company_name)
    submit_meta = job_detail_submit_meta(
        db,
        job=job,
        pipeline_status=str(pipeline_meta.get("pipeline_status") or ""),
        pipeline_has_draft=bool(pipeline_meta.get("pipeline_has_draft")),
    )
    next_action_meta = job_detail_next_action_meta(
        job=job,
        pipeline_status=str(pipeline_meta.get("pipeline_status") or ""),
        pipeline_has_draft=bool(pipeline_meta.get("pipeline_has_draft")),
    )
    payload = {
        "id": job.id,
        "external_id": job.external_id or "",
        "ba_url": ba_jobdetail_url(job.external_id) if (job.source or "").strip().lower() == "ba" else "",
        "title": job.title,
        "company": job.company_name,
        "city": job.company_city or "",
        "location_text": job.location_text or "",
        "country": job.country or "",
        "is_remote": bool(job.is_remote),
        "url": job_public_url(job),
        "language_guess": job.language_guess or "",
        "seniority_guess": job.seniority_guess or "",
        "description": job.vacancy_full_text or job.description_text or "",
        "enrichment_status": job.enrichment_status or "",
        "enrichment_source": job.enrichment_source or "",
        "enrichment_summary": enrichment_summary_meta(job),
        "enrichment_url": enrichment_url,
        "enrichment_text_len": len((job.vacancy_full_text or "").strip()),
        "enrichment_html_len": len((job.vacancy_full_html or "").strip()),
        "enrichment_error": job.enrichment_error or "",
        "availability_status": job.availability_status or "",
        "availability_checked_at": job.availability_checked_at,
        "availability_error": job.availability_error or "",
        "tags": tags,
        "applied": applied,
        "sources": sources_out,
        "contact": job_contact_payload(contact),
        "company_history": company_history,
        "company_history_count": len(company_history),
        "company_profile": company_profile,
        **pipeline_meta,
        **submit_meta,
        **next_action_meta,
        **manual_description_meta(job),
        "pipeline_add_blocked_manual_desc": requires_manual_description_before_pipeline(job),
    }
    return payload, related_cities
