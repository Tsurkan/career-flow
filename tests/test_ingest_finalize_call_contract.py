import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INGEST_FILES = (
    ROOT / "app" / "services" / "ingest_ba.py",
    ROOT / "app" / "services" / "ingest_jooble.py",
    ROOT / "app" / "services" / "ingest_arbeitnow.py",
)


class IngestFinalizeCallContractTest(unittest.TestCase):
    def test_finalize_calls_pass_sr_keyword(self):
        for path in INGEST_FILES:
            with self.subTest(path=str(path.name)):
                tree = ast.parse(path.read_text(encoding="utf-8-sig"))
                calls = []
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    if isinstance(node.func, ast.Name) and node.func.id == "finalize_source_run":
                        calls.append(node)

                self.assertTrue(calls, f"No finalize_source_run calls found in {path}")
                for call in calls:
                    keyword_names = {kw.arg for kw in call.keywords if kw.arg is not None}
                    self.assertIn(
                        "sr",
                        keyword_names,
                        f"{path.name}:{call.lineno} finalize_source_run must pass `sr=` keyword",
                    )


if __name__ == "__main__":
    unittest.main()
