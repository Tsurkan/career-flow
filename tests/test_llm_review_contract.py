import unittest

from app.services.llm_review_contract import (
    apply_profile_memory_to_llm_payload,
    build_llm_review_preview,
    normalize_llm_review_payload,
)


def _sample_payload() -> dict:
    return {
        "schema_version": "llm_prompt_contract_v1",
        "resume_output": {
            "headline": "Python Engineer",
            "personal_data": ["Standort: Berlin"],
            "summary": ["Backend Engineer mit Fokus auf APIs."],
            "skills": ["Python", "FastAPI"],
            "experience": [],
            "projects": [],
            "education": [],
            "languages": ["Deutsch B2"],
            "soft_skills": [],
            "courses_certificates": [],
            "links": [],
        },
        "letter_output": {
            "opening": ["ich bewerbe mich mit großem Interesse."],
            "body_fit": ["Python und APIs passen gut."],
            "body_gap": [],
            "closing": ["Ich freue mich auf Ihre Rückmeldung."],
        },
        "blocked_claims": [
            {"subject_key": "kubernetes", "short_label": "Kubernetes", "reason": "nicht belegt"}
        ],
        "questions": [
            {
                "id": "linux_depth",
                "short_label": "Linux",
                "subject_key": "linux",
                "question": "Wie stark ist deine Linux-Erfahrung?",
                "block": "skills",
                "target_slot": "resume.skills",
                "target_slot_letter": "letter.body_fit",
                "answer_type": "single_choice",
                "save_to_profile": True,
                "options": [
                    {
                        "value": "work",
                        "label": "Im Arbeitskontext",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Linux"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Linux im Arbeitskontext."}],
                    }
                ],
            }
        ],
        "documents_plan": [
            {"subject_key": "zeugnis", "short_label": "Zeugnisse", "required": True, "detail": "optional raw detail"}
        ],
        "growth_plan": [
            {"type": "technology", "subject_key": "kubernetes", "short_label": "Kubernetes", "detail": "später ausbauen"}
        ],
    }


