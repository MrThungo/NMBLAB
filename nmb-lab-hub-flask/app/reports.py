"""Shared PDF report builder for all roles.

Uses ReportLab Platypus so reports look polished and paginate cleanly.
The single `build_report_pdf()` helper renders a branded NMB-HLab document
with title, optional subtitle, summary lines, and one or more data tables.
"""
from __future__ import annotations
from io import BytesIO
from datetime import datetime, date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
)


BRAND = colors.HexColor("#0ea5e9")
DARK = colors.HexColor("#0f172a")
MUTED = colors.HexColor("#475569")
ZEBRA = colors.HexColor("#f1f5f9")


def _styles():
    s = getSampleStyleSheet()
    s.add(ParagraphStyle(name="HeroTitle", parent=s["Title"], fontSize=20,
                         textColor=DARK, spaceAfter=4))
    s.add(ParagraphStyle(name="HeroSub", parent=s["Normal"], fontSize=10,
                         textColor=MUTED, spaceAfter=14))
    s.add(ParagraphStyle(name="Section", parent=s["Heading2"], fontSize=13,
                         textColor=BRAND, spaceBefore=10, spaceAfter=6))
    s.add(ParagraphStyle(name="Meta", parent=s["Normal"], fontSize=9,
                         textColor=MUTED))
    return s


def _table(headers, rows, col_widths=None):
    data = [headers] + (rows or [["—"] * len(headers)])
    t = Table(data, colWidths=col_widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), BRAND),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, 0), "LEFT"),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    t.setStyle(TableStyle(style))
    return t


def _header_footer(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(BRAND)
    canvas.rect(0, A4[1] - 14 * mm, A4[0], 14 * mm, fill=1, stroke=0)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(15 * mm, A4[1] - 9 * mm, "NMB-HLabSys")
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(A4[0] - 15 * mm, A4[1] - 9 * mm,
                           "Nelson Mandela Bay Haematology Diagnostic Laboratories")
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(15 * mm, 10 * mm,
                      f"Generated {datetime.now():%Y-%m-%d %H:%M}")
    canvas.drawRightString(A4[0] - 15 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build_report_pdf(title, subtitle=None, summary=None, sections=None):
    """Build a PDF.

    sections: list of dicts: {"heading": str, "headers": [...], "rows": [...],
                              "col_widths": [...] or None}
    Returns a BytesIO seeked to start.
    """
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=22 * mm, bottomMargin=18 * mm,
        title=title,
    )
    s = _styles()
    flow = [Paragraph(title, s["HeroTitle"])]
    if subtitle:
        flow.append(Paragraph(subtitle, s["HeroSub"]))
    if summary:
        for line in summary:
            flow.append(Paragraph(line, s["Meta"]))
        flow.append(Spacer(1, 8))
    for sec in sections or []:
        flow.append(Paragraph(sec.get("heading", ""), s["Section"]))
        flow.append(_table(sec["headers"], sec.get("rows") or [],
                           col_widths=sec.get("col_widths")))
        flow.append(Spacer(1, 6))
    doc.build(flow, onFirstPage=_header_footer, onLaterPages=_header_footer)
    buf.seek(0)
    return buf


def parse_range(args):
    """Parse ?from=YYYY-MM-DD&to=YYYY-MM-DD; default = last 30 days."""
    today = date.today()
    def _p(key, default):
        v = (args.get(key) or "").strip()
        if not v:
            return default
        try:
            return date.fromisoformat(v)
        except ValueError:
            return default
    frm = _p("from", today.replace(day=1) if today.day > 1 else today)
    to = _p("to", today)
    if frm > to:
        frm, to = to, frm
    start = datetime.combine(frm, datetime.min.time())
    end = datetime.combine(to, datetime.max.time())
    return frm, to, start, end
