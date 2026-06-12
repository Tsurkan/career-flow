from app.services.llm_review_prompt import build_llm_review_prompt


def test_llm_prompt_keeps_profile_evidence_and_resume_builder_baseline_separate():
    prompt = build_llm_review_prompt(
        vacancy_payload={"title": "Backend Entwickler", "company": "ACME"},
        baseline_resume_text="Resume Builder baseline: Python, PostgreSQL",
        profile_evidence={
            "skills": [{"skill_name": "Kubernetes", "level": "basic"}],
            "projects": [{"title": "API Proof", "proof": "https://example.org/api"}],
        },
        document_inventory={
            "certificate": [{"original_name": "B1-Zertifikat.pdf"}],
        },
    )

    assert "[FACTUAL BASELINE RESUME FROM RESUME BUILDER]" in prompt
    assert "Resume Builder baseline: Python, PostgreSQL" in prompt
    assert "[STRUCTURED PROFILE EVIDENCE]" in prompt
    assert "Kubernetes" in prompt
    assert "API Proof" in prompt
    assert "[AVAILABLE DOCUMENT INVENTORY]" in prompt
    assert "B1-Zertifikat.pdf" in prompt
    assert "summary_text" not in prompt
    assert "languages_text" not in prompt
    assert "target_roles_text" not in prompt
    assert "skills_text" not in prompt
