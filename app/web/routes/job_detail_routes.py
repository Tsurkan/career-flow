from flask import request

from app.web.routes.jobs_page_handlers import job_detail as _handle_job_detail


def register(app, *, jobs_page_deps):
    @app.get("/jobs/<int:job_id>")
    def job_detail(job_id: int):
        return _handle_job_detail(request, deps=jobs_page_deps(), job_id=job_id)
