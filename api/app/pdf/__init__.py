import io
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    Flowable,
    KeepInFrame,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)


class PdfError(ValueError):
    pass


# pdfium is not thread-safe, and both the worker threads and the API threadpool use it. Operations here are
# seconds at most (model calls take minutes), so one global lock is cheap. It also covers reportlab's global state.
_lock = threading.Lock()

# DejaVu Sans (Bitstream Vera licence, see fonts/LICENSE) covers Latin, Greek, Cyrillic and maths symbols, which
# reportlab's built-in Helvetica (Latin-1 only) does not: feedback such as "x ≤ θ → √2" must survive the export.
_FONT_DIR = Path(__file__).parent / "fonts"
_REGULAR_TTF = _FONT_DIR / "DejaVuSans.ttf"
_BOLD_TTF = _FONT_DIR / "DejaVuSans-Bold.ttf"
pdfmetrics.registerFont(TTFont("DejaVu", str(_REGULAR_TTF)))
pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(_BOLD_TTF)))
pdfmetrics.registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold", italic="DejaVu", boldItalic="DejaVu-Bold")

_ERR_PASSWORD = getattr(pdfium_raw, "FPDF_ERR_PASSWORD", 4)


@contextmanager
def _open(data: bytes) -> Iterator[pdfium.PdfDocument]:
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        if getattr(e, "err_code", None) == _ERR_PASSWORD:
            raise PdfError("PDF is password protected") from e
        raise PdfError(f"Not a readable PDF: {e}") from e
    except Exception as e:
        raise PdfError(f"Not a readable PDF: {e}") from e
    try:
        if len(doc) == 0:
            raise PdfError("PDF has no pages")
        yield doc
    finally:
        doc.close()


_FILE_ID = re.compile(rb"/ID\s*\[\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\]")


def _save(doc: pdfium.PdfDocument) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    # pdfium puts a random second half in the trailer /ID on every save. Output must be byte-for-byte repeatable (the
    # Moodle export announces a ZIP entry's size from one render and serves another), so pin it to the first half
    # (same length, and the trailer lies beyond every offset the xref table records).
    return _FILE_ID.sub(lambda m: m.group(0).replace(m.group(2), m.group(1)) if len(m.group(1)) == len(m.group(2)) else m.group(0), buf.getvalue())


def page_count(data: bytes) -> int:
    with _lock, _open(data) as doc:
        return len(doc)


def extract_ranges(data: bytes, ranges: list[tuple[int, int]]) -> list[bytes]:
    """Cut a combined scan into one PDF per (first_page, last_page) range, 1-based and inclusive.

    Ranges may leave gaps (cover sheets, blank pages) but must not overlap.
    """
    with _lock, _open(data) as doc:
        n = len(doc)
        last_end = 0
        for first, last in sorted(ranges):
            if first < 1 or last < first or last > n:
                raise PdfError(f"Page range {first}-{last} is invalid for a {n}-page PDF")
            if first <= last_end:
                raise PdfError(f"Page range {first}-{last} overlaps another range")
            last_end = last
        parts = []
        for first, last in ranges:
            part = pdfium.PdfDocument.new()
            try:
                part.import_pages(doc, list(range(first - 1, last)))
                parts.append(_save(part))
            finally:
                part.close()
        return parts


def _render(page: pdfium.PdfPage, dpi: int) -> Image.Image:
    # render() honours the page's /Rotate, so the image matches what a viewer shows.
    return page.render(scale=dpi / 72).to_pil().convert("RGB")


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_pages(data: bytes, dpi: int = 150) -> list[bytes]:
    """Return each page as PNG bytes (used by the worker before calling the grader).

    A list rather than a generator so the lock is never held across a caller's yield point.
    """
    with _lock, _open(data) as doc:
        return [_png(_render(doc[i], dpi)) for i in range(len(doc))]


def render_page(data: bytes, index: int, dpi: int = 110, jpeg_quality: int | None = None) -> bytes:
    """Return a single 1-based page as PNG bytes, or as JPEG when `jpeg_quality` is given (far smaller)."""
    with _lock, _open(data) as doc:
        if index < 1 or index > len(doc):
            raise PdfError(f"Page {index} is invalid for a {len(doc)}-page PDF")
        img = _render(doc[index - 1], dpi)
        if not jpeg_quality:
            return _png(img)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg_quality)
        return buf.getvalue()


@dataclass(frozen=True)
class QuestionComment:
    question_number: str
    score: float | None
    max_points: float
    feedback: str


