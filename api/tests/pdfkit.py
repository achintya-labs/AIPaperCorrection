"""Small PDF helpers for tests: build PDFs with reportlab, read them back with pypdfium2."""

import io
from collections.abc import Sequence

import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

# A page is its text (A4), a (w, h) blank page, or (w, h, [(x, y_from_top, text, fontsize), ...]).
PageSpec = str | tuple


def make_pdf(pages: int | Sequence[PageSpec] = 2, rotation: int = 0, encrypt: str | None = None) -> bytes:
    """`pages` is a count (pages reading "page 0", "page 1" ...) or a list of page specs.

    `rotation` sets /Rotate on every page. `encrypt` makes it password protected."""
    if isinstance(pages, int):
        pages = [f"page {i}" for i in range(pages)]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, invariant=1)
    if encrypt:
        from reportlab.lib.pdfencrypt import StandardEncryption

        c = canvas.Canvas(buf, invariant=1, encrypt=StandardEncryption(encrypt, canPrint=1))
    for spec in pages:
        if isinstance(spec, str):
            w, h = A4
            texts = [(72, 72, spec, 12)]
        else:
            w, h = spec[0], spec[1]
            texts = spec[2] if len(spec) > 2 else []
        c.setPageSize((w, h))
        for x, y_top, text, size in texts:
            c.setFont("Helvetica", size)
            c.drawString(x, h - y_top, text)
        c.showPage()
    c.save()
    data = buf.getvalue()
    if not rotation:
        return data
    doc = pdfium.PdfDocument(data)
    for i in range(len(doc)):
        doc[i].set_rotation(rotation)
    out = io.BytesIO()
    doc.save(out)
    doc.close()
    return out.getvalue()


def page_count(pdf: bytes) -> int:
    doc = pdfium.PdfDocument(pdf)
    try:
        return len(doc)
    finally:
        doc.close()


def page_size(pdf: bytes, index: int) -> tuple[float, float]:
    """The size a viewer shows (rotation applied)."""
    doc = pdfium.PdfDocument(pdf)
    try:
        return doc[index].get_size()
    finally:
        doc.close()


def page_text(pdf: bytes, index: int) -> str:
    doc = pdfium.PdfDocument(pdf)
    try:
        return doc[index].get_textpage().get_text_range()
    finally:
        doc.close()


def all_text(pdf: bytes) -> str:
    return "".join(page_text(pdf, i) for i in range(page_count(pdf)))


def render(pdf: bytes, index: int, dpi: int = 72) -> Image.Image:
    doc = pdfium.PdfDocument(pdf)
    try:
        return doc[index].render(scale=dpi / 72).to_pil().convert("RGB")
    finally:
        doc.close()


def png_page(text: str, w: int = 300, h: int = 420) -> bytes:
    """A PNG of a w x h page with `text` near the top (what contact sheets are built from)."""
    img = render(make_pdf([(w, h, [(20, 40, text, 20)])]), 0)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
