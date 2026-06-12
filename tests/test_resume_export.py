import json
from io import BytesIO
import unittest

from pypdf import PdfReader

from app.main import app
from app.models import CandidateProfile, Job, JobContact
from app.services.cover_letter_pdf_export import build_cover_letter_pdf_render_model, render_cover_letter_pdf_result
from app.services.resume_export import (
    RESUME_PDF_STYLE_REGISTRY,
    SUPPORTED_RESUME_PDF_STYLES,
    build_resume_export_model,
    build_resume_export_model_from_output,
    build_ats_preflight_report,
    prepare_resume_model_for_ats,
    resume_pdf_template_name,
    validate_resume_theme_layout,
    validate_resume_export_model_contract,
)
from app.services.pdf_quality import (
    analyze_pdf_bytes,
    analyze_pdf_path,
    analyze_pdf_render_bytes,
    summarize_pdf_quality,
)
from app.services.resume_pdf_export import (
    RESUME_PDF_THEME_TEMPLATES,
    build_resume_pdf_render_model,
    render_resume_pdf_result,
)


class ResumeExportTests(unittest.TestCase):
    def test_build_resume_export_model_keeps_key_resume_sections(self):
        profile = CandidateProfile(full_name="Export Test User")
        text = (
            "PersГ¶nliche Daten\n"
            "- E-Mail: export@example.com\n"
            "- Adresse: Example Street 1\n"
            "- Standort: Berlin\n\n"
            "PersГ¶nliches Profil\n"
            "Backend Engineer mit Fokus auf APIs.\n\n"
            "FГ¤higkeiten\n"
            "- Python\n"
            "- FastAPI\n\n"
            "Aktuelle Entwicklung in Deutschland\n"
            "2024 | Sprachkurs | Berlin\n"
            "- B2 Abschluss vorbereitet.\n\n"
            "Relevante Projekte\n"
            "2023 | Export Platform | Private\n"
            "- Built export pipeline.\n\n"
            "Links\n"
            "- https://github.com/export-user\n"
        )

        model = build_resume_export_model(text=text, profile=profile, role_hint="Python Engineer")

        ordered_sections = [str(block.get("section") or "") for block in (model.get("ordered_blocks") or [])]
        self.assertLess(ordered_sections.index("projects"), ordered_sections.index("skills"))
        self.assertIn("current_development", ordered_sections)
        self.assertIn("projects", ordered_sections)

        sidebar_sections = [str(block.get("section") or "") for block in (model.get("sidebar_blocks") or [])]
        self.assertIn("links", sidebar_sections)

        contacts = model.get("ats_contact_items") or []
        self.assertIn("E-Mail: export@example.com", contacts)
        self.assertIn("Adresse: Example Street 1", contacts)
        self.assertIn("Standort: Berlin", contacts)

    def test_build_resume_export_model_from_output_strips_markdown_mailto_contacts(self):
        profile = CandidateProfile(full_name="Export Test User")
        output = {
            "headline": "Python Engineer",
            "personal_data": ["E-Mail: [export@example.com](mailto:export@example.com)", "Telefon: +49 123"],
            "summary": ["Backend Engineer mit Fokus auf APIs."],
            "skills": ["Python"],
        }

        model = build_resume_export_model_from_output(
            output=output,
            profile=profile,
            role_hint="Python Engineer",
        )

        self.assertIn("E-Mail: export@example.com", model.get("ats_contact_items") or [])
        self.assertNotIn("[export@example.com](mailto:export@example.com)", " | ".join(model.get("ats_contact_items") or []))

    def test_build_resume_export_model_recognizes_manual_german_headings(self):
        profile = CandidateProfile(full_name="Manual Edit User")
        text = (
            "Zielposition: Softwareentwickler Java/Python\n\n"
            "Persönliche Daten\n"
            "- E-Mail: manual@example.com\n"
            "- Standort: Bensheim\n\n"
            "Profil\n"
            "Backend-orientierter Softwareentwickler mit Schwerpunkt Java und Python.\n\n"
            "Berufserfahrung\n"
            "2021 - 2024 | Backend Engineer | Example Systems\n"
            "- Entwicklung von REST-Services mit Java und PostgreSQL.\n\n"
            "Kenntnisse\n"
            "- Java\n"
            "- Python\n"
            "- PostgreSQL\n\n"
            "Zertifikate und Kurse\n"
            "- 2022: Udemy - Java von Null zum ersten Job\n"
        )

        model = build_resume_export_model(text=text, profile=profile)

        sections = [str(block.get("section") or "") for block in (model.get("ordered_blocks") or [])]
        self.assertIn("profile", sections)
        self.assertIn("experience", sections)
        self.assertIn("skills", sections)
        self.assertIn("courses", sections)
        self.assertNotIn("custom_2", sections)
        self.assertEqual("Softwareentwickler Java/Python", model.get("role"))
        self.assertTrue(validate_resume_export_model_contract(model)["ok"])

    def test_prepare_resume_model_for_ats_uses_compact_contacts_and_static_languages(self):
        profile = CandidateProfile(full_name="Export Test User")
        profile.resume_builder_payload_json = json.dumps(
            {
                "version": 1,
                "blocks": [
                    {
                        "id": "personal-1",
                        "section": "personal",
                        "title": "Persönliche Daten",
                        "kind": "personal",
                        "items": [
                            {"key": "name", "label": "Name", "value": "Export Test User"},
                            {"key": "address", "label": "Adresse", "value": "Example Street 1"},
                            {"key": "phone", "label": "Telefon", "value": "+49 123"},
                            {"key": "email", "label": "E-Mail", "value": "export@example.com"},
                            {"key": "location", "label": "Standort", "value": "Berlin"},
                        ],
                    },
                    {
                        "id": "languages-1",
                        "section": "languages",
                        "title": "Sprachen",
                        "kind": "languages",
                        "items": [
                            {"id": "l1", "name": "Deutsch", "level": "B1, B2 in Vorbereitung"},
                            {"id": "l2", "name": "Englisch", "level": "technische Lesekenntnisse"},
                            {"id": "l3", "name": "Russisch", "level": "Muttersprache"},
                            {"id": "l4", "name": "Ukrainisch", "level": "Muttersprache"},
                        ],
                    },
                ],
            },
            ensure_ascii=False,
        )
        model = {
            "name": "Export Test User",
            "role": "Java Backend Entwickler",
            "ats_contact_items": [
                "Telefon: +49 123",
                "E-Mail: export@example.com",
                "Adresse: Example Street 1",
                "Standort: Berlin",
            ],
            "ordered_blocks": [
                {
                    "section": "personal",
                    "title": "Persönliche Daten",
                    "kind": "personal",
                    "personal_items": [{"label": "Führerschein", "value": "B"}],
                },
                {
                    "section": "skills",
                    "title": "Fähigkeiten",
                    "kind": "list",
                    "list_items": [
                        "Java",
                        "Spring Boot",
                        "AWS (Grundlagen)",
                        "Maven / Gradle",
                        "Maven / Gradle (Konfiguration und Nutzung)",
                    ],
                },
                {
                    "section": "languages",
                    "title": "Sprachen",
                    "kind": "languages",
                    "language_items": [{"name": "Deutsch", "level": "B1"}],
                },
            ],
        }

        prepared = prepare_resume_model_for_ats(model=model, profile=profile)

        self.assertEqual(
            ["Telefon: +49 123", "E-Mail: export@example.com", "Standort: Berlin"],
            prepared.get("ats_contact_items"),
        )
        sections = [str(block.get("section") or "") for block in (prepared.get("ordered_blocks") or [])]
        self.assertNotIn("personal", sections)
        skills_block = next(block for block in prepared["ordered_blocks"] if block.get("section") == "skills")
        self.assertEqual("paragraph", skills_block.get("kind"))
        self.assertEqual("Java | Spring Boot | AWS | Maven / Gradle", skills_block.get("paragraph_text"))
        languages_block = next(block for block in prepared["ordered_blocks"] if block.get("section") == "languages")
        self.assertEqual(
            [
                {"name": "Deutsch", "level": "B1, B2 in Vorbereitung"},
                {"name": "Englisch", "level": "technische Lesekenntnisse"},
                {"name": "Russisch, Ukrainisch", "level": "Muttersprache"},
            ],
            languages_block.get("language_items"),
        )

    def test_prepare_resume_model_for_ats_builds_ordered_blocks_from_builder_shape(self):
        prepared = prepare_resume_model_for_ats(
            model={
                "name": "Export Test User",
                "role": "Backend Engineer",
                "main_blocks": [
                    {
                        "section": "profile",
                        "title": "Persönliches Profil",
                        "kind": "paragraph",
                        "paragraph_text": "Backend Engineer.",
                    },
                    {
                        "section": "experience",
                        "title": "Meine Erfahrungen",
                        "kind": "timeline",
                        "timeline_items": [{"date": "2021", "title": "Engineer", "subtitle": "ACME"}],
                    },
                    {
                        "section": "education",
                        "title": "Bildung",
                        "kind": "timeline",
                        "timeline_items": [{"date": "2014", "title": "Bachelor", "subtitle": "University"}],
                    },
                    {
                        "section": "current_development",
                        "title": "Aktuelle Entwicklung in Deutschland",
                        "kind": "timeline",
                        "timeline_items": [{"date": "2024", "title": "Deutsch B2", "subtitle": "Bensheim"}],
                    },
                ],
                "sidebar_blocks": [
                    {"section": "skills", "title": "Fähigkeiten", "kind": "list", "list_items": ["Python"]},
                    {
                        "section": "courses",
                        "title": "Kurse",
                        "kind": "list",
                        "course_items": [{"line1": "2022 Udemy", "line2": "Java von Null zum ersten Job"}],
                    },
                    {"section": "hobbies", "title": "Hobbys", "kind": "list", "list_items": ["Reisen"]},
                    {
                        "section": "languages",
                        "title": "Sprachen",
                        "kind": "languages",
                        "language_items": [{"name": "Deutsch", "level": "B2"}],
                    },
                ],
                "ordered_blocks": [],
            },
        )

        sections = [str(block.get("section") or "") for block in prepared.get("ordered_blocks") or []]
        titles = {str(block.get("section") or ""): str(block.get("title") or "") for block in prepared["ordered_blocks"]}
        self.assertEqual(
            ["profile", "skills", "experience", "current_development", "education", "languages", "courses"],
            sections,
        )
        self.assertEqual("Profil", titles["profile"])
        self.assertEqual("Berufserfahrung", titles["experience"])
        self.assertEqual("Aktuelle Entwicklung in Deutschland", titles["current_development"])
        self.assertEqual("Kenntnisse", titles["skills"])
        self.assertEqual("Bildung", titles["education"])
        self.assertEqual("Zertifikate und Kurse", titles["courses"])
        self.assertNotIn("hobbies", sections)

    def test_prepare_resume_model_for_ats_hides_school_when_higher_education_exists(self):
        prepared = prepare_resume_model_for_ats(
            model={
                "name": "Export Test User",
                "role": "Backend Engineer",
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "Backend Engineer.",
                    },
                    {
                        "section": "skills",
                        "title": "Kenntnisse",
                        "kind": "list",
                        "list_items": ["Java"],
                    },
                    {
                        "section": "education",
                        "title": "Bildung",
                        "kind": "timeline",
                        "timeline_items": [
                            {"date": "2014 - 2015", "title": "Magister Softwareentwicklung", "subtitle": "Universität"},
                            {"date": "2000 - 2010", "title": "Mittlere Reife", "subtitle": "Mittelschule"},
                        ],
                    },
                ],
            },
        )

        education = next(block for block in prepared["ordered_blocks"] if block.get("section") == "education")
        self.assertEqual(
            ["Magister Softwareentwicklung"],
            [str(row.get("title") or "") for row in education.get("timeline_items") or []],
        )

    def test_prepare_resume_model_for_ats_keeps_school_when_it_is_only_education(self):
        prepared = prepare_resume_model_for_ats(
            model={
                "name": "Export Test User",
                "role": "Support Specialist",
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "IT Support.",
                    },
                    {
                        "section": "skills",
                        "title": "Kenntnisse",
                        "kind": "list",
                        "list_items": ["Windows"],
                    },
                    {
                        "section": "education",
                        "title": "Bildung",
                        "kind": "timeline",
                        "timeline_items": [
                            {"date": "2000 - 2010", "title": "Mittlere Reife", "subtitle": "Mittelschule"},
                        ],
                    },
                ],
            },
        )

        education = next(block for block in prepared["ordered_blocks"] if block.get("section") == "education")
        self.assertEqual(
            ["Mittlere Reife"],
            [str(row.get("title") or "") for row in education.get("timeline_items") or []],
        )

    def test_resume_pdf_theme_registry_exposes_only_ats_template(self):
        self.assertEqual(("ats",), SUPPORTED_RESUME_PDF_STYLES)
        self.assertTrue(RESUME_PDF_STYLE_REGISTRY["ats"]["production_ready"])
        self.assertEqual({"ats"}, set(RESUME_PDF_STYLE_REGISTRY))
        with self.assertRaises(ValueError):
            resume_pdf_template_name("modern")
        self.assertEqual(
            {
                "ats": "resume_document_ats.html",
            },
            RESUME_PDF_THEME_TEMPLATES,
        )

    def test_build_resume_pdf_render_model_uses_current_text_and_prepares_ats(self):
        profile = CandidateProfile(full_name="Export Test User")
        text = (
            "PersГ¶nliche Daten\n"
            "- Zielposition: Platform Engineer\n"
            "- E-Mail: export@example.com\n"
            "- Adresse: Example Street 1\n"
            "- Standort: Berlin\n"
            "- FГјhrerschein: B\n\n"
            "FГ¤higkeiten\n"
            "- Python (Grundlagen)\n"
            "- Python\n"
            "- FastAPI\n\n"
            "PersГ¶nliches Profil\n"
            "Backend Engineer mit Fokus auf APIs."
        )

        model = build_resume_pdf_render_model(
            text=text,
            title="Export Test User",
            subtitle="Platform Engineer",
            profile=profile,
            style="ats",
        )

        self.assertEqual("Export Test User", model.get("name"))
        self.assertEqual("Platform Engineer", model.get("role"))
        self.assertEqual(["E-Mail: export@example.com", "Standort: Berlin"], model.get("ats_contact_items"))
        self.assertNotIn("Führerschein", " ".join(model.get("ats_contact_items") or []))
        self.assertFalse(
            any(str(block.get("section") or "") == "personal" for block in model.get("ordered_blocks") or [])
        )
        self.assertEqual(
            ["profile", "skills"],
            [str(block.get("section") or "") for block in (model.get("ordered_blocks") or [])[:2]],
        )
        skills_block = next(block for block in model["ordered_blocks"] if block.get("section") == "skills")
        self.assertEqual("Python | FastAPI", skills_block.get("paragraph_text"))

    def test_build_resume_pdf_render_model_rejects_unsupported_style(self):
        with self.assertRaises(ValueError):
            build_resume_pdf_render_model(
                text="Profil\nBackend Engineer",
                title="Export Test User",
                subtitle="Backend Engineer",
                profile=CandidateProfile(full_name="Export Test User"),
                style="modern",
            )

    def test_build_resume_export_model_from_output_keeps_structured_sections(self):
        profile = CandidateProfile(full_name="Export Test User")
        output = {
            "headline": "Platform Engineer",
            "personal_data": ["E-Mail: export@example.com", "Standort: Berlin"],
            "summary": ["Backend Engineer mit Fokus auf APIs."],
            "skills": ["Python", "FastAPI"],
            "experience": [
                {
                    "date": "2021 - 2024",
                    "title": "Backend Engineer",
                    "subtitle": "ACME",
                    "bullets": ["Entwicklung von APIs."],
                }
            ],
            "current_development": [
                {
                    "date": "2024 - heute",
                    "title": "Deutsch-Sprachkurs",
                    "subtitle": "Berlin",
                    "bullets": ["B2-Aufbau."],
                }
            ],
            "projects": [
                {
                    "date": "2024",
                    "title": "Portfolio API",
                    "subtitle": "GitHub",
                    "bullets": ["REST API mit Tests."],
                }
            ],
            "education": [],
            "languages": ["Deutsch B1", "Englisch - technische Lesekenntnisse"],
            "soft_skills": ["Klare Kommunikation"],
            "courses_certificates": [],
            "links": ["https://github.com/export-user"],
        }

        model = build_resume_export_model_from_output(output=output, profile=profile)

        self.assertEqual("Platform Engineer", model.get("role"))
        self.assertEqual(["E-Mail: export@example.com", "Standort: Berlin"], model.get("ats_contact_items"))
        ordered_sections = [str(block.get("section") or "") for block in (model.get("ordered_blocks") or [])]
        self.assertIn("experience", ordered_sections)
        self.assertIn("current_development", ordered_sections)
        self.assertIn("projects", ordered_sections)
        self.assertLess(ordered_sections.index("projects"), ordered_sections.index("skills"))
        languages_block = next(block for block in model["ordered_blocks"] if block.get("section") == "languages")
        self.assertEqual(
            [
                {"name": "Deutsch", "level": "B1"},
                {"name": "Englisch", "level": "technische Lesekenntnisse"},
            ],
            languages_block.get("language_items"),
        )
        contract = validate_resume_export_model_contract(model)
        self.assertTrue(contract.get("ok"), contract)
        self.assertEqual(
            ["profile", "experience", "projects", "current_development", "skills", "languages", "soft_skills", "links"],
            contract.get("sections"),
        )

    def test_validate_resume_export_model_contract_reports_missing_core_schema(self):
        contract = validate_resume_export_model_contract(
            {
                "name": "Export Test User",
                "role": "",
                "ats_contact_items": [],
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "",
                    }
                ],
            }
        )

        self.assertFalse(contract.get("ok"))
        self.assertIn("role is required", contract.get("errors") or [])
        self.assertIn("ats_contact_items must contain at least one visible contact line", contract.get("errors") or [])
        self.assertIn("required section missing: skills", contract.get("errors") or [])
        self.assertIn("at least one timeline section is required", contract.get("errors") or [])
        self.assertIn("paragraph block is empty: profile", contract.get("errors") or [])

    def test_validate_resume_export_model_contract_accepts_personal_remainder_block(self):
        contract = validate_resume_export_model_contract(
            {
                "name": "Export Test User",
                "role": "Platform Engineer",
                "ats_contact_items": ["E-Mail: export@example.com"],
                "ordered_blocks": [
                    {
                        "section": "profile",
                        "title": "Profil",
                        "kind": "paragraph",
                        "paragraph_text": "Backend Engineer mit Fokus auf APIs.",
                    },
                    {
                        "section": "personal",
                        "title": "Persönliche Daten",
                        "kind": "personal",
                        "personal_items": [{"label": "Führerschein", "value": "B"}],
                    },
                    {
                        "section": "experience",
                        "title": "Berufserfahrung",
                        "kind": "timeline",
                        "timeline_items": [{"date": "2024", "title": "Backend Engineer", "bullets": ["APIs gebaut."]}],
                    },
                    {
                        "section": "skills",
                        "title": "Kenntnisse",
                        "kind": "paragraph",
                        "paragraph_text": "Python | FastAPI",
                    },
                ],
            }
        )

        self.assertTrue(contract.get("ok"), contract)

    def test_validate_resume_theme_layout_reports_overflow_and_empty_blocks(self):
        long_bullet = " ".join(["Very long backend migration bullet with service boundaries and PDF validation"] * 14)
        model = {
            "name": "Export Test User",
            "role": "Platform Engineer",
            "ats_contact_items": ["E-Mail: export@example.com"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Profil",
                    "kind": "paragraph",
                    "paragraph_text": " ".join(["Dense profile paragraph"] * 90),
                },
                {
                    "section": "experience",
                    "title": "Berufserfahrung",
                    "kind": "timeline",
                    "timeline_items": [
                        {"date": f"202{i}", "title": f"Role {i}", "bullets": [long_bullet]}
                        for i in range(12)
                    ],
                },
                {
                    "section": "skills",
                    "title": "Kenntnisse",
                    "kind": "paragraph",
                    "paragraph_text": "Python | FastAPI",
                },
                {
                    "section": "links",
                    "title": "Links",
                    "kind": "list",
                    "list_items": [],
                },
            ],
        }

        layout = validate_resume_theme_layout(model, max_pages=1)

        self.assertFalse(layout.get("ok"))
        self.assertIn("estimated_page_overflow", layout.get("risks") or [])
        self.assertIn("empty_blocks", layout.get("risks") or [])
        self.assertIn("orphan_headings", layout.get("risks") or [])
        self.assertIn("long_bullets", layout.get("risks") or [])
        self.assertIn("long_paragraphs", layout.get("risks") or [])
        self.assertGreater(int(layout.get("estimated_pages") or 0), 1)

        preflight = build_ats_preflight_report(model)
        self.assertTrue(preflight.get("ats_overflow"))
        self.assertGreater(int(preflight.get("ats_long_bullet_count") or 0), 0)
        self.assertGreater(int(preflight.get("ats_long_paragraph_count") or 0), 0)

    def test_render_resume_pdf_result_reports_renderer(self):
        model = {
            "name": "Export Test User",
            "role": "Platform Engineer",
            "ats_contact_items": ["E-Mail: export@example.com"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Pers\u00f6nliches Profil",
                    "kind": "paragraph",
                    "paragraph_text": "Backend Engineer mit Fokus auf APIs.",
                }
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        self.assertEqual("weasyprint", result.get("renderer"))
        self.assertGreater(len(result.get("content") or b""), 1000)

        quality = analyze_pdf_bytes(result.get("content"))
        self.assertTrue(quality.get("ok"))
        self.assertGreaterEqual(int(quality.get("pages") or 0), 1)
        self.assertGreater(int(quality.get("extract_chars") or 0), 80)

        render_quality = analyze_pdf_render_bytes(result.get("content"))
        self.assertTrue(render_quality.get("ok"))
        self.assertGreater(int(render_quality.get("first_page_width") or 0), 0)
        self.assertGreater(int(render_quality.get("first_page_height") or 0), 0)
        self.assertGreater(float(render_quality.get("first_page_nonwhite_ratio") or 0), 0.001)

    def test_render_cover_letter_pdf_result_uses_source_text_order(self):
        profile = CandidateProfile(full_name="Export Test User", email="export@example.com", phone="+49 123", city="Berlin")
        profile.resume_builder_payload_json = json.dumps(
            {
                "version": 1,
                "blocks": [
                    {
                        "section": "personal",
                        "kind": "personal",
                        "items": [{"key": "address", "label": "Adresse", "value": "Example Street 1"}],
                    }
                ],
            },
            ensure_ascii=False,
        )
        job = Job(title="Python Engineer", company_name="Example GmbH", company_city="Munich")
        contact = JobContact(name="Maria Schmidt", email="maria.schmidt@example.com")
        text = (
            "Sehr geehrte Damen und Herren,\n\n"
            "Unique opening paragraph for the cover letter export.\n\n"
            "Unique body paragraph with Python and PostgreSQL.\n\n"
            "Mit freundlichen Grüßen\n"
            "Export Test User"
        )

        model = build_cover_letter_pdf_render_model(text=text, profile=profile, job=job, job_contact=contact)
        self.assertEqual(
            ["Export Test User", "Example Street 1", "Berlin", "export@example.com", "+49 123"],
            model.get("sender_lines"),
        )
        self.assertEqual("Export Test User - Example Street 1 - Berlin", model.get("sender_return_line"))
        self.assertEqual(["Example GmbH", "z. Hd. Maria Schmidt", "Munich"], model.get("recipient_lines"))
        self.assertEqual("Maria Schmidt", model.get("contact_name"))
        self.assertRegex(str(model.get("place_date") or ""), r"Berlin, \d{2}\.\d{2}\.\d{4}")
        with app.app_context():
            result = render_cover_letter_pdf_result(model=model, title="Export Test User")

        self.assertEqual("weasyprint", result.get("renderer"))
        quality = analyze_pdf_bytes(result.get("content"))
        self.assertTrue(quality.get("ok"))
        self.assertGreater(int(quality.get("extract_chars") or 0), 120)
        render_quality = analyze_pdf_render_bytes(result.get("content"))
        self.assertTrue(render_quality.get("ok"))

        reader = PdfReader(BytesIO(result.get("content") or b""))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        expected_order = [
            "Guten Tag Maria Schmidt",
            "Unique opening paragraph",
            "Unique body paragraph",
            "Mit freundlichen",
        ]
        cursor = -1
        for label in expected_order:
            cursor = extracted.index(label, cursor + 1)
        self.assertIn("Bewerbung als Python Engineer bei Example GmbH", extracted)
        self.assertIn("Example GmbH", extracted)
        self.assertIn("z. Hd. Maria Schmidt", extracted)
        self.assertNotIn("Sehr geehrte Damen und Herren", extracted)
        self.assertIn("Munich", extracted)
        self.assertIn("Export Test User", extracted)

    def test_render_resume_pdf_result_handles_two_page_ats_resume(self):
        experience_items = []
        for index in range(1, 9):
            start_year = 2014 + index
            end_year = start_year + 1
            experience_items.append(
                {
                    "date": f"{start_year} - {end_year}",
                    "title": f"Backend Engineer {index}",
                    "subtitle": f"Example Company {index}, Berlin",
                    "bullets": [
                        "Entwicklung wartbarer REST APIs mit Python, PostgreSQL, Tests und dokumentierten Schnittstellen.",
                        "Verbesserung bestehender Bewerbungs- und Datenprozesse durch klare Services und Review-Schritte.",
                        "Zusammenarbeit mit Fachbereichen, um Anforderungen in nachvollziehbare technische Aufgaben zu übersetzen.",
                    ],
                }
            )
        model = {
            "name": "Export Test User",
            "role": "Senior Python Backend Engineer",
            "ats_contact_items": [
                "Telefon: +49 123 456789",
                "E-Mail: export@example.com",
                "Standort: Berlin",
            ],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Pers\u00f6nliches Profil",
                    "kind": "paragraph",
                    "paragraph_text": (
                        "Backend Engineer mit Fokus auf stabile APIs, PostgreSQL, Tests und klare Dokumentation. "
                        "Arbeitet strukturiert und kann fachliche Anforderungen in wartbare Services \u00fcbersetzen."
                    ),
                },
                {
                    "section": "experience",
                    "title": "Berufserfahrung",
                    "kind": "timeline",
                    "timeline_items": experience_items,
                },
                {
                    "section": "skills",
                    "title": "F\u00e4higkeiten",
                    "kind": "paragraph",
                    "paragraph_text": (
                        "Python | FastAPI | PostgreSQL | SQLAlchemy | Pytest | Docker | Git | REST APIs | "
                        "CI | Dokumentation | Datenmodellierung"
                    ),
                },
                {
                    "section": "languages",
                    "title": "Sprachen",
                    "kind": "languages",
                    "language_items": [
                        {"name": "Deutsch", "level": "B1, B2 in Vorbereitung"},
                        {"name": "Englisch", "level": "technische Lesekenntnisse"},
                        {"name": "Ukrainisch", "level": "Muttersprache"},
                    ],
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        quality = analyze_pdf_bytes(result.get("content"))
        self.assertTrue(quality.get("ok"))
        self.assertGreaterEqual(int(quality.get("pages") or 0), 2)
        self.assertEqual(int(quality.get("pages") or 0), int(quality.get("non_empty_pages") or 0))
        self.assertGreater(int(quality.get("extract_chars") or 0), 2500)

        render_quality = analyze_pdf_render_bytes(result.get("content"), max_pages=int(quality.get("pages") or 1))
        self.assertTrue(render_quality.get("ok"))
        self.assertEqual(int(quality.get("pages") or 0), int(render_quality.get("pages_rendered") or 0))
        self.assertTrue(
            all(float(value or 0) > 0.001 for value in (render_quality.get("page_nonwhite_ratios") or []))
        )

    def test_render_resume_pdf_result_preserves_german_glyphs(self):
        from pypdf import PdfReader

        model = {
            "name": "Export Test User",
            "role": "Backend Entwickler",
            "ats_contact_items": ["E-Mail: export@example.com", "Standort: München"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Pers\u00f6nliches Profil",
                    "kind": "paragraph",
                    "paragraph_text": "F\u00e4higkeiten f\u00fcr zuverl\u00e4ssige APIs und \u00fcbersichtliche Dokumentation.",
                },
                {
                    "section": "skills",
                    "title": "F\u00e4higkeiten",
                    "kind": "paragraph",
                    "paragraph_text": "Python | PostgreSQL | Qualit\u00e4tssicherung",
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        reader = PdfReader(BytesIO(result.get("content") or b""))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("Profil", text)
        self.assertIn("F\u00e4higkeiten", text)
        self.assertIn("Kenntnisse", text)
        self.assertIn("M\u00fcnchen", text)
        self.assertNotIn("Pers?nliches", text)

    def test_render_resume_pdf_result_groups_languages_with_same_level(self):
        from pypdf import PdfReader

        model = {
            "name": "Export Test User",
            "role": "Backend Entwickler",
            "ats_contact_items": ["E-Mail: export@example.com"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Profil",
                    "kind": "paragraph",
                    "paragraph_text": "Backend Engineer mit Fokus auf APIs.",
                },
                {
                    "section": "skills",
                    "title": "Kenntnisse",
                    "kind": "paragraph",
                    "paragraph_text": "Python | PostgreSQL",
                },
                {
                    "section": "languages",
                    "title": "Sprachen",
                    "kind": "languages",
                    "language_items": [
                        {"name": "Russisch", "level": "Muttersprache"},
                        {"name": "Ukrainisch", "level": "Muttersprache"},
                        {"name": "Deutsch", "level": "B2"},
                    ],
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        reader = PdfReader(BytesIO(result.get("content") or b""))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("Russisch, Ukrainisch (Muttersprache)", text)
        self.assertIn("Deutsch (B2)", text)

    def test_render_resume_pdf_result_compacts_soft_skills_line(self):
        from pypdf import PdfReader

        model = {
            "name": "Export Test User",
            "role": "Backend Entwickler",
            "ats_contact_items": ["E-Mail: export@example.com"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Profil",
                    "kind": "paragraph",
                    "paragraph_text": "Backend Engineer mit Fokus auf APIs.",
                },
                {
                    "section": "skills",
                    "title": "Kenntnisse",
                    "kind": "paragraph",
                    "paragraph_text": "Python | PostgreSQL",
                },
                {
                    "section": "soft_skills",
                    "title": "Soft Skills",
                    "kind": "list",
                    "list_items": ["Strukturierte Fehleranalyse", "Teamarbeit", "Lernbereitschaft"],
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        reader = PdfReader(BytesIO(result.get("content") or b""))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("Soft Skills", text)
        self.assertIn("Strukturierte Fehleranalyse | Teamarbeit | Lernbereitschaft", text)
        self.assertNotIn("- Strukturierte Fehleranalyse", text)

    def test_render_resume_pdf_result_creates_pdf_links(self):
        from pypdf import PdfReader

        github_url = "https://github.com/export-user"
        cert_url = "https://cert.example.org/verify/abc123"
        model = {
            "name": "Export Test User",
            "role": "Backend Entwickler",
            "ats_contact_items": ["Telefon: +49 123", "E-Mail: export@example.com"],
            "ordered_blocks": [
                {
                    "section": "profile",
                    "title": "Profil",
                    "kind": "paragraph",
                    "paragraph_text": "Backend Engineer mit Fokus auf APIs.",
                },
                {
                    "section": "skills",
                    "title": "Kenntnisse",
                    "kind": "paragraph",
                    "paragraph_text": "Python | PostgreSQL",
                },
                {
                    "section": "projects",
                    "title": "Projekte",
                    "kind": "timeline",
                    "timeline_items": [
                        {
                            "date": "2024",
                            "title": "Portfolio-Projekt",
                            "subtitle": "GitHub",
                            "bullets": [f"Projektlink: [GitHub]({github_url})"],
                        }
                    ],
                },
                {
                    "section": "courses",
                    "title": "Zertifikate und Kurse",
                    "kind": "list",
                    "course_items": [
                        {"line1": "Deutsch B2 Zertifikat", "line2": f"[Nachweis online]({cert_url})"}
                    ],
                },
                {
                    "section": "links",
                    "title": "Links",
                    "kind": "list",
                    "list_items": [f"GitHub: {github_url}"],
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        reader = PdfReader(BytesIO(result.get("content") or b""))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        uris = []
        for page in reader.pages:
            for annot_ref in page.get("/Annots") or []:
                annot = annot_ref.get_object()
                action = annot.get("/A") or {}
                uri = str(action.get("/URI") or "")
                if uri:
                    uris.append(uri)

        self.assertIn("Portfolio-Projekt: GitHub", text)
        self.assertNotIn("Projektlink: GitHub", text)
        self.assertIn("Deutsch B2 Zertifikat: Nachweis online", text)
        self.assertIn(f"GitHub: {github_url}", text)
        self.assertIn("mailto:export@example.com", uris)
        self.assertIn("tel:+49123", uris)
        self.assertIn(github_url, uris)
        self.assertIn(cert_url, uris)

    def test_render_resume_pdf_result_handles_long_unbroken_links(self):
        long_link = "https://github.com/export-user/" + "portfolio-application-pipeline-" * 6
        model = {
            "name": "Export Test User",
            "role": "Backend Entwickler",
            "ats_contact_items": ["E-Mail: export@example.com", f"Website: {long_link}"],
            "ordered_blocks": [
                {
                    "section": "links",
                    "title": "Links",
                    "kind": "list",
                    "list_items": [long_link],
                },
                {
                    "section": "skills",
                    "title": "F\u00e4higkeiten",
                    "kind": "paragraph",
                    "paragraph_text": "Python | FastAPI | PostgreSQL | " + "VeryLongSkillToken" * 8,
                },
            ],
        }

        with app.app_context():
            result = render_resume_pdf_result(model=model, title="Export Test User", style="ats")

        quality = analyze_pdf_bytes(result.get("content"))
        self.assertTrue(quality.get("ok"))
        self.assertGreater(int(quality.get("extract_chars") or 0), 250)

        render_quality = analyze_pdf_render_bytes(result.get("content"))
        self.assertTrue(render_quality.get("ok"))
        self.assertGreater(float(render_quality.get("first_page_nonwhite_ratio") or 0), 0.001)

    def test_analyze_pdf_path_reports_missing_file(self):
        quality = analyze_pdf_path("missing-export-quality.pdf")

        self.assertFalse(quality.get("ok"))
        self.assertEqual(0, int(quality.get("size_bytes") or 0))
        self.assertTrue(str(quality.get("parse_error") or ""))

    def test_summarize_pdf_quality_reports_ready_and_issues(self):
        ready = summarize_pdf_quality(
            quality={"ok": True, "pages": 2, "non_empty_pages": 2, "extract_chars": 1200},
            render_quality={"ok": True, "renderer_available": True, "pages_rendered": 2},
        )
        self.assertTrue(ready.get("ready"))
        self.assertEqual([], ready.get("issues"))

        broken = summarize_pdf_quality(
            quality={"ok": True, "pages": 2, "non_empty_pages": 1, "extract_chars": 0},
            render_quality={"ok": False, "renderer_available": True, "pages_rendered": 1},
        )
        self.assertFalse(broken.get("ready"))
        self.assertIn("pdf_has_empty_pages", broken.get("issues") or [])
        self.assertIn("pdf_has_no_extractable_text", broken.get("issues") or [])
        self.assertIn("pdf_render_failed", broken.get("issues") or [])
        self.assertIn("pdf_rendered_page_count_mismatch", broken.get("issues") or [])

if __name__ == "__main__":
    unittest.main()
