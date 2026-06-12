import unittest

from app.services.job_detail_view import split_city_tokens


class JobCityTokensTest(unittest.TestCase):
    def test_split_city_tokens_drops_truncated_tail(self):
        out = split_city_tokens("Karlsruhe, Berlin, Hamburg, München...")
        self.assertEqual(out, ["Karlsruhe", "Berlin", "Hamburg"])

    def test_split_city_tokens_dedupes_case_insensitive(self):
        out = split_city_tokens("Berlin, berlin, BERLIN, Frankfurt")
        self.assertEqual(out, ["Berlin", "Frankfurt"])


if __name__ == "__main__":
    unittest.main()
