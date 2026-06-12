import unittest

from app.services.application_drafts import action_item_key
from app.services.draft_workbench_state import (
    action_requires_regeneration,
    build_action_center_payload,
    build_document_package_payload,
    llm_normalized_from_workbench_payload,
    preflight_action_texts,
    question_block_label,
)
from app.services.profile_evidence import profile_memory_probe_keys


def _normalized_payload() -> dict:
    return {
        "resume_output": {
            "headline": "Python Engineer",
            "personal_data": [],
            "summary": [],
            "skills": [],
            "experience": [],
            "current_development": [],
            "projects": [],
            "education": [],
            "languages": [],
            "soft_skills": [],
            "courses_certificates": [],
            "links": [],
        },
        "letter_output": {
            "opening": [],
            "body_fit": [],
            "body_gap": [],
            "closing": [],
        },
        "question_items": [
            {
                "id": "linux_depth",
                "short_label": "Linux",
                "subject_key": "linux",
                "question": "How strong is your Linux experience?",
                "target_slot": "resume.skills",
                "target_slot_letter": "letter.body_fit",
                "save_to_profile": True,
                "options": [
                    {
                        "value": "work",
                        "label": "At work",
                        "resume_snippets": [
                            {"action": "append", "target_slot": "resume.skills", "text": "Linux"}
                        ],
                        "letter_snippets": [
                            {
                                "action": "append",
                                "target_slot": "letter.body_fit",
                                "text": "Linux in production environments.",
                            }
                        ],
                    }
                ],
            }
        ],
        "blocked_claim_items": [
            {"subject_key": "kubernetes", "short_label": "Kubernetes", "reason": "Not evidenced yet."}
        ],
        "documents_items": [
            {"subject_key": "cover_letter", "short_label": "Anschreiben", "required": True},
            {"subject_key": "zeugnis", "short_label": "Zeugnisse", "required": True},
            {"subject_key": "certificate", "short_label": "Zertifikate", "required": False},
        ],
        "growth_items": [
            {
                "type": "technology",
                "subject_key": "aws",
                "short_label": "AWS",
                "detail": "Useful for similar backend roles.",
            }
        ],
    }


