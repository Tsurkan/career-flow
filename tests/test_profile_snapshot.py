import unittest

from app.models import CandidateProfile
from app.services.profile_snapshot import build_profile_snapshot
from app.services.resume_builder import load_resume_builder_text, save_builder_payload
from tests.db_testkit import build_test_sessionmaker


class ProfileSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_snapshot_falls_back_to_resume_builder_payload(self):
        db = self.Session()
        try:
            profile = CandidateProfile()
            db.add(profile)
            db.commit()
            db.refresh(profile)
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "personal-1",
                            "section": "personal",
                            "title": "Persoenliche Daten",
                            "kind": "personal",
                            "items": [
                                "Name: Max Mustermann",
                                "Email: max@example.com",
                                "Phone: +49 123",
                                "City: Berlin",
                                "Country: Germany",
                                "LinkedIn: https://linkedin.com/in/max",
                                "Target role: Backend Engineer",
                            ],
                        },
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Backend engineer focused on Python services."],
                        },
                        {
                            "id": "skills-1",
                            "section": "skills",
                            "title": "Skills",
                            "kind": "list",
                            "items": ["Python", "FastAPI"],
                        },
                        {
                            "id": "languages-1",
                            "section": "languages",
                            "title": "Languages",
                            "kind": "languages",
                            "items": [{"name": "Deutsch", "level": "B2"}],
                        },
                    ],
                },
                db=db,
            )
            db.commit()

            snapshot = build_profile_snapshot(db, profile)

            self.assertEqual("Max Mustermann", snapshot["full_name"])
            self.assertEqual("max@example.com", snapshot["email"])
            self.assertEqual("+49 123", snapshot["phone"])
            self.assertEqual("Berlin", snapshot["city"])
            self.assertIn("linkedin.com/in/max", snapshot["links_text"])
        finally:
            db.close()

    def test_load_resume_builder_text_does_not_require_notes_token(self):
        db = self.Session()
        try:
            profile = CandidateProfile(full_name="Builder User")
            db.add(profile)
            db.commit()
            db.refresh(profile)
            save_builder_payload(
                profile,
                {
                    "version": 1,
                    "blocks": [
                        {
                            "id": "profile-1",
                            "section": "profile",
                            "title": "Persoenliches Profil",
                            "kind": "paragraph",
                            "items": ["Manual builder text"],
                        }
                    ],
                },
                db=db,
            )
            db.commit()

            text = load_resume_builder_text(db, profile)

            self.assertIn("Manual builder text", text)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
