import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.weasyprint_runtime import prepare_weasyprint_runtime, resume_pdf_font_face_css


class WeasyPrintRuntimeTest(unittest.TestCase):
    def test_prepare_weasyprint_runtime_sets_fontconfig_file_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            project_root = Path(tmp) / "project"
            (project_root / "vendor" / "gtk-runtime" / "bin").mkdir(parents=True, exist_ok=True)
            windir = Path(tmp) / "windows"
            (windir / "Fonts").mkdir(parents=True, exist_ok=True)

            env = dict(os.environ)
            env.pop("FONTCONFIG_FILE", None)
            env["WINDIR"] = str(windir)

            fake_settings = SimpleNamespace(data_dir=data_dir, project_root=project_root)
            with patch("app.services.weasyprint_runtime.settings", fake_settings):
                with patch.dict(os.environ, env, clear=True):
                    if hasattr(os, "add_dll_directory"):
                        with patch("os.add_dll_directory", autospec=True):
                            prepare_weasyprint_runtime()
                    else:
                        prepare_weasyprint_runtime()

                    fontconfig_file = os.environ.get("FONTCONFIG_FILE") or ""
                    self.assertTrue(fontconfig_file)
                    config_path = Path(fontconfig_file)
                    self.assertTrue(config_path.exists())
                    self.assertIn("Fonts", config_path.read_text(encoding="utf-8"))

    def test_resume_pdf_font_face_css_uses_available_system_fonts(self):
        with tempfile.TemporaryDirectory() as tmp:
            windir = Path(tmp) / "windows"
            fonts_dir = windir / "Fonts"
            fonts_dir.mkdir(parents=True, exist_ok=True)
            (fonts_dir / "arial.ttf").write_bytes(b"regular")
            (fonts_dir / "arialbd.ttf").write_bytes(b"bold")

            with patch.dict(os.environ, {"WINDIR": str(windir)}, clear=False):
                css = resume_pdf_font_face_css()

        self.assertIn("@font-face", css)
        self.assertIn("JobHuntATS", css)
        self.assertIn("arial.ttf", css)
        self.assertIn("arialbd.ttf", css)


if __name__ == "__main__":
    unittest.main()
