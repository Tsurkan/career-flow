from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest


_TRUNCATE_LOCK_ID = 774_271_002


_FILE_MARKERS: dict[str, tuple[str, ...]] = {
    "test_smoke_routes.py": ("smoke",),
    "test_db_postgres_migrations.py": ("smoke",),
    "test_application_drafts_service.py": ("drafts",),
    "test_application_drafts_routes.py": ("drafts",),
    "test_application_drafts_pdf_regressions.py": ("drafts",),
    "test_draft_workbench_state.py": ("drafts",),
    "test_document_requirements.py": ("drafts",),
    "test_application_submit_gate.py": ("drafts",),
    "test_llm_review_contract.py": ("drafts",),
    "test_llm_review_prompt.py": ("drafts",),
    "test_llm_review_render.py": ("drafts",),
    "test_resume_diff.py": ("drafts",),
    "test_resume_export.py": ("drafts",),
    "test_weasyprint_runtime.py": ("drafts", "smoke"),
    "test_application_pipeline.py": ("pipeline",),
    "test_application_apply_sync.py": ("pipeline",),
    "test_application_context_actions.py": ("pipeline",),
    "test_resume_builder_service.py": ("builder",),
    "test_resume_builder_routes.py": ("builder",),
    "test_profile_routes.py": ("profile",),
    "test_profile_snapshot.py": ("profile",),
    "test_profile_resume_import.py": ("profile", "builder"),
    "test_user_context.py": ("profile",),
    "test_ingest_ba.py": ("ingest", "ingest_ba"),
    "test_ingest_dedup_variants.py": ("ingest", "ingest_core"),
    "test_ingest_finalize.py": ("ingest", "ingest_core"),
    "test_ingest_finalize_call_contract.py": ("ingest", "ingest_core"),
    "test_ingest_gmail_parser.py": ("ingest", "ingest_gmail"),
    "test_ingest_gmail_route.py": ("ingest", "ingest_gmail"),
    "test_ingest_kleinanzeigen.py": ("ingest", "ingest_marketplaces"),
    "test_ingest_mapping_quality.py": ("ingest", "ingest_core", "source_status"),
    "test_ingest_orchestrator.py": ("ingest", "ingest_core"),
    "test_ingest_jobs_runtime.py": ("ingest", "ingest_core"),
    "test_vacancy_enrichment.py": ("enrichment",),
    "test_vacancy_fit.py": ("enrichment",),
    "test_job_scoring_sync.py": ("enrichment",),
    "test_public_links_and_scoring.py": ("enrichment",),
    "test_rescore_route.py": ("enrichment",),
    "test_enrichment_state.py": ("enrichment",),
    "test_term_parsing.py": ("enrichment",),
    "test_job_city_tokens.py": ("enrichment",),
    "test_source_statuses_api.py": ("source_status",),
    "test_source_statuses_quality.py": ("source_status",),
    "test_test_db_guard.py": ("smoke",),
    "test_jobs_query_telemetry.py": ("source_status",),
    "test_perf_benchmark_runner.py": ("smoke",),
}


def pytest_collection_modifyitems(config, items):
    for item in items:
        filename = Path(str(item.fspath)).name
        for marker_name in _FILE_MARKERS.get(filename, ()):
            item.add_marker(getattr(pytest.mark, marker_name))


def _test_db_connection_kwargs() -> dict[str, object]:
    url = str(os.getenv("JOBHUNT_DATABASE_URL") or "").strip()
    parsed = urlparse(url)
    if not parsed.scheme.startswith("postgresql"):
        return {}
    dbname = (parsed.path or "").lstrip("/")
    if not dbname:
        return {}
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": int(parsed.port or 5432),
        "user": parsed.username or "",
        "password": parsed.password or "",
        "dbname": dbname,
    }


@pytest.fixture(autouse=True)
def isolate_postgres_data():
    yield
    kwargs = _test_db_connection_kwargs()
    if not kwargs:
        return
    with psycopg.connect(**kwargs, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (_TRUNCATE_LOCK_ID,))
            try:
                cur.execute(
                    """
                    SELECT tablename
                    FROM pg_tables
                    WHERE schemaname = 'public'
                    ORDER BY tablename
                    """
                )
                tables = [str(row[0]) for row in cur.fetchall() if str(row[0]) != "alembic_version"]
                if not tables:
                    return
                quoted = ", ".join(f'"{name}"' for name in tables)
                cur.execute(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")
            finally:
                cur.execute("SELECT pg_advisory_unlock(%s)", (_TRUNCATE_LOCK_ID,))
