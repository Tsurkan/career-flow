import unittest
from datetime import datetime

from app.models import Job, SourceRunHistory, User, UserJob
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from app.services.jobs_workspace_views import build_jobs_base_query
from app.services.smart_alerts import build_smart_alerts
from app.services.source_run_history import save_source_run_history
from tests.db_testkit import build_test_sessionmaker


def _job(*, title: str, first_seen_at: datetime) -> Job:
    return Job(
        source="ba",
        external_id=title.lower().replace(" ", "-"),
        fingerprint=f"fp-{title.lower().replace(' ', '-')}",
        title=title,
        company_name="ACME",
        country="DE",
        first_seen_at=first_seen_at,
        last_seen_at=first_seen_at,
        score=1.0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )


class SmartAlertsUserScopeTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.db = self.Session()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _create_users(self) -> tuple[User, User]:
        first = User(name="First User", jobcenter_aktenzeichen="A", is_active=1)
        second = User(name="Second User", jobcenter_aktenzeichen="B", is_active=0)
        self.db.add_all([first, second])
        self.db.commit()
        self.db.refresh(first)
        self.db.refresh(second)
        return first, second

    def test_source_run_history_records_current_ingest_user(self):
        first, _second = self._create_users()
        token = set_current_ingest_user_id(int(first.id))
        try:
            save_source_run_history(
                self.db,
                source="ba",
                started_at=datetime(2026, 5, 1, 10, 0, 0),
                finished_at=datetime(2026, 5, 1, 10, 1, 0),
                ok=True,
                fetched=3,
                created=2,
            )
            self.db.commit()
        finally:
            reset_current_ingest_user_id(token)

        row = self.db.query(SourceRunHistory).filter(SourceRunHistory.source == "ba").one()
        self.assertEqual(int(first.id), int(row.user_id))

    def test_smart_alerts_use_active_user_ingest_cycles(self):
        first, second = self._create_users()
        old_job = _job(title="Old Job", first_seen_at=datetime(2026, 5, 1, 8, 0, 0))
        new_job = _job(title="New User Job", first_seen_at=datetime(2026, 5, 2, 8, 0, 0))
        foreign_job = _job(title="Foreign Job", first_seen_at=datetime(2026, 5, 10, 8, 0, 0))
        self.db.add_all([old_job, new_job, foreign_job])
        self.db.flush()
        self.db.add_all(
            [
                UserJob(user_id=int(first.id), job_id=int(old_job.id)),
                UserJob(user_id=int(first.id), job_id=int(new_job.id)),
                UserJob(user_id=int(second.id), job_id=int(foreign_job.id)),
                SourceRunHistory(
                    user_id=int(first.id),
                    source="ba",
                    started_at=datetime(2026, 5, 1, 9, 0, 0),
                    finished_at=datetime(2026, 5, 1, 9, 1, 0),
                    ok=1,
                ),
                SourceRunHistory(
                    user_id=int(first.id),
                    source="ba",
                    started_at=datetime(2026, 5, 3, 9, 0, 0),
                    finished_at=datetime(2026, 5, 3, 9, 1, 0),
                    ok=1,
                ),
                SourceRunHistory(
                    user_id=int(second.id),
                    source="ba",
                    started_at=datetime(2026, 5, 10, 9, 0, 0),
                    finished_at=datetime(2026, 5, 10, 9, 1, 0),
                    ok=1,
                ),
            ]
        )
        self.db.commit()

        token = set_current_ingest_user_id(int(first.id))
        try:
            base_query = build_jobs_base_query(
                self.db,
                user_id=int(first.id),
                search_text="",
                show_excluded=False,
                source_filters=[],
                source_filters_all=True,
                show_hidden=False,
                show_inactive=True,
                show_online=True,
                inactive_cutoff=datetime(2000, 1, 1),
            )
            payload = build_smart_alerts(
                self.db,
                base_query,
                format_dt=lambda value: value.isoformat() if value else "",
            )
        finally:
            reset_current_ingest_user_id(token)

        self.assertEqual("since_prev_cycle", payload["window_kind"])
        self.assertEqual("2026-05-01T09:01:00", payload["window_start"])
        self.assertEqual("2026-05-03T09:01:00", payload["window_end"])
        self.assertEqual(1, payload["new_total"])
        self.assertEqual([{"name": "ACME", "count": 1}], payload["top_companies"])


if __name__ == "__main__":
    unittest.main()