_INK = HexColor("#0f172a")
_SLATE = HexColor("#334155")
_MUTED = HexColor("#64748b")


def _style(name: str, size: float, color: Color = _INK, bold: bool = False, leading: float | None = None, **kw) -> ParagraphStyle:
    return ParagraphStyle(
        name, fontName="DejaVu-Bold" if bold else "DejaVu", fontSize=size, leading=leading or size * 1.3, textColor=color, **kw
    )


def _text(value: str) -> str:
    """Escape for a reportlab Paragraph, keeping line breaks."""
    return escape(value).replace("\r\n", "\n").replace("\n", "<br/>")


class _Card(Flowable):
    """One comment: white box, light border, darker bar on the left."""

    PAD_X, PAD_Y, BAR = 8.0, 6.0, 3.0
    _head = _style("card-head", 9.5, bold=True, leading=12.8, spaceAfter=3)
    _body = _style("card-body", 9.5, _SLATE, leading=12.8)

    def __init__(self, c: QuestionComment):
        super().__init__()
        score = "–" if c.score is None else f"{c.score:g}"
        header = f"Q{escape(c.question_number)} — {score} / {c.max_points:g} pts"
        body = _text(c.feedback) if c.feedback.strip() else f'<font color="{_MUTED.hexval()}">(No comment)</font>'
        self.paras = [Paragraph(header, self._head), Paragraph(body, self._body)]

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        inner = availWidth - 2 * self.PAD_X - self.BAR
        self.height = 2 * self.PAD_Y + sum(p.wrap(inner, 1e6)[1] + p.style.spaceAfter for p in self.paras)
        return self.width, self.height

    def draw(self):
        c = self.canv
        c.setFillColor(white)
        c.setStrokeColor(HexColor("#cbd5e1"))
        c.setLineWidth(1)
        c.rect(0, 0, self.width, self.height, fill=1, stroke=1)
        c.setFillColor(_MUTED)
        c.rect(0, 0, self.BAR, self.height, fill=1, stroke=0)
        y = self.height - self.PAD_Y
        for p in self.paras:
            h = p.height
            p.drawOn(c, self.BAR + self.PAD_X, y - h)
            y -= h + p.style.spaceAfter


def annotate_pdf(data: bytes, page_comments: dict[int, list[QuestionComment]], margin_w: float = 240.0) -> bytes:
    """Extend pages to the right and render question comments in the added margin.

    Nothing on the original answer sheet is obscured or rescaled, and it stays vector/text: reportlab draws the
    margin pages, then each original page is placed on its margin page as a form XObject.
    """
    if not any(page_comments.values()):
        return data

    pad = 12.0
    box_w = margin_w - 2 * pad
    with _lock, _open(data) as src:
        # pdfium's page size is the shown one (/Rotate applied), like the app's page images.
        shown = [src[i].get_size() for i in range(len(src))]
        layouts = []  # per page: (comment cards, destination height)
        for idx, (_, orig_h) in enumerate(shown, start=1):
            cards = [_Card(c) for c in page_comments.get(idx, [])]
            heights = [card.wrap(box_w, 1e6)[1] for card in cards]
            needed = sum(heights) + 8.0 * max(0, len(cards) - 1) + 2 * pad if cards else 0.0
            layouts.append((cards, heights, max(orig_h, needed)))

        buf = io.BytesIO()
        c = rl_canvas.Canvas(buf, pageCompression=1, invariant=1)
        for (orig_w, _), (cards, heights, dst_h) in zip(shown, layouts, strict=True):
            c.setPageSize((orig_w + margin_w, dst_h))
            c.setFillColorRGB(0.973, 0.980, 0.988)
            c.rect(orig_w, 0, margin_w, dst_h, fill=1, stroke=0)
            c.setStrokeColorRGB(0.796, 0.835, 0.882)
            c.setLineWidth(0.75)
            c.line(orig_w, 0, orig_w, dst_h)
            y = dst_h - pad
            for card, h in zip(cards, heights, strict=True):
                card.drawOn(c, orig_w + pad, y - h)
                y -= h + 8.0
            c.showPage()
        c.save()

        dst = pdfium.PdfDocument(buf.getvalue())
        try:
            for i, ((_, orig_h), (_, _, dst_h)) in enumerate(zip(shown, layouts, strict=True)):
                obj = src.page_as_xobject(i, dst).as_pageobject()
                # pdfium's XObject already applies the page's /Rotate and crop box, so it only needs lifting to the top-left.
                obj.set_matrix(pdfium.PdfMatrix(1, 0, 0, 1, 0, dst_h - orig_h))
                out = dst[i]  # one PdfPage object: each dst[i] would be a fresh one
                out.insert_obj(obj)
                out.gen_content()
            return _save(dst)
        finally:
            dst.close()


