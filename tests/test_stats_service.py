import json
import unittest
from datetime import timedelta

from app.models import Application, ApplicationDraft, ApplicationPipeline, Job, JobAction, JobContact, User, UserJob
from app.services.normalize import make_fingerprint
from app.services.time_utils import utc_now_naive
from app.services.user_context import get_active_user
import app.services.stats as stats_service
import app.services.stats_queries as stats_queries_service
from tests.db_testkit import build_test_sessionmaker


def _insert_job(
    db,
    *,
    source: str,
    external_suffix: str,
    title: str,
    company: str,
    city: str,
    score: float,
    tags: list[str] | None = None,
    first_seen_days_ago: int = 0,
    assign_to_active: bool = True,
):
    now = utc_now_naive()
    first_seen = now - timedelta(days=max(0, int(first_seen_days_ago)))
    job = Job(
        source=source,
        external_id=f"ext-{source}-{external_suffix}",
        fingerprint=make_fingerprint(company, title),
        title=title,
        company_name=company,
        company_city=city,
        company_site=None,
        location_text=city,
        country="DE",
        is_remote=0,
        distance_km=None,
        url=f"https://example.org/jobs/{external_suffix}",
        description_text="Stats test vacancy text",
        description_html=None,
        salary_text=None,
        source_meta_json=None,
        language_guess="de",
        seniority_guess="mid",
        employment_type_guess="fulltime",
        tags_json=json.dumps(tags or [], ensure_ascii=False),
        score=float(score),
        published_at=first_seen,
        first_seen_at=first_seen,
        last_seen_at=now,
        relisted_count=0,
        is_excluded=0,
        is_recruiter_guess=0,
        is_zeitarbeit_guess=0,
        is_pav_guess=0,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    if assign_to_active:
        user_id = int(get_active_user(db).id)
        db.add(UserJob(user_id=user_id, job_id=job.id, score=float(score), is_excluded=0))
        db.commit()
    return job


def _insert_application(
    db,
    *,
    job_id: int,
    company_name: str,
    title: str,
    bewerbungsdatum_days_ago: int,
    ergebnis: str | None,
    art: int = 3,
):
    now = utc_now_naive()
    user_id = int(get_active_user(db).id)
    app = Application(
        job_id=job_id,
        user_id=user_id,
        bewerbungsdatum=now - timedelta(days=max(0, int(bewerbungsdatum_days_ago))),
        unternehmen_name=company_name,
        unternehmen_city="Berlin",
        stellenbeschreibung_title=title,
        art_der_bewerbung=int(art),
        ergebnis=ergebnis,
        ergebnis_datum=(now - timedelta(days=1)) if ergebnis else None,
    )
    db.add(app)
    db.commit()
    db.refresh(app)
    return app


def _insert_action(db, *, job_id: int, action_type: str, days_ago: int):
    user_id = int(get_active_user(db).id)
    action = JobAction(
        job_id=job_id,
        user_id=user_id,
        action_type=action_type,
        action_at=utc_now_naive() - timedelta(days=max(0, int(days_ago))),
        payload_json=None,
    )
    db.add(action)
    db.commit()
    db.refresh(action)
    return action


class StatsServiceContractTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()
        self.original_session_local = stats_service.SessionLocal
        stats_service.SessionLocal = self.Session

    def tearDown(self):
        stats_service.SessionLocal = self.original_session_local
        self.engine.dispose()

    def test_build_stats_empty_payload_has_expected_top_level_keys(self):
        payload = stats_service.build_stats(days=90)
        self.assertEqual(90, payload["days"])
        self.assertIn("summary", payload)
        self.assertIn("funnel", payload)
        self.assertIn("recent_rows", payload)
        self.assertIn("response_time", payload)
        self.assertIn("sources_table", payload)
        self.assertIn("channel_table", payload)
        self.assertIn("stuck_rows", payload)
        self.assertIn("source_efficiency_rows", payload)
        self.assertIn("quality_rows", payload)
        self.assertIn("weekly_trends", payload)
        self.assertIn("score_bins", payload)
        self.assertIn("tags_offer_rate", payload)
        summary = {row["label"]: row["value"] for row in payload["summary"]}
        self.assertEqual(0, summary["stats.summary.total_jobs"])
        self.assertEqual(0, summary["stats.summary.applied"])

    def test_build_stats_counts_and_tags_offer_rate_are_stable(self):
        db = self.Session()
        try:
            j1 = _insert_job(
                db,
                source="ba",
                external_suffix="1",
                title="Python Engineer",
                company="Acme A",
                city="Berlin",
                score=80.0,
                tags=["python", "sql"],
                first_seen_days_ago=2,
            )
            j2 = _insert_job(
                db,
                source="jooble",
                external_suffix="2",
                title="Backend Engineer",
                company="Acme B",
                city="Berlin",
                score=65.0,
                tags=["python", "api"],
                first_seen_days_ago=4,
            )
            j3 = _insert_job(
                db,
                source="arbeitnow",
                external_suffix="3",
                title="Platform Engineer",
                company="Acme C",
                city="Munich",
                score=55.0,
                tags=["python", "cloud"],
                first_seen_days_ago=8,
            )
            _insert_application(
                db,
                job_id=j1.id,
                company_name=j1.company_name,
                title=j1.title,
                bewerbungsdatum_days_ago=5,
                ergebnis="reply",
            )
            _insert_application(
                db,
                job_id=j2.id,
                company_name=j2.company_name,
                title=j2.title,
                bewerbungsdatum_days_ago=4,
                ergebnis="offer",
            )
            _insert_application(
                db,
                job_id=j3.id,
                company_name=j3.company_name,
                title=j3.title,
                bewerbungsdatum_days_ago=3,
                ergebnis=None,
            )
            _insert_action(db, job_id=j3.id, action_type="applied", days_ago=3)
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        summary = {row["label"]: row["value"] for row in payload["summary"]}
        self.assertEqual(3, summary["stats.summary.total_jobs"])
        self.assertEqual(3, summary["stats.summary.applied"])
        self.assertEqual(1, summary["stats.summary.reply"])
        self.assertEqual(1, summary["stats.summary.offer"])

        tags_offer_rate = payload["tags_offer_rate"]
        python_row = next((row for row in tags_offer_rate if row.get("tag") == "python"), None)
        self.assertIsNotNone(python_row)
        self.assertEqual(3, int(python_row["applied"]))
        self.assertEqual(1, int(python_row["offer"]))
        self.assertIn("%", str(python_row["offer_rate"]))

    def test_build_stats_response_time_shape(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                source="ba",
                external_suffix="rt1",
                title="Response Time Engineer",
                company="Acme RT",
                city="Berlin",
                score=50.0,
                tags=["timing"],
                first_seen_days_ago=10,
            )
            _insert_application(
                db,
                job_id=job.id,
                company_name=job.company_name,
                title=job.title,
                bewerbungsdatum_days_ago=7,
                ergebnis=None,
            )
            _insert_action(db, job_id=job.id, action_type="applied", days_ago=7)
            _insert_action(db, job_id=job.id, action_type="reply", days_ago=5)
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        response_time = payload["response_time"]
        self.assertEqual(4, len(response_time))
        for row in response_time:
            self.assertIn("event", row)
            self.assertIn("count", row)
            self.assertIn("median", row)
            self.assertIn("avg", row)
            self.assertIn("p75", row)

    def test_build_stats_uses_active_rows_and_ignores_legacy_null(self):
        db = self.Session()
        original_active_user_id = stats_queries_service.get_active_user_id
        try:
            stats_queries_service.get_active_user_id = lambda _db: 42
            db.add(
                User(
                    id=42,
                    name="User 42",
                    jobcenter_aktenzeichen="AZ-42",
                    is_active=0,
                )
            )
            db.commit()
            job = _insert_job(
                db,
                source="ba",
                external_suffix="scope-1",
                title="Scoped Stats Role",
                company="Scoped Co",
                city="Berlin",
                score=77.0,
                tags=["python"],
                first_seen_days_ago=1,
            )
            legacy_only_job = _insert_job(
                db,
                source="ba",
                external_suffix="scope-legacy-only",
                title="Legacy Only Stats Role",
                company="Legacy Only Co",
                city="Berlin",
                score=70.0,
                tags=["python"],
                first_seen_days_ago=1,
                assign_to_active=False,
            )
            now = utc_now_naive()
            db.add(
                Application(
                    job_id=job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=6),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=3,
                    ergebnis="offer",
                    ergebnis_datum=now - timedelta(days=5),
                )
            )
            db.add(
                Application(
                    job_id=job.id,
                    user_id=42,
                    bewerbungsdatum=now - timedelta(days=4),
                    unternehmen_name=job.company_name,
                    unternehmen_city=job.company_city,
                    stellenbeschreibung_title=job.title,
                    art_der_bewerbung=3,
                    ergebnis="reply",
                    ergebnis_datum=now - timedelta(days=3),
                )
            )
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=None,
                    action_type="applied",
                    action_at=now - timedelta(days=7),
                )
            )
            db.add(
                JobAction(
                    job_id=job.id,
                    user_id=42,
                    action_type="applied",
                    action_at=now - timedelta(days=2),
                )
            )
            db.add(
                Application(
                    job_id=legacy_only_job.id,
                    user_id=None,
                    bewerbungsdatum=now - timedelta(days=4),
                    unternehmen_name=legacy_only_job.company_name,
                    unternehmen_city=legacy_only_job.company_city,
                    stellenbeschreibung_title=legacy_only_job.title,
                    art_der_bewerbung=3,
                    ergebnis="offer",
                    ergebnis_datum=now - timedelta(days=3),
                )
            )
            db.add(
                JobAction(
                    job_id=legacy_only_job.id,
                    user_id=None,
                    action_type="applied",
                    action_at=now - timedelta(days=4),
                )
            )
            db.commit()
        finally:
            db.close()

        try:
            payload = stats_service.build_stats(days=90)
            summary = {row["label"]: row["value"] for row in payload["summary"]}
            self.assertEqual(1, summary["stats.summary.applied"])
            self.assertEqual(1, summary["stats.summary.reply"])
            self.assertEqual(0, summary["stats.summary.offer"])
            response_time = payload["response_time"]
            response_row = next((row for row in response_time if row.get("event") == "response"), None)
            self.assertIsNotNone(response_row)
            self.assertEqual(1, int(response_row.get("count") or 0))
        finally:
            stats_queries_service.get_active_user_id = original_active_user_id

    def test_build_stats_counts_applied_from_actions_without_application_row(self):
        db = self.Session()
        try:
            job = _insert_job(
                db,
                source="ba",
                external_suffix="actions-only-1",
                title="Actions Only Role",
                company="Actions Co",
                city="Berlin",
                score=61.0,
                tags=["python"],
                first_seen_days_ago=1,
            )
            _insert_action(db, job_id=job.id, action_type="applied", days_ago=1)
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        summary = {row["label"]: row["value"] for row in payload["summary"]}
        self.assertEqual(1, summary["stats.summary.applied"])
        self.assertEqual(1, summary["stats.summary.applied_only"])
        self.assertEqual(0, summary["stats.summary.reply"])

    def test_build_stats_score_bins_single_bucket_when_scores_equal(self):
        db = self.Session()
        try:
            j1 = _insert_job(
                db,
                source="ba",
                external_suffix="score-flat-1",
                title="Flat Score One",
                company="Flat Co A",
                city="Berlin",
                score=42.0,
                tags=["python"],
                first_seen_days_ago=3,
            )
            j2 = _insert_job(
                db,
                source="jooble",
                external_suffix="score-flat-2",
                title="Flat Score Two",
                company="Flat Co B",
                city="Munich",
                score=42.0,
                tags=["api"],
                first_seen_days_ago=2,
            )
            _insert_application(
                db,
                job_id=j1.id,
                company_name=j1.company_name,
                title=j1.title,
                bewerbungsdatum_days_ago=2,
                ergebnis=None,
            )
            _insert_application(
                db,
                job_id=j2.id,
                company_name=j2.company_name,
                title=j2.title,
                bewerbungsdatum_days_ago=1,
                ergebnis=None,
            )
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        bins = payload["score_bins"]
        self.assertEqual(1, len(bins))
        self.assertEqual("42.0", bins[0]["range"])
        self.assertEqual(2, int(bins[0]["applied"]))

    def test_build_stats_ignores_malformed_tags_and_keeps_source_table_order(self):
        db = self.Session()
        try:
            j1 = _insert_job(
                db,
                source="jooble",
                external_suffix="malformed-tags-1",
                title="Malformed Tags One",
                company="Malformed Co A",
                city="Berlin",
                score=71.0,
                tags=[],
                first_seen_days_ago=2,
            )
            j2 = _insert_job(
                db,
                source="ba",
                external_suffix="malformed-tags-2",
                title="Malformed Tags Two",
                company="Malformed Co B",
                city="Berlin",
                score=72.0,
                tags=[],
                first_seen_days_ago=2,
            )
            j1.tags_json = "not-json"
            j2.tags_json = "{\"oops\": 1}"
            _insert_application(
                db,
                job_id=j1.id,
                company_name=j1.company_name,
                title=j1.title,
                bewerbungsdatum_days_ago=1,
                ergebnis=None,
            )
            _insert_application(
                db,
                job_id=j2.id,
                company_name=j2.company_name,
                title=j2.title,
                bewerbungsdatum_days_ago=1,
                ergebnis=None,
            )
            db.commit()
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        self.assertEqual([], payload["tags_applied"])
        self.assertEqual([], payload["tags_offer"])
        self.assertEqual([], payload["tags_offer_rate"])
        sources = payload["sources_table"]
        self.assertGreaterEqual(len(sources), 2)
        self.assertEqual("ba", sources[0]["key"])
        self.assertEqual("jooble", sources[1]["key"])

    def test_build_stats_decision_support_rows(self):
        db = self.Session()
        try:
            user_id = int(get_active_user(db).id)
            job = _insert_job(
                db,
                source="ba",
                external_suffix="decision-1",
                title="Decision Support Role",
                company="Decision Co",
                city="Frankfurt",
                score=82.0,
                tags=["python"],
                first_seen_days_ago=10,
            )
            job.description_text = ""
            job.vacancy_full_text = ""
            now = utc_now_naive()
            db.add(
                ApplicationPipeline(
                    job_id=job.id,
                    user_id=user_id,
                    status="reviewed",
                    apply_channel="email",
                    created_at=now - timedelta(days=6),
                    updated_at=now - timedelta(days=5),
                )
            )
            db.add(
                ApplicationDraft(
                    job_id=job.id,
                    user_id=user_id,
                    resume_text="Resume",
                    letter_text="Letter",
                    created_at=now - timedelta(days=4),
                    updated_at=now - timedelta(days=4),
                )
            )
            db.add(
                JobContact(
                    job_id=job.id,
                    user_id=user_id,
                    email="hr@example.org",
                    source="user_entered",
                    updated_at=now - timedelta(days=4),
                )
            )
            db.commit()
            _insert_application(
                db,
                job_id=job.id,
                company_name=job.company_name,
                title=job.title,
                bewerbungsdatum_days_ago=3,
                ergebnis="reply",
                art=4,
            )
            _insert_action(db, job_id=job.id, action_type="reply", days_ago=2)
        finally:
            db.close()

        payload = stats_service.build_stats(days=90)
        channel = next(row for row in payload["channel_table"] if row["key"] == "email")
        self.assertEqual(1, int(channel["applied"]))
        self.assertEqual(1, int(channel["reply"]))

        stuck = next(row for row in payload["stuck_rows"] if row["status"] == "reviewed")
        self.assertEqual(1, int(stuck["count"]))
        self.assertGreaterEqual(int(stuck["oldest_days"]), 4)

        source_efficiency = next(row for row in payload["source_efficiency_rows"] if row["source"] == "ba")
        self.assertEqual(1, int(source_efficiency["found"]))
        self.assertEqual(1, int(source_efficiency["pipeline"]))
        self.assertEqual(1, int(source_efficiency["drafts"]))
        self.assertEqual(1, int(source_efficiency["responses"]))

        quality = {row["metric"]: row["count"] for row in payload["quality_rows"]}
        self.assertEqual(1, quality["missing_full_text"])
        self.assertEqual(0, quality["missing_contact"])
        self.assertEqual(0, quality["missing_package_ready"])
        self.assertEqual(8, len(payload["weekly_trends"]))


if __name__ == "__main__":
    unittest.main()
