from types import SimpleNamespace
import unittest

from app.services.job_scoring_sync import (
    build_job_exclusion_blob,
    build_job_score_blob,
    sync_job_score_fields,
    sync_user_job_score_fields,
)
from app.services.scoring import get_runtime_filter_terms, set_runtime_filter_terms


def _job(
    *,
    title: str = "Backend Engineer",
    company_name: str = "ACME",
    location_text: str = "Berlin",
    vacancy_full_text: str | None = None,
    description_text: str | None = None,
    score: float = 0.0,
    is_excluded: int = 0,
):
    return SimpleNamespace(
        title=title,
        company_name=company_name,
        location_text=location_text,
        vacancy_full_text=vacancy_full_text,
        description_text=description_text,
        score=score,
        is_excluded=is_excluded,
    )


class JobScoringSyncTest(unittest.TestCase):
    def test_blob_prefers_full_text_and_falls_back_to_description(self):
        row_with_full = _job(
            vacancy_full_text="Python backend with Docker",
            description_text="short snippet",
        )
        self.assertIn("Python backend with Docker", build_job_score_blob(row_with_full))
        self.assertNotIn("short snippet", build_job_score_blob(row_with_full))

        row_with_description = _job(
            vacancy_full_text=None,
            description_text="Java and SQL",
        )
        self.assertIn("Java and SQL", build_job_score_blob(row_with_description))

    def test_exclusion_blob_uses_title_only(self):
        row = _job(
            title="Backend Engineer",
            company_name="SAP Consulting",
            location_text="Pflegeweg Berlin",
            vacancy_full_text="SAP ABAP Pflege Ausbildung",
        )
        self.assertEqual(build_job_exclusion_blob(row), "Backend Engineer")

    def test_sync_updates_score_and_exclusion_flags(self):
        row = _job(
            title="SAP Backend Engineer",
            vacancy_full_text="Python Backend",
            score=111.0,
            is_excluded=0,
        )
        changed = sync_job_score_fields(row)
        self.assertTrue(changed)
        self.assertTrue(row.is_excluded)

        changed_second = sync_job_score_fields(row)
        self.assertFalse(changed_second)

    def test_sync_user_job_updates_user_scoped_fields_only(self):
        job = _job(
            title="SAP Backend Engineer",
            vacancy_full_text="Python Backend",
            score=111.0,
            is_excluded=0,
        )
        user_job = SimpleNamespace(score=0.0, is_excluded=0)

        changed = sync_user_job_score_fields(user_job, job)

        self.assertTrue(changed)
        self.assertNotEqual(float(user_job.score or 0.0), 0.0)
        self.assertEqual(int(user_job.is_excluded or 0), 1)
        self.assertEqual(float(job.score or 0.0), 111.0)
        self.assertEqual(int(job.is_excluded or 0), 0)

    def test_sync_exclusion_ignores_full_text_and_partial_terms_outside_title(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=["sap"], exclude_partial_terms=["pflege"])
            row = _job(
                title="Backend Engineer",
                company_name="SAP GmbH",
                vacancy_full_text="Pflegedienst SAP ABAP",
                score=0.0,
                is_excluded=1,
            )
            changed = sync_job_score_fields(row, update_score=False)
            self.assertTrue(changed)
            self.assertEqual(int(row.is_excluded or 0), 0)

            row.title = "Backend Pflegedienst Engineer"
            changed = sync_job_score_fields(row, update_score=False)
            self.assertTrue(changed)
            self.assertEqual(int(row.is_excluded or 0), 1)
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_sync_exclusion_tolerates_cyrillic_latin_lookalike_terms(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=["аpotheker"], exclude_partial_terms=[])
            row = _job(
                title="Apotheker",
                vacancy_full_text="Offizin und Beratung",
                score=0.0,
                is_excluded=0,
            )

            user_job = SimpleNamespace(score=0.0, is_excluded=0)
            changed = sync_user_job_score_fields(user_job, row)

            self.assertTrue(changed)
            self.assertEqual(int(user_job.is_excluded or 0), 1)
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )


if __name__ == "__main__":
    unittest.main()
