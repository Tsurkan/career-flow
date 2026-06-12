import unittest

from app.models import FilterProfile
from app.services.filter_profiles import (
    get_or_create_default_profile,
    load_active_filter_terms,
    parse_weighted_terms_text,
    save_active_filter_terms,
    validate_terms_text,
    weighted_terms_to_text,
)
from app.services.ingest_runtime_context import reset_current_ingest_user_id, set_current_ingest_user_id
from tests.db_testkit import build_test_sessionmaker, create_test_user_profile


class FilterProfilesWeightedTermsTest(unittest.TestCase):
    def test_parse_grouped_weighted_terms_text(self):
        items = parse_weighted_terms_text(
            "python, java; spring, spring boot: 10\nmanager: -7",
            default_weight=5.0,
        )
        self.assertEqual(
            items,
            [
                {"term": "python", "weight": 10.0},
                {"term": "java", "weight": 10.0},
                {"term": "spring", "weight": 10.0},
                {"term": "spring boot", "weight": 10.0},
                {"term": "manager", "weight": -7.0},
            ],
        )

    def test_weighted_terms_to_text_groups_equal_weights(self):
        text = weighted_terms_to_text(
            [
                {"term": "python", "weight": 10},
                {"term": "java", "weight": 10},
                {"term": "docker", "weight": 5},
            ]
        )
        self.assertEqual(text, "python, java: 10\ndocker: 5")

    def test_parse_weighted_terms_text_rejects_pipe_separator(self):
        with self.assertRaises(ValueError):
            parse_weighted_terms_text("python|java:10", default_weight=5.0)

    def test_validate_terms_text_rejects_scoring_syntax_in_filters(self):
        with self.assertRaises(ValueError):
            validate_terms_text("sap|abap")
        with self.assertRaises(ValueError):
            validate_terms_text("sap: 10")


class FilterProfilesPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.engine, self.Session = build_test_sessionmaker()

    def tearDown(self):
        self.engine.dispose()

    def test_user_profile_uses_required_user_id_not_default_name(self):
        db = self.Session()
        try:
            user, _profile = create_test_user_profile(db)

            row = get_or_create_default_profile(db)
            terms = load_active_filter_terms(db)

            self.assertEqual(int(user.id), int(row.user_id))
            self.assertEqual(f"user:{int(user.id)}", row.name)
            self.assertNotEqual("default", row.name)
            self.assertEqual(
                0,
                db.query(FilterProfile).filter(FilterProfile.name == "default").count(),
            )
            self.assertIn("exclude_terms", terms)
        finally:
            db.close()

    def test_filter_profiles_are_owned_by_user_id_not_profile_name(self):
        db = self.Session()
        try:
            first_user, _first_profile = create_test_user_profile(db, full_name="First User")
            second_user, _second_profile = create_test_user_profile(db, full_name="Second User")

            token = set_current_ingest_user_id(int(first_user.id))
            try:
                save_active_filter_terms(db, exclude_terms=["first-only"])
                first_row = get_or_create_default_profile(db)
            finally:
                reset_current_ingest_user_id(token)

            token = set_current_ingest_user_id(int(second_user.id))
            try:
                save_active_filter_terms(db, exclude_terms=["second-only"])
                second_row = get_or_create_default_profile(db)
                second_terms = load_active_filter_terms(db)
            finally:
                reset_current_ingest_user_id(token)

            self.assertNotEqual(first_row.id, second_row.id)
            self.assertEqual(int(first_user.id), int(first_row.user_id))
            self.assertEqual(int(second_user.id), int(second_row.user_id))
            self.assertEqual(("second-only",), second_terms["exclude_terms"])

            token = set_current_ingest_user_id(int(first_user.id))
            try:
                first_terms = load_active_filter_terms(db)
            finally:
                reset_current_ingest_user_id(token)

            self.assertEqual(("first-only",), first_terms["exclude_terms"])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
