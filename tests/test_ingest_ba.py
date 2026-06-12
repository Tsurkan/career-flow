import unittest

from app.services.ingest_ba import ba_total_pages


class IngestBaTest(unittest.TestCase):
    def test_ba_total_pages_caps_hard_limit_at_400_pages(self):
        self.assertEqual(ba_total_pages(10024, 25), 400)
        self.assertEqual(ba_total_pages(20000, 25), 400)

    def test_ba_total_pages_handles_normal_and_invalid_values(self):
        self.assertEqual(ba_total_pages(9999, 25), 400)
        self.assertEqual(ba_total_pages(26, 25), 2)
        self.assertEqual(ba_total_pages(None, 25), 0)
        self.assertEqual(ba_total_pages(100, 0), 0)


if __name__ == "__main__":
    unittest.main()
