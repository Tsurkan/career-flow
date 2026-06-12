from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

from app.config import settings


_CFFI_DLOPEN_PATCHED = False


def _css_url(path: Path) -> str:
    return path.resolve().as_uri()


def resume_pdf_font_face_css(*, family: str = "JobHuntATS") -> str:
    candidates = (
        (Path(os.environ.get("WINDIR") or "C:/Windows") / "Fonts" / "arial.ttf", 400),
        (Path(os.environ.get("WINDIR") or "C:/Windows") / "Fonts" / "arialbd.ttf", 700),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), 400),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), 700),
        (Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"), 400),
        (Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"), 700),
    )
    rules: list[str] = []
    seen_weights: set[int] = set()
    for path, weight in candidates:
        if weight in seen_weights or not path.exists():
            continue
        seen_weights.add(weight)
        rules.append(
            "\n".join(
                [
                    "@font-face {",
                    f'  font-family: "{family}";',
                    f'  src: url("{_css_url(path)}") format("truetype");',
                    f"  font-weight: {weight};",
                    "  font-style: normal;",
                    "}",
                ]
            )
        )
    return "\n\n".join(rules)


def _resolve_project_local_path(raw_value: str) -> Path | None:
    value = (raw_value or "").strip()
    if not value:
        return None
    base = settings.project_root.resolve()
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        resolved = candidate.resolve()
    except Exception:
        return None
    try:
        resolved.relative_to(base)
    except Exception:
        return None
    return resolved


def _patch_cffi_dlopen_for_windows(dll_dirs: list[Path]) -> None:
    global _CFFI_DLOPEN_PATCHED
    if _CFFI_DLOPEN_PATCHED or os.name != "nt":
        return
    try:
        import cffi
    except Exception:
        return

    alias_map = {
        "libgobject-2.0-0": "libgobject-2.0-0.dll",
        "libgobject-2.0-0.dll": "libgobject-2.0-0.dll",
        "gobject-2.0-0": "libgobject-2.0-0.dll",
        "libpango-1.0-0": "libpango-1.0-0.dll",
        "libpango-1.0-0.dll": "libpango-1.0-0.dll",
        "pango-1.0-0": "libpango-1.0-0.dll",
        "libharfbuzz-0": "libharfbuzz-0.dll",
        "libharfbuzz-0.dll": "libharfbuzz-0.dll",
        "harfbuzz": "libharfbuzz-0.dll",
        "harfbuzz-0.0": "libharfbuzz-0.dll",
        "libharfbuzz-subset-0": "harfbuzz-subset.dll",
        "libharfbuzz-subset-0.dll": "harfbuzz-subset.dll",
        "harfbuzz-subset": "harfbuzz-subset.dll",
        "harfbuzz-subset-0.0": "harfbuzz-subset.dll",
        "libfontconfig-1": "libfontconfig-1.dll",
        "libfontconfig-1.dll": "libfontconfig-1.dll",
        "fontconfig-1": "libfontconfig-1.dll",
        "libpangoft2-1.0-0": "libpangoft2-1.0-0.dll",
        "libpangoft2-1.0-0.dll": "libpangoft2-1.0-0.dll",
        "pangoft2-1.0-0": "libpangoft2-1.0-0.dll",
    }

    original_dlopen = cffi.FFI.dlopen

    def patched_dlopen(self, name, flags=0):
        if isinstance(name, str) and name and ("\\" not in name and "/" not in name):
            key = name.lower()
            candidates: list[str] = []
            preferred = alias_map.get(key)
            if preferred:
                candidates.append(preferred)
            if not key.endswith(".dll"):
                candidates.append(f"{name}.dll")
            for dll_name in candidates:
                for dll_dir in dll_dirs:
                    dll_path = dll_dir / dll_name
                    if dll_path.exists():
                        return original_dlopen(self, str(dll_path), flags)
        return original_dlopen(self, name, flags)

    cffi.FFI.dlopen = patched_dlopen
    _CFFI_DLOPEN_PATCHED = True


def prepare_weasyprint_runtime() -> None:
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        env_dirs = str(os.getenv("WEASYPRINT_DLL_DIRECTORIES") or "").strip()
        candidates = [settings.project_root.resolve() / "vendor" / "gtk-runtime" / "bin"]
        if env_dirs:
            for raw in env_dirs.split(";"):
                resolved = _resolve_project_local_path(raw)
                if resolved is not None:
                    candidates.append(resolved)

        dll_dirs: list[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            try:
                path = Path(candidate).resolve()
            except Exception:
                continue
            key = str(path).lower()
            if key in seen or not path.exists():
                continue
            seen.add(key)
            dll_dirs.append(path)
            try:
                os.add_dll_directory(str(path))
            except Exception:
                continue

        _patch_cffi_dlopen_for_windows(dll_dirs)

    if os.name != "nt":
        return
    os.environ.setdefault("GIO_USE_VFS", "local")
    if str(os.getenv("FONTCONFIG_FILE") or "").strip():
        return

    windir = Path(os.environ.get("WINDIR") or "C:/Windows")
    fonts_dir = windir / "Fonts"
    config_dir = settings.data_dir / "fontconfig"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "fonts.conf"
    if not config_path.exists():
        config_path.write_text(
            "\n".join(
                [
                    "<?xml version=\"1.0\"?>",
                    "<!DOCTYPE fontconfig SYSTEM \"fonts.dtd\">",
                    "<fontconfig>",
                    f"  <dir>{fonts_dir.as_posix()}</dir>",
                    "  <cachedir>cache</cachedir>",
                    "</fontconfig>",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    os.environ["FONTCONFIG_FILE"] = str(config_path)


@contextlib.contextmanager
def suppress_native_stderr():
    if os.name != "nt":
        yield
        return
    try:
        stderr_fd = sys.stderr.fileno()
    except Exception:
        yield
        return
    saved_fd = os.dup(stderr_fd)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, stderr_fd)
        yield
    finally:
        os.dup2(saved_fd, stderr_fd)
        os.close(saved_fd)
        os.close(devnull_fd)
