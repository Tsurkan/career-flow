from __future__ import annotations

import json
from concurrent.futures import Future
from datetime import datetime, timedelta
from unittest.mock import patch

import app.services.ingest_jobs as ingest_jobs
from app.models import SourceRun
from tests.db_testkit import build_test_sessionmaker


def test_configured_ingest_max_workers_uses_config_for_any_driver():
    original = ingest_jobs.settings.ingest_max_workers
    try:
        object.__setattr__(ingest_jobs.settings, "ingest_max_workers", 3)
        assert ingest_jobs.configured_ingest_max_workers("postgresql+psycopg") == 3
        assert ingest_jobs.configured_ingest_max_workers("any-driver") == 3
    finally:
        object.__setattr__(ingest_jobs.settings, "ingest_max_workers", original)


def test_configured_ingest_max_workers_clamps_to_min_one():
    original = ingest_jobs.settings.ingest_max_workers
    try:
        object.__setattr__(ingest_jobs.settings, "ingest_max_workers", 0)
        assert ingest_jobs.configured_ingest_max_workers("postgresql+psycopg") == 1
    finally:
        object.__setattr__(ingest_jobs.settings, "ingest_max_workers", original)


def test_claim_sources_queued_blocks_fresh_and_allows_stale():
    test_engine, TestSession = build_test_sessionmaker()
    original_session_local = ingest_jobs.SessionLocal
    try:
        ingest_jobs.SessionLocal = TestSession

        queued_at = datetime(2026, 4, 3, 12, 0, 0)
        with patch.object(ingest_jobs, "_utcnow", return_value=queued_at):
            busy = ingest_jobs._claim_sources_queued(["ba"], queued_at, run_id="run-1", user_id=1)
            assert busy == []

        with patch.object(ingest_jobs, "_utcnow", return_value=queued_at + timedelta(seconds=5)):
            busy = ingest_jobs._claim_sources_queued(
                ["ba"],
                queued_at + timedelta(seconds=5),
                run_id="run-2",
                user_id=1,
            )
            assert busy == ["ba"]

        stale_now = queued_at + timedelta(seconds=ingest_jobs._CLAIM_STALE_AFTER_SECONDS + 30)
        with patch.object(ingest_jobs, "_utcnow", return_value=stale_now):
            busy = ingest_jobs._claim_sources_queued(["ba"], stale_now, run_id="run-3", user_id=1)
            assert busy == []

        db = TestSession()
        try:
            sr = db.query(SourceRun).filter(SourceRun.source == "ba").first()
            assert sr is not None
            cursor = json.loads(sr.cursor_json or "{}")
            active = cursor.get("active_progress") or {}
            assert active.get("state") == "queued"
            assert active.get("run_id") == "run-3"
            assert cursor.get("active_run_id") == "run-3"
        finally:
            db.close()
    finally:
        ingest_jobs.SessionLocal = original_session_local
        test_engine.dispose()


def test_submit_ingest_job_releases_claim_if_in_process_busy_detected():
    test_engine, TestSession = build_test_sessionmaker()
    original_session_local = ingest_jobs.SessionLocal
    old_running = ingest_jobs._RUNNING_BY_SOURCE.copy()
    try:
        ingest_jobs.SessionLocal = TestSession
        ingest_jobs._RUNNING_BY_SOURCE.clear()
        ingest_jobs._RUNNING_BY_SOURCE["ba"] = Future()

        result = ingest_jobs.submit_ingest_job(
            sources=["ba"],
            runner=lambda: {"ok": True, "fetched": 0, "created": 0, "updated": 0, "errors": 0},
        )
        assert result.get("ok") is False
        assert result.get("busy") is True

        db = TestSession()
        try:
            sr = db.query(SourceRun).filter(SourceRun.source == "ba").first()
            assert sr is not None
            cursor = json.loads(sr.cursor_json or "{}")
            assert cursor.get("active_progress") is None
            assert cursor.get("active_run_id") is None
        finally:
            db.close()
    finally:
        ingest_jobs._RUNNING_BY_SOURCE.clear()
        ingest_jobs._RUNNING_BY_SOURCE.update(old_running)
        ingest_jobs.SessionLocal = original_session_local
        test_engine.dispose()
