from types import SimpleNamespace
import unittest

from app.services.llm_review_prompt import build_llm_review_prompt, llm_review_contract_example, vacancy_prompt_payload


class LlmReviewPromptTest(unittest.TestCase):
    def test_vacancy_prompt_payload_prefers_full_text(self):
        job = SimpleNamespace(
            id=42,
            title="Python Engineer",
            company_name="ACME",
            source="ba",
            company_city="Berlin",
            location_text="Berlin",
            country="DE",
            url="https://example.org/job/42",
            language_guess="de",
            seniority_guess="mid",
            vacancy_full_text="FULL VACANCY",
            description_text="SHORT VACANCY",
        )

        payload = vacancy_prompt_payload(job)

        self.assertEqual("FULL VACANCY", payload["vacancy_text"])
        self.assertEqual("Python Engineer", payload["title"])
        self.assertEqual("ACME", payload["company"])

    def test_build_llm_review_prompt_omits_empty_document_inventory(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Python"]},
            document_inventory={},
        )

        self.assertIn("[TARGET CONTRACT]", prompt)
        self.assertIn("[VACANCY FACTS]", prompt)
        self.assertIn("[FACTUAL BASELINE RESUME FROM RESUME BUILDER]", prompt)
        self.assertIn("[STRUCTURED PROFILE EVIDENCE]", prompt)
        self.assertNotIn("[AVAILABLE DOCUMENT INVENTORY]", prompt)

    def test_build_llm_review_prompt_includes_document_inventory_when_present(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Python"]},
            document_inventory={"zeugnis": [{"original_name": "zeugnis.pdf"}]},
        )

        self.assertIn("[AVAILABLE DOCUMENT INVENTORY]", prompt)
        self.assertIn("zeugnis.pdf", prompt)

    def test_build_llm_review_prompt_describes_pdf_section_semantics(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Python"]},
        )

        self.assertIn("Treat resume_output keys as semantic blocks", prompt)
        self.assertIn("Zertifikate und Kurse", prompt)
        self.assertIn("courses_certificates", prompt)
        self.assertIn("Keep soft_skills short", prompt)

    def test_build_llm_review_prompt_warns_against_duplicate_skill_variants(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Java", "Java Backend", "Docker-Grundkenntnisse"]},
        )

        self.assertIn("Do not duplicate the same skill as multiple variants", prompt)
        self.assertIn("one canonical wording per technology or capability", prompt)
        self.assertIn("broad skill and its weaker/stronger wording", prompt)

    def test_build_llm_review_prompt_handles_senior_overreach_cover_letters(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Senior Java Developer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Java"]},
        )

        self.assertIn("Never label the candidate as Senior", prompt)
        self.assertIn("In resume_output.headline / Zielposition", prompt)
        self.assertIn("neutral role title from the vacancy domain", prompt)
        self.assertIn("Do not force IT wording unless the vacancy and evidence are IT-related", prompt)
        self.assertIn('healthcare: "Pflegefachkraft"', prompt)
        self.assertIn('logistics: "Fachkraft Lagerlogistik"', prompt)
        self.assertIn('office/admin: "kaufmännischer Mitarbeiter"', prompt)
        self.assertIn("Do not auto-downgrade the candidate as Junior", prompt)
        self.assertIn("Use Junior wording only when the vacancy is Junior/Entry-level", prompt)
        self.assertIn("domain-specific wording with practical prior experience", prompt)
        self.assertIn("Junior Backend-Entwickler mit praktischer Vorerfahrung", prompt)
        self.assertIn("openness to Junior- bis Professional-Level", prompt)
        self.assertIn("Wiedereinstieg, German-market entry, or language transition", prompt)

    def test_build_llm_review_prompt_does_not_hardcode_narrow_english_wording(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text=(
                "Sprachen:\n"
                "- Deutsch (B2, Zertifikat vorhanden)\n"
                "- Englisch (technische Dokumentation sicher lesbar, mündliche Kommunikation wird aufgefrischt)"
            ),
            profile_evidence={"skills": ["Python"]},
        )

        self.assertIn("languages and education are builder-owned canonical facts", prompt)
        self.assertIn("mündliche Kommunikation wird aufgefrischt", prompt)
        self.assertNotIn("technische Lesekenntnisse", prompt)

    def test_build_llm_review_prompt_keeps_soft_skills_out_of_skills(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Python"]},
        )

        self.assertIn("interpersonal traits", prompt)
        self.assertIn("into soft_skills, not skills", prompt)

    def test_build_llm_review_prompt_marks_builder_owned_fields(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={"skills": ["Python"]},
        )

        self.assertIn("personal_data and links are builder-owned canonical facts", prompt)
        self.assertIn("languages and education are builder-owned canonical facts", prompt)
        self.assertIn("Prefer returning empty lists for these fields", prompt)

    def test_build_llm_review_prompt_describes_short_proof_links(self):
        prompt = build_llm_review_prompt(
            vacancy_payload={"title": "Python Engineer"},
            baseline_resume_text="BASELINE",
            profile_evidence={
                "projects": [
                    {
                        "title": "Telegram-Bot",
                        "proof": "https://github.com/example/telegram-bot",
                        "pdf_title_link": "[GitHub](https://github.com/example/telegram-bot)",
                    }
                ]
            },
            document_inventory={
                "certificate": [
                    {
                        "original_name": "telc.pdf",
                        "public_link": "https://cert.example.org/verify/abc",
                        "pdf_proof_link": "[Nachweis online](https://cert.example.org/verify/abc)",
                    }
                ]
            },
        )

        self.assertIn("pdf_proof_link", prompt)
        self.assertIn("[Nachweis online](https://...)", prompt)
        self.assertIn("pdf_title_link", prompt)
        self.assertIn("Telegram-Bot zur Warteschlangenverwaltung: [GitHub](https://...)", prompt)
        self.assertIn("do not add a separate \"Projektlink\" bullet", prompt)

    def test_llm_review_contract_example_uses_neutral_facts(self):
        example_text = str(llm_review_contract_example())

        for forbidden in (
            "Python",
            "FastAPI",
            "PostgreSQL",
            "Docker",
            "Kubernetes",
            "Linux",
            "Leipzig",
            "Udemy",
            "technische Lesekenntnisse",
        ):
            self.assertNotIn(forbidden, example_text)
        self.assertEqual([], llm_review_contract_example()["resume_output"]["languages"])


if __name__ == "__main__":
    unittest.main()
