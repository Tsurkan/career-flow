import logging

from flask import request

from app.config import settings
from app.db import SessionLocal, engine
from app.services.ingest import (
    KNOWN_INGEST_SOURCES,
    apply_runtime_filter_terms,
    build_source_statuses,
    clear_source_run_statuses,
    get_busy_sources,
    ingest_all_task_sources,
    ingest_task_run_sources,
    load_runtime_ingest_settings,
    request_source_run_cancel,
    rescore_all_jobs,
    resolve_run_sources_for_tasks,
    run_all_ingests,
    run_arbeitnow_ingest,
    run_ba_ingest,
    run_gmail_ingest,
    run_jooble_ingest,
    run_kleinanzeigen_ingest,
    submit_ingest_job,
    top_job_cities,
)
from app.web.routes.ingest_actions import (
    ingest_all as run_ingest_all_route,
    ingest_arbeitnow as run_ingest_arbeitnow_route,
    ingest_ba as run_ingest_ba_route,
    ingest_ba_it_100km as run_ingest_ba_it_100km_route,
    ingest_gmail as run_ingest_gmail_route,
    ingest_gmail_indeed as run_ingest_gmail_indeed_route,
    ingest_gmail_stepstone as run_ingest_gmail_stepstone_route,
    ingest_jooble as run_ingest_jooble_route,
    ingest_kleinanzeigen as run_ingest_kleinanzeigen_route,
)
from app.web.routes.ingest_shared import IngestRouteDeps
from app.web.routes.ingest_status import (
    api_source_statuses as run_api_source_statuses_route,
    clear_source_statuses as run_clear_source_statuses_route,
    ingest_stop as run_ingest_stop_route,
    rescore as run_rescore_route,
)


LOGGER = logging.getLogger(__name__)
INGEST_RUN_SOURCES = list(KNOWN_INGEST_SOURCES)


def _deps() -> IngestRouteDeps:
    return IngestRouteDeps(
        settings=settings,
        SessionLocal=SessionLocal,
        engine=engine,
        load_runtime_ingest_settings=load_runtime_ingest_settings,
        submit_ingest_job=submit_ingest_job,
        run_all_ingests=run_all_ingests,
        run_ba_ingest=run_ba_ingest,
        run_jooble_ingest=run_jooble_ingest,
        run_arbeitnow_ingest=run_arbeitnow_ingest,
        run_kleinanzeigen_ingest=run_kleinanzeigen_ingest,
        run_gmail_ingest=run_gmail_ingest,
        get_busy_sources=get_busy_sources,
        build_source_statuses=build_source_statuses,
        request_source_run_cancel=request_source_run_cancel,
        clear_source_run_statuses=clear_source_run_statuses,
        top_job_cities=top_job_cities,
        ingest_all_task_sources=ingest_all_task_sources,
        ingest_task_run_sources=ingest_task_run_sources,
        resolve_run_sources_for_tasks=resolve_run_sources_for_tasks,
        ingest_run_sources=INGEST_RUN_SOURCES,
        apply_runtime_filter_terms=apply_runtime_filter_terms,
        rescore_all_jobs=rescore_all_jobs,
        logger=LOGGER,
    )


def register(app):
    @app.post("/ingest/ba")
    def ingest_ba():
        return run_ingest_ba_route(request, _deps())

    @app.post("/ingest/ba-it-100km")
    def ingest_ba_it_100km():
        return run_ingest_ba_it_100km_route(request, _deps())

    @app.post("/ingest/jooble")
    def ingest_jooble():
        return run_ingest_jooble_route(request, _deps())

    @app.post("/ingest/arbeitnow")
    def ingest_arbeitnow():
        return run_ingest_arbeitnow_route(request, _deps())

    @app.post("/ingest/kleinanzeigen")
    def ingest_kleinanzeigen():
        return run_ingest_kleinanzeigen_route(request, _deps())

    @app.get("/api/source-statuses")
    def api_source_statuses():
        return run_api_source_statuses_route(request, _deps())

    @app.post("/ingest/stop")
    def ingest_stop():
        return run_ingest_stop_route(request, _deps())

    @app.post("/source-statuses/clear")
    def clear_source_statuses():
        return run_clear_source_statuses_route(request, _deps())

    @app.post("/ingest/all")
    def ingest_all():
        return run_ingest_all_route(request, _deps())

    @app.post("/ingest/gmail")
    def ingest_gmail():
        return run_ingest_gmail_route(request, _deps())

    @app.post("/ingest/gmail/stepstone")
    def ingest_gmail_stepstone():
        return run_ingest_gmail_stepstone_route(request, _deps())

    @app.post("/ingest/gmail/indeed")
    def ingest_gmail_indeed():
        return run_ingest_gmail_indeed_route(request, _deps())

    @app.post("/rescore")
    def rescore():
        return run_rescore_route(request, _deps())
