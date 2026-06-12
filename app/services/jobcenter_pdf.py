"""app/services/jobcenter_pdf.py: Jobcenter PDF builder."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle, Paragraph
from reportlab.pdfgen import canvas as rl_canvas

from app.services.time_utils import format_date_de


def _fmt_date(dt: datetime | None) -> str:
    return format_date_de(dt)


def _draw_footer(canvas, page_count: int) -> None:
    canvas.saveState()
    canvas.setFont("Times-Roman", 9)
    page_width = canvas._pagesize[0]
    canvas.drawRightString(
        page_width - 12 * mm,
        8 * mm,
        f"Seite {canvas.getPageNumber()} von {page_count}",
    )
    canvas.restoreState()


class PageCountCanvas(rl_canvas.Canvas):
    def __init__(self, *args, person_name: str = "Bewerber", **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []
        self._person_name = person_name or "Bewerber"

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        page_count = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.setAuthor(self._person_name)
            self.setTitle(getattr(self, "_doc_title", "Jobcenter Report"))
            _draw_footer(self, page_count)
            rl_canvas.Canvas.showPage(self)
        rl_canvas.Canvas.save(self)


def build_jobcenter_pdf(
    rows: list[dict],
    *,
    person_name: str = "Bewerber",
    jobcenter_aktenzeichen: str = "",
) -> bytes:
    """
    Build Jobcenter PDF from rows produced by build_jobcenter_rows.
    """
    person_label = str(person_name or "").strip() or "Bewerber"
    aktenzeichen_label = str(jobcenter_aktenzeichen or "").strip() or "-"
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=25 * mm,
        rightMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )
    doc.title = f"Bewerbungstagebuch von {person_label}"

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "title",
        parent=styles["Heading2"],
        fontName="Times-Bold",
        fontSize=16,
        leading=18,
        spaceAfter=3 * mm,
    )
    meta_style = ParagraphStyle(
        "meta",
        parent=styles["Normal"],
        fontName="Times-Roman",
        fontSize=14,
        leading=16,
    )
    cell_style = ParagraphStyle(
        "cell",
        parent=styles["Normal"],
        fontName="Times-Roman",
        fontSize=12,
        leading=14,
    )
    cell_style_center = ParagraphStyle(
        "cell_center",
        parent=cell_style,
        alignment=TA_CENTER,
    )
    header_style = ParagraphStyle(
        "header",
        parent=cell_style,
        fontName="Times-Bold",
    )
    header_style_center = ParagraphStyle(
        "header_center",
        parent=header_style,
        alignment=TA_CENTER,
    )

    elements = []
    elements.append(
        Paragraph(f"Bewerbungstagebuch von {person_label}", title_style)
    )
    elements.append(
        Paragraph(
            f"<b>Aktenzeichen:</b> {aktenzeichen_label}", meta_style
        )
    )
    created_at = datetime.now().strftime("%d.%m.%Y %H:%M")
    elements.append(Paragraph(f"<b>Erstellt:</b> {created_at}", meta_style))
    elements.append(Spacer(1, 6 * mm))

    if not rows:
        elements.append(Paragraph("Zeilen: 0", meta_style))

    headers = [
        ("Bewerbungs-<br />datum", header_style),
        ("Unternehmen", header_style_center),
        ("Ansprechpartner", header_style_center),
        ("Stellenbeschreibung", header_style_center),
        ("Art der<br />Bewerbung", header_style_center),
        ("Ergebnis", header_style_center),
    ]

    data = [[Paragraph(text, style) for text, style in headers]]
    for r in rows:
        data.append(
            [
                Paragraph(_fmt_date(r.get("bewerbungsdatum")), cell_style),
                Paragraph(str(r.get("unternehmen_name", "")), cell_style),
                Paragraph(str(r.get("ansprechpartner", "")), cell_style),
                Paragraph(str(r.get("stellenbeschreibung", "")), cell_style),
                Paragraph(str(r.get("art_der_bewerbung", "")), cell_style_center),
                Paragraph(str(r.get("ergebnis", "")), cell_style),
            ]
        )

    col_widths = [
        26 * mm,  # Bewerbungsdatum
        55 * mm,  # Unternehmen
        39 * mm,  # Ansprechpartner
        80 * mm,  # Stellenbeschreibung
        23 * mm,  # Art der Bewerbung
        29 * mm,  # Ergebnis
    ]

    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.hAlign = "LEFT"
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
                ("ALIGN", (1, 0), (5, 0), "CENTER"),
                ("ALIGN", (4, 0), (4, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )

    elements.append(table)

    def _canvas_maker(*args, **kwargs):
        c = PageCountCanvas(*args, person_name=person_label, **kwargs)
        c._doc_title = doc.title
        return c

    doc.build(elements, canvasmaker=_canvas_maker)
    return buf.getvalue()
