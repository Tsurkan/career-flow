from app.web.routes.applications_pipeline import register as register_applications_pipeline_routes
from app.web.routes.applications_drafts import register as register_applications_drafts_routes
from app.web.routes.applications_final_review import register as register_applications_final_review_routes
from app.web.routes.ingest import register as register_ingest_routes
from app.web.routes.jobcenter import register as register_jobcenter_routes
from app.web.routes.jobs import register as register_jobs_routes
from app.web.routes.profile import register as register_profile_routes
from app.web.routes.resume_builder import register as register_resume_builder_routes
from app.web.routes.reports import register as register_reports_routes
from app.web.routes.settings import register as register_settings_routes
from app.web.routes.stats import register as register_stats_routes
from app.web.routes.users import register as register_users_routes


def register_routes(app):
    register_jobs_routes(app)
    register_profile_routes(app)
    register_resume_builder_routes(app)
    register_applications_pipeline_routes(app)
    register_applications_drafts_routes(app)
    register_applications_final_review_routes(app)
    register_ingest_routes(app)
    register_settings_routes(app)
    register_jobcenter_routes(app)
    register_reports_routes(app)
    register_stats_routes(app)
    register_users_routes(app)
