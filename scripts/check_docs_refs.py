from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _iter_markdown_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*.md"):
        if ".git" in path.parts or any(part == ".venv" or part.startswith(".venv_") for part in path.parts):
            continue
        files.append(path)
    return sorted(files)


def _should_skip_target(target: str) -> bool:
    value = target.strip()
    if not value:
        return True
    lower = value.lower()
    return (
        lower.startswith("http://")
        or lower.startswith("https://")
        or lower.startswith("mailto:")
        or lower.startswith("#")
        or lower.startswith("app://")
        or lower.startswith("file://")
        or value.startswith("/")
    )


def _normalize_target(raw: str) -> str:
    value = raw.strip()
    value = value.split("#", 1)[0]
    value = value.split("?", 1)[0]
    return value


def main() -> int:
    missing: list[str] = []
    for md_file in _iter_markdown_files():
        try:
            text = md_file.read_text(encoding="utf-8")
        except Exception as exc:
            missing.append(f"{md_file}: read-failed ({exc})")
            continue

        for match in LINK_RE.finditer(text):
            raw_target = match.group(1) or ""
            target = _normalize_target(raw_target)
            if _should_skip_target(target):
                continue
            resolved = (md_file.parent / target).resolve()
            if not resolved.exists():
                missing.append(
                    f"{md_file.relative_to(ROOT)} -> {raw_target}"
                )

    if missing:
        print("Broken markdown links:")
        for row in missing:
            print(f" - {row}")
        return 1

    print("Markdown local links check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
