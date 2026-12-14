"""Файлы из ответа модели: docx / pdf / xlsx / csv / txt / md / html / json / код.
Модель отдаёт текст в простом формате, а сборка — наша (так надёжнее, чем просить её писать бинарные файлы)."""
import csv
import io
import os
import re

SYSTEM = (
    "You create the CONTENT of a file for the user. Reply in exactly this format and nothing else:\n"
    "FILENAME: <short_name.ext>\n<file content>\n"
    "Pick the extension that fits the request: docx, pdf, xlsx, csv, txt, md, html, json, py, js, etc. "
    "For docx/pdf/md/txt write Markdown (# headings, - bullets, plain paragraphs). "
    "For xlsx and csv write CSV rows only (first row = header), comma separated, quote cells with commas. "
    "For code/html/json write the raw file text with no code fences. Write in the user's language.")

_FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:\\Windows\\Fonts\\arial.ttf",
          "C:\\Windows\\Fonts\\segoeui.ttf", "/Library/Fonts/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
          "/usr/share/fonts/TTF/DejaVuSans.ttf")


def parse(reply):
    """→ (filename, content). Имя чистим от опасных символов."""
    m = re.match(r"\s*FILENAME:\s*(\S+)\s*\n(.*)", reply, re.S)
    name, body = (m.group(1), m.group(2)) if m else ("result.txt", reply)
    name = re.sub(r"[^\w.\-]", "_", os.path.basename(name))[:60] or "result.txt"
    if "." not in name:
        name += ".txt"
    body = re.sub(r"^```\w*\n|\n```\s*$", "", body.strip())
    return name, body


def _docx(body):
    from docx import Document
    d = Document()
    for line in body.splitlines():
        s = line.rstrip()
        if not s:
            continue
        h = re.match(r"^(#{1,3})\s+(.*)", s)
        if h:
            d.add_heading(h.group(2), level=len(h.group(1)))
        elif re.match(r"^\s*[-*]\s+", s):
            d.add_paragraph(re.sub(r"^\s*[-*]\s+", "", s), style="List Bullet")
        else:
            d.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", s))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _pdf(body):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    font = next((f for f in _FONTS if os.path.exists(f)), None)
    if not font:
        raise RuntimeError("не найден шрифт с кириллицей для PDF (попроси docx)")
    pdfmetrics.registerFont(TTFont("UI", font))
    base = getSampleStyleSheet()["BodyText"]
    body_st = ParagraphStyle("b", parent=base, fontName="UI", fontSize=11, leading=15)
    h_st = ParagraphStyle("h", parent=body_st, fontSize=16, leading=20, spaceBefore=8, spaceAfter=4)
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    flow = []
    for line in body.splitlines():
        s = line.rstrip()
        if not s:
            flow.append(Spacer(1, 6))
            continue
        h = re.match(r"^#{1,3}\s+(.*)", s)
        if h:
            flow.append(Paragraph(esc(h.group(1)), h_st))
        else:
            s = re.sub(r"^\s*[-*]\s+", "• ", esc(s))
            flow.append(Paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", s), body_st))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build(flow)
    return buf.getvalue()


def _xlsx(body):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    for row in csv.reader(io.StringIO(body)):
        ws.append([_num(c) for c in row])
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(50, max(10, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(v):
    try:
        return int(v) if re.fullmatch(r"-?\d+", v.strip()) else float(v) if re.fullmatch(r"-?\d+\.\d+", v.strip()) else v
    except ValueError:
        return v


def build(reply):
    """→ (filename, bytes). Если нужная библиотека не установлена — даёт текстовую версию."""
    name, body = parse(reply)
    ext = name.rsplit(".", 1)[-1].lower()
    try:
        if ext == "docx":
            return name, _docx(body)
        if ext == "pdf":
            return name, _pdf(body)
        if ext in ("xlsx", "xls"):
            return name.rsplit(".", 1)[0] + ".xlsx", _xlsx(body)
    except ImportError:
        name = name.rsplit(".", 1)[0] + (".csv" if ext.startswith("xls") else ".md")
    return name, body.encode("utf-8")
