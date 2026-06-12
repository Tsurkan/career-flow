import json
import unittest
from unittest.mock import patch

from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.models import SourceRun
from app.services.source_run_control import (
    IngestCancelledError,
    raise_if_source_run_cancelled,
    request_source_run_cancel,
)
from app.services.source_run_state import ensure_source_run, mark_source_run_queued, mark_source_run_started, save_active_progress
import app.services.source_run_state as source_run_state
from tests.db_testkit import build_test_sessionmaker


class SourceRunStateTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.original_session_local = source_run_state.SessionLocal
        source_run_state.SessionLocal = self.Session

    def tearDown(self):
        source_run_state.SessionLocal = self.original_session_local
        self.engine.dispose()

    def test_save_active_progress_skips_duplicate_write_within_same_second(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "gmail")
            with patch.object(source_run_state, "_progress_timestamp_now", return_value="2026-04-03T12:00:00"):
                save_active_progress(db, sr, pct=25, detail="loading", messages_total=10)
                first_cursor_json = sr.cursor_json
                save_active_progress(db, sr, pct=25, detail="loading", messages_total=10)
                second_cursor_json = sr.cursor_json

            self.assertEqual(first_cursor_json, second_cursor_json)

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("pct"), 25)
            self.assertEqual(cursor.get("active_progress", {}).get("detail"), "loading")
            self.assertEqual(cursor.get("active_progress", {}).get("messages_total"), 10)
            self.assertEqual(cursor.get("active_progress", {}).get("updated_at"), "2026-04-03T12:00:00")
        finally:
            db.close()

    def test_save_active_progress_writes_when_payload_changes_same_second(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "ba")
            with patch.object(source_run_state, "_progress_timestamp_now", return_value="2026-04-03T12:00:00"):
                save_active_progress(db, sr, pct=10, detail="page 1")
                save_active_progress(db, sr, pct=20, detail="page 2")

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("pct"), 20)
            self.assertEqual(cursor.get("active_progress", {}).get("detail"), "page 2")
        finally:
            db.close()

    def test_save_active_progress_throttles_same_payload_between_heartbeats(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "arbeitnow")
            with patch.object(
                source_run_state,
                "_progress_timestamp_now",
                side_effect=["2026-04-03T12:00:00", "2026-04-03T12:00:01"],
            ):
                save_active_progress(db, sr, pct=40, detail="page 1", pages_total=5)
                first_cursor_json = sr.cursor_json
                save_active_progress(db, sr, pct=40, detail="page 1", pages_total=5)
                second_cursor_json = sr.cursor_json

            self.assertEqual(first_cursor_json, second_cursor_json)
        finally:
            db.close()

    def test_save_active_progress_reuses_active_session_transaction(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "jooble")
            db.query(SourceRun).filter(SourceRun.id == sr.id).first()

            def fail_session_local():
                raise AssertionError("save_active_progress should reuse the active session transaction")

            source_run_state.SessionLocal = fail_session_local
            with patch.object(source_run_state, "_progress_timestamp_now", return_value="2026-04-03T12:00:00"):
                save_active_progress(db, sr, pct=30, detail="page 1")

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("pct"), 30)
            self.assertEqual(cursor.get("active_progress", {}).get("detail"), "page 1")
        finally:
            db.close()

    def test_save_active_progress_reuses_session_for_reused_transaction_boundary(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "kleinanzeigen")
            db.commit()

            def fail_session_local():
                raise AssertionError("progress writes should use the caller session")

            source_run_state.SessionLocal = fail_session_local
            with patch.object(source_run_state, "_progress_timestamp_now", return_value="2026-04-03T12:00:00"):
                save_active_progress(db, sr, pct=45, detail="page 2")

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("pct"), 45)
            self.assertEqual(cursor.get("active_progress", {}).get("detail"), "page 2")
        finally:
            db.close()

    def test_mark_source_run_started_retries_locked_commit(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "kleinanzeigen")
            started_at = source_run_state.datetime(2026, 4, 3, 12, 0, 0)
            original_commit = db.commit
            calls = {"count": 0}

            def flaky_commit():
                calls["count"] += 1
                if calls["count"] == 1:
                    raise OperationalError(
                        "UPDATE source_runs SET cursor_json=?",
                        {},
                        Exception("deadlock detected"),
                    )
                return original_commit()

            with patch.object(db, "commit", side_effect=flaky_commit):
                mark_source_run_started(db, "kleinanzeigen", started_at)

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(fresh.last_run_at, started_at)
            self.assertEqual(cursor.get("active_progress", {}).get("state"), "running")
            self.assertGreaterEqual(calls["count"], 2)
        finally:
            db.close()

    def test_mark_source_run_started_preserves_pending_cancel_request(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "ba")
            sr.cursor_json = json.dumps(
                {
                    "cancel_requested": True,
                    "cancel_requested_at": "2026-04-03T12:00:05",
                }
            )
            db.commit()

            started_at = source_run_state.datetime(2026, 4, 3, 12, 0, 10)
            mark_source_run_started(db, "ba", started_at)

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertTrue(cursor.get("cancel_requested"))
            self.assertEqual(cursor.get("cancel_requested_at"), "2026-04-03T12:00:05")
            self.assertEqual(cursor.get("active_progress", {}).get("state"), "running")
        finally:
            db.close()

    def test_mark_source_run_queued_does_not_reset_last_run_timer(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "ba")
            previous_run_at = source_run_state.datetime(2026, 4, 3, 11, 0, 0)
            sr.last_run_at = previous_run_at
            sr.last_success_at = previous_run_at
            db.commit()

            queued_at = source_run_state.datetime(2026, 4, 3, 12, 0, 0)
            mark_source_run_queued(db, "ba", queued_at)

            fresh = db.query(SourceRun).filter(SourceRun.id == sr.id).first()
            cursor = json.loads(fresh.cursor_json or "{}")
            self.assertEqual(fresh.last_run_at, previous_run_at)
            self.assertEqual(cursor.get("active_progress", {}).get("state"), "queued")
        finally:
            db.close()

    def test_mark_source_run_started_and_queued_store_run_id(self):
        db = self.Session()
        try:
            started_at = source_run_state.datetime(2026, 4, 3, 12, 0, 0)
            queued_at = source_run_state.datetime(2026, 4, 3, 11, 59, 0)

            sr = mark_source_run_queued(
                db,
                "jooble",
                queued_at,
                run_id="run-queued-1",
            )
            cursor = json.loads(sr.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("run_id"), "run-queued-1")
            self.assertEqual(cursor.get("active_run_id"), "run-queued-1")

            sr = mark_source_run_started(
                db,
                "jooble",
                started_at,
                run_id="run-started-2",
            )
            cursor = json.loads(sr.cursor_json or "{}")
            self.assertEqual(cursor.get("active_progress", {}).get("run_id"), "run-started-2")
            self.assertEqual(cursor.get("active_run_id"), "run-started-2")
        finally:
            db.close()

    def test_request_source_run_cancel_creates_missing_source_run(self):
        db = self.Session()
        try:
            requested = request_source_run_cancel(db, ["ba"])
            self.assertEqual(requested, ["ba"])

            sr = db.query(SourceRun).filter(SourceRun.source == "ba").first()
            self.assertIsNotNone(sr)
            cursor = json.loads(sr.cursor_json or "{}")
            self.assertTrue(cursor.get("cancel_requested"))
            self.assertTrue(cursor.get("cancel_requested_at"))
        finally:
            db.close()

    def test_raise_if_source_run_cancelled_reads_fresh_state(self):
        db = self.Session()
        try:
            sr = ensure_source_run(db, "ba")
            db.commit()

            other = self.Session()
            try:
                request_source_run_cancel(other, ["ba"])
            finally:
                other.close()

            # Simulate a SQLAlchemy refresh failure on a busy/stale caller session.
            with patch.object(db, "refresh", side_effect=SQLAlchemyError("refresh failed")):
                with self.assertRaises(IngestCancelledError):
                    raise_if_source_run_cancelled(db, sr)
        finally:
            db.close()
