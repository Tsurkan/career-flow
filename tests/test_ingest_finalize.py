import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from app.services.ingest_run_finalize import finalize_source_run


class _FakeDB:
    def __init__(self) -> None:
        self.commits = 0

    def commit(self) -> None:
        self.commits += 1


class _FakeSourceRun:
    def __init__(self, cursor_json=None) -> None:
        self.cursor_json = cursor_json
        self.last_success_at = None
        self.last_error = None


class IngestFinalizeTest(unittest.TestCase):
    @patch("app.services.ingest_run_finalize.save_source_run_history")
    def test_finalize_success_updates_source_run_cursor_and_history(self, save_history):
        db = _FakeDB()
        sr = _FakeSourceRun(cursor_json=json.dumps({"existing": "yes"}))
        started_at = datetime(2026, 1, 1, 10, 0, 0)
        finished_at = started_at + timedelta(seconds=5)
        stats = {
            "fetched": 10,
            "created": 3,
            "updated": 2,
            "skipped": 1,
            "errors": 0,
        }

        cursor = finalize_source_run(
            db,
            sr=sr,
            source="unit_source",
            started_at=started_at,
            finished_at=finished_at,
            ok=True,
            stats=stats,
            params={"k": "v"},
            cursor_updates={"page": 2},
            last_error="   ",
        )

        self.assertEqual(db.commits, 1)
        self.assertEqual(sr.last_success_at, finished_at)
        self.assertIsNone(sr.last_error)
        self.assertEqual(cursor.get("existing"), "yes")
        self.assertEqual(cursor.get("page"), 2)
        self.assertEqual(cursor.get("last_run_stats"), stats)

        persisted_cursor = json.loads(sr.cursor_json or "{}")
        self.assertEqual(persisted_cursor.get("page"), 2)
        self.assertEqual(persisted_cursor.get("last_run_stats"), stats)

        save_history.assert_called_once()
        kwargs = save_history.call_args.kwargs
        self.assertEqual(kwargs["source"], "unit_source")
        self.assertEqual(kwargs["ok"], True)
        self.assertEqual(kwargs["fetched"], 10)
        self.assertEqual(kwargs["created"], 3)
        self.assertEqual(kwargs["updated"], 2)
        self.assertEqual(kwargs["skipped"], 1)
        self.assertEqual(kwargs["errors"], 0)
        self.assertIsNone(kwargs["error_text"])

    @patch("app.services.ingest_run_finalize.save_source_run_history")
    def test_finalize_error_sets_last_error_without_touching_last_success(self, save_history):
        db = _FakeDB()
        sr = _FakeSourceRun(cursor_json=None)
        previous_success = datetime(2026, 1, 2, 12, 0, 0)
        sr.last_success_at = previous_success
        started_at = datetime(2026, 1, 3, 8, 0, 0)
        finished_at = started_at + timedelta(seconds=3)

        finalize_source_run(
            db,
            sr=sr,
            source="unit_source",
            started_at=started_at,
            finished_at=finished_at,
            ok=False,
            stats={"fetched": 0, "created": 0, "updated": 0, "skipped": 0, "errors": 1},
            params={"k": "v"},
            cursor_updates=None,
            last_error="boom",
        )

        self.assertEqual(db.commits, 1)
        self.assertEqual(sr.last_success_at, previous_success)
        self.assertEqual(sr.last_error, "boom")
        save_history.assert_called_once()

    @patch("app.services.ingest_run_finalize.save_source_run_history")
    def test_finalize_moves_active_run_id_to_last_run_id(self, save_history):
        db = _FakeDB()
        sr = _FakeSourceRun(
            cursor_json=json.dumps(
                {
                    "active_run_id": "run-123",
                    "active_progress": {
                        "state": "running",
                        "pct": 40,
                        "run_id": "run-123",
                    },
                }
            )
        )
        started_at = datetime(2026, 1, 4, 8, 0, 0)
        finished_at = started_at + timedelta(seconds=7)

        cursor = finalize_source_run(
            db,
            sr=sr,
            source="unit_source",
            started_at=started_at,
            finished_at=finished_at,
            ok=True,
            stats={"fetched": 1, "created": 1, "updated": 0, "skipped": 0, "errors": 0},
            params={},
            cursor_updates={"active_progress": None},
            last_error=None,
        )

        self.assertEqual(cursor.get("active_run_id"), None)
        self.assertEqual(cursor.get("last_run_id"), "run-123")
        persisted_cursor = json.loads(sr.cursor_json or "{}")
        self.assertEqual(persisted_cursor.get("active_run_id"), None)
        self.assertEqual(persisted_cursor.get("last_run_id"), "run-123")
        save_history.assert_called_once()


if __name__ == "__main__":
    unittest.main()