@dataclass(frozen=True)
class SectionScore:
    name: str
    score: float
    max_points: float
    # (question number, score or None if ungraded, max points)
    questions: tuple[tuple[str, float | None, float], ...] = ()


def _pdf_from_story(story: list, pagesize: tuple[float, float], margin: float) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=pagesize, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin, invariant=1
    ).build(story)
    return buf.getvalue()


def add_cover_page(
    data: bytes, exam_name: str, student: str, sections: list[SectionScore], note: str = "", margin: float = 48.0
) -> bytes:
    """Insert a marks-summary page in front, the same size as the document's first page."""
    with _lock, _open(data) as doc:
        w, h = doc[0].get_size()
        margin = min(margin, w / 4, h / 4)
        inner_w = w - 2 * margin
        total = sum(s.score for s in sections)
        max_total = sum(s.max_points for s in sections)
        pct = f"{100 * total / max_total:.1f}%" if max_total else ""

        label = _style("label", 9, _MUTED, spaceAfter=4)
        story: list = [
            Paragraph("MARKS SUMMARY", label),
            Paragraph(escape(exam_name), _style("exam", 24, bold=True, spaceBefore=4)),
            Paragraph(escape(student), _style("student", 13, _SLATE, spaceBefore=4)),
        ]
        box = Table(
            [
                [Paragraph("TOTAL MARKS OBTAINED", label)],
                [
                    Paragraph(
                        f'{total:g} <font size="18" color="#475569">/ {max_total:g}</font>'
                        f' <font size="12" color="#475569"> {pct}</font>',
                        _style("total", 34, bold=True, leading=42),
                    )
                ],
            ],
            colWidths=[inner_w],
            style=TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 1, HexColor("#94a3b8")),
                    ("BACKGROUND", (0, 0), (-1, -1), HexColor("#f1f5f9")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 16),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            ),
        )
        story += [Table([[""]], colWidths=[inner_w], rowHeights=[18]), box, Table([[""]], colWidths=[inner_w], rowHeights=[18])]
        story.append(Paragraph("BREAKDOWN BY SECTION", label))
        name_style = _style("sec-name", 13, bold=True, leading=16)
        qs_style = _style("sec-qs", 9, HexColor("#475569"), leading=12)
        score_style = _style("sec-score", 16, bold=True, alignment=2)
        rows = []
        for s in sections:
            qs = " · ".join(
                f"<b>{escape(n)}</b> {'–' if sc is None else f'{sc:g}'}/{mx:g}" for n, sc, mx in s.questions
            )
            rows.append(
                [
                    [Paragraph(escape(s.name), name_style)] + ([Paragraph(qs, qs_style)] if qs else []),
                    Paragraph(f'{s.score:g}<font size="13" color="#475569"> / {s.max_points:g}</font>', score_style),
                ]
            )
        if rows:
            story.append(
                Table(
                    rows,
                    colWidths=[inner_w * 0.75, inner_w * 0.25],
                    style=TableStyle(
                        [
                            ("LINEABOVE", (0, 0), (-1, 0), 2, _SLATE),
                            ("LINEBELOW", (0, 0), (-1, -1), 1, HexColor("#cbd5e1")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 8),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                        ]
                    ),
                )
            )
        if note:
            story.append(Paragraph(escape(note), _style("note", 9, HexColor("#475569"), spaceBefore=16)))

        # One page whatever the content: KeepInFrame shrinks it to fit rather than flowing onto a second page.
        fit = KeepInFrame(inner_w, h - 2 * margin - 12, story, mode="shrink")
        cover = pdfium.PdfDocument(_pdf_from_story([fit], (w, h), margin))
        try:
            doc.import_pages(cover, [0], index=0)
        finally:
            cover.close()
        return _save(doc)


