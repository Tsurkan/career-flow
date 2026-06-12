import unittest

from app.services.public_links import ba_jobdetail_url, public_job_url
from app.services.scoring import (
    exclusion_matches,
    get_runtime_filter_terms,
    is_excluded,
    score_job,
    score_job_breakdown,
    set_runtime_filter_terms,
)
from app.services.url_security import safe_external_http_url


class PublicLinksAndScoringTest(unittest.TestCase):
    def test_stepstone_click_link_is_preserved(self):
        out = public_job_url(
            source="stepstone_email",
            url="https://click.stepstone.de/f/a/abc",
            title="Senior Java Entwickler",
            company="ACME GmbH",
            city="Frankfurt",
        )
        self.assertEqual(out, "https://click.stepstone.de/f/a/abc")

    def test_stepstone_google_link_falls_back_to_search_url(self):
        out = public_job_url(
            source="stepstone_email",
            url="https://www.google.com/?!=!",
            title="Senior Java Entwickler",
            company="ACME GmbH",
            city="Frankfurt",
        )
        self.assertTrue(out.startswith("https://www.stepstone.de/jobs?ke="))
        self.assertIn("Senior+Java+Entwickler", out)

    def test_public_job_url_rejects_script_urls(self):
        out = public_job_url(
            source="jooble",
            url="javascript:alert(1)",
            title="Senior Java Entwickler",
            company="ACME GmbH",
            city="Frankfurt",
        )
        self.assertEqual(out, "")

    def test_safe_external_http_url_blocks_private_hosts(self):
        self.assertEqual(safe_external_http_url("http://127.0.0.1:8000/jobs"), "")
        self.assertEqual(safe_external_http_url("http://localhost:8000/jobs"), "")
        self.assertEqual(safe_external_http_url("http://[::1]:8000/jobs"), "")
        self.assertEqual(safe_external_http_url("http://10.0.0.5/jobs"), "")
        self.assertEqual(safe_external_http_url("http://internal.local/jobs"), "")
        self.assertEqual(safe_external_http_url("https://example.org/jobs"), "https://example.org/jobs")

    def test_safe_external_http_url_rejects_malformed_or_credential_urls(self):
        self.assertEqual(safe_external_http_url("https://user:pass@example.org/jobs"), "")
        self.assertEqual(safe_external_http_url("https://[broken/jobs"), "")
        self.assertEqual(safe_external_http_url("https://example.org/a path"), "")

    def test_score_breakdown_contains_positive_and_penalty(self):
        parts = score_job_breakdown("Senior Java Developer with Docker")
        self.assertIn("java+10", parts)
        self.assertIn("docker+5", parts)
        self.assertTrue(any("senior" in part and part.endswith("-20") for part in parts))

    def test_runtime_scoring_terms_override_defaults(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(
                score_bonus_terms=[{"term": "go", "weight": 9}],
                score_penalty_terms=[{"term": "manager", "weight": -7}],
            )
            parts = score_job_breakdown("Go backend manager")
            self.assertIn("go+9", parts)
            self.assertIn("manager-7", parts)
            self.assertEqual(score_job("Go backend manager"), 2.0)
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_runtime_partial_exclusion_matches_inside_words(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=[], exclude_partial_terms=["pflege"])
            self.assertTrue(is_excluded("Krankenpfleger gesucht"))
            self.assertTrue(is_excluded("Pflegedienst Teamleitung"))
            self.assertFalse(is_excluded("Java Backend Engineer"))
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_exclusion_matches_returns_exact_and_partial_terms(self):
        prev = get_runtime_filter_terms()
        try:
            set_runtime_filter_terms(exclude_terms=["sap"], exclude_partial_terms=["pflege"])
            self.assertEqual(exclusion_matches("SAP Pflegedienst"), ["sap", "pflege"])
        finally:
            set_runtime_filter_terms(
                exclude_terms=prev.get("exclude_terms"),
                exclude_partial_terms=prev.get("exclude_partial_terms"),
                score_bonus_terms=prev.get("score_bonus_terms"),
                score_penalty_terms=prev.get("score_penalty_terms"),
            )

    def test_default_scoring_penalizes_sap_and_ausbildung_via_runtime_terms(self):
        parts = score_job_breakdown("SAP ABAP Werkstudent")
        self.assertIn("sap-50", parts)
        self.assertIn("abap-50", parts)
        self.assertIn("werkstudent-50", parts)
        self.assertLess(score_job("SAP ABAP Werkstudent"), 0.0)

    def test_ba_jobdetail_url_from_external_id(self):
        out = ba_jobdetail_url("10000-1234567890-S")
        self.assertEqual(
            out,
            "https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-1234567890-S",
        )

    def test_ba_jobdetail_url_empty_external_id(self):
        self.assertEqual(ba_jobdetail_url(""), "")
        self.assertEqual(ba_jobdetail_url(None), "")


if __name__ == "__main__":
    unittest.main()