class LlmReviewContractTest(unittest.TestCase):
    def test_normalize_llm_review_payload_keeps_only_active_question_fields(self):
        normalized = normalize_llm_review_payload(_sample_payload())
        question = (normalized.get("question_items") or [])[0]

        self.assertEqual("linux_depth", question.get("id"))
        self.assertEqual("resume.skills", question.get("target_slot"))
        self.assertEqual("letter.body_fit", question.get("target_slot_letter"))
        self.assertNotIn("block", question)
        self.assertNotIn("answer_type", question)

    def test_normalize_llm_review_payload_drops_unused_document_detail(self):
        normalized = normalize_llm_review_payload(_sample_payload())
        document = (normalized.get("documents_items") or [])[0]

        self.assertEqual("Zeugnisse", document.get("short_label"))
        self.assertTrue(document.get("required"))
        self.assertNotIn("detail", document)

    def test_build_llm_review_preview_reads_normalized_payload(self):
        normalized = normalize_llm_review_payload(_sample_payload())
        preview = build_llm_review_preview(normalized)

        self.assertEqual("Python Engineer", preview.get("headline"))
        self.assertIn("Kubernetes", preview.get("blocked_claims") or [])
        self.assertIn("Wie stark ist deine Linux-Erfahrung?", preview.get("questions") or [])
        self.assertIn("Zeugnisse", preview.get("documents_plan") or [])

    def test_normalize_keeps_replace_snippet_with_empty_text(self):
        payload = {
            "schema_version": "llm_prompt_contract_v1",
            "resume_output": {"headline": "", "personal_data": [], "summary": [], "skills": ["Docker (Grundkenntnisse)"]},
            "letter_output": {"opening": [], "body_fit": ["Erfahrung mit Docker bringe ich ebenfalls mit."], "body_gap": [], "closing": []},
            "blocked_claims": [],
            "documents_plan": [],
            "growth_plan": [],
            "questions": [
                {
                    "id": "docker_depth",
                    "short_label": "Docker",
                    "subject_key": "docker",
                    "question": "Wie stark ist deine Docker-Erfahrung?",
                    "target_slot": "resume.skills",
                    "target_slot_letter": "letter.body_fit",
                    "options": [
                        {
                            "value": "none",
                            "label": "Nein",
                            "resume_snippets": [{"action": "replace", "target_slot": "resume.skills", "text": ""}],
                            "letter_snippets": [{"action": "nothing", "target_slot": "letter.body_fit", "text": ""}],
                        }
                    ],
                }
            ],
        }

        normalized = normalize_llm_review_payload(payload)
        option = normalized["question_items"][0]["options"][0]

        self.assertEqual("replace", option["resume_snippets"][0]["action"])
        self.assertEqual("", option["resume_snippets"][0]["text"])

    def test_apply_profile_memory_replaces_skill_variant_by_subject_key(self):
        payload = {
            "schema_version": "llm_prompt_contract_v1",
            "resume_output": {
                "headline": "",
                "personal_data": [],
                "summary": [],
                "skills": ["Java", "Docker (Grundkenntnisse)", "Git"],
            },
            "letter_output": {"opening": [], "body_fit": ["Erfahrung mit Docker bringe ich ebenfalls mit."], "body_gap": [], "closing": []},
            "blocked_claims": [{"subject_key": "docker", "short_label": "Docker", "reason": "nicht belegt"}],
            "documents_plan": [],
            "growth_plan": [],
            "questions": [
                {
                    "id": "docker_depth",
                    "short_label": "Docker",
                    "subject_key": "docker",
                    "question": "Wie stark ist deine Docker-Erfahrung?",
                    "target_slot": "resume.skills",
                    "target_slot_letter": "letter.body_fit",
                    "options": [
                        {
                            "value": "project",
                            "label": "Projekt",
                            "resume_snippets": [{"action": "replace", "target_slot": "resume.skills", "text": "Docker"}],
                            "letter_snippets": [{"action": "replace", "target_slot": "letter.body_fit", "text": "Praktische Erfahrung mit Docker aus Projekten bringe ich mit."}],
                        }
                    ],
                }
            ],
        }

        normalized = normalize_llm_review_payload(payload)
        applied = apply_profile_memory_to_llm_payload(
            normalized,
            profile_memory={"answers": {"qid:docker-depth": {"status": "project"}}},
        )

        self.assertEqual(["Java", "Docker", "Git"], applied["resume_output"]["skills"])
        self.assertEqual(
            ["Praktische Erfahrung mit Docker aus Projekten bringe ich mit."],
            applied["letter_output"]["body_fit"],
        )
        self.assertEqual([], applied["blocked_claim_items"])
        self.assertEqual([], applied["question_items"])

    def test_apply_profile_memory_negative_answer_removes_subject_claims(self):
        payload = {
            "schema_version": "llm_prompt_contract_v1",
            "resume_output": {
                "headline": "",
                "personal_data": [],
                "summary": [],
                "skills": ["Java", "Docker (Grundkenntnisse)", "Git"],
            },
            "letter_output": {
                "opening": [],
                "body_fit": [
                    "Erfahrung mit Datenbanken bringe ich mit.",
                    "Erfahrung mit Docker bringe ich ebenfalls mit.",
                ],
                "body_gap": [],
                "closing": [],
            },
            "blocked_claims": [{"subject_key": "docker", "short_label": "Docker", "reason": "nicht belegt"}],
            "documents_plan": [],
            "growth_plan": [],
            "questions": [
                {
                    "id": "docker_depth",
                    "short_label": "Docker",
                    "subject_key": "docker",
                    "question": "Wie stark ist deine Docker-Erfahrung?",
                    "target_slot": "resume.skills",
                    "target_slot_letter": "letter.body_fit",
                    "options": [
                        {
                            "value": "none",
                            "label": "Nein",
                            "resume_snippets": [{"action": "replace", "target_slot": "resume.skills", "text": ""}],
                            "letter_snippets": [{"action": "nothing", "target_slot": "letter.body_fit", "text": ""}],
                        }
                    ],
                }
            ],
        }

        normalized = normalize_llm_review_payload(payload)
        applied = apply_profile_memory_to_llm_payload(
            normalized,
            profile_memory={"answers": {"qid:docker-depth": {"status": "none"}}},
        )

        self.assertEqual(["Java", "Git"], applied["resume_output"]["skills"])
        self.assertEqual(["Erfahrung mit Datenbanken bringe ich mit."], applied["letter_output"]["body_fit"])
        self.assertEqual(
            [{"subject_key": "docker", "short_label": "Docker", "reason": "nicht belegt"}],
            applied["blocked_claim_items"],
        )

    def test_apply_profile_memory_replaces_summary_sentence_instead_of_appending(self):
        payload = {
            "schema_version": "llm_prompt_contract_v1",
            "resume_output": {
                "headline": "",
                "personal_data": [],
                "summary": [
                    "Backend-Entwickler mit praktischer Erfahrung in Python und Java.",
                    "Erfahrung mit REST-Schnittstellen und Automatisierung.",
                ],
                "skills": [],
            },
            "letter_output": {"opening": [], "body_fit": [], "body_gap": [], "closing": []},
            "blocked_claims": [{"subject_key": "python", "short_label": "Python", "reason": "Tiefe unklar"}],
            "documents_plan": [],
            "growth_plan": [],
            "questions": [
                {
                    "id": "python_depth",
                    "short_label": "Python",
                    "subject_key": "python",
                    "question": "Ist Python dein Hauptfokus?",
                    "target_slot": "resume.summary",
                    "options": [
                        {
                            "value": "primary",
                            "label": "Ja",
                            "resume_snippets": [
                                {
                                    "action": "replace",
                                    "target_slot": "resume.summary",
                                    "text": "Backend-Entwickler mit Schwerpunkt Python und praktischer Erfahrung in Java.",
                                }
                            ],
                            "letter_snippets": [],
                        }
                    ],
                }
            ],
        }

        normalized = normalize_llm_review_payload(payload)
        applied = apply_profile_memory_to_llm_payload(
            normalized,
            profile_memory={"answers": {"qid:python-depth": {"status": "primary"}}},
        )

        self.assertEqual(
            [
                "Backend-Entwickler mit Schwerpunkt Python und praktischer Erfahrung in Java.",
                "Erfahrung mit REST-Schnittstellen und Automatisierung.",
            ],
            applied["resume_output"]["summary"],
        )
        self.assertEqual([], applied["blocked_claim_items"])


if __name__ == "__main__":
    unittest.main()
