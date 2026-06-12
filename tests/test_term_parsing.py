import unittest

from app.services.term_parsing import (
    compose_or_terms,
    join_or_terms,
    split_csv_terms,
    split_or_terms,
)


class TermParsingTest(unittest.TestCase):
    def test_split_or_terms_basic(self):
        terms = split_or_terms("python OR backend, api|sql;\ngo")
        self.assertEqual(terms, ["python", "backend", "api", "sql", "go"])

    def test_split_or_terms_default_is_case_sensitive(self):
        terms = split_or_terms("Python,python")
        self.assertEqual(terms, ["Python", "python"])

    def test_split_or_terms_lowercase_and_min_len(self):
        terms = split_or_terms(" A,Go,go, OR PYTHON ", lowercase=True, min_len=2)
        self.assertEqual(terms, ["go", "python"])

    def test_split_csv_terms_dedupe_case_insensitive_by_default(self):
        terms = split_csv_terms("Berlin,berlin, Munich")
        self.assertEqual(terms, ["Berlin", "Munich"])

    def test_compose_and_join_or_terms(self):
        self.assertEqual(compose_or_terms(["python,go", "go OR rust"]), "python OR go OR rust")
        self.assertEqual(join_or_terms(["a", "b"]), "a OR b")
        self.assertEqual(join_or_terms([]), "")


if __name__ == "__main__":
    unittest.main()
