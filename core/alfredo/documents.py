"""Documents Alfred makes: the model writes Markdown, this turns it into a designed PDF, a Word file or an Excel
workbook. Small models write good content and poor layout code, so the layout lives here, once.

PDF: Markdown -> HTML in Alfred's template (cover, header, page numbers, tables, notes, code) -> WeasyPrint.
Persian text gets right-to-left pages and the Vazirmatn font that ships with the app (ui/fonts).
Word: the same Markdown as headings, paragraphs, lists, tables and code, right-to-left where Persian.
Excel: every Markdown table becomes a sheet (named after the heading above it), numbers stay numbers.
"""
from __future__ import annotations

import html
import os
import re
import time
from pathlib import Path

KINDS = ("pdf", "docx", "xlsx")
FA = re.compile(r"[\u0600-\u06FF]")
LATIN = re.compile(r"[A-Za-z]")


def ui_dir() -> Path:
    return Path(os.environ.get("ALFREDO_UI") or Path(__file__).resolve().parents[2] / "ui")


def persian(text: str) -> bool:
    return len(FA.findall(text)) > len(LATIN.findall(text))


def out_path(folder: Path, title: str, kind: str, name: str = "") -> Path:
    base = re.sub(r"[^\w\u0600-\u06FF .()-]+", "", (name or title or "document").strip())[:80].strip(" .") or "document"
    base = re.sub(r"\.(pdf|docx|xlsx)$", "", base, flags=re.I)
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{base}.{kind}"
    n = 2
    while p.exists():
        p = folder / f"{base} ({n}).{kind}"
        n += 1
    return p


def make(kind: str, title: str, content: str, folder: Path, subtitle: str = "", author: str = "", name: str = "",
         base: Path | None = None) -> Path:
    kind = kind.lower().strip(".")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not (content or "").strip():
        raise ValueError("content is empty")
    path = out_path(folder, title, kind, name)
    {"pdf": pdf, "docx": docx, "xlsx": xlsx}[kind](path, title, content, subtitle, author, base)
    return path


# ---------- PDF ----------
CSS = """
@font-face { font-family: VazirArabic; src: url('{fonts}/vazirmatn-arabic.woff2') format('woff2');
  unicode-range: U+0600-06FF, U+0750-077F, U+08A0-08FF, U+200C-200F, U+FB50-FDFF, U+FE70-FEFF; }
@font-face { font-family: VazirLatin; src: url('{fonts}/vazirmatn-latin.woff2') format('woff2');
  unicode-range: U+0000-024F, U+2000-206F, U+20AC, U+2122, U+2190-21FF, U+2212; }
@page {
  direction: ltr;
  size: A4; margin: 22mm 18mm 20mm 18mm;
  @top-left { content: string(doctitle); font: 8pt VazirLatin, VazirArabic, sans-serif; color: #8a93a3; }
  @top-right { content: string(docdate); font: 8pt VazirLatin, VazirArabic, sans-serif; color: #8a93a3; }
  @bottom-center { content: counter(page) " / " counter(pages); font: 8pt VazirLatin, VazirArabic, sans-serif; color: #8a93a3; }
}
@page :first { margin-top: 0; @top-left { content: none } @top-right { content: none } }
html { font-family: VazirLatin, VazirArabic, "Noto Sans", sans-serif; font-size: 10.5pt; line-height: 1.65; color: #1d2330; }
.cover { height: 74mm; margin: 0 -18mm 12mm; padding: 28mm 18mm 8mm; background: #0f1a2e; color: #f4f1e8;
         border-bottom: 3mm solid #e0a83a; }
.cover h1 { string-set: doctitle content(); font-size: 25pt; line-height: 1.25; margin: 0 0 4mm; color: #fff; border: 0; padding: 0; }
.cover .sub { font-size: 12pt; color: #c9cfdb; margin: 0 0 8mm; }
.cover .meta { font-size: 9pt; color: #9aa5b8; }
.cover .meta span { string-set: docdate content(); unicode-bidi: isolate; }
h1 { font-size: 17pt; color: #0f1a2e; margin: 9mm 0 3mm; padding-bottom: 1.5mm; border-bottom: 0.6mm solid #e0a83a; }
h2 { font-size: 13.5pt; color: #0f1a2e; margin: 7mm 0 2mm; }
h3 { font-size: 11.5pt; color: #33405a; margin: 5mm 0 1.5mm; }
h1, h2, h3 { page-break-after: avoid; line-height: 1.3; }
p { margin: 0 0 2.6mm; }
ul, ol { margin: 0 0 3mm; padding-inline-start: 6mm; } li { margin: 0.6mm 0; }
strong { color: #0f1a2e; }
a { color: #1f5fbf; text-decoration: none; }
table { width: 100%; border-collapse: collapse; margin: 3mm 0 5mm; font-size: 9.5pt; page-break-inside: auto; }
thead { display: table-header-group; }
th { background: #0f1a2e; color: #fff; font-weight: 600; text-align: start; padding: 2mm 2.5mm; }
td { padding: 1.8mm 2.5mm; border-bottom: 0.25mm solid #dde2ea; vertical-align: top; }
tr:nth-child(even) td { background: #f5f7fa; }
tr { page-break-inside: avoid; }
blockquote { margin: 3mm 0 4mm; padding: 2.5mm 4mm; background: #fdf6e7; border-inline-start: 1.2mm solid #e0a83a; color: #4a3a17; }
blockquote p:last-child { margin: 0; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8.8pt; background: #eef1f5; padding: 0.3mm 1mm; border-radius: 1mm; direction: ltr; unicode-bidi: embed; }
pre { background: #0f1a2e; color: #e6e9ef; padding: 3mm 4mm; border-radius: 1.5mm; font-size: 8.5pt; line-height: 1.5;
      white-space: pre-wrap; direction: ltr; text-align: left; page-break-inside: avoid; }
pre code { background: none; color: inherit; padding: 0; }
hr { border: 0; border-top: 0.3mm solid #dde2ea; margin: 5mm 0; }
img { max-width: 100%; }
.ok, .warn, .bad { font-family: "DejaVu Sans", "Noto Sans Symbols 2", "Noto Sans", sans-serif; }
.ok { color: #1c7c4a; font-weight: 600; } .warn { color: #a86a00; font-weight: 600; } .bad { color: #b3261e; font-weight: 600; }
"""


