from __future__ import annotations

from io import BytesIO
from pathlib import Path

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - optional in local test env
    PdfReader = None

try:
    import pypdfium2
except Exception:  # pragma: no cover - optional visual smoke dependency
    pypdfium2 = None


def analyze_pdf_bytes(content: bytes | bytearray | memoryview | None) -> dict:
    raw = bytes(content or b"")
    result = {
        "ok": False,
        "parser_available": PdfReader is not None,
        "size_bytes": len(raw),
        "pages": 0,
        "non_empty_pages": 0,
        "extract_chars": 0,
        "parse_error": "",
    }
    if not raw:
        result["parse_error"] = "empty_pdf_bytes"
        return result
    if PdfReader is None:
        result["ok"] = True
        return result
    try:
        reader = PdfReader(BytesIO(raw))
        result["pages"] = len(reader.pages)
        for page in reader.pages:
            text = (page.extract_text() or "").strip()
            result["extract_chars"] += len(text)
            if text:
                result["non_empty_pages"] += 1
        result["ok"] = result["pages"] > 0
        if not result["ok"]:
            result["parse_error"] = "no_pages"
        return result
    except Exception as exc:
        result["parse_error"] = str(exc)[:200]
        return result


def analyze_pdf_render_bytes(content: bytes | bytearray | memoryview | None, *, max_pages: int = 1) -> dict:
    raw = bytes(content or b"")
    result = {
        "ok": False,
        "renderer_available": pypdfium2 is not None,
        "pages_rendered": 0,
        "first_page_width": 0,
        "first_page_height": 0,
        "first_page_nonwhite_ratio": 0.0,
        "page_nonwhite_ratios": [],
        "render_error": "",
    }
    if not raw:
        result["render_error"] = "empty_pdf_bytes"
        return result
    if pypdfium2 is None:
        result["ok"] = True
        return result
    try:
        document = pypdfium2.PdfDocument(raw)
        pages_to_render = min(max(1, int(max_pages or 1)), len(document))
        for page_index in range(pages_to_render):
            bitmap = document[page_index].render(scale=1).to_pil().convert("L")
            width, height = bitmap.size
            histogram = bitmap.histogram()
            nonwhite = sum(histogram[:250])
            total = max(1, width * height)
            page_ratio = round(nonwhite / total, 6)
            result["page_nonwhite_ratios"].append(page_ratio)
            if page_index == 0:
                result["first_page_width"] = width
                result["first_page_height"] = height
                result["first_page_nonwhite_ratio"] = page_ratio
            result["pages_rendered"] += 1
        ratios = [float(value or 0) for value in result["page_nonwhite_ratios"]]
        result["ok"] = result["pages_rendered"] > 0 and bool(ratios) and all(value > 0 for value in ratios)
        if not result["ok"]:
            result["render_error"] = "blank_or_unrendered_pdf"
        return result
    except Exception as exc:
        result["render_error"] = str(exc)[:200]
        return result


def summarize_pdf_quality(*, quality: dict, render_quality: dict | None = None) -> dict:
    render_quality = render_quality or {}
    pages = int(quality.get("pages") or 0)
    non_empty_pages = int(quality.get("non_empty_pages") or 0)
    extract_chars = int(quality.get("extract_chars") or 0)
    rendered_pages = int(render_quality.get("pages_rendered") or 0)
    renderer_available = bool(render_quality.get("renderer_available"))

    issues: list[str] = []
    if not quality.get("ok"):
        issues.append("pdf_parse_failed")
    if pages <= 0:
        issues.append("pdf_has_no_pages")
    if pages > 0 and non_empty_pages < pages:
        issues.append("pdf_has_empty_pages")
    if extract_chars <= 0:
        issues.append("pdf_has_no_extractable_text")
    if render_quality and not render_quality.get("ok"):
        issues.append("pdf_render_failed")
    if renderer_available and pages > 0 and rendered_pages < pages:
        issues.append("pdf_rendered_page_count_mismatch")

    return {
        "ready": not issues,
        "issues": issues,
        "pages": pages,
        "non_empty_pages": non_empty_pages,
        "extract_chars": extract_chars,
        "rendered_pages": rendered_pages,
    }


def analyze_pdf_path(path: Path | str) -> dict:
    try:
        raw = Path(path).read_bytes()
    except Exception as exc:
        result = analyze_pdf_bytes(b"")
        result["parse_error"] = str(exc)[:200]
        return result
    return analyze_pdf_bytes(raw)
