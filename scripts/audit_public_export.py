from __future__ import annotations

import argparse
import re
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile


INTERNAL_ENTRIES = {
    ".github/pull_request_template.md",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "CERTIFICATIONS.md",
    "CONTRIBUTING.md",
    "TASKS.txt",
    "docs/",
}

INTERNAL_PREFIXES = (
    "docs/",
    "data/",
    "test-results/",
    "vendor/",
    ".venv/",
    ".venv_",
    ".pytest_cache/",
    ".ruff_cache/",
    ".vscode/",
)

BANNED_TEXT_PATTERNS = (
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"MYKHAILO\s+TSURKAN",
        r"\bTSURKAN\b",
        r"1004\.065539",
        r"1004\.067053",
        r"BEGIN (RSA|OPENSSH|PRIVATE) KEY",
        r"client_secret\s*[:=]\s*[\"'][^\"']+[\"']",
        r"sk-[A-Za-z0-9]{20,}",
    )
)

TEXT_SUFFIXES = {
    ".cfg",
    ".css",
    ".env",
    ".example",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".md",
    ".py",
    ".ps1",
    ".txt",
    ".toml",
    ".yml",
}


def _is_text_entry(name: str) -> bool:
    path = Path(name)
    if path.name in {".coveragerc", ".editorconfig", ".gitignore", ".gitattributes", ".importlinter"}:
        return True
    return path.suffix.lower() in TEXT_SUFFIXES


def _archive_to(path: Path, ref: str) -> None:
    subprocess.run(
        ["git", "archive", "--worktree-attributes", "--format=zip", "--output", str(path), ref],
        check=True,
    )


def audit_public_export(*, ref: str) -> list[str]:
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="careerflow-public-export-") as tmp:
        archive_path = Path(tmp) / "career-flow-public.zip"
        _archive_to(archive_path, ref)
        with ZipFile(archive_path) as archive:
            names = sorted(info.filename for info in archive.infolist())
            name_set = set(names)

            for entry in sorted(INTERNAL_ENTRIES):
                if entry in name_set:
                    errors.append(f"internal entry exported: {entry}")
            for name in names:
                if any(name.startswith(prefix) for prefix in INTERNAL_PREFIXES):
                    errors.append(f"internal path prefix exported: {name}")

            for name in names:
                if name.endswith("/") or not _is_text_entry(name):
                    continue
                try:
                    text = archive.read(name).decode("utf-8", errors="ignore")
                except Exception as exc:
                    errors.append(f"could not read text entry {name}: {exc}")
                    continue
                for pattern in BANNED_TEXT_PATTERNS:
                    if pattern.search(text):
                        errors.append(f"banned text pattern {pattern.pattern!r} in {name}")
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit the archive-based public CareerFlow export.")
    parser.add_argument("--ref", default="HEAD", help="Git ref to archive and audit.")
    args = parser.parse_args()

    errors = audit_public_export(ref=str(args.ref))
    if errors:
        print("Public export audit failed:")
        for error in errors:
            print(f"- {error}")
        raise SystemExit(1)
    print("Public export audit passed.")


if __name__ == "__main__":
    main()
