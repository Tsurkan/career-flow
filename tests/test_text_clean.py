import unittest

from app.services.text_clean import clean_html_text


class TextCleanTest(unittest.TestCase):
    def test_clean_html_text_normalizes_basic_html(self):
        raw = "<div>Hello<br>World</div><ul><li>One</li><li>Two</li></ul>"
        self.assertEqual(clean_html_text(raw), "Hello\nWorld\n- One\n- Two")

    def test_clean_html_text_repairs_common_mojibake(self):
        source = "Локальное приложение — обработка вакансий"
        mojibake = source.encode("utf-8").decode("latin1")
        self.assertEqual(clean_html_text(mojibake), source)


if __name__ == "__main__":
    unittest.main()
