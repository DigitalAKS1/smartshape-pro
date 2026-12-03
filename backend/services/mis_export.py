"""Turn a MIS report dict (services/mis_reports.py) into an Excel workbook or a PDF.
Both carry the same title, filters, headline numbers, chart and table as the screen."""
import io

BRAND = "E94560"
NAVY = "1A1A2E"


def _fmt(v, type_):
    if v is None or v == "":
        return ""
    if type_ == "money":
        return f"{float(v):,.0f}"
    if type_ == "pct":
        return f"{float(v):.1f}%"
    if type_ == "num":
        f = float(v)
        return f"{f:,.0f}" if f == int(f) else f"{f:,.1f}"
    return str(v)


def _subtitle(report) -> str:
    f = report.get("filters") or {}
    bits = []
    if report.get("uses_dates"):
        bits.append(f"Period: {f.get('date_from')} to {f.get('date_to')}")
    if f.get("agent_name"):
        bits.append(f"Agent: {f['agent_name']}")
    if report.get("filtered"):
        bits.append(f"Filter: {report['filtered']}")
    bits.append(f"Generated: {report.get('generated_at', '')}")
    return "   |   ".join(bits)


# ───────────────────────────── Excel ─────────────────────────────
def to_xlsx(report: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    cols, rows = report["columns"], report["rows"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws["A1"] = report["title"]
    ws["A1"].font = Font(size=16, bold=True, color=NAVY)
    ws["A2"] = _subtitle(report)
    ws["A2"].font = Font(size=9, color="666666")
    # headline numbers
    for i, s in enumerate(report.get("summary") or []):
        c = 1 + i * 2
        lab, val = ws.cell(row=4, column=c, value=s["label"]), ws.cell(row=5, column=c, value=s["value"])
        lab.font = Font(size=9, color="666666")
        val.font = Font(size=13, bold=True, color=BRAND)
        val.number_format = "#,##0" if s.get("type") in ("money", "num") else '0.0"%"' if s.get("type") == "pct" else "General"
    head = 7
    thin = Side(style="thin", color="DDDDDD")
    for j, c in enumerate(cols, 1):
        cell = ws.cell(row=head, column=j, value=c["label"])
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
    widths = [len(c["label"]) + 2 for c in cols]
    for i, r in enumerate(rows, head + 1):
        for j, c in enumerate(cols, 1):
            v = r.get(c["key"], "")
            cell = ws.cell(row=i, column=j, value=v)
            if c["type"] in ("money", "num"):
                cell.number_format = "#,##0.##" if c["type"] == "num" else "#,##0"
                cell.alignment = Alignment(horizontal="right")
            elif c["type"] == "pct":
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="right")
            if (i - head) % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F7F8FA")
            widths[j - 1] = min(max(widths[j - 1], len(str(v)) + 2), 60)
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = max(w, 10)
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    if rows:
        ws.auto_filter.ref = f"A{head}:{get_column_letter(len(cols))}{head + len(rows)}"
    if report.get("note"):
        ws.cell(row=head + len(rows) + 2, column=1, value=f"Note: {report['note']}").font = Font(size=9, italic=True, color="666666")

    ch = report.get("chart")
    if ch and ch.get("data"):
        cs = wb.create_sheet("Chart")
        series = ch["series"]
        cs.append([ch["x"].title()] + [s["label"] for s in series])
        for d in ch["data"]:
            cs.append([d.get(ch["x"], "")] + [d.get(s["key"], 0) or 0 for s in series])
        n = len(ch["data"])
        chart = {"line": LineChart, "pie": PieChart}.get(ch["type"], BarChart)()
        chart.title = report["title"]
        chart.height, chart.width = 9, 20
        data = Reference(cs, min_col=2, max_col=1 + len(series), min_row=1, max_row=n + 1)
        cats = Reference(cs, min_col=1, min_row=2, max_row=n + 1)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        if ch["type"] == "bar" and ch.get("stacked"):
            chart.grouping, chart.overlap = "stacked", 100
        cs.add_chart(chart, f"{get_column_letter(len(series) + 3)}2")
        cs.column_dimensions["A"].width = 24
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ───────────────────────────── PDF ─────────────────────────────
PDF_MAX_ROWS = 400


def _short(v) -> str:
    """Indian short form for an axis: 1,50,000 → 1.5L, 2,50,00,000 → 2.5Cr."""
    v = float(v)
    for cut, unit in ((1e7, "Cr"), (1e5, "L"), (1e3, "k")):
        if abs(v) >= cut:
            return f"{v / cut:.1f}".rstrip("0").rstrip(".") + unit
    return f"{v:.0f}"


def _drawing(ch, title):
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.charts.legends import Legend
    from reportlab.graphics.charts.linecharts import HorizontalLineChart
    from reportlab.graphics.charts.piecharts import Pie
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors

    palette = [colors.HexColor(c) for c in ("#E94560", "#1A1A2E", "#3B82F6", "#10B981", "#F59E0B", "#8B5CF6", "#64748B")]
    data, series = ch["data"][:14], ch["series"]
    labels = [str(d.get(ch["x"], ""))[:16] for d in data]
    d = Drawing(760, 190)
    if ch["type"] == "pie":
        p = Pie()
        p.x, p.y, p.width, p.height = 270, 15, 160, 160
        p.data = [float(x.get(series[0]["key"], 0) or 0) for x in data] or [1]
        p.labels = [f"{l} ({int(v)})" for l, v in zip(labels, p.data)]
        p.sideLabels = 1
        for i in range(len(p.data)):
            p.slices[i].fillColor = palette[i % len(palette)]
        d.add(p)
        return d
    c = (HorizontalLineChart if ch["type"] == "line" else VerticalBarChart)()
    c.x, c.y, c.width, c.height = 55, 35, 560, 135
    c.data = [[float(x.get(s["key"], 0) or 0) for x in data] for s in series] or [[0]]
    c.categoryAxis.categoryNames = labels
    c.categoryAxis.labels.angle = 25 if len(labels) > 6 else 0
    c.categoryAxis.labels.boxAnchor = "ne" if len(labels) > 6 else "n"
    c.categoryAxis.labels.fontSize = 7
    c.valueAxis.labels.fontSize = 7
    c.valueAxis.valueMin = 0
    c.valueAxis.labelTextFormat = _short        # 25000000 → 2.5Cr
    for i in range(len(series)):
        if ch["type"] == "line":
            c.lines[i].strokeColor = palette[i % len(palette)]
            c.lines[i].strokeWidth = 2
        else:
            c.bars[i].fillColor = palette[i % len(palette)]
    if ch["type"] == "bar" and ch.get("stacked"):
        c.categoryAxis.style = "stacked"
    d.add(c)
    if len(series) > 1:
        lg = Legend()
        lg.x, lg.y, lg.fontSize, lg.alignment = 640, 150, 8, "right"
        lg.colorNamePairs = [(palette[i % len(palette)], s["label"]) for i, s in enumerate(series)]
        d.add(lg)
    return d


def to_pdf(report: dict, company_name: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    cols, rows = report["columns"], report["rows"]
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=11 * mm, bottomMargin=11 * mm, title=report["title"])
    W = landscape(A4)[0] - 24 * mm
    T = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=colors.HexColor("#" + NAVY))
    K = ParagraphStyle("k", fontName="Helvetica", fontSize=7, leading=9, textColor=colors.HexColor("#666666"))
    V = ParagraphStyle("v", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=colors.HexColor("#" + BRAND))
    S = ParagraphStyle("s", fontName="Helvetica", fontSize=8, textColor=colors.HexColor("#666666"), leading=11)
    C = ParagraphStyle("c", fontName="Helvetica", fontSize=7, leading=8.5)
    H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=7, leading=8.5, textColor=colors.white, alignment=1)
    R = ParagraphStyle("r", parent=C, alignment=2)
    el = [Paragraph(f"{company_name + ' — ' if company_name else ''}{report['title']}", T), Spacer(1, 3),
          Paragraph(_subtitle(report), S), Spacer(1, 6)]
    summ = report.get("summary") or []
    if summ:
        t = Table([[[Paragraph(str(s["label"]), K), Paragraph(_fmt(s["value"], s.get("type")), V)] for s in summ]],
                  colWidths=[W / len(summ)] * len(summ))
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
                               ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
                               ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F7F8FA")),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        el += [t, Spacer(1, 6)]
    ch = report.get("chart")
    if ch and ch.get("data"):
        el += [_drawing(ch, report["title"]), Spacer(1, 4)]
    # column widths: text columns share what the number columns leave
    weight = [3.2 if c["type"] == "text" and c["key"] in ("note", "notes", "missing", "ship_to", "place", "name", "school") else
              2 if c["type"] == "text" else 1.25 for c in cols]
    widths = [W * w / sum(weight) for w in weight]
    body = [[Paragraph(c["label"], H) for c in cols]]
    for r in rows[:PDF_MAX_ROWS]:
        body.append([Paragraph(_fmt(r.get(c["key"]), c["type"]).replace("&", "&amp;").replace("<", "&lt;"),
                               R if c["type"] in ("money", "num", "pct") else C) for c in cols])
    tbl = Table(body, colWidths=widths, repeatRows=1)
    tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)),
                             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F8FA")]),
                             ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#DDDDDD")),
                             ("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
    el.append(tbl)
    tail = []
    if len(rows) > PDF_MAX_ROWS:
        tail.append(f"Showing the first {PDF_MAX_ROWS} of {len(rows)} rows — download Excel for the full list.")
    if not rows:
        tail.append("No records for these filters.")
    if report.get("note"):
        tail.append(f"Note: {report['note']}")
    for x in tail:
        el += [Spacer(1, 4), Paragraph(x, S)]

    def _footer(canvas, d):
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 6 * mm, f"Page {d.page}")
        canvas.drawString(12 * mm, 6 * mm, f"{report['title']} — SmartShape Pro MIS")

    doc.build(el, onFirstPage=_footer, onLaterPages=_footer)
    return out.getvalue()
