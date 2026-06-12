import unittest

from app.services.ingest_mapping_quality import (
    finalize_mapping_diagnostics,
    init_mapping_diagnostics,
    observe_mapping_row,
)


class IngestMappingQualityTest(unittest.TestCase):
    def test_finalize_zero_rows(self):
        diag = init_mapping_diagnostics()
        out = finalize_mapping_diagnostics(diag)
        self.assertEqual(out.get("mapping_total"), 0)
        self.assertEqual(out.get("mapping_quality_pct"), 0)
        self.assertIn("mapping_missing_counts", out)
        self.assertIn("mapping_missing_rates_pct", out)

    def test_counts_missing_and_quality(self):
        diag = init_mapping_diagnostics()

        observe_mapping_row(
            diag,
            {
                "source": "ba",
                "external_id": "123",
                "title": "Backend Engineer",
                "company_name": "ACME",
                "company_city": "Berlin",
                "location_text": "Berlin",
                "is_remote": 0,
                "url": "https://example.com/job/1",
                "description_text": "job details",
                "description_html": "",
                "published_at": "2026-03-01T10:00:00",
                "tags_json": '["python"]',
            },
        )
        observe_mapping_row(
            diag,
            {
                "source": "ba",
                "title": "Data Engineer",
                "company_name": "Beta",
                "is_remote": 1,
                "company_city": "Hamburg",
                "description_html": "<p>desc</p>",
                "tags_json": "[]",
            },
        )

        out = finalize_mapping_diagnostics(diag)
        self.assertEqual(out.get("mapping_total"), 2)
        self.assertEqual(out.get("mapping_quality_pct"), 79)

        missing = out.get("mapping_missing_counts") or {}
        self.assertEqual(int(missing.get("external_id") or 0), 1)
        self.assertEqual(int(missing.get("url") or 0), 1)
        self.assertEqual(int(missing.get("published_at") or 0), 1)
        self.assertEqual(int(missing.get("description_any") or 0), 0)
        self.assertEqual(int(missing.get("tags_any") or 0), 1)
        self.assertEqual(int(missing.get("location_or_city") or 0), 0)

        rates = out.get("mapping_missing_rates_pct") or {}
        self.assertEqual(int(rates.get("external_id") or 0), 50)
        self.assertEqual(int(rates.get("url") or 0), 50)
        self.assertEqual(int(rates.get("published_at") or 0), 50)
        self.assertEqual(int(rates.get("tags_any") or 0), 50)

    def test_location_or_city_and_description_any_derived(self):
        diag = init_mapping_diagnostics()
        observe_mapping_row(
            diag,
            {
                "source": "x",
                "title": "Role",
                "company_name": "Org",
                "is_remote": 0,
                "external_id": "e1",
                "url": "https://example.org",
                "company_city": "",
                "location_text": "Munich",
                "description_text": "",
                "description_html": "<div>fallback html</div>",
                "published_at": "2026-03-01",
                "tags_json": "",
            },
        )
        out = finalize_mapping_diagnostics(diag)
        missing = out.get("mapping_missing_counts") or {}
        self.assertEqual(int(missing.get("location_or_city") or 0), 0)
        self.assertEqual(int(missing.get("description_any") or 0), 0)
        self.assertEqual(int(missing.get("tags_any") or 0), 1)


if __name__ == "__main__":
    unittest.main()