BLOCK_START = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|\||#{1,6}\s|>|```)")


def tidy(content: str) -> str:
    """A blank line before a list, table, heading or quote that follows a paragraph line: models often leave it
    out, and Markdown then runs the list into the paragraph."""
    out, prev, fence = [], "", False
    for line in content.replace("\r", "").split("\n"):
        if line.strip().startswith("```"):
            fence = not fence
        m, pm = BLOCK_START.match(line), BLOCK_START.match(prev)
        same = m and pm and m.group(1)[0] == pm.group(1)[0] and m.group(1)[0] in "-*+|>0123456789"
        if not fence and m and prev.strip() and not same:
            out.append("")
        out.append(line)
        prev = line
    return "\n".join(out)


def md_html(content: str) -> str:
    import markdown
    content = tidy(content)
    body = markdown.markdown(content, extensions=["tables", "fenced_code", "sane_lists"], output_format="html5")
    # Status marks get colour: [ok] [warn] [bad]
    return re.sub(r"\[(ok|warn|bad)\]", lambda m: f'<span class="{m[1]}">●</span>', body)


def pdf(path: Path, title: str, content: str, subtitle: str, author: str, base: Path | None) -> None:
    import weasyprint
    fa = persian(title + content)
    when = time.strftime("%Y-%m-%d %H:%M")
    meta = " · ".join(x for x in (f"<bdi>{html.escape(author)}</bdi>" if author else "", f'<span dir="ltr">{when}</span>') if x)
    doc = f"""<!doctype html><html lang="{'fa' if fa else 'en'}" dir="{'rtl' if fa else 'ltr'}"><head><meta charset="utf-8">
<style>{CSS.replace('{fonts}', (ui_dir() / 'fonts').resolve().as_uri())}</style></head><body>
<section class="cover"><h1>{html.escape(title)}</h1>{f'<p class="sub">{html.escape(subtitle)}</p>' if subtitle else ''}<p class="meta">{meta}</p></section>
{md_html(content)}</body></html>"""
    weasyprint.HTML(string=doc, base_url=str(base or path.parent)).write_pdf(str(path))


