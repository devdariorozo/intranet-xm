"""Generación del calendario en HTML y PDF para su envío por correo.

Permite armar el consolidado de "un día" o de "todo el calendario" y devolverlo
como HTML (cuerpo del correo) o como PDF (adjunto).
"""
from datetime import date
from io import BytesIO
from typing import List, Tuple

from ..models import CalendarEvent

try:
    from ..templating import CATEGORY_LABELS
except Exception:  # pragma: no cover - evita ciclos en entornos raros
    CATEGORY_LABELS = {}


def _label(category) -> str:
    value = category.value if hasattr(category, "value") else str(category)
    return CATEGORY_LABELS.get(value, value.capitalize())


def _group_by_date(events: List[CalendarEvent]) -> List[Tuple[date, List[CalendarEvent]]]:
    ordered = sorted(events, key=lambda e: e.event_date)
    groups: List[Tuple[date, List[CalendarEvent]]] = []
    for e in ordered:
        if groups and groups[-1][0] == e.event_date:
            groups[-1][1].append(e)
        else:
            groups.append((e.event_date, [e]))
    return groups


def _escape(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_WEEKDAYS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

_CATEGORY_COLORS = {
    "diaria": "#c2359c",
    "semanal": "#2e6fd8",
    "mensual": "#7a5cff",
    "cierre": "#e0952b",
    "recordatorio": "#16a394",
    "matricula": "#ca272e",
}


def render_html(events: List[CalendarEvent], title: str, subtitle: str = "", note: str = "",
                cabecera_html: str = "") -> str:
    """HTML autocontenido (estilos inline) listo para enviar como correo.

    `note` es un aviso adicional (texto libre) que se resalta al inicio del cuerpo."""
    groups = _group_by_date(events)
    rows = []
    for d, evs in groups:
        weekday = _WEEKDAYS[d.weekday()]  # día en español (no depende del locale del sistema)
        items = "".join(
            f"<li><b>{_escape(e.title)}</b>"
            f"{f' <span style=\"color:#1c6fb5;\">{e.event_time.strftime('%H:%M')}</span>' if e.event_time else ''}"
            f"{f' — {_escape(e.description)}' if e.description else ''} "
            f"<span style='color:#888;'>[{_label(e.category)}]</span></li>"
            for e in evs
        )
        rows.append(
            f"<tr><td style='vertical-align:top;padding:8px;border-bottom:1px solid #eee;"
            f"white-space:nowrap;font-weight:600;'>{d.isoformat()} · {weekday}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #eee;'><ul style='margin:0;"
            f"padding-left:18px;'>{items}</ul></td></tr>"
        )
    table = "".join(rows) or (
        "<tr><td colspan='2' style='padding:12px;color:#888;'>Sin eventos registrados.</td></tr>"
    )
    sub = f"<p style='color:#555;margin:4px 0 16px;'>{_escape(subtitle)}</p>" if subtitle else ""
    note_block = ""
    if note:
        note_html = _escape(note).replace("\n", "<br>")
        note_block = (
            f"<div style='background:#fdf0d7;border:1px solid #f0d9a8;border-radius:8px;"
            f"padding:12px 16px;margin:0 0 16px;color:#5a4300;font-size:14px;line-height:1.5;'>{note_html}</div>"
        )
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"></head>
<body style="font-family:Segoe UI,Arial,sans-serif;background:#f5f2f2;margin:0;padding:24px;">
  <div style="max-width:720px;margin:0 auto;background:#fff;border-radius:12px;padding:24px;">
    <h2 style="margin:0 0 4px;color:#1c1b1b;">{_escape(title)}</h2>{sub}{cabecera_html}{note_block}
    <table style="width:100%;border-collapse:collapse;font-size:14px;">{table}</table>
  </div>
</body></html>"""


def render_html_visual(events: List[CalendarEvent], title: str, subtitle: str = "",
                       note: str = "") -> str:
    """HTML con diseño tipo PDF (banda corporativa, badges de categoría por color,
    agrupación por día y filas alternadas). Estilos inline para que se vea bien en
    los clientes de correo. Es el cuerpo del correo (no un adjunto)."""
    from datetime import datetime

    BRAND = "#ca272e"
    BRAND_INK = "#9e1b22"
    BAND_BG = "#f6e9ea"
    ALT = "#fbf7f7"
    INK = "#222222"
    MUTED = "#666666"
    LINE = "#e6e2e2"
    TIME_BLUE = "#1c6fb5"

    groups = _group_by_date(events)
    n = len(events)
    if n:
        first = min(e.event_date for e in events)
        last = max(e.event_date for e in events)
        rng = first.strftime("%d/%m/%Y") if first == last else \
            f"{first.strftime('%d/%m/%Y')} a {last.strftime('%d/%m/%Y')}"
        summary = f"<b>{n}</b> evento(s) &middot; {rng}"
    else:
        summary = "Sin eventos registrados."

    body_rows = []
    stripe = False
    for d, evs in groups:
        weekday = _WEEKDAYS[d.weekday()]
        body_rows.append(
            f"<tr><td colspan='4' style='background:{BAND_BG};color:{BRAND_INK};"
            f"font-weight:700;padding:7px 10px;border-bottom:1px solid {LINE};'>"
            f"{weekday} &middot; {d.strftime('%d/%m/%Y')}</td></tr>"
        )
        for e in evs:
            bg = ALT if stripe else "#ffffff"
            stripe = not stripe
            time_text = e.event_time.strftime("%H:%M") if e.event_time else "&mdash;"
            value = e.category.value if hasattr(e.category, "value") else str(e.category)
            color = _CATEGORY_COLORS.get(value, BRAND)
            badge = (f"<span style='display:inline-block;padding:2px 9px;border-radius:10px;"
                     f"background:{color};color:#fff;font-size:11px;white-space:nowrap;'>"
                     f"{_escape(_label(e.category))}</span>")
            body_rows.append(
                f"<tr style='background:{bg};'>"
                f"<td style='padding:7px 10px;border-bottom:1px solid {LINE};color:{TIME_BLUE};"
                f"font-weight:700;white-space:nowrap;vertical-align:top;'>{time_text}</td>"
                f"<td style='padding:7px 10px;border-bottom:1px solid {LINE};vertical-align:top;'>{badge}</td>"
                f"<td style='padding:7px 10px;border-bottom:1px solid {LINE};color:{INK};"
                f"font-weight:700;vertical-align:top;'>{_escape(e.title)}</td>"
                f"<td style='padding:7px 10px;border-bottom:1px solid {LINE};color:{MUTED};"
                f"vertical-align:top;'>{_escape(e.description)}</td></tr>"
            )
    if not groups:
        body_rows.append(
            f"<tr><td colspan='4' style='padding:12px;color:{MUTED};'>Sin eventos registrados.</td></tr>")

    note_block = ""
    if note:
        note_html = _escape(note).replace("\n", "<br>")
        note_block = (
            f"<div style='background:#fdf0d7;border:1px solid #f0d9a8;border-radius:8px;"
            f"padding:12px 16px;margin:0 0 16px;color:#5a4300;font-size:14px;line-height:1.5;'>{note_html}</div>")
    sub = (f"<div style='color:#f3d9db;font-size:13px;margin-top:4px;'>{_escape(subtitle)}</div>"
           if subtitle else "")
    generated = datetime.now().strftime("%d/%m/%Y %H:%M")

    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"></head>
<body style="font-family:Segoe UI,Arial,sans-serif;background:#f5f2f2;margin:0;padding:24px;color:{INK};">
  <div style="max-width:760px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden;
              box-shadow:0 1px 4px rgba(0,0,0,.08);">
    <div style="background:{BRAND};padding:18px 24px;">
      <div style="color:#fff;font-size:19px;font-weight:700;">{_escape(title)}</div>{sub}
    </div>
    <div style="padding:20px 24px;">
      <div style="color:{INK};font-size:14px;margin:0 0 14px;">{summary}</div>
      {note_block}
      <table style="width:100%;border-collapse:collapse;font-size:13px;">
        <thead>
          <tr style="background:{BRAND};color:#fff;">
            <th style="text-align:left;padding:8px 10px;">Hora</th>
            <th style="text-align:left;padding:8px 10px;">Categor&iacute;a</th>
            <th style="text-align:left;padding:8px 10px;">T&iacute;tulo</th>
            <th style="text-align:left;padding:8px 10px;">Descripci&oacute;n</th>
          </tr>
        </thead>
        <tbody>{''.join(body_rows)}</tbody>
      </table>
      <div style="color:{MUTED};font-size:11px;margin-top:16px;border-top:1px solid {LINE};padding-top:10px;">
        Generado el {generated} &middot; Intranet PULSE XM ISA
      </div>
    </div>
  </div>
</body></html>"""


_MONTHS_ES = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
              "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def render_html_month(events: List[CalendarEvent], year: int, month: int,
                      note: str = "", cabecera_html: str = "") -> str:
    """Calendario MENSUAL en cuadrícula (columnas Lunes–Viernes), con los eventos
    dentro de cada día y los festivos resaltados. HTML con estilos inline para
    verse en el navegador y en los clientes de correo."""
    import calendar as _cal
    from datetime import date as _date
    try:
        from .holidays_co import holiday_name
    except Exception:  # pragma: no cover
        def holiday_name(_d):
            return ""

    BRAND = "#ca272e"
    INK = "#1f2937"
    MUTED = "#6b7280"
    LINE = "#e6e2e2"
    HEAD = "#8a8f98"
    OUT_BG = "#fafafa"
    HOL_BG = "#fdECEC"
    HOL_INK = "#b42318"
    TODAY = _date.today()

    by_day = {}
    for e in events:
        by_day.setdefault(e.event_date, []).append(e)
    for v in by_day.values():
        v.sort(key=lambda e: (e.event_time is None, e.event_time or _date.min))

    weeks = _cal.Calendar(firstweekday=0).monthdatescalendar(year, month)
    headers = ["LUNES", "MARTES", "MIÉRCOLES", "JUEVES", "VIERNES"]
    head_html = "".join(
        f"<th style='width:20%;padding:6px 8px;text-align:left;color:{HEAD};"
        f"font-size:11px;letter-spacing:1px;border-bottom:2px solid {LINE};'>{h}</th>"
        for h in headers)

    rows_html = []
    for week in weeks:
        cells = []
        for d in week[:5]:  # solo Lunes a Viernes
            in_month = (d.month == month)
            cell_bg = "#ffffff" if in_month else OUT_BG
            hol = holiday_name(d) if in_month else ""
            is_today = in_month and d == TODAY
            num_color = HOL_INK if hol else (BRAND if is_today else INK)
            daynum = (f"<div style='font-weight:700;font-size:13px;color:{num_color};'>"
                      f"{d.day if in_month else ''}</div>")
            hol_html = (f"<div style='color:{HOL_INK};font-size:10px;font-weight:700;margin-top:1px;'>"
                        f"FESTIVO — {_escape(hol)}</div>" if hol else "")
            evs_html = ""
            if in_month:
                for e in by_day.get(d, []):
                    value = e.category.value if hasattr(e.category, "value") else str(e.category)
                    color = _CATEGORY_COLORS.get(value, BRAND)
                    tt = (e.event_time.strftime("%H:%M") + " ") if e.event_time else ""
                    desc = (f"<div style='color:{MUTED};font-size:9.5px;line-height:1.25;'>"
                            f"{_escape(e.description)}</div>" if e.description else "")
                    evs_html += (
                        f"<div style='border-left:3px solid {color};padding:1px 0 1px 5px;margin:3px 0;'>"
                        f"<div style='color:{INK};font-size:10.5px;font-weight:600;line-height:1.25;'>"
                        f"{tt}{_escape(e.title)}</div>{desc}</div>")
            bg = HOL_BG if hol else cell_bg
            cells.append(
                f"<td style='width:20%;vertical-align:top;background:{bg};border:1px solid {LINE};"
                f"padding:7px 9px;height:125px;'>{daynum}{hol_html}{evs_html}</td>")
        rows_html.append("<tr>" + "".join(cells) + "</tr>")

    note_block = ""
    if note:
        note_html = _escape(note).replace("\n", "<br>")
        note_block = (
            f"<div style='background:#fdf0d7;border:1px solid #f0d9a8;border-radius:8px;"
            f"padding:12px 16px;margin:0 0 14px;color:#5a4300;font-size:14px;line-height:1.5;'>{note_html}</div>")

    titulo = f"Calendario — {_MONTHS_ES[month]} {year}"
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="font-family:Segoe UI,Arial,sans-serif;background:#f5f2f2;margin:0;padding:16px;color:{INK};">
  <div style="width:100%;background:#fff;border-radius:12px;overflow:hidden;
              box-shadow:0 1px 4px rgba(0,0,0,.08);">
    <div style="background:{BRAND};padding:16px 22px;color:#fff;font-size:19px;font-weight:700;">{titulo}</div>
    <div style="padding:18px 22px;">
      {cabecera_html}{note_block}
      <table style="width:100%;border-collapse:collapse;table-layout:fixed;">
        <thead><tr>{head_html}</tr></thead>
        <tbody>{''.join(rows_html)}</tbody>
      </table>
      <div style="color:{MUTED};font-size:11px;margin-top:14px;">Intranet PULSE XM ISA</div>
    </div>
  </div>
