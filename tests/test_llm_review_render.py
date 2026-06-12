import unittest

from app.services.llm_review_render import (
    normalize_personal_data_line,
    render_letter_output_text,
    render_resume_output_text,
)


class LlmReviewRenderTest(unittest.TestCase):
    def test_normalize_personal_data_line_strips_mailto_markdown(self):
        self.assertEqual(
            "E-Mail: user@example.com",
            normalize_personal_data_line("E-Mail: [user@example.com](mailto:user@example.com)"),
        )

    def test_render_resume_output_text_formats_sections_and_mailto(self):
        text = render_resume_output_text(
            {
                "headline": "Python Engineer",
                "personal_data": ["E-Mail: [user@example.com](mailto:user@example.com)", "Standort: Berlin"],
                "summary": ["Backend Engineer mit APIs."],
                "skills": ["Python", "FastAPI"],
                "experience": [
                    {
                        "date": "2021 - 2024",
                        "title": "Backend Engineer",
                        "subtitle": "ACME",
                        "bullets": ["Implemented APIs", "Worked with Docker"],
                    }
                ],
                "current_development": [],
                "projects": [],
                "education": [],
                "languages": ["Deutsch B2"],
                "soft_skills": [],
                "courses_certificates": [],
                "links": [],
            }
        )

        self.assertTrue(text.startswith("Zielposition: Python Engineer\n\nPersönliche Daten"))
        self.assertIn("Persönliche Daten", text)
        self.assertNotIn("- Zielposition: Python Engineer", text)
        self.assertIn("- E-Mail: user@example.com", text)
        self.assertIn("Profil", text)
        self.assertIn("Berufserfahrung", text)
        self.assertIn("Kenntnisse", text)
        self.assertIn("2021 - 2024 | Backend Engineer | ACME", text)
        self.assertIn("- Implemented APIs", text)

    def test_render_letter_output_text_keeps_paragraph_gaps(self):
        text = render_letter_output_text(
            {
                "opening": ["Sehr geehrte Damen und Herren,"],
                "body_fit": ["mein Backend-Fokus passt gut."],
                "body_gap": ["fehlende Themen benenne ich offen."],
                "closing": ["Ich freue mich auf Ihre Rückmeldung."],
            }
        )

        self.assertIn("Sehr geehrte Damen und Herren,\n\nmein Backend-Fokus passt gut.", text)
        self.assertIn("\n\nFehlende Themen benenne ich offen.\n\n", text)
        self.assertIn("\n\nIch freue mich auf Ihre Rückmeldung.\n\n", text)
        self.assertTrue(text.endswith("Mit freundlichen Grüßen"))

    def test_render_letter_output_text_normalizes_explicit_salutation_and_signoff(self):
        text = render_letter_output_text(
            {
                "opening": ["Sehr geehrte Damen und Herren"],
                "body_fit": ["mein Backend-Fokus passt gut."],
                "body_gap": [],
                "closing": ["Mit freundlichen Grüßen"],
            },
            signature_name="Draft User",
        )

        self.assertIn("Sehr geehrte Damen und Herren,\n\nmein Backend-Fokus passt gut.", text)
        self.assertNotIn("Sehr geehrte Damen und Herren.,", text)
        self.assertTrue(text.endswith("Mit freundlichen Grüßen\nDraft User"))
        self.assertNotIn("Mit freundlichen Grüßen.\nDraft User", text)

    def test_render_letter_output_text_adds_default_salutation_and_signoff(self):
        text = render_letter_output_text(
            {
                "opening": ["mit Interesse habe ich Ihre Ausschreibung gelesen."],
                "body_fit": ["mein Backend-Fokus passt gut."],
                "body_gap": [],
                "closing": ["gerne erläutere ich meine Motivation persönlich."],
            }
        )

        self.assertTrue(text.startswith("Sehr geehrte Damen und Herren,\n\nmit Interesse habe ich Ihre Ausschreibung gelesen."))
        self.assertIn("\n\nGerne erläutere ich meine Motivation persönlich.\n\n", text)
        self.assertTrue(text.endswith("Mit freundlichen Grüßen"))

    def test_render_letter_output_text_lowercases_grosses_interesse_after_salutation(self):
        text = render_letter_output_text(
            {
                "opening": ["Sehr geehrte Damen und Herren,", "Mit großem Interesse habe ich Ihre Ausschreibung gelesen."],
                "body_fit": ["Besonders relevant finde ich Java und SQL."],
                "body_gap": [],
                "closing": ["Ich freue mich auf Ihre Rückmeldung."],
            }
        )

        self.assertTrue(text.startswith("Sehr geehrte Damen und Herren,\n\nmit großem Interesse"))
        self.assertIn("\n\nBesonders relevant finde ich Java und SQL.\n\n", text)


if __name__ == "__main__":
    unittest.main()
