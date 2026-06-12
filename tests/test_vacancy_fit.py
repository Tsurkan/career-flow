import unittest

from app.services.vacancy_fit import (
    build_requirement_coverage,
    extract_requirement_buckets,
    extract_terms,
    find_cliche_phrases,
)


class VacancyFitTest(unittest.TestCase):
    def test_extract_requirement_buckets_detects_must_and_nice(self):
        text = (
            "Erforderlich: Python, REST API, Docker.\n"
            "Nice to have: AWS, Kubernetes.\n"
            "Aufgaben: API Entwicklung und Betrieb."
        )
        buckets = extract_requirement_buckets(text, title="Backend Engineer Python")
        self.assertIn("python", buckets.get("must") or [])
        self.assertIn("docker", buckets.get("must") or [])
        self.assertIn("aws", buckets.get("nice") or [])
        self.assertIn("kubernetes", buckets.get("nice") or [])

    def test_build_requirement_coverage_uses_synonyms(self):
        requirements = {
            "must": ["postgresql", "rest api", "kubernetes"],
            "nice": ["aws"],
            "context": [],
        }
        candidate_text = "Erfahrung mit Postgres, REST APIs und Docker."
        coverage = build_requirement_coverage(requirements, candidate_text)
        self.assertEqual(coverage.get("must_total"), 3)
        self.assertIn("postgresql", coverage.get("must_matched") or [])
        self.assertIn("rest api", coverage.get("must_matched") or [])
        self.assertIn("kubernetes", coverage.get("must_missing") or [])

    def test_extract_terms_and_cliche_detection(self):
        text = "Motivierter Teamplayer mit Python, FastAPI, CI/CD und SQL."
        terms = extract_terms(text)
        self.assertIn("python", terms)
        self.assertIn("fastapi", terms)
        self.assertIn("ci/cd", terms)
        cliches = find_cliche_phrases(text)
        self.assertIn("teamplayer", cliches)

    def test_extract_requirement_buckets_filters_recruiter_noise_and_false_must_matches(self):
        text = (
            "Unternehmensbeschreibung\n"
            "Als Private Arbeitsvermittlung (KEINE Zeitarbeit) vermittelt Arbitex erfolgreich Arbeitsuchende.\n"
            "Aufgaben\n"
            "- Sie erkennen eigenständig Fehlermuster und verbessern die Systeme fortlaufend.\n"
            "Qualifikationen\n"
            "- Folgende Technologien sind Ihnen nicht fremd: Java/Spring, Perl/Python/TCL, "
            "Oracle/Postgres, XML/YAML/JSON, REST/SOAP/ESB, Git/Maven/Jenkins/SonarQube.\n"
            "- Referenznummer: B122-C02\n"
            "- Allgemeines Anschreiben, Lebenslauf und Arbeitszeugnisse\n"
        )
        buckets = extract_requirement_buckets(
            text,
            title="B122-C02 Softwareentwickler / Entwickler OSS (m/w/d)",
        )
        must_terms = buckets.get("must") or []
        self.assertIn("softwareentwickler", must_terms)
        self.assertIn("entwickler", must_terms)
        self.assertIn("oss", must_terms)
        self.assertIn("java", must_terms)
        self.assertIn("python", must_terms)
        self.assertNotIn("b122-c02", must_terms)
        self.assertNotIn("m/w/d", must_terms)
        self.assertNotIn("erkennen", must_terms)
        self.assertNotIn("eigenständig", must_terms)
        self.assertNotIn("fehlermuster", must_terms)
        self.assertNotIn("systeme", must_terms)


if __name__ == "__main__":
    unittest.main()