# ---------- Markdown, read simply (for Word and Excel) ----------
INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def blocks(content: str):
    """Markdown as ('h', level, text) | ('p', text) | ('li', ordered, text) | ('table', rows) | ('code', text) | ('quote', text)."""
    lines = tidy(content).split("\n")
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            yield ("code", "\n".join(lines[i + 1:j]))
            i = j + 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            yield ("h", len(m[1]), m[2].strip())
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            rows = [_cells(s)]
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(_cells(lines[j]))
                j += 1
            yield ("table", rows)
            i = j
            continue
        m = re.match(r"^([-*+]|\d+[.)])\s+(.*)$", s)
        if m:
            yield ("li", m[1][0].isdigit(), m[2])
            i += 1
            continue
        if s.startswith(">"):
            yield ("quote", s.lstrip("> ").strip())
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,})$", s):
            i += 1
            continue
        para = [s]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|```)", lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        yield ("p", " ".join(para))


# ---------- Word ----------
def _runs(par, text: str) -> None:
    text = re.sub(r"\[(ok|warn|bad)\]", lambda m: {"ok": "✓", "warn": "!", "bad": "✗"}[m[1]], text)
    for piece in INLINE.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            par.add_run(piece[2:-2]).bold = True
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            par.add_run(piece[1:-1]).font.name = "DejaVu Sans Mono"
        elif piece.startswith("*") and piece.endswith("*") and len(piece) > 2:
            par.add_run(piece[1:-1]).italic = True
        else:
            par.add_run(piece)


def _rtl(par) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    bidi = OxmlElement("w:bidi")
    bidi.set(qn("w:val"), "1")
    par._p.get_or_add_pPr().append(bidi)
    for r in par.runs:
        el = OxmlElement("w:rtl")
        el.set(qn("w:val"), "1")
        r._r.get_or_add_rPr().append(el)


def docx(path: Path, title: str, content: str, subtitle: str, author: str, base: Path | None) -> None:
    import docx as d
    from docx.shared import Pt, RGBColor
    fa = persian(title + content)
    doc = d.Document()
    doc.styles["Normal"].font.name = "Vazirmatn"
    doc.styles["Normal"].font.size = Pt(11)
    pars = [doc.add_heading(title, 0)]
    for x in (subtitle, " · ".join(x for x in (author, time.strftime("%Y-%m-%d")) if x)):
        if x:
            p = doc.add_paragraph(x)
            p.runs[0].font.color.rgb = RGBColor(0x5a, 0x66, 0x7a)
            pars.append(p)
    for b in blocks(content):
        if b[0] == "h":
            pars.append(doc.add_heading(b[2], min(b[1], 4)))
        elif b[0] in ("p", "li", "quote"):
            style = {"p": None, "quote": "Intense Quote"}.get(b[0]) if b[0] != "li" else ("List Number" if b[1] else "List Bullet")
            p = doc.add_paragraph(style=style)
            _runs(p, b[-1])
            pars.append(p)
        elif b[0] == "code":
            r = doc.add_paragraph().add_run(b[1])
            r.font.name, r.font.size = "DejaVu Sans Mono", Pt(9)
        elif b[0] == "table":
            rows = b[1]
            width = max(len(r) for r in rows)
            tbl = doc.add_table(rows=len(rows), cols=width)
            tbl.style = "Light Grid Accent 1"
            for ri, row in enumerate(rows):
                for ci in range(width):
                    par = tbl.cell(ri, ci).paragraphs[0]
                    _runs(par, row[ci] if ci < len(row) else "")
                    if ri == 0:
                        for r in par.runs:
                            r.bold = True
                    if fa:
                        _rtl(par)
    if fa:
        for p in pars:
            _rtl(p)
    doc.save(str(path))


# ---------- Excel ----------
def _value(s: str):
    s = s.strip().replace("**", "")
    t = s.replace(",", "").replace("٬", "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if re.fullmatch(r"-?\d+\.\d+", t):
        return float(t)
    if re.fullmatch(r"-?\d+(\.\d+)?%", t):
        return float(t[:-1]) / 100
    return s


def xlsx(path: Path, title: str, content: str, subtitle: str, author: str, base: Path | None) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    fa = persian(title + content)
    wb = Workbook()
    wb.remove(wb.active)
    heading, used = title, set()
    for b in blocks(content):
        if b[0] == "h":
            heading = b[2]
            continue
        if b[0] != "table":
            continue
        name = re.sub(r"[\[\]:*?/\\]", "", heading)[:28] or "Sheet"
        n, first = 2, name
        while name in used:
            name = f"{first[:25]} {n}"
            n += 1
        used.add(name)
        ws = wb.create_sheet(name)
        ws.sheet_view.rightToLeft = fa
        for ri, row in enumerate(b[1], 1):
            for ci, cell in enumerate(row, 1):
                v = _value(cell) if ri > 1 else cell.replace("**", "")
                c = ws.cell(ri, ci, v)
                if isinstance(v, float) and cell.strip().endswith("%"):
                    c.number_format = "0.0%"
                if ri == 1:
                    c.font = Font(bold=True, color="FFFFFF")
                    c.fill = PatternFill("solid", fgColor="0F1A2E")
                    c.alignment = Alignment(vertical="center")
        for ci in range(1, max(len(r) for r in b[1]) + 1):
            longest = max(len(str(r[ci - 1])) if ci - 1 < len(r) else 0 for r in b[1])
            ws.column_dimensions[get_column_letter(ci)].width = min(60, max(10, longest + 2))
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    if not wb.sheetnames:
        raise ValueError("an Excel file needs at least one Markdown table in content")
    wb.save(str(path))
