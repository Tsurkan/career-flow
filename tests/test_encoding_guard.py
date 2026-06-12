from __future__ import annotations

from pathlib import Path


_TEXT_EXTENSIONS = {
    ".py",
    ".js",
    ".html",
    ".css",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".json",
}


def _has_utf8_bom(path: Path) -> bool:
    data = path.read_bytes()
    return len(data) >= 3 and data[0] == 0xEF and data[1] == 0xBB and data[2] == 0xBF


def test_app_and_tests_text_files_have_no_utf8_bom():
    root = Path(__file__).resolve().parents[1]
    offenders: list[str] = []
    for base in (root / "app", root / "tests"):
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in _TEXT_EXTENSIONS:
                continue
            if _has_utf8_bom(path):
                offenders.append(str(path.relative_to(root)))
    assert not offenders, "UTF-8 BOM is not allowed in app/tests text files:\n" + "\n".join(offenders)