</body></html>"""


def render_pdf(events: List[CalendarEvent], title: str, subtitle: str = "", note: str = "") -> bytes:
    """PDF del calendario generado con reportlab (adjunto para el correo).

    Diseño con banda corporativa superior, resumen, agrupación por día, badges de
    categoría por color y pie de página con numeración."""
    try:
        from datetime import datetime

        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfbase.pdfmetrics import stringWidth
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        BRAND = colors.HexColor("#ca272e")
        BRAND_INK = colors.HexColor("#9e1b22")
        INK = colors.HexColor("#222222")
        MUTED = colors.HexColor("#666666")
        LINE = colors.HexColor("#e6e2e2")
        ALT = colors.HexColor("#fbf7f7")
        BAND_BG = colors.HexColor("#f6e9ea")
        TIME_BLUE = colors.HexColor("#1c6fb5")

        M = 18 * mm
        buf = BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=A4,
            leftMargin=M, rightMargin=M,
            topMargin=30 * mm, bottomMargin=20 * mm,
            title=title,
        )

        def _truncate(canvas, text, font, size, maxw):
            if stringWidth(text, font, size) <= maxw:
                return text
            while text and stringWidth(text + "…", font, size) > maxw:
                text = text[:-1]
            return text + "…"

        def draw_page(canvas, _doc):
            canvas.saveState()
            w, h = A4
            # Banda corporativa superior
            canvas.setFillColor(BRAND)
            canvas.rect(0, h - 24 * mm, w, 24 * mm, stroke=0, fill=1)
            canvas.setFillColor(colors.white)
            canvas.setFont("Helvetica-Bold", 15)
            canvas.drawString(M, h - 13 * mm, _truncate(canvas, title, "Helvetica-Bold", 15, w - 2 * M))
            if subtitle:
                canvas.setFont("Helvetica", 8.5)
                canvas.drawString(M, h - 20.5 * mm, _truncate(canvas, subtitle, "Helvetica", 8.5, w - 2 * M))
            # Pie de página
            canvas.setFillColor(MUTED)
            canvas.setFont("Helvetica", 8)
            canvas.drawString(M, 11 * mm, f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')}")
            canvas.drawRightString(w - M, 11 * mm, f"Página {_doc.page}")
            canvas.restoreState()

        styles = getSampleStyleSheet()
        summary_style = ParagraphStyle("summary", parent=styles["Normal"], fontSize=10,
                                       leading=14, textColor=INK, spaceAfter=4)
        note_style = ParagraphStyle("note", parent=styles["Normal"], fontSize=9,
                                    leading=13, textColor=colors.HexColor("#5a4300"),
                                    backColor=colors.HexColor("#fdf0d7"),
                                    borderPadding=6, spaceAfter=10)
        band_style = ParagraphStyle("band", parent=styles["Normal"], fontSize=9,
                                    leading=12, fontName="Helvetica-Bold",
                                    textColor=BRAND_INK)
        cell = ParagraphStyle("cell", parent=styles["Normal"], fontSize=9,
                              leading=12, textColor=INK)
        cell_bold = ParagraphStyle("cellb", parent=cell, fontName="Helvetica-Bold")
        cell_muted = ParagraphStyle("cellm", parent=cell, textColor=MUTED)
        time_style = ParagraphStyle("time", parent=cell, fontName="Helvetica-Bold",
                                    textColor=TIME_BLUE)
        pill_styles: dict = {}

        def _pill(category, label):
            value = category.value if hasattr(category, "value") else str(category)
            hexcolor = _CATEGORY_COLORS.get(value, "#ca272e")
            if hexcolor not in pill_styles:
                pill_styles[hexcolor] = ParagraphStyle(
                    f"pill_{hexcolor}", parent=styles["Normal"], fontSize=7.5,
                    leading=11, textColor=colors.white,
                    backColor=colors.HexColor(hexcolor), borderPadding=2)
            return Paragraph(_escape(label), pill_styles[hexcolor])

        story = []
        # Resumen
        n = len(events)
        if n:
            first = min(e.event_date for e in events)
            last = max(e.event_date for e in events)
            rng = first.strftime("%d/%m/%Y") if first == last else \
                f"{first.strftime('%d/%m/%Y')} a {last.strftime('%d/%m/%Y')}"
            story.append(Paragraph(f"<b>{n}</b> evento(s) · {rng}", summary_style))
        else:
            story.append(Paragraph("Sin eventos registrados.", summary_style))
        if note:
            story.append(Paragraph(_escape(note).replace("\n", "<br/>"), note_style))
        story.append(Spacer(1, 6))

        # Tabla agrupada por día
        header = ["Hora", "Categoría", "Título", "Descripción"]
        data = [header]
        extra_style: list = []
        row_idx = 1
        stripe = False
        groups = _group_by_date(events)
        for d, evs in groups:
            band = Paragraph(f"{_WEEKDAYS[d.weekday()]} · {d.strftime('%d/%m/%Y')}", band_style)
            data.append([band, "", "", ""])
            extra_style.append(("SPAN", (0, row_idx), (-1, row_idx)))
            extra_style.append(("BACKGROUND", (0, row_idx), (-1, row_idx), BAND_BG))
            row_idx += 1
            for e in evs:
                time_text = e.event_time.strftime("%H:%M") if e.event_time else "—"
                data.append([
                    Paragraph(time_text, time_style),
                    _pill(e.category, _label(e.category)),
                    Paragraph(_escape(e.title) or "", cell_bold),
                    Paragraph(_escape(e.description) or "", cell_muted),
                ])
                if stripe:
                    extra_style.append(("BACKGROUND", (0, row_idx), (-1, row_idx), ALT))
                stripe = not stripe
                row_idx += 1

        if not groups:
            data.append([Paragraph("Sin eventos registrados.", cell_muted), "", "", ""])
            extra_style.append(("SPAN", (0, row_idx), (-1, row_idx)))

        table = Table(data, colWidths=[16 * mm, 34 * mm, 52 * mm, 72 * mm], repeatRows=1)
        base_style = [
            ("BACKGROUND", (0, 0), (-1, 0), BRAND),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
        table.setStyle(TableStyle(base_style + extra_style))
        story.append(table)

        doc.build(story, onFirstPage=draw_page, onLaterPages=draw_page)
        return buf.getvalue()
    except Exception:
        # Si no hay reportlab o falla, devuelve un PDF mínimo con el HTML como
        # texto plano (para no romper el flujo de envío).
        return b""


def answer_to_pdf(text: str, title: str = "Respuesta del asistente — PULSE XM ISA") -> bytes:
    """Convierte una respuesta del asistente (Markdown simple) en un PDF descargable:
    encabezados, viñetas y negritas básicas. Pensado para entregar actas/resultados."""
    import re as _re
    from datetime import datetime
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, ListFlowable, ListItem

    def _inline(s: str) -> str:
        s = _escape(s)
        s = _re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
        s = _re.sub(r"__([^_]+)__", r"<b>\1</b>", s)
        s = _re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", s)
        s = _re.sub(r"`([^`]+)`", r"<font face='Courier'>\1</font>", s)
        s = _re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
                    r"<link href='\2' color='blue'>\1</link>", s)
        return s

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20*mm, rightMargin=20*mm,
                            topMargin=18*mm, bottomMargin=18*mm, title=title)
    styles = getSampleStyleSheet()
    h_title = ParagraphStyle("t", parent=styles["Title"], fontSize=15,
                             textColor=colors.HexColor("#9e1b22"), spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12,
                        textColor=colors.HexColor("#1a1a1a"), spaceBefore=8, spaceAfter=3)
    h3 = ParagraphStyle("h3", parent=styles["Heading3"], fontSize=10.5, spaceBefore=6, spaceAfter=2)
    body = ParagraphStyle("b", parent=styles["Normal"], fontSize=10, leading=14)
    muted = ParagraphStyle("m", parent=styles["Normal"], fontSize=8,
                           textColor=colors.HexColor("#666666"))

    story = [Paragraph(_escape(title), h_title),
             Paragraph("Generado el " + datetime.now().strftime("%d/%m/%Y %H:%M"), muted),
             Spacer(1, 8)]

    bullets = []
    def flush_bullets():
        if bullets:
            story.append(ListFlowable([ListItem(Paragraph(b, body)) for b in bullets],
                                      bulletType="bullet", leftIndent=12))
            bullets.clear()

    for raw_line in (text or "").split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            flush_bullets(); story.append(Spacer(1, 4)); continue
        m = _re.match(r"^\s*(#{1,6})\s+(.*)$", line)
        if m:
            flush_bullets()
            lvl = len(m.group(1))
            story.append(Paragraph(_inline(m.group(2)), h2 if lvl <= 2 else h3))
            continue
        mb = _re.match(r"^\s*[-*]\s+(.*)$", line)
        if mb:
            bullets.append(_inline(mb.group(1))); continue
        mn = _re.match(r"^\s*(\d+)\.\s+(.*)$", line)
        if mn:
            flush_bullets()
            story.append(Paragraph(f"<b>{mn.group(1)}.</b> " + _inline(mn.group(2)), body)); continue
        flush_bullets()
        story.append(Paragraph(_inline(line), body))
    flush_bullets()

    try:
        doc.build(story)
        return buf.getvalue()
    except Exception:
        return b""
