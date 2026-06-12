import json
import unittest
from datetime import datetime, timedelta

from app.models import Job, SourceRun, User, UserJob
from app.services.normalize import make_fingerprint
from app.services.source_statuses import (
    ACTIVE_PROGRESS_STALE_SECONDS,
    RUNNING_STALE_SECONDS,
    _quality_top_missing_from_rates,
    build_source_statuses,
    get_busy_sources,
    top_job_cities,
)
import app.services.source_statuses as source_statuses
from app.services.time_utils import utc_now_naive
from tests.db_testkit import build_test_sessionmaker


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def filter(self, *_args, **_kwargs):
        return self

    def join(self, *_args, **_kwargs):
        return self

    def distinct(self):
        return self


class _FakeDB:
    def __init__(self, source_runs, source_rows, city_rows=None):
        self._source_runs = source_runs
        self._source_rows = source_rows
        self._city_rows = city_rows or []

    def query(self, model_or_column):
        if model_or_column is SourceRun:
            return _Query(self._source_runs)
        if model_or_column is Job.source:
            return _Query(self._source_rows)
        if model_or_column is Job.company_city:
            return _Query(self._city_rows)
        return _Query([])


class SourceStatusesQualityTest(unittest.TestCase):
    def setUp(self):
        self.original_active_user_id = source_statuses.get_active_user_id
        source_statuses.get_active_user_id = lambda _db: None

    def tearDown(self):
        source_statuses.get_active_user_id = self.original_active_user_id

    def test_quality_top_missing_formatter(self):
        out = _quality_top_missing_from_rates(
            {"description_any": 80, "published_at": 40, "company_name": 0},
            limit=2,
        )
        self.assertEqual(out, "description 80%, published_at 40%")

    def test_top_job_cities_trims_counts_and_sorts(self):
        db = _FakeDB(
            [],
            [],
            city_rows=[
                ("Berlin",),
                (" Hamburg ",),
                ("Berlin",),
                ("",),
                (None,),
                ("Aachen",),
            ],
        )

        self.assertEqual(
            top_job_cities(db, limit=2),
            [("Berlin", 2), ("Aachen", 1)],
        )

    def test_top_job_cities_uses_active_user_assignments(self):
        engine, Session = build_test_sessionmaker()
        db = Session()
        try:
            user_a = User(name="City User A", jobcenter_aktenzeichen="A", is_active=1)
            user_b = User(name="City User B", jobcenter_aktenzeichen="B", is_active=0)
            db.add_all([user_a, user_b])
            db.commit()
            db.refresh(user_a)
            db.refresh(user_b)
            now = utc_now_naive()

            def add_job(title: str, city: str) -> Job:
                row = Job(
                    source="ba",
                    external_id=f"ext-{title.lower().replace(' ', '-')}",
                    fingerprint=make_fingerprint("ACME", title),
                    title=title,
                    company_name="ACME",
                    company_city=city,
                    location_text=city,
                    country="DE",
                    is_remote=0,
                    url="https://example.org/job",
                    description_text="desc",
                    language_guess="de",
                    seniority_guess="mid",
                    score=10.0,
                    published_at=now,
                    first_seen_at=now,
                    last_seen_at=now,
                    relisted_count=0,
                    is_excluded=0,
                    is_recruiter_guess=0,
                    is_zeitarbeit_guess=0,
                    is_pav_guess=0,
                )
                db.add(row)
                db.commit()
                db.refresh(row)
                return row

            berlin = add_job("Berlin Scoped", "Berlin")
            hamburg = add_job("Hamburg Foreign", "Hamburg")
            db.add(UserJob(user_id=int(user_a.id), job_id=int(berlin.id)))
            db.add(UserJob(user_id=int(user_b.id), job_id=int(hamburg.id)))
            db.commit()

            source_statuses.get_active_user_id = lambda _db: int(user_a.id)
            self.assertEqual(top_job_cities(db, limit=5), [("Berlin", 1)])
        finally:
            db.close()
            engine.dispose()

    def test_build_source_statuses_reads_quality_from_last_run_stats(self):
        sr = SourceRun(source="ba")
        sr.last_success_at = datetime(2026, 3, 1, 12, 0, 0)
        sr.last_run_at = datetime(2026, 3, 1, 12, 0, 5)
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "last_run_stats": {
                    "fetched": 10,
                    "created": 3,
                    "mapping_total": 8,
                    "mapping_quality_pct": 87,
                    "mapping_missing_rates_pct": {
                        "description_any": 25,
                        "published_at": 12,
                    },
                }
            }
        )

        db = _FakeDB([sr], [("ba",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        row = statuses[0]
        self.assertEqual(row.get("source"), "ba")
        self.assertEqual(row.get("quality_pct"), 87)
        self.assertEqual(row.get("quality_total"), 8)
        self.assertEqual(row.get("quality_top_missing"), "description 25%, published_at 12%")

    def test_build_source_statuses_without_quality_defaults(self):
        sr = SourceRun(source="jooble")
        sr.last_success_at = datetime(2026, 3, 1, 12, 0, 0)
        sr.last_run_at = datetime(2026, 3, 1, 12, 0, 5)
        sr.last_error = None
        sr.cursor_json = json.dumps({"last_run_stats": {"fetched": 2, "created": 1}})

        db = _FakeDB([sr], [("jooble",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        row = statuses[0]
        self.assertIsNone(row.get("quality_pct"))
        self.assertEqual(int(row.get("quality_total") or 0), 0)
        self.assertEqual(row.get("quality_top_missing"), "")

    def test_build_source_statuses_exposes_fetched_raw_when_available(self):
        sr = SourceRun(source="ba")
        sr.last_success_at = datetime(2026, 3, 1, 12, 0, 0)
        sr.last_run_at = datetime(2026, 3, 1, 12, 0, 5)
        sr.last_error = None
        sr.cursor_json = json.dumps({"last_run_stats": {"fetched": 5, "fetched_raw": 11, "created": 1}})

        db = _FakeDB([sr], [("ba",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        row = statuses[0]
        self.assertEqual(int(row.get("fetched") or 0), 5)
        self.assertEqual(int(row.get("fetched_raw") or 0), 11)

    def test_build_source_statuses_marks_stale_running_as_interrupted(self):
        sr = SourceRun(source="ba")
        sr.last_success_at = None
        sr.last_run_at = utc_now_naive() - timedelta(seconds=RUNNING_STALE_SECONDS + 30)
        sr.last_error = None
        sr.cursor_json = json.dumps({})

        db = _FakeDB([sr], [("ba",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0].get("status_key"), "interrupted")

    def test_build_source_statuses_keeps_background_runner_active(self):
        sr = SourceRun(source="ba")
        sr.last_success_at = None
        sr.last_run_at = utc_now_naive() - timedelta(seconds=RUNNING_STALE_SECONDS + 300)
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_progress": {
                    "state": "running",
                    "pct": 42,
                    "updated_at": (
                        utc_now_naive() - timedelta(seconds=ACTIVE_PROGRESS_STALE_SECONDS + 300)
                    ).isoformat(timespec="seconds"),
                }
            }
        )

        db = _FakeDB([sr], [("ba",)])
        original = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: ["ba"]
        try:
            statuses = build_source_statuses(db)
            busy = get_busy_sources(db, ["ba"])
        finally:
            source_statuses.get_active_ingest_sources = original

        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0].get("status_key"), "running")
        self.assertEqual(statuses[0].get("progress_pct"), 42)
        self.assertEqual(busy, ["ba"])

    def test_build_source_statuses_does_not_reopen_completed_source_from_active_future(self):
        now = utc_now_naive()
        sr = SourceRun(source="ba")
        sr.last_run_at = now
        sr.last_success_at = now + timedelta(seconds=1)
        sr.last_error = None
        sr.cursor_json = json.dumps({"active_progress": None})

        db = _FakeDB([sr], [("ba",)])
        original = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: ["ba"]
        try:
            statuses = build_source_statuses(db)
        finally:
            source_statuses.get_active_ingest_sources = original

        self.assertEqual(statuses[0].get("status_key"), "ok")

    def test_build_source_statuses_marks_active_future_without_running_progress_as_queued(self):
        now = utc_now_naive()
        sr = SourceRun(source="ba")
        sr.last_run_at = now - timedelta(hours=1)
        sr.last_success_at = sr.last_run_at
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_progress": {
                    "state": "queued",
                    "pct": 0,
                    "updated_at": now.isoformat(timespec="seconds"),
                }
            }
        )

        db = _FakeDB([sr], [("ba",)])
        original = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: ["ba"]
        try:
            statuses = build_source_statuses(db)
        finally:
            source_statuses.get_active_ingest_sources = original

        self.assertEqual(statuses[0].get("status_key"), "queued")
        self.assertIsNone(statuses[0].get("running_since_unix"))

    def test_build_source_statuses_marks_fresh_queued_progress_even_without_active_future(self):
        now = utc_now_naive()
        sr = SourceRun(source="jooble")
        sr.last_run_at = None
        sr.last_success_at = None
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_progress": {
                    "state": "queued",
                    "pct": 0,
                    "updated_at": now.isoformat(timespec="seconds"),
                }
            }
        )

        db = _FakeDB([sr], [("jooble",)])
        original = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: []
        try:
            statuses = build_source_statuses(db)
        finally:
            source_statuses.get_active_ingest_sources = original

        self.assertEqual(statuses[0].get("status_key"), "queued")

    def test_build_source_statuses_uses_last_run_for_stale_progress(self):
        last_run_at = utc_now_naive() - timedelta(seconds=ACTIVE_PROGRESS_STALE_SECONDS + 10)
        sr = SourceRun(source="jooble")
        sr.last_success_at = None
        sr.last_run_at = last_run_at
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_progress": {
                    "state": "running",
                    "pct": 20,
                    "updated_at": last_run_at.isoformat(timespec="seconds"),
                }
            }
        )

        db = _FakeDB([sr], [("jooble",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0].get("status_key"), "running")

    def test_build_source_statuses_exposes_run_id_from_cursor(self):
        now = utc_now_naive()
        sr = SourceRun(source="ba")
        sr.last_success_at = None
        sr.last_run_at = now
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_run_id": "run-555",
                "active_progress": {
                    "state": "running",
                    "pct": 10,
                    "updated_at": now.isoformat(timespec="seconds"),
                    "run_id": "run-555",
                },
            }
        )

        db = _FakeDB([sr], [("ba",)])
        statuses = build_source_statuses(db)
        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0].get("run_id"), "run-555")

    def test_build_source_statuses_hides_foreign_user_running_progress(self):
        now = utc_now_naive()
        sr = SourceRun(source="ba")
        sr.last_success_at = now
        sr.last_run_at = now
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_run_id": "run-foreign",
                "last_run_id": "run-last",
                "active_progress": {
                    "state": "running",
                    "pct": 77,
                    "updated_at": now.isoformat(timespec="seconds"),
                    "run_id": "run-foreign",
                    "user_id": 1,
                },
            }
        )

        db = _FakeDB([sr], [("ba",)])
        original_active_sources = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: ["ba"]
        source_statuses.get_active_user_id = lambda _db: 2
        try:
            statuses = build_source_statuses(db)
        finally:
            source_statuses.get_active_ingest_sources = original_active_sources

        self.assertEqual(statuses[0].get("status_key"), "ok")
        self.assertIsNone(statuses[0].get("progress_pct"))
        self.assertEqual(statuses[0].get("run_id"), "run-last")

    def test_build_source_statuses_masks_foreign_running_without_success_as_never(self):
        now = utc_now_naive()
        sr = SourceRun(source="ba")
        sr.last_success_at = None
        sr.last_run_at = now
        sr.last_error = None
        sr.cursor_json = json.dumps(
            {
                "active_progress": {
                    "state": "running",
                    "pct": 33,
                    "updated_at": now.isoformat(timespec="seconds"),
                    "run_id": "run-foreign",
                    "user_id": 1,
                }
            }
        )

        db = _FakeDB([sr], [("ba",)])
        original_active_sources = source_statuses.get_active_ingest_sources
        source_statuses.get_active_ingest_sources = lambda _requested_sources=None: ["ba"]
        source_statuses.get_active_user_id = lambda _db: 2
        try:
            statuses = build_source_statuses(db)
        finally:
            source_statuses.get_active_ingest_sources = original_active_sources

        self.assertEqual(statuses[0].get("status_key"), "never")
        self.assertIsNone(statuses[0].get("progress_pct"))


if __name__ == "__main__":
    unittest.main()
