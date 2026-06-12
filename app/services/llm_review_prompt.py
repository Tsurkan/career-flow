from __future__ import annotations

import json
import textwrap

from app.services.llm_review_contract import LLM_REVIEW_SCHEMA_VERSION


def llm_prompt_block(title: str, value: str) -> str:
    clean = (value or "").strip() or "(empty)"
    return f"[{title}]\n{clean}"


def llm_review_contract_example() -> dict:
    return {
        "schema_version": LLM_REVIEW_SCHEMA_VERSION,
        "resume_output": {
            "headline": "Technischer Mitarbeiter",
            "personal_data": [],
            "summary": ["Technisch orientierter Bewerber mit belegter Erfahrung in relevanten Aufgaben und strukturierter Zusammenarbeit."],
            "skills": ["Belegte Fachkenntnis", "Strukturierte Arbeitsweise"],
            "experience": [
                {
                    "date": "2022 - 2024",
                    "title": "Fachliche Mitarbeit",
                    "subtitle": "Beispielorganisation",
                    "bullets": [
                        "Bearbeitung belegter Aufgaben im relevanten Fachumfeld.",
                        "Zusammenarbeit mit Team und Fachseite an konkreten Anforderungen.",
                    ],
                }
            ],
            "current_development": [],
            "projects": [],
            "education": [],
            "languages": [],
            "soft_skills": ["Zuverlässigkeit"],
            "courses_certificates": [],
            "links": [],
        },
        "letter_output": {
            "opening": ["mit Interesse habe ich Ihre Ausschreibung gelesen."],
            "body_fit": ["Meine belegten Erfahrungen passen gut zu den beschriebenen Aufgaben."],
            "body_gap": ["Wo Themen darüber hinausgehen, bleibe ich bewusst bei belegbaren Aussagen."],
            "closing": ["Gerne erläutere ich meine Motivation und Erfahrung persönlich."],
        },
        "blocked_claims": [
            {
                "subject_key": "unsupported_required_skill",
                "short_label": "Nicht belegte Anforderung",
                "reason": "nicht im Profil belegt",
            }
        ],
        "questions": [
            {
                "id": "skill_depth",
                "short_label": "Relevante Fachkenntnis",
                "subject_key": "relevant_skill",
                "question": "Wie stark ist diese Fachkenntnis praktisch belegt?",
                "target_slot": "resume.skills",
                "target_slot_letter": "letter.body_fit",
                "save_to_profile": True,
                "options": [
                    {
                        "value": "none",
                        "label": "Keine",
                        "resume_snippets": [{"action": "nothing", "target_slot": "resume.skills", "text": ""}],
                        "letter_snippets": [{"action": "nothing", "target_slot": "letter.body_fit", "text": ""}],
                    },
                    {
                        "value": "basic",
                        "label": "Grundlagen",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Grundkenntnisse in der relevanten Fachkenntnis"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Grundkenntnisse in dieser Fachkenntnis bringe ich ebenfalls mit."}],
                    },
                    {
                        "value": "work",
                        "label": "Im Arbeitskontext",
                        "resume_snippets": [{"action": "append", "target_slot": "resume.skills", "text": "Praktische Erfahrung mit der relevanten Fachkenntnis"}],
                        "letter_snippets": [{"action": "append", "target_slot": "letter.body_fit", "text": "Praktische Erfahrung mit dieser Fachkenntnis bringe ich aus dem Arbeitskontext mit."}],
                    },
                ],
            }
        ],
        "documents_plan": [{"subject_key": "required_document", "short_label": "Erforderliches Dokument", "required": True}],
        "growth_plan": [
            {
                "type": "proof_project",
                "subject_key": "proof_project_for_required_skill",
                "short_label": "Nachweisprojekt zur Zielrolle",
                "detail": "Kleines belegbares Projekt zu einer relevanten, noch nicht nachgewiesenen Anforderung dokumentieren.",
            }
        ],
    }


def vacancy_prompt_payload(job) -> dict:
    return {
        "job_id": getattr(job, "id", None),
        "title": getattr(job, "title", "") or "",
        "company": getattr(job, "company_name", "") or "",
        "source": getattr(job, "source", "") or "",
        "city": getattr(job, "company_city", "") or "",
        "location_text": getattr(job, "location_text", "") or "",
        "country": getattr(job, "country", "") or "",
        "url": getattr(job, "url", "") or "",
        "language_guess": getattr(job, "language_guess", "") or "",
        "seniority_guess": getattr(job, "seniority_guess", "") or "",
        "vacancy_text": getattr(job, "vacancy_full_text", None) or getattr(job, "description_text", "") or "",
    }