def rubric_pdf(exam_name: str, version: int | None, questions: list[dict], margin: float = 48.0) -> bytes:
    """A readable PDF of a rubric (question, marks, expected answer, criteria), laid out across as many A4 pages as needed."""
    total = sum(float(q.get("max_points") or 0) for q in questions)
    label = f"version {version}" if version else "draft"
    story: list = [
        Paragraph("MARKING SCHEME", _style("r-label", 9, _MUTED)),
        Paragraph(escape(exam_name), _style("r-title", 22, bold=True, spaceBefore=2)),
        Paragraph(
            f"Rubric {label} · {len(questions)} questions · {total:g} marks",
            _style("r-sub", 11, _SLATE, spaceBefore=3, spaceAfter=10),
        ),
    ]
    # Each box is a single Paragraph with a background and border, which (unlike a table cell) can split across pages.
    head = _style(
        "r-head", 13, white, bold=True, spaceBefore=14, spaceAfter=0, leftIndent=8, rightIndent=8, borderPadding=6,
        backColor=HexColor("#1e293b"), keepWithNext=1,
    )

    def box(title: str, body: str, color: str, bg: str, border: str) -> Paragraph:
        style = _style(
            "r-box", 10, spaceBefore=8, leftIndent=8, rightIndent=8, borderPadding=6, borderWidth=1,
            backColor=HexColor(bg), borderColor=HexColor(border),
        )
        return Paragraph(f'<font size="9" color="{color}"><b>{title}</b></font><br/>{body}', style)

    for q in questions:
        crit = "<br/>".join(
            f'<font color="{"#166534" if float(c["points"]) >= 0 else "#b91c1c"}"><b>{float(c["points"]):+g}</b></font>'
            f"  {_text(str(c['description']))}"
            for c in q.get("criteria") or []
        )
        story.append(
            Paragraph(f'Question {escape(str(q["number"]))} <font size="11">· {float(q["max_points"]):g} marks</font>', head)
        )
        if q.get("text"):
            story.append(box("QUESTION", _text(q["text"]), "#1d4ed8", "#eff6ff", "#93c5fd"))
        if q.get("expected_answer"):
            story.append(box("EXPECTED ANSWER", _text(q["expected_answer"]), "#15803d", "#f0fdf4", "#86efac"))
        if crit:
            story.append(box("MARKING CRITERIA", crit, "#b45309", "#fffbeb", "#fcd34d"))
    with _lock:
        return _pdf_from_story(story, A4, margin)


@dataclass(frozen=True)
class Sheet:
    png: bytes
    pages: tuple[int, ...]  # the page numbers on this sheet, row by row


def contact_sheets(
    pages: list[tuple[int, bytes]],
    top_fraction: float = 0.4,
    cell_w: int = 740,
    cols: int = 2,
    max_h: int = 1500,
) -> list[Sheet]:
    """Tile the top part of many pages onto a few images, each cell labelled "PAGE <n>" in red.

    Finding where one student's paper ends and the next begins only needs the header (roll number, name,
    "Q1" restarting), so showing the top `top_fraction` of every page is enough, and a 158-page scan becomes
    about 27 images instead of 158. `pages` is (page number, PNG bytes). Cells keep the page's proportions; the
    number of rows per sheet follows from them so a sheet never exceeds `max_h` pixels (the model downsizes
    anything much larger than ~1500 px, which would blur the handwriting).
    """
    if not pages:
        return []
    top_fraction = min(1.0, max(0.1, top_fraction))
    gap = 4
    strips: list[tuple[int, Image.Image]] = []
    for no, png in pages:
        try:
            with Image.open(io.BytesIO(png)) as opened:
                im = opened.convert("RGB")
            strips.append((no, im.crop((0, 0, im.width, max(1, int(im.height * top_fraction))))))
        except Exception as e:
            raise PdfError(f"Page {no} is not a readable image: {e}") from e
    cell_h = max(int(cell_w * s.height / s.width) for _, s in strips)
    rows = max(1, int(max_h // (cell_h + gap)))
    per_sheet = rows * cols
    with _lock:
        font = ImageFont.truetype(str(_BOLD_TTF), 14)

    sheets: list[Sheet] = []
    for start in range(0, len(strips), per_sheet):
        group = strips[start : start + per_sheet]
        used_rows = -(-len(group) // cols)
        sheet = Image.new("RGB", (cols * cell_w, used_rows * (cell_h + gap)), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        for k, (no, strip) in enumerate(group):
            r, c = divmod(k, cols)
            x, y = c * cell_w, r * (cell_h + gap)
            cell_h_here = int(cell_w * strip.height / strip.width)
            sheet.paste(strip.resize((cell_w, cell_h_here), Image.Resampling.LANCZOS), (x, y))
            draw.rectangle((x, y, x + cell_w - 1, y + cell_h_here - 1), outline=(140, 140, 140), width=1)
            draw.rectangle((x, y, x + 91, y + 21), fill=(255, 255, 255))
            draw.text((x + 5, y + 17), f"PAGE {no}", font=font, fill=(217, 0, 0), anchor="ls")
        sheets.append(Sheet(_png(sheet), tuple(no for no, _ in group)))
    return sheets
