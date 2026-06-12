import unittest

from app.services.resume_diff import (
    _list_section_diff,
    _split_sentences,
    _timeline_section_diff,
)


class ResumeDiffTest(unittest.TestCase):
    def test_personal_data_ignores_label_only_changes(self):
        diff = _list_section_diff(
            key="personal_data",
            old_items=[
                "Telefonnummer: +49 175 8828395",
                "E-Mail-Adresse: candidate.user@example.com",
            ],
            new_items=[
                "Telefon: +49 175 8828395",
                "E-Mail: [candidate.user@example.com](mailto:candidate.user@example.com)",
            ],
        )

        self.assertEqual("unchanged", diff["status"])
        self.assertEqual(0, diff["changed_count"])
        self.assertEqual(["unchanged", "unchanged"], [row["status"] for row in diff["item_diffs"]])

    def test_languages_match_by_language_name_instead_of_level_text(self):
        diff = _list_section_diff(
            key="languages",
            old_items=["Deutsch Level 3/5", "Englisch Level 3/5"],
            new_items=["Deutsch – B2 in Vorbereitung", "Englisch – gute technische Arbeitskenntnisse"],
        )

        self.assertEqual("rewritten", diff["status"])
        self.assertEqual(["rewritten", "rewritten"], [row["status"] for row in diff["item_diffs"]])

    def test_courses_certificates_ignores_dash_and_colon_formatting(self):
        diff = _list_section_diff(
            key="courses_certificates",
            old_items=["2022 – Udemy: Java von Null zum ersten Job"],
            new_items=["2022 - Udemy Java von Null zum ersten Job"],
        )

        self.assertEqual("unchanged", diff["status"])
        self.assertEqual(0, diff["changed_count"])

    def test_summary_splits_into_sentences(self):
        self.assertEqual(
            ["First sentence.", "Second sentence."],
            _split_sentences(["First sentence. Second sentence."]),
        )

    def test_timeline_diff_marks_only_changed_bullet(self):
        diff = _timeline_section_diff(
            key="experience",
            old_rows=[
                {
                    "date": "2021 - 2024",
                    "title": "Backend Engineer",
                    "subtitle": "ACME",
                    "bullets": ["Implemented APIs", "Worked with Docker"],
                }
            ],
            new_rows=[
                {
                    "date": "2021 - 2024",
                    "title": "Backend Engineer",
                    "subtitle": "ACME",
                    "bullets": ["Implemented APIs", "Worked with Docker and CI"],
                }
            ],
        )

        self.assertEqual("rewritten", diff["status"])
        self.assertEqual(1, diff["changed_count"])
        entry = diff["entries"][0]
        self.assertFalse(any(entry["field_changes"].values()))
        self.assertEqual(["unchanged", "rewritten"], [row["status"] for row in entry["bullet_diffs"]])

    def test_timeline_match_falls_back_to_title_similarity(self):
        diff = _timeline_section_diff(
            key="current_development",
            old_rows=[
                {
                    "date": "Dez 2023 - Gegenwärtig",
                    "title": "Deutsch-Sprachkurs (B2)",
                    "subtitle": "Privatschule Kaulbach und VHS, Bensheim",
                    "bullets": ["Sprachtraining zur beruflichen Integration."],
                }
            ],
            new_rows=[
                {
                    "date": "Dez 2023 – heute",
                    "title": "Deutsch-Sprachkurs (B2) und berufliche Integration",
                    "subtitle": "Bensheim, Deutschland",
                    "bullets": ["Sprachtraining zur beruflichen Integration."],
                }
            ],
        )

        entry = diff["entries"][0]
        self.assertEqual("rewritten", entry["status"])
        self.assertTrue(any(entry["field_changes"].values()))


if __name__ == "__main__":
    unittest.main()