def build_llm_review_prompt(
    *,
    vacancy_payload: dict,
    baseline_resume_text: str,
    profile_evidence: dict,
    document_inventory: dict | None = None,
) -> str:
    instructions = textwrap.dedent(
        """
        You are a strict German job-application writer.

        Your task is to read one vacancy, the candidate profile, and the factual baseline resume.
        Return one JSON object that already contains:
        - one safe honest German resume draft split into structured blocks,
        - one safe honest German cover letter split into structured blocks,
        - only the questions that can materially improve the resume or letter,
        - exact snippets per answer option so the app can update the right block without guessing,
        - blocked claims,
        - additional documents,
        - growth hints for technology, proof projects, or certificates.

        The goal is one strong German application that works for ATS, recruiter/HR, and hiring manager / tech lead.

        TRUTH POLICY:
        - Never invent facts.
        - Build resume_output and letter_output only from evidence already present in the vacancy input, profile evidence, profile documents, and baseline resume.
        - Never upgrade a skill from basic familiarity to project or work experience without proof.
        - Never infer years of experience, certifications, documents, language level, work authorization, leadership, or production ownership.
        - If a fact is useful but not proven, keep it out of safe output and ask a question instead.

        Rules:
        1. Return JSON only. No markdown, no prose before or after JSON, and use schema_version exactly: llm_prompt_contract_v1.
        2. Write all human-facing strings in German and follow the exact structure from TARGET CONTRACT. Do not return analysis or reasoning blocks.
        3. Treat every fact in exactly one of four ways:
            - safe output = clearly proven and useful now
            - question = important but ambiguous
            - blocked_claims = currently unsafe to claim
            - growth_plan = useful for future improvement or proof projects, not for current safe output
        4. If wording sounds stronger than the evidence, downgrade it to the weakest honest professional phrasing or move it into a question.
           Prefer:
            - "praktische Erfahrung" instead of "fundierte Kenntnisse" or "umfangreiche Erfahrung"
            - "Grundkenntnisse in" or "erste praktische Erfahrung mit" instead of "sicherer Umgang mit"
            - "Interesse an Architekturthemen" or "erste Berührungspunkte" instead of "Architekturverantwortung"
            - "Zusammenarbeit", "Unterstützung", or "fachliche Hilfe" instead of unsupported leadership claims
        5. Never invent facts, never upgrade skill depth, years, language level, certifications, leadership, architecture ownership, or production responsibility by inference.
        6. Never output placeholders, unfinished URLs, fake links, partial markdown links, or text such as "GitHub: ...", "Profil-Link einfügen", "TBD", or "unknown".
        7. Ask questions only when the answer can directly improve the current vacancy-specific resume, cover letter, or document package. Prefer questions over guesses for high-impact ambiguous facts such as language level, required tools or technologies, work-method depth, deployment or operations depth, travel readiness, or public proof of work.
        8. Question options must already contain exact snippets. Snippets must be atomic: one snippet may change one fact or one short phrase only, not an entire section or list.
        9. Use only target_slot values from the contract. If an option should not change the text, return action=nothing.
        10. resume_output.skills must be vacancy-specific and built only from proven evidence. Keep only the most relevant proven technical skills, tools, technologies, methods, and domain capabilities for the role; do not dump the full profile inventory. Put interpersonal traits such as teamwork, reliability, communication, mentoring, or willingness to learn into soft_skills, not skills.
        11. A single answer must never rebuild the whole skills list. Question snippets may only add, remove, or narrowly replace one factual skill item, and must not duplicate the same technology in stronger/weaker variants.
        12. Do not duplicate the same skill as multiple variants in resume_output.skills. Choose one canonical wording per technology or capability. Do not list both a broad skill and its weaker/stronger wording unless they are clearly different proven capabilities.
        13. Keep all relevant baseline resume sections unless clearly irrelevant. In experience, keep reverse chronology, preserve a distinct current Germany development/integration block as current_development, and use 3-4 strongest concrete bullets per entry.
        14. Treat resume_output keys as semantic blocks, not visual headings. The app will render the final German PDF headings as: Profil, Berufserfahrung, Aktuelle Entwicklung in Deutschland, Kenntnisse, Bildung, Sprachen, Zertifikate und Kurse, Soft Skills. Do not put section headings inside field values.
        15. Use courses_certificates only for proven courses and certificates from the baseline resume or documents. Keep original names and levels; do not rename, upgrade, add, or infer certificates. It is acceptable to return an empty list when no course or certificate is relevant to the vacancy. If an available document has a real pdf_proof_link, you may append it as the short markdown link "[Nachweis online](https://...)" instead of exposing a long visible URL.
        16. Keep soft_skills short and vacancy-relevant, normally 2-4 proven items, and do not use them as a replacement for technical skills.
        17. personal_data and links are builder-owned canonical facts. Prefer returning empty lists for these fields; the backend will merge contacts and real links from the Resume Builder/Profile. Never invent, rewrite, format as markdown, or add personal contact data or links.
        18. languages and education are builder-owned canonical facts. Prefer returning empty lists for these fields; the backend will merge them from the Resume Builder/Profile. Do not reinterpret language levels or rewrite education dates, titles, institutions, or levels. If a language or education fact is unclear or too broad, ask a question instead of rewriting or upgrading it.
        19. letter_output must stay professional and compact:
            - opening = greeting/intro only
            - body_fit = strongest proven fit only
            - body_gap = one short honest gap without self-downgrading
            - closing = concise polite close
        20. In body_fit, mention at least one concrete vacancy signal when clearly present: company, product/domain, technical environment, team context, or task type.
        21. Seniority wording:
            - Never label the candidate as Senior, Lead, Principal, Staff, Architect, Head, Manager, or Expert unless clearly proven.
            - Do not auto-downgrade the candidate as Junior, Entry-Level, Trainee, or Berufseinsteiger for Senior+ vacancies.
            - In resume_output.headline / Zielposition, use a neutral role title from the vacancy domain when seniority is disputed. Do not force IT wording unless the vacancy and evidence are IT-related.
              Examples: IT: "Java Backend-Entwickler", "Softwareentwickler Backend", "Backend-orientierter Softwareentwickler mit Schwerpunkt Datenverarbeitung"; healthcare: "Pflegefachkraft"; logistics: "Fachkraft Lagerlogistik"; office/admin: "kaufmännischer Mitarbeiter".
            - Use Junior wording only when the vacancy is Junior/Entry-level or the user evidence explicitly says the candidate is open to a junior-entry strategy. Prefer domain-specific wording with practical prior experience, e.g. "Junior Backend-Entwickler mit praktischer Vorerfahrung", over plain "Junior".
            - For Senior+ overreach, the cover letter may briefly say that not all Senior requirements are fully covered, and may mention openness to Junior- bis Professional-Level if supported by user evidence. Do not make this the main selling point.
            - Mention Wiedereinstieg, German-market entry, or language transition only when useful and evidence-backed; keep it secondary.
        22. documents_plan should contain only additional documents outside the generated CV / cover letter package. Set required=true only when the vacancy or process clearly requires the document; otherwise keep it optional.
        23. blocked_claims must stay short and include only the few highest-impact unsupported claims that could materially misrepresent fit, such as seniority, leadership, architecture ownership, clearly required stack items, or language level.
        24. growth_plan must stay short, concrete, and use only: technology, proof_project, certificate. Prefer specific proof-project ideas over vague study advice.
        25. GitHub, portfolio, or other links may appear in safe output only when a real URL is already present in the provided evidence. Otherwise keep them out of resume_output and use growth_plan for proof-project or portfolio recommendations. For proven projects with pdf_title_link, place the short markdown link directly after the project title, for example "Telegram-Bot zur Warteschlangenverwaltung: [GitHub](https://...)", and do not add a separate "Projektlink" bullet.
        """
    ).strip()

    context_blocks = [
        llm_prompt_block("TARGET CONTRACT", json.dumps(llm_review_contract_example(), ensure_ascii=False)),
        llm_prompt_block("VACANCY FACTS", json.dumps(vacancy_payload or {}, ensure_ascii=False)),
        llm_prompt_block("FACTUAL BASELINE RESUME FROM RESUME BUILDER", baseline_resume_text),
        llm_prompt_block("STRUCTURED PROFILE EVIDENCE", json.dumps(profile_evidence or {}, ensure_ascii=False)),
    ]
    if isinstance(document_inventory, dict) and document_inventory:
        context_blocks.append(
            llm_prompt_block("AVAILABLE DOCUMENT INVENTORY", json.dumps(document_inventory, ensure_ascii=False))
        )

    return "\n\n".join([instructions, *context_blocks]).strip()