class DraftWorkbenchStateTest(unittest.TestCase):
    def test_llm_normalized_from_workbench_payload_applies_profile_memory(self):
        memory_key = profile_memory_probe_keys("term", "Linux", question_id="linux_depth")[0]
        payload = {
            "llm_review": {"normalized": _normalized_payload()},
            "profile_memory": {
                "answers": {
                    memory_key: {
                        "kind": "term",
                        "text": "Linux",
                        "status": "work",
                        "question_id": "linux_depth",
                    }
                }
            },
        }

        normalized = llm_normalized_from_workbench_payload(payload)

        self.assertEqual([], normalized.get("question_items") or [])
        self.assertIn("Linux", (normalized.get("resume_output") or {}).get("skills") or [])
        self.assertEqual(
            ["Linux in production environments."],
            (normalized.get("letter_output") or {}).get("body_fit") or [],
        )

    def test_build_document_package_payload_drops_available_docs_and_sets_core_status(self):
        payload = {
            "llm_review": {"normalized": _normalized_payload()},
            "profile_documents": {"zeugnis": [{"original_name": "zeugnis.pdf"}]},
            "resume_text": "Resume body",
            "letter_text": "",
        }

        package = build_document_package_payload(payload)

        self.assertEqual("ready", package["core_package"][0]["status"])
        self.assertEqual("prepare", package["core_package"][1]["status"])
        self.assertEqual([], package["additional_required"])
        self.assertEqual(["Сертификаты"], package["additional_optional"])

    def test_build_action_center_payload_returns_only_pending_items(self):
        payload = {
            "llm_review": {"normalized": _normalized_payload()},
            "profile_documents": {},
            "resume_text": "Resume body",
            "letter_text": "",
            "pipeline_status": "draft_ready",
            "submit_gate": {
                "ok": False,
                "blocks": [
                    "Missing required documents: Zeugnisse.",
                    "Apply requires pipeline status 'apply_in_progress' or an override reason.",
                ],
                "warnings": ["Recommended documents are missing: Zertifikate."],
            },
            "action_state": {
                action_item_key("term", "Kubernetes"): {"status": "skip"},
            },
            "profile_memory": {},
        }

        action_center = build_action_center_payload(
            payload,
            translate=lambda key: key,
            action_key_builder=action_item_key,
        )

        sections = {section["key"]: section for section in action_center.get("sections") or []}
        question_section_key = next(key for key in sections if str(key).startswith("questions:"))
        self.assertIn("submit-readiness", sections)
        self.assertIn("documents", sections)
        self.assertIn("backlog", sections)
        self.assertNotIn("blocked", sections)
        self.assertEqual(3, sections["submit-readiness"]["pending_count"])
        self.assertEqual(1, sections[question_section_key]["pending_count"])
        self.assertEqual(2, sections["documents"]["pending_count"])
        self.assertEqual(1, sections["backlog"]["pending_count"])
        question_options = sections[question_section_key]["items"][0]["options"]
        self.assertIn(
            {"status": "builder", "label": "drafts.actions.btn.builder"},
            question_options,
        )

    def test_preflight_action_texts_render_only_ats_blocks_and_warnings(self):
        texts = preflight_action_texts(
            {
                "resume_empty": True,
                "contacts_ok": False,
                "vacancy_signals": {"required_documents": ["cv"]},
                "llm_hints": {"required_documents": ["Zeugnisse"]},
                "ats_blocks": ["ATS export model is empty.", "ATS export model is empty.", ""],
                "ats_warnings": ["ATS resume has no skills section."],
            }
        )

        self.assertEqual(
            [
                "ATS export model is empty.",
                "ATS resume has no skills section.",
            ],
            texts,
        )

    def test_action_center_renders_ats_preflight_from_explicit_report_fields(self):
        payload = {
            "llm_review": {"normalized": {}},
            "profile_documents": {},
            "resume_text": "Resume body",
            "letter_text": "Letter body",
            "pipeline_status": "apply_in_progress",
            "submit_gate": {"ok": True, "blocks": [], "warnings": []},
            "preflight_report": {
                "ats_blocks": ["ATS export model is empty."],
                "ats_warnings": ["ATS resume has no skills section."],
                "llm_hints": {"required_documents": ["Zeugnisse"]},
            },
            "action_state": {},
            "profile_memory": {},
        }

        action_center = build_action_center_payload(
            payload,
            translate=lambda key: key,
            action_key_builder=action_item_key,
        )

        sections = {section["key"]: section for section in action_center.get("sections") or []}
        self.assertIn("ats-preflight", sections)
        self.assertEqual("drafts.actions.section.ats", sections["ats-preflight"]["title"])
        self.assertEqual(
            [
                "ATS export model is empty.",
                "ATS resume has no skills section.",
            ],
            [item["text"] for item in sections["ats-preflight"]["items"]],
        )
        self.assertNotIn("Zeugnisse", [item["text"] for item in sections["ats-preflight"]["items"]])

    def test_action_requires_regeneration_only_for_effective_answers(self):
        self.assertTrue(action_requires_regeneration(kind="confirm", status="confirmed", question_id=""))
        self.assertTrue(action_requires_regeneration(kind="term", status="basic", question_id="linux_depth"))
        self.assertFalse(action_requires_regeneration(kind="term", status="builder", question_id="linux_depth"))
        self.assertFalse(action_requires_regeneration(kind="doc", status="ready", question_id=""))
        self.assertFalse(action_requires_regeneration(kind="confirm", status="later", question_id=""))

    def test_question_block_label_uses_translate_callback(self):
        self.assertEqual(
            question_block_label("resume.skills", translate=lambda key: f"t:{key}"),
            "t:drafts.question_block.resume.skills",
        )
        self.assertEqual(
            question_block_label("unknown.slot", translate=lambda key: f"t:{key}"),
            "t:drafts.question_block.generic",
        )


if __name__ == "__main__":
    unittest.main()
