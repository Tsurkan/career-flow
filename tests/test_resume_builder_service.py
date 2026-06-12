import unittest

from app.models import CandidateDocument, CandidateProfile
from app.services.resume_builder import resume_builder_source_doc
from app.services.resume_builder_render import builder_payload_profile_facts, builder_payload_with_profile_facts
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile


class ResumeBuilderServiceTest(unittest.TestCase):
    def test_resume_builder_source_doc_prefers_profile_source_doc(self):
        engine, Session = build_test_sessionmaker()
        db = Session()
        try:
            _, profile = create_test_user_profile(db, full_name="Builder")
            older = CandidateDocument(
                profile_id=profile.id,
                doc_type="cv",
                original_name="older.pdf",
                stored_name="older.pdf",
                size_bytes=1,
            )
            selected = CandidateDocument(
                profile_id=profile.id,
                doc_type="cv",
                original_name="selected.pdf",
                stored_name="selected.pdf",
                size_bytes=1,
            )
            db.add_all([older, selected])
            db.commit()
            profile.resume_builder_source_doc_id = selected.id
            db.commit()

            row = resume_builder_source_doc(db, profile)

            self.assertIsNotNone(row)
            self.assertEqual(row.id, selected.id)
        finally:
            db.close()
            engine.dispose()

    def test_builder_payload_with_profile_facts_uses_german_contact_labels(self):
        profile = CandidateProfile(
            full_name="Builder User",
            email="builder@example.com",
            phone="+49 123",
            city="Berlin",
        )
        payload = {
            "version": 1,
            "blocks": [
                {
                    "id": "personal",
                    "section": "personal",
                    "title": "Persönliche Daten",
                    "kind": "personal",
                    "items": ["Name: Old", "City: Old City"],
                }
            ],
        }

        updated = builder_payload_with_profile_facts(payload, profile=profile)
        personal = next(block for block in updated["blocks"] if block["section"] == "personal")

        self.assertIn("Name: Builder User", personal["items"])
        self.assertIn("E-Mail: builder@example.com", personal["items"])
        self.assertIn("Telefon: +49 123", personal["items"])
        self.assertIn("Standort: Berlin", personal["items"])
        self.assertNotIn("City: Berlin", personal["items"])
        facts = builder_payload_profile_facts(updated)
        self.assertEqual("Berlin", facts["city"])


if __name__ == "__main__":
    unittest.main()
