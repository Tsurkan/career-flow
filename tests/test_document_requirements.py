import unittest

from app.models import Job
from app.services.document_requirements import required_doc_types_for_job, resolve_document_requirement


class DocumentRequirementsTest(unittest.TestCase):
    def test_resolve_document_requirement_normalizes_known_labels(self):
        self.assertEqual(("zeugnis", "Zeugnisse"), resolve_document_requirement("Arbeitszeugnisse"))
        self.assertEqual(("certificate", "Сертификаты"), resolve_document_requirement("Zertifikate"))
        self.assertEqual(("cover_letter", "Anschreiben"), resolve_document_requirement("", subject_key="cover_letter"))

    def test_required_doc_types_for_job_detects_required_and_recommended(self):
        job = Job(
            title="Backend Engineer",
            description_text="Bitte Anschreiben und Arbeitszeugnis einreichen. Zertifikate sind von Vorteil.",
        )

        minimum, required_extended, recommended = required_doc_types_for_job(job)

        self.assertIn("cv", minimum)
        self.assertIn("cover_letter", minimum)
        self.assertIn("zeugnis", required_extended)
        self.assertIn("certificate", recommended)

    def test_required_doc_types_for_job_merges_llm_document_plan(self):
        job = Job(
            title="Backend Engineer",
            description_text="Lebenslauf einreichen.",
        )
        normalized_payload = {
            "documents_items": [
                {"subject_key": "zeugnis", "short_label": "Arbeitszeugnisse", "required": True},
                {"subject_key": "certificate", "short_label": "Zertifikate", "required": False},
            ]
        }

        minimum, required_extended, recommended = required_doc_types_for_job(
            job,
            normalized_payload=normalized_payload,
        )

        self.assertEqual(["cv"], minimum)
        self.assertIn("zeugnis", required_extended)
        self.assertIn("certificate", recommended)


if __name__ == "__main__":
    unittest.main()
