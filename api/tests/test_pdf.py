import io

import pypdfium2 as pdfium
import pytest

from app import pdf
from tests import pdfkit


def test_unicode_feedback_is_extractable_from_the_annotated_pdf():
    raw = pdfkit.make_pdf(["answer"])
    out = pdf.annotate_pdf(raw, {1: [pdf.QuestionComment("2", 1, 2, "E ≤ θ → √x, naïve café")]})
    text = pdfkit.page_text(out, 0)
    assert "≤ θ → √" in text and "naïve café" in text


def test_the_original_page_stays_vector_text_not_a_picture():
    raw = pdfkit.make_pdf([(400, 300, [(40, 60, "Original answer text", 14)])])
    out = pdf.annotate_pdf(raw, {1: [pdf.QuestionComment("1", 1, 2, "fb")]})
    assert "Original answer text" in pdfkit.page_text(out, 0)
    doc = pdfium.PdfDocument(out)
    try:
        # get_objects() descends into form XObjects: the original is text drawing there, not a bitmap
        kinds = {o.type for o in doc[0].get_objects()}
        assert pdfium.raw.FPDF_PAGEOBJ_IMAGE not in kinds
        assert pdfium.raw.FPDF_PAGEOBJ_FORM in kinds and pdfium.raw.FPDF_PAGEOBJ_TEXT in kinds
    finally:
        doc.close()


def test_pages_without_comments_still_get_the_margin():
    raw = pdfkit.make_pdf([(300, 200), (300, 200)])
    out = pdf.annotate_pdf(raw, {2: [pdf.QuestionComment("1", None, 2, "")]})
    assert [pdfkit.page_size(out, i)[0] for i in range(2)] == [pytest.approx(540.0)] * 2
    assert "(No comment)" in pdfkit.page_text(out, 1)


def test_password_protected_pdf_is_rejected():
    locked = pdfkit.make_pdf(1, encrypt="secret")
    with pytest.raises(pdf.PdfError, match="password protected"):
        pdf.page_count(locked)


def test_garbage_and_empty_pdfs_are_reported():
    with pytest.raises(pdf.PdfError, match="Not a readable PDF"):
        pdf.page_count(b"not a pdf")


def test_split_pages_keep_their_rotation():
    raw = pdfkit.make_pdf([(400, 300), (400, 300)], rotation=90)
    (part,) = pdf.extract_ranges(raw, [(2, 2)])
    assert pdfkit.page_count(part) == 1 and pdfkit.page_size(part, 0) == pytest.approx((300.0, 400.0))


def test_render_dpi_and_jpeg():
    raw = pdfkit.make_pdf([(360, 180)])
    png = pdf.render_page(raw, 1, dpi=144)
    jpg = pdf.render_page(raw, 1, dpi=144, jpeg_quality=60)
    from PIL import Image

    assert Image.open(io.BytesIO(png)).size == (720, 360) and png.startswith(b"\x89PNG")
    assert Image.open(io.BytesIO(jpg)).format == "JPEG"
    with pytest.raises(pdf.PdfError):
        pdf.render_page(raw, 2)


def test_cover_stays_one_page_however_much_content():
    raw = pdfkit.make_pdf([(300, 400)])
    secs = [pdf.SectionScore(f"Section {i}", 1, 2, tuple((f"{i}.{j}", 1, 2) for j in range(30))) for i in range(40)]
    out = pdf.add_cover_page(raw, "Exam " * 20, "Student", secs, "note " * 50)
    assert pdfkit.page_count(out) == 2
    assert "Section 39" in pdfkit.page_text(out, 0)


def test_rubric_flows_across_pages():
    questions = [{"number": str(i), "max_points": 2, "text": "Question text " * 40, "expected_answer": "answer " * 80,
                  "criteria": [{"description": "criterion " * 10, "points": 1}]} for i in range(12)]
    out = pdf.rubric_pdf("Exam", 1, questions)
    assert pdfkit.page_count(out) > 1
    text = pdfkit.all_text(out)
    assert "Question 11" in text and "24 marks" in text
