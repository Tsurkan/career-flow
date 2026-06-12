from __future__ import annotations

from flask import Request, jsonify

from app.web.routes.ingest_shared import (
    IngestRouteDeps,
    busy_payload,
    json_or_redirect,
)


def api_source_statuses(_request: Request, deps: IngestRouteDeps):
    db = deps.SessionLocal()
    try:
        runtime_cfg = deps.load_runtime_ingest_settings()
        ba_it_enabled = False
        gmail_enabled = bool((runtime_cfg.get("gmail") or {}).get("enabled"))
        enabled_sources = (
            list(runtime_cfg.get("enabled_sources") or [])
            if "enabled_sources" in runtime_cfg
            else None
        )
        task_sources = deps.ingest_all_task_sources(
            include_ba_it_100=ba_it_enabled,
            include_gmail=gmail_enabled,
            enabled_tasks=enabled_sources,
        )
        allowed_sources = deps.resolve_run_sources_for_tasks(task_sources)
        sources = deps.build_source_statuses(
            db,
            include_known_sources=True,
            allowed_sources=allowed_sources,
        )
        running = [int(s.get("progress_pct") or 0) for s in sources if s.get("status_key") == "running"]
        overall_progress_pct = int(sum(running) / len(running)) if running else None
        return jsonify(
            {
                "sources": sources,
                "overall_progress_pct": overall_progress_pct,
            }
        )
    finally:
        db.close()


def ingest_stop(request: Request, deps: IngestRouteDeps):
    db = deps.SessionLocal()
    try:
        busy_sources = deps.get_busy_sources(db, deps.ingest_run_sources)
        requested_sources = deps.request_source_run_cancel(db, busy_sources)
        deps.logger.info(
            "ingest_stop requested_sources=%s busy_sources=%s",
            ",".join(requested_sources),
            ",".join(busy_sources),
        )
        return json_or_redirect(
            request,
            {
                "ok": True,
                "requested_sources": requested_sources,
                "running": bool(requested_sources),
            },
        )
    finally:
        db.close()


def clear_source_statuses(request: Request, deps: IngestRouteDeps):
    db = deps.SessionLocal()
    try:
        busy_sources = deps.get_busy_sources(db, deps.ingest_run_sources)
        if busy_sources:
            deps.logger.info("source_statuses_clear_busy busy_sources=%s", ",".join(busy_sources))
            return json_or_redirect(request, busy_payload(busy_sources))
        cleared = deps.clear_source_run_statuses(db)
        deps.logger.info("source_statuses_cleared count=%s", int(cleared))
        return json_or_redirect(request, {"ok": True, "cleared": int(cleared)})
    finally:
        db.close()


def rescore(request: Request, deps: IngestRouteDeps):
    db = deps.SessionLocal()
    try:
        deps.apply_runtime_filter_terms(db)
        updated, total = deps.rescore_all_jobs(db)
        return json_or_redirect(request, {"updated": updated, "total": total})
    finally:
        db.close()
