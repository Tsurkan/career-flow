from flask import request

from app.web.routes.jobs_page_handlers import (
    api_jobs_smart_alerts as _handle_api_jobs_smart_alerts,
    jobs_list as _handle_jobs_list,
    jobs_processed as _handle_jobs_processed,
    jobs_waiting as _handle_jobs_waiting,
)


def register(app, *, jobs_page_deps):
    @app.get("/jobs")
    def jobs_list():
        return _handle_jobs_list(request, deps=jobs_page_deps())

    @app.get("/api/jobs-smart-alerts")
    def api_jobs_smart_alerts():
        return _handle_api_jobs_smart_alerts(request, deps=jobs_page_deps())

    @app.get("/jobs/waiting")
    def jobs_waiting():
        return _handle_jobs_waiting(request, deps=jobs_page_deps())

    @app.get("/jobs/processed")
    def jobs_processed():
        return _handle_jobs_processed(request, deps=jobs_page_deps())
