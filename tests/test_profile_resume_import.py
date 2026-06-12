import unittest

from app.services.profile_resume_import import parse_resume_text


SAMPLE_DE_RESUME_TEXT = """
FÄHIGKEITEN
Java, Python
Spring Boot
RESTful APIs, SOAP
SQL: MySQL, PostgreSQL
DEMO CANDIDATE
Ich bin Backend-Entwickler mit umfassenden Kenntnissen in Java und Python sowie Erfahrung im System- und IT-Management.
MEINE ERFAHRUNGEN
Systemadministrator und Leitender Fachmann
PERSÖNLICHE DATEN
Name
Candidate User
Adresse
Schuhgasse 3
Bensheim, 64625
Telefonnummer
+491111223344
E-Mail-Adresse
candidate.user@example.com
SPRACHEN
Deutsch
Englisch
Ukrainisch
"""


SAMPLE_MOJIBAKE_RESUME_TEXT = """
FГ„HIGKEITEN
Java, Python
Spring Boot
DEMO CANDIDATE
Ich bin Backend-Entwickler mit umfassenden Kenntnissen in Java und Python sowie Erfahrung im System- und IT-Management.
PERSГ–NLICHE DATEN
Name
Candidate User
Adresse
Schuhgasse 3
Bensheim, 64625 Germany
Telefonnummer
+491111223344
E-Mail-Adresse
candidate.user@example.com
SPRACHEN
Deutsch
Englisch
"""


class ProfileResumeImportTest(unittest.TestCase):
    def test_parse_resume_text_extracts_personal_fields_from_de_layout(self):
        parsed = parse_resume_text(SAMPLE_DE_RESUME_TEXT)
        self.assertEqual(parsed.full_name, "Candidate User")
        self.assertEqual(parsed.email, "candidate.user@example.com")
        self.assertEqual(parsed.phone, "+491111223344")
        self.assertEqual(parsed.city, "Bensheim")
        self.assertIn("Backend", parsed.summary_text)
        self.assertIn("Deutsch", parsed.languages_text)
        self.assertIn("Backend", parsed.target_roles_text)
        self.assertTrue(any(skill.lower() == "java" for skill in parsed.skill_candidates))
        self.assertFalse(any(skill.lower() == "fahigkeiten" for skill in parsed.skill_candidates))

    def test_parse_resume_text_repairs_mojibake_and_extracts_country(self):
        parsed = parse_resume_text(SAMPLE_MOJIBAKE_RESUME_TEXT)
        self.assertEqual(parsed.full_name, "Candidate User")
        self.assertEqual(parsed.city, "Bensheim")
        self.assertEqual(parsed.country, "Germany")
        self.assertIn("Backend-Entwickler", parsed.summary_text)
        self.assertTrue(any(skill.lower() == "spring boot" for skill in parsed.skill_candidates))

    def test_parse_resume_text_recognizes_ascii_ae_headings_for_skills(self):
        sample = """
PERSOENLICHE DATEN
Name
Max Mustermann
Adresse
Bergstrasse 5
Bensheim, 64625 Germany
FAEHIGKEITEN
Python, FastAPI, PostgreSQL, Docker
Ich bin Backend-Entwickler mit Python und FastAPI.
"""
        parsed = parse_resume_text(sample)
        self.assertEqual("Bensheim", parsed.city)
        self.assertEqual(
            ["python", "fastapi", "postgresql", "docker"],
            [item.lower() for item in parsed.skill_candidates],
        )
        self.assertNotIn("bergstrasse", [item.lower() for item in parsed.skill_candidates])
        self.assertNotIn("backend-entwickler", [item.lower() for item in parsed.skill_candidates])


if __name__ == "__main__":
    unittest.main()
