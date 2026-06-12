from math import ceil

from flask import jsonify, render_template, request

from app.db import SessionLocal
from app.models import PIPELINE_STATUS_APPLIED, PIPELINE_STATUSES_ALL
from app.services.application_pipeline import (
    PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED,
    PIPELINE_STATUS_LABELS,
    PipelineAddError,
    add_job_to_pipeline_checked,
    collect_manual_pipeline_job_form,
    collect_pipeline_enrich_filters,
    collect_pipeline_remove_form,
    count_pipeline_items,
    create_manual_job_and_add_pipeline,
    enrich_pipeline_items,
    enrich_pipeline_item_job,
    list_pipeline_item_ids,
    list_pipeline_items,
    list_pipeline_sources,
    normalize_pipeline_status,
    remove_pipeline_item,
)
from app.services.list_defaults import LIST_DEFAULTS
from app.services.pagination import build_pagination_links
from app.i18n import T
from app.web.routes.common import _fmt_date_de, _parse_date_yyyy_mm_dd, _redirect_next


def _t(key: str) -> str:
    return T.get(key, key)


def register(app):
    def _json_or_redirect(payload: dict):
        if request.form.get("next") or request.args.get("next"):
            return _redirect_next("applications_pipeline_page")
        return jsonify(payload)

    @app.get("/applications/pipeline")
    def applications_pipeline_page():
        status_filter = normalize_pipeline_status(request.args.get("status"))
        include_applied = status_filter == PIPELINE_STATUS_APPLIED
        source_filter = (request.args.get("source") or "").strip().lower()
        date_from_raw = (request.args.get("date_from") or "").strip()
        date_to_raw = (request.args.get("date_to") or "").strip()
        sort_by = (request.args.get("sort_by") or "updated_at").strip().lower()
        sort_dir = (request.args.get("sort_dir") or "desc").strip().lower()
        if sort_dir not in ("asc", "desc"):
            sort_dir = "desc"
        try:
            page = int(request.args.get("page", "1"))
        except (TypeError, ValueError):
            page = 1
        if page < 1:
            page = 1
        page_size = LIST_DEFAULTS.applications_pipeline_page_size
        date_from = _parse_date_yyyy_mm_dd(date_from_raw)
        date_to = _parse_date_yyyy_mm_dd(date_to_raw)

        db = SessionLocal()
        try:
            items_total = count_pipeline_items(
                db,
                status=status_filter,
                include_applied=include_applied,
                source=source_filter,
                date_from=date_from,
                date_to=date_to,
            )
            total_pages = max(1, int(ceil(items_total / float(page_size))))
            if page > total_pages:
                page = total_pages
            items = list_pipeline_items(
                db,
                status=status_filter,
                include_applied=include_applied,
                source=source_filter,
                date_from=date_from,
                date_to=date_to,
                sort_by=sort_by,
                sort_dir=sort_dir,
                page=page,
                page_size=page_size,
            )
            sources = list_pipeline_sources(db, include_applied=include_applied)
            status_options = [
                {"key": key, "label": PIPELINE_STATUS_LABELS.get(key, key)}
                for key in PIPELINE_STATUSES_ALL
            ]
            for item in items:
                item["created_at_label"] = _fmt_date_de(item.get("created_at"))
                item["updated_at_label"] = _fmt_date_de(item.get("updated_at"))
                item["enriched_at_label"] = _fmt_date_de(
                    (item.get("job") or {}).get("enriched_at")
                )
            sla_due_count = sum(
                1
                for item in items
                if isinstance(item.get("sla"), dict) and item["sla"].get("requires_action")
            )
            return render_template(
                "applications_pipeline.html",
                items=items,
                status_options=status_options,
                available_sources=sources,
                status_filter=status_filter or "",
                source_filter=source_filter,
                date_from=date_from_raw,
                date_to=date_to_raw,
                sort_by=sort_by,
                sort_dir=sort_dir,
                items_total=items_total,
                sla_due_count=sla_due_count,
                page=page,
                total_pages=total_pages,
                page_links=build_pagination_links(page=page, total_pages=total_pages),
                page_size=page_size,
            )
        finally:
            db.close()

    @app.post("/applications/pipeline/add/<int:job_id>")
    def applications_pipeline_add_job(job_id: int):
        db = SessionLocal()
        try:
            try:
                add_job_to_pipeline_checked(
                    db,
                    job_id,
                    created_by="jobs_ui",
                )
            except PipelineAddError as exc:
                if exc.code == PIPELINE_ADD_ERROR_MANUAL_DESCRIPTION_REQUIRED:
                    return _t("pipeline.error.manual_desc_required"), 400
                return _t("pipeline.error.job_not_found"), 404
            return _redirect_next("applications_pipeline_page")
        finally:
            db.close()

    @app.post("/applications/pipeline/add-manual")
    def applications_pipeline_add_manual():
        db = SessionLocal()
        try:
            create_manual_job_and_add_pipeline(
                db,
                **collect_manual_pipeline_job_form(request.form),
                created_by="manual_ui",
            )
            return _redirect_next("applications_pipeline_page")
        finally:
            db.close()

    @app.post("/applications/pipeline/<int:item_id>/remove")
    def applications_pipeline_remove(item_id: int):
        form_payload = collect_pipeline_remove_form(request.form)
        db = SessionLocal()
        try:
            if not remove_pipeline_item(
                db,
                item_id,
                mark_skipped_for_jobs=True,
                **form_payload,
            ):
                return _t("pipeline.error.item_not_found"), 404
            return _json_or_redirect({"ok": True, "removed": True, "item_id": item_id})
        finally:
            db.close()

    @app.post("/applications/pipeline/<int:item_id>/enrich")
    def applications_pipeline_enrich(item_id: int):
        db = SessionLocal()
        try:
            result = enrich_pipeline_item_job(db, item_id)
            if result.get("error") == "pipeline item not found":
                return _t("pipeline.error.item_not_found"), 404
            if result.get("error") == "pipeline status is terminal":
                return _t("pipeline.error.item_terminal"), 400
            if str(result.get("error") or "").startswith("enrichment disabled for source:"):
                return _t("pipeline.error.enrich_source_disabled"), 400
            return _json_or_redirect(result)
        finally:
            db.close()

    @app.post("/applications/pipeline/enrich-all")
    def applications_pipeline_enrich_all():
        form_payload = collect_pipeline_enrich_filters(request.form)
        status_filter = form_payload["status"]
        source_filter = str(form_payload["source"] or "")
        date_from = _parse_date_yyyy_mm_dd(str(form_payload["date_from_raw"] or ""))
        date_to = _parse_date_yyyy_mm_dd(str(form_payload["date_to_raw"] or ""))

        db = SessionLocal()
        try:
            item_ids = list_pipeline_item_ids(
                db,
                status=status_filter,
                include_applied=bool(form_payload["include_applied"]),
                source=source_filter,
                date_from=date_from,
                date_to=date_to,
            )
            summary = enrich_pipeline_items(db, item_ids=item_ids)
            summary.update(
                {
                    "success": True,
                    "status": status_filter or "",
                    "source": source_filter,
                }
            )
            return _json_or_redirect(summary)
        finally:
            db.close()
