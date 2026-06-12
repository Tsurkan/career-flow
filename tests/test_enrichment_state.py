import unittest

from app.services.enrichment_state import (
    is_effectively_enriched,
    is_enrichment_status_positive,
    is_source_full_by_default,
)


class EnrichmentStateTest(unittest.TestCase):
    def test_status_positive(self):
        self.assertTrue(is_enrichment_status_positive("ok"))
        self.assertTrue(is_enrichment_status_positive("skipped_full_source"))
        self.assertFalse(is_enrichment_status_positive("failed"))

    def test_source_full_by_default(self):
        self.assertTrue(is_source_full_by_default("arbeitnow"))
        self.assertFalse(is_source_full_by_default("ba"))

    def test_effectively_enriched_by_text(self):
        self.assertTrue(
            is_effectively_enriched(
                source="ba",
                enrichment_status="failed",
                vacancy_full_text="Full vacancy text.",
            )
        )

    def test_effectively_enriched_by_status_or_source(self):
        self.assertTrue(
            is_effectively_enriched(
                source="ba",
                enrichment_status="ok",
                vacancy_full_text="",
            )
        )
        self.assertTrue(
            is_effectively_enriched(
                source="arbeitnow",
                enrichment_status="",
                vacancy_full_text="",
            )
        )
        self.assertFalse(
            is_effectively_enriched(
                source="ba",
                enrichment_status="failed",
                vacancy_full_text="",
            )
        )


if __name__ == "__main__":
    unittest.main()
