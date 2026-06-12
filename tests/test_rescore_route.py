import unittest

from app.main import app
from app.models import Job, User, UserJob
from app.services.normalize import make_fingerprint
from app.services.scoring import score_job
from app.services.time_utils import utc_now_naive
import app.web.routes.ingest as ingest_routes
from tests.db_testkit import build_test_sessionmaker


def _insert_job(
    db,
    *,
    source: str,
    external_id: str,
    title: str,
    description_text: str,
    score: float,
    is_excluded: int = 0,
) -> Job:
    now = utc_now_naive()
    company = f"ACME {source}"
    city = "Berlin"
    fp = make_fingerprint(company, title)
    row = Job(
        source=source,
        external_id=external_id,
        fingerprint=fp,
        title=title,
        company_name=company,
        company_city=city,
        company_site=None,
        location_text=city,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=f"https://example.org/{source}/{external_id}",
        description_text=description_text,
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess="de",
        seniority_guess="mid",
        employment_type_guess=None,
        tags_json=None,
        score=score,
        published_at=now,
        first_seen_at=now,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=is_excluded,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class RescoreRouteTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.client = app.test_client()
        self.original_session_local = ingest_routes.SessionLocal
        self.original_apply_runtime_filter_terms = ingest_routes.apply_runtime_filter_terms
        ingest_routes.SessionLocal = self.Session
        ingest_routes.apply_runtime_filter_terms = lambda _db: None

    def tearDown(self):
        ingest_routes.SessionLocal = self.original_session_local
        ingest_routes.apply_runtime_filter_terms = self.original_apply_runtime_filter_terms
        self.engine.dispose()

    def test_rescore_counts_all_changed_rows_and_syncs_flags(self):
        db = self.Session()
        try:
            active_user = User(name="Rescore User", jobcenter_aktenzeichen="R-1", is_active=1)
            db.add(active_user)
            db.commit()
            db.refresh(active_user)
            job_score_change = _insert_job(
                db,
                source="ba",
                external_id="r-1",
                title="Python Backend Engineer",
                description_text="Python SQL Docker APIs",
                score=0.0,
            )
            score_only_blob = (
                f"{job_score_change.title}\n{job_score_change.company_name}\n"
                f"{job_score_change.location_text or ''}\n"
                f"{job_score_change.description_text or ''}"
            )
            self.assertNotEqual(float(score_job(score_only_blob) or 0.0), 0.0)

            title_flags = "SAP Developer"
            desc_flags = "Great team and mentoring"
            blob_flags = f"{title_flags}\nACME jooble\nBerlin\n{desc_flags}"
            expected_score = float(score_job(blob_flags) or 0.0)
            job_flag_only = _insert_job(
                db,
                source="jooble",
                external_id="r-2",
                title=title_flags,
                description_text=desc_flags,
                score=expected_score,
                is_excluded=0,
            )
            job_ids = (job_score_change.id, job_flag_only.id)
            db.add_all(
                [
                    UserJob(user_id=active_user.id, job_id=job_score_change.id, score=0.0, is_excluded=0),
                    UserJob(
                        user_id=active_user.id,
                        job_id=job_flag_only.id,
                        score=expected_score,
                        is_excluded=0,
                    ),
                ]
            )
            db.commit()
            user_id = active_user.id
        finally:
            db.close()

        resp = self.client.post("/rescore")
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json(silent=True) or {}
        self.assertEqual(payload.get("total"), 2)
        self.assertEqual(payload.get("updated"), 2)

        db = self.Session()
        try:
            first = db.query(UserJob).filter(UserJob.user_id == user_id, UserJob.job_id == job_ids[0]).first()
            second = db.query(UserJob).filter(UserJob.user_id == user_id, UserJob.job_id == job_ids[1]).first()
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            self.assertNotEqual(float(first.score or 0.0), 0.0)
            self.assertEqual(int(second.is_excluded or 0), 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
