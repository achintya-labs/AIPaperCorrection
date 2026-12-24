import csv
import io
import zipfile

import fitz
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update

from app import pdf as pdf_mod

from app.main import app
from app.models import Grade, GradeStatus, Role, Student, Submission, SubmissionStatus, User
from app.storage import LocalStorage, get_storage
from tests.support import TestSession, client, login  # noqa: F401  (fixture reuse)
from tests.test_jobs import run, seed


@pytest.fixture()
def env(client, tmp_path):
    """A graded submission (2 questions, 3 pages) assigned to ta@x.io and ta2@x.io."""
    storage = LocalStorage(tmp_path)
    app.dependency_overrides[get_storage] = lambda: storage
    exam_id, (sid,) = seed(storage)
    run(storage)
    with TestSession() as s:
        ta1 = s.query(User).filter_by(email="ta@x.io").one()
        ta2 = User(email="ta2@x.io", role=Role.ta)
        outsider = User(email="out@x.io", role=Role.ta)
        s.add_all([ta2, outsider])
        s.get(Submission, sid).tas = [ta1, ta2]
        s.commit()

    def as_user(email, password="pw"):
        c = TestClient(app)
        assert login(c, email, password).status_code == 200
        return c

    login(client, "admin@x.io")
    return type("Env", (), {"sid": sid, "exam_id": exam_id, "as_user": staticmethod(as_user), "admin": client, "storage": storage})


def detail(c, sid):
    return c.get(f"/submissions/{sid}/detail").json()


def test_detail_pages_grades_and_scoping(env):
    ta = env.as_user("ta@x.io")
    d = detail(ta, env.sid)
    assert [p["index"] for p in d["pages"]] == [1, 2, 3]
    assert [g["question_number"] for g in d["grades"]] == ["1", "2"]
    g2 = d["grades"][1]
    assert g2["max_points"] == 6 and g2["criteria"] and g2["ai_score"] == 3 and g2["final_score"] is None
    assert env.as_user("out@x.io").get(f"/submissions/{env.sid}/detail").status_code == 404


def test_page_image(env):
    r = env.as_user("ta@x.io").get(f"/submissions/{env.sid}/pages/2/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert env.as_user("ta@x.io").get(f"/submissions/{env.sid}/pages/9/image").status_code == 404
    assert env.as_user("out@x.io").get(f"/submissions/{env.sid}/pages/1/image").status_code == 404


def test_approve_then_override(env):
    ta = env.as_user("ta@x.io")
    g = detail(ta, env.sid)["grades"][0]
    ok = ta.patch(
        f"/grades/{g['id']}",
        json={"version": g["version"], "final_score": g["ai_score"], "final_feedback": g["ai_feedback"]},
    ).json()
    assert ok["status"] == "reviewed" and ok["version"] == g["version"] + 1 and ok["final_score"] == g["ai_score"]

    changed = ta.patch(
        f"/grades/{g['id']}", json={"version": ok["version"], "final_score": 4, "final_feedback": "better"}
    ).json()
    assert changed["status"] == "overridden" and changed["final_feedback"] == "better"
    assert changed["ai_score"] == g["ai_score"] and changed["ai_feedback"] == g["ai_feedback"]  # AI kept
    assert changed["reviewed_by"] is not None


def test_score_bounds(env):
    ta = env.as_user("ta@x.io")
    g = detail(ta, env.sid)["grades"][0]  # max 4
    body = {"version": g["version"], "final_feedback": "x"}
    assert ta.patch(f"/grades/{g['id']}", json={**body, "final_score": 4.5}).status_code == 422
    assert ta.patch(f"/grades/{g['id']}", json={**body, "final_score": -4.5}).status_code == 422
    assert ta.patch(f"/grades/{g['id']}", json={**body, "final_score": 4}).status_code == 200


def test_negative_marks_are_allowed_down_to_minus_max(env):
    ta = env.as_user("ta@x.io")
    g = detail(ta, env.sid)["grades"][0]  # max 4
    r = ta.patch(f"/grades/{g['id']}", json={"version": g["version"], "final_score": -1, "final_feedback": "wrong"})
    assert r.status_code == 200 and r.json()["final_score"] == -1 and r.json()["status"] == "overridden"
    r = ta.patch(f"/grades/{g['id']}", json={"version": r.json()["version"], "final_score": -4, "final_feedback": "x"})
    assert r.status_code == 200


def test_concurrent_tas_stale_write_gets_409(env):
    a, b = env.as_user("ta@x.io"), env.as_user("ta2@x.io")
    g = detail(a, env.sid)["grades"][0]
    v = g["version"]
    assert a.patch(f"/grades/{g['id']}", json={"version": v, "final_score": 1, "final_feedback": "A"}).status_code == 200
    r = b.patch(f"/grades/{g['id']}", json={"version": v, "final_score": 2, "final_feedback": "B"})
    assert r.status_code == 409
    cur = r.json()["detail"]["current"]
    assert cur["final_feedback"] == "A" and cur["version"] == v + 1  # B is shown A's edit, not overwritten
    assert detail(b, env.sid)["grades"][0]["final_feedback"] == "A"


def test_grade_access_rules(env):
    g = detail(env.admin, env.sid)["grades"][0]
    body = {"version": g["version"], "final_score": 1, "final_feedback": "x"}
    assert env.as_user("out@x.io").patch(f"/grades/{g['id']}", json=body).status_code == 404
    assert env.as_user("ta@x.io").patch("/grades/9999", json=body).status_code == 404
    with TestSession() as s:
        s.get(Submission, env.sid).status = SubmissionStatus.queued
        s.commit()
    assert env.as_user("ta@x.io").patch(f"/grades/{g['id']}", json=body).status_code == 409


def test_status_follows_grades_and_complete_approves_rest(env):
    ta = env.as_user("ta@x.io")
    grades = detail(ta, env.sid)["grades"]
    g0 = grades[0]
    ok = ta.patch(
        f"/grades/{g0['id']}",
        json={"version": g0["version"], "final_score": g0["ai_score"], "final_feedback": g0["ai_feedback"]},
    ).json()
    assert detail(ta, env.sid)["status"] == "ready_for_review"
    # unapprove puts it back to pending
    back = ta.post(f"/grades/{g0['id']}/unapprove", json={"version": ok["version"]})
    assert back.status_code == 200 and back.json()["status"] == "pending" and back.json()["final_score"] is None
    assert ta.post(f"/grades/{g0['id']}/unapprove", json={"version": ok["version"]}).status_code == 409  # stale
    # reviewing every grade completes the paper by itself
    for g in detail(ta, env.sid)["grades"]:
        ta.patch(
            f"/grades/{g['id']}",
            json={"version": g["version"], "final_score": g["ai_score"], "final_feedback": g["ai_feedback"]},
        )
    d = detail(ta, env.sid)
    assert d["status"] == "reviewed"
    first = d["grades"][0]
    ta.post(f"/grades/{first['id']}/unapprove", json={"version": first["version"]})
    assert detail(ta, env.sid)["status"] == "ready_for_review"
    # complete approves what is left
    r = ta.post(f"/submissions/{env.sid}/complete")
    assert r.status_code == 200 and r.json()["status"] == "reviewed"
    assert all(g["status"] == "reviewed" for g in detail(ta, env.sid)["grades"])
    assert env.as_user("out@x.io").post(f"/submissions/{env.sid}/complete").status_code == 404


def test_unapprove_access_rules_and_overridden_grade(env):
    g = detail(env.admin, env.sid)["grades"][0]
    body = {"version": g["version"]}
    assert env.as_user("out@x.io").post(f"/grades/{g['id']}/unapprove", json=body).status_code == 404
    assert env.as_user("ta@x.io").post("/grades/9999/unapprove", json=body).status_code == 404
    ta = env.as_user("ta@x.io")
    edited = ta.patch(
        f"/grades/{g['id']}", json={"version": g["version"], "final_score": 0, "final_feedback": "changed"}
    ).json()
    assert edited["status"] == "overridden"
    back = ta.post(f"/grades/{g['id']}/unapprove", json={"version": edited["version"]}).json()
    assert (back["status"], back["final_score"], back["final_feedback"], back["reviewed_by"]) == ("pending", None, None, None)
    with TestSession() as s:
        s.get(Submission, env.sid).status = SubmissionStatus.queued
        s.commit()
    assert ta.post(f"/grades/{g['id']}/unapprove", json={"version": back["version"]}).status_code == 409
    assert ta.post(f"/submissions/{env.sid}/complete").status_code == 409


def test_complete_records_reviewer_and_is_idempotent(env):
    ta = env.as_user("ta@x.io")
    assert ta.post(f"/submissions/{env.sid}/complete").status_code == 200
    d = detail(ta, env.sid)
    assert d["status"] == "reviewed"
    for g in d["grades"]:
        assert g["status"] == "reviewed" and g["final_score"] == g["ai_score"] and g["reviewed_by"] is not None
    assert ta.post(f"/submissions/{env.sid}/complete").status_code == 200


def test_complete_does_not_overwrite_an_edit_made_while_it_runs(env):
    """Another TA overrides Q2 after complete has read the grades but before it writes: the override must survive."""
    ta = env.as_user("ta@x.io")
    q2 = detail(ta, env.sid)["grades"][1]
    fired = []

    def competing_write(state):
        if fired or not state.is_select or state.statement.column_descriptions[0].get("entity") is not Grade:
            return None
        fired.append(True)
        frozen = state.invoke_statement().freeze()  # complete's read happens (rows fetched) first...
        state.session.connection().execute(  # ...then the other TA's save lands
            update(Grade)
            .where(Grade.id == q2["id"])
            .values(final_score=5.5, final_feedback="other TA", status=GradeStatus.overridden, version=Grade.version + 1)
        )
        return frozen()

    event.listen(TestSession, "do_orm_execute", competing_write)
    try:
        assert ta.post(f"/submissions/{env.sid}/complete").status_code == 200
    finally:
        event.remove(TestSession, "do_orm_execute", competing_write)
    assert fired
    d = detail(ta, env.sid)
    g = d["grades"][1]
    assert (g["status"], g["final_score"], g["final_feedback"]) == ("overridden", 5.5, "other TA")
    assert d["grades"][0]["status"] == "reviewed" and d["status"] == "reviewed"


def test_view_pdf_inline_with_byte_ranges(env):
    ta = env.as_user("ta@x.io")
    full = ta.get(f"/submissions/{env.sid}/view.pdf")
    assert full.status_code == 200 and full.content.startswith(b"%PDF")
    assert full.headers["content-type"] == "application/pdf"
    assert full.headers["content-disposition"] == "inline" and full.headers["accept-ranges"] == "bytes"
    n = len(full.content)
    part = ta.get(f"/submissions/{env.sid}/view.pdf", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and part.content == full.content[:10]
    assert part.headers["content-range"] == f"bytes 0-9/{n}"
    tail = ta.get(f"/submissions/{env.sid}/view.pdf", headers={"Range": "bytes=-5"})
    assert tail.status_code == 206 and tail.content == full.content[-5:]
    open_ended = ta.get(f"/submissions/{env.sid}/view.pdf", headers={"Range": f"bytes={n - 3}-"})
    assert open_ended.status_code == 206 and open_ended.content == full.content[-3:]
    clipped = ta.get(f"/submissions/{env.sid}/view.pdf", headers={"Range": f"bytes={n - 2}-{n + 100}"})
    assert clipped.status_code == 206 and clipped.headers["content-range"] == f"bytes {n - 2}-{n - 1}/{n}"
    for bad in (f"bytes={n}-", "bytes=5-2", "bytes=-0", "bytes=-", "items=0-1", "bytes=0-1,4-5"):
        r = ta.get(f"/submissions/{env.sid}/view.pdf", headers={"Range": bad})
        assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{n}", bad


def test_view_pdf_scoping_and_missing_file(env):
    assert env.as_user("out@x.io").get(f"/submissions/{env.sid}/view.pdf").status_code == 404
    assert env.admin.get("/submissions/9999/view.pdf").status_code == 404
    with TestSession() as s:
        path = s.get(Submission, env.sid).pdf_path
    env.storage.delete(path)
    assert env.admin.get(f"/submissions/{env.sid}/view.pdf").status_code == 404


def test_list_progress_fields(env):
    ta = env.as_user("ta@x.io")
    (s,) = ta.get("/submissions").json()
    assert (s["grades_total"], s["grades_reviewed"], s["min_confidence"]) == (2, 0, 0.5)
    assert (s["score_total"], s["max_score"]) == (5.0, 10.0)
    g = detail(ta, env.sid)["grades"][0]
    ta.patch(f"/grades/{g['id']}", json={"version": 1, "final_score": 1, "final_feedback": "x"})
    after = ta.get("/submissions").json()[0]
    assert after["grades_reviewed"] == 1
    assert (after["score_total"], after["max_score"]) == (4.0, 10.0)


def tsv_rows(text):
    return list(csv.reader(io.StringIO(text), delimiter="\t"))


def test_export_tsv(env):
    with TestSession() as s:
        s.get(Student, 1).external_id = "=cmd|calc"
        s.get(Student, 1).name = "Ann"
        s.query(User).filter_by(email="ta@x.io").one().name = "Tia"
        s.commit()
    ta = env.as_user("ta@x.io")
    g = detail(ta, env.sid)["grades"][0]
    ta.patch(f"/grades/{g['id']}", json={"version": 1, "final_score": 4, "final_feedback": "x"})

    r = env.admin.get(f"/exams/{env.exam_id}/export.tsv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/tab-separated-values")
    assert f"exam-{env.exam_id}-grades.tsv" in r.headers["content-disposition"]
    rows = tsv_rows(r.text)
    assert rows[0] == ["student_id", "name", "Q1", "Q2", "total", "status", "ta_names", "ta_emails", "Q1 feedback", "Q2 feedback"]
    # Q1 = TA's 4 (final beats AI's 2), Q2 = AI's 3 (untouched); formula-looking id is neutralised.
    assert rows[1][:5] == ["'=cmd|calc", "Ann", "4", "3", "7"]
    assert rows[1][5] == "ready_for_review"
    # Same order in both TA columns; ta2 has no name, so the email stands in.
    assert rows[1][6:8] == ["ta2@x.io; Tia", "ta2@x.io; ta@x.io"]
    # Feedback follows the same rule as the score: the TA's text where they wrote some, Claude's otherwise.
    assert rows[1][8] == "x" and rows[1][9] == "Fake grader: half marks."
    assert env.as_user("ta@x.io").get(f"/exams/{env.exam_id}/export.tsv").status_code == 403
    assert env.admin.get("/exams/999/export.tsv").status_code == 404
    assert env.admin.get(f"/exams/{env.exam_id}/export.csv").status_code == 404  # the old name is gone


def test_export_tsv_keeps_one_row_per_paper_whatever_the_comments_hold(env):
    """Commas, quotes, tabs and line breaks in names and feedback must not move a cell or split a row."""
    with TestSession() as s:
        s.get(Student, 1).name = 'Ann, "A."\tLee'
        s.commit()
    ta = env.as_user("ta@x.io")
    g = detail(ta, env.sid)["grades"][0]
    nasty = 'Good, but\r\n+1\tformula  \n\n-1 "quoted", missing unit'
    ta.patch(f"/grades/{g['id']}", json={"version": 1, "final_score": 1, "final_feedback": nasty})
    text = env.admin.get(f"/exams/{env.exam_id}/export.tsv").text
    assert len(text.rstrip("\n").split("\n")) == 2  # a header and one paper: no embedded line break
    for line in text.rstrip("\n").split("\n"):
        assert len(line.split("\t")) == 10  # no embedded tab either: a plain split reads every cell
    rows = tsv_rows(text)
    assert rows[1][1] == 'Ann, "A." Lee'
    assert rows[1][8] == 'Good, but | +1 formula | -1 "quoted", missing unit'


def test_export_submission_pdf(env):
    ta = env.as_user("ta@x.io")
    g1 = detail(ta, env.sid)["grades"][0]
    ta.patch(f"/grades/{g1['id']}", json={"version": 1, "final_score": 4, "final_feedback": "TA revised comment"})

    r = ta.get(f"/submissions/{env.sid}/export.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    with fitz.open(stream=r.content, filetype="pdf") as doc:
        assert doc.page_count == 4  # marks summary + the 3 answer pages
        cover = doc[0].get_text()
        assert "MARKS SUMMARY" in cover and "TOTAL MARKS OBTAINED" in cover and "BREAKDOWN BY SECTION" in cover
        # The summary page is the same size as the pages after it.
        assert doc[0].rect == doc[1].rect
        # Pages are extended to the right so original content is never obscured.
        assert doc[1].rect.width > 600
        page1_text = doc[1].get_text()
        assert "Q1" in page1_text and "TA revised comment" in page1_text
        # Original page text is still intact on the left.
        assert "page 0" in page1_text
        assert "Fake grader: half marks." in doc[2].get_text()

    assert env.as_user("out@x.io").get(f"/submissions/{env.sid}/export.pdf").status_code == 404
    assert env.admin.get("/submissions/9999/export.pdf").status_code == 404


def test_export_exam_zip(env):
    r = env.admin.get(f"/exams/{env.exam_id}/export.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        assert names == ["s0.pdf"]
        with fitz.open(stream=zf.read("s0.pdf"), filetype="pdf") as doc:
            assert doc.page_count == 4
            assert "TOTAL MARKS OBTAINED" in doc[0].get_text()
            assert "Fake grader: half marks." in doc[1].get_text()

    # A TA may download, but only the papers assigned to them (and nothing once the exam is locked).
    ta_zip = env.as_user("ta@x.io").get(f"/exams/{env.exam_id}/export.zip")
    assert ta_zip.status_code == 200
    assert env.as_user("out@x.io").get(f"/exams/{env.exam_id}/export.zip").status_code == 404
    assert env.admin.get("/exams/999/export.zip").status_code == 404


def test_annotate_pdf_expands_height_for_long_comments():
    with fitz.open() as src:
        p = src.new_page(width=400, height=200)
        p.insert_text((40, 60), "Student answer")
        raw = src.tobytes()

    assert pdf_mod.annotate_pdf(raw, {}) == raw

    long_feedback = " ".join(["Detailed feedback sentence."] * 40)
    out = pdf_mod.annotate_pdf(
        raw,
        {1: [pdf_mod.QuestionComment(question_number="1", score=3.5, max_points=5, feedback=long_feedback)]},
    )
    with fitz.open(stream=out, filetype="pdf") as doc:
        assert doc[0].rect.width == pytest.approx(640.0)
        assert doc[0].rect.height > 200.0
        txt = doc[0].get_text()
        assert "Student answer" in txt
        assert "Detailed feedback sentence." in txt


def test_cover_page_sums_marks_per_section():
    with fitz.open() as src:
        src.new_page(width=300, height=400)
        raw = src.tobytes()
    secs = [
        pdf_mod.SectionScore("Section I", 3, 4, (("I.1", 2, 2), ("I.2", 1, 2))),
        pdf_mod.SectionScore("Section II", 5, 6, (("II.1", 5, 6),)),
    ]
    out = pdf_mod.add_cover_page(raw, "Physics Final", "S1 · Ann", secs, "Some marks are unreviewed.")
    with fitz.open(stream=out, filetype="pdf") as doc:
        assert doc.page_count == 2 and doc[0].rect == doc[1].rect
        text = doc[0].get_text()
        assert "Physics Final" in text and "S1" in text and "8" in text and "10" in text  # 3+5 of 4+6
        assert "Section I" in text and "Section II" in text and "Some marks are unreviewed." in text


def test_sections_group_by_question_number_prefix():
    from types import SimpleNamespace as NS
    from app.routes.review import _sections

    def g(num, pos, score, mx):
        return NS(question=NS(number=num, position=pos, max_points=mx), question_id=pos, final_score=None, ai_score=score)

    secs = _sections([g("I.1", 0, 2, 2), g("I.2", 1, -1, 2), g("II.1", 2, 3, 4)])
    assert [(s.name, s.score, s.max_points) for s in secs] == [("Section I", 1, 4), ("Section II", 3, 4)]
    flat = _sections([g("1", 0, 2, 2), g("2a", 1, 1, 3)])
    assert [(s.name, s.score, s.max_points) for s in flat] == [("All questions", 3, 5)]
    mixed = _sections([g("I.1", 0, 2, 2), g("7", 1, 1, 3)])
    assert [s.name for s in mixed] == ["Section I", "Other questions"]


def test_reviewer_note_is_visible_to_the_ta_but_never_exported(env):
    ta = env.as_user("ta@x.io")
    for g in detail(ta, env.sid)["grades"]:
        assert g["ai_note"] == "Reviewer note: produced by the fake grader."  # shown in the review screen

    r = ta.get(f"/submissions/{env.sid}/export.pdf")
    with fitz.open(stream=r.content, filetype="pdf") as doc:
        assert "Reviewer note" not in "".join(p.get_text() for p in doc)  # not in the student-facing PDF

    csv_text = env.admin.get(f"/exams/{env.exam_id}/export.tsv").text
    assert "Reviewer note" not in csv_text


def _png_page(text, w=300, h=420):
    with fitz.open() as d:
        p = d.new_page(width=w, height=h)
        p.insert_text((20, 40), text, fontsize=20)
        return p.get_pixmap(dpi=72).tobytes("png")


def test_contact_sheets_tile_the_top_of_many_pages():
    pages = [(i, _png_page(f"ROLL {i}")) for i in range(1, 14)]
    sheets = pdf_mod.contact_sheets(pages, top_fraction=0.4)
    assert [s.pages for s in sheets] == [(1, 2, 3, 4, 5, 6), (7, 8, 9, 10, 11, 12), (13,)]
    with fitz.open(stream=sheets[0].png, filetype="png") as img:
        assert img.page_count == 1
    pm = fitz.Pixmap(sheets[0].png)
    assert pm.width == 2 * 740 and pm.height <= 1500  # never taller than the model reads sharply
    # the last sheet only has one row
    assert fitz.Pixmap(sheets[2].png).height < pm.height
    assert pdf_mod.contact_sheets([]) == []


def test_taller_crops_put_fewer_pages_on_a_sheet():
    pages = [(i, _png_page("x")) for i in range(1, 9)]
    top = pdf_mod.contact_sheets(pages, top_fraction=0.4)
    full = pdf_mod.contact_sheets(pages, top_fraction=1.0)
    assert max(len(s.pages) for s in full) < max(len(s.pages) for s in top)
    assert all(fitz.Pixmap(s.png).height <= 1500 for s in full)


def test_a_page_that_is_not_an_image_is_reported_by_number():
    with pytest.raises(pdf_mod.PdfError, match="Page 2"):
        pdf_mod.contact_sheets([(1, _png_page("a")), (2, b"not a png")])


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_export_keeps_the_orientation_of_rotated_scans(rotation):
    """A scan marked /Rotate (common from scanners and PDF viewers) must look the same in the export as it does in
    the app. show_pdf_page alone dropped the rotation, so these came out upside down or sideways."""
    with fitz.open() as d:
        p = d.new_page(width=400, height=300)
        p.insert_text((30, 60), "HELLO top-left", fontsize=24)
        p.insert_text((250, 280), "bottom-right", fontsize=14)
        p.set_rotation(rotation)
        raw = d.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as src:
        shown = src[0].get_pixmap(dpi=40)  # what the app renders and Claude sees
        w, h = src[0].rect.width, src[0].rect.height
    out = pdf_mod.annotate_pdf(raw, {1: [pdf_mod.QuestionComment("1", 1, 2, "fb")]})
    with fitz.open(stream=out, filetype="pdf") as doc:
        exported = doc[0].get_pixmap(dpi=40, clip=fitz.Rect(0, 0, w, h))  # the answer-sheet part, not the margin
    assert (shown.width, shown.height) == (exported.width, exported.height)
    diff = sum(abs(a - b) for a, b in zip(shown.samples, exported.samples)) / len(shown.samples)
    assert diff < 0.5, f"export differs from the page as shown (mean pixel difference {diff:.2f})"


def test_exported_pdf_is_byte_for_byte_repeatable():
    """The Moodle export announces a ZIP part's size from one render and serves it from another: they must be the same bytes
    (PyMuPDF otherwise writes a new random trailer /ID each time, which changes the length by a few bytes)."""
    with fitz.open() as src:
        src.new_page(width=300, height=400)
        raw = src.tobytes()
    once = pdf_mod.add_cover_page(pdf_mod.annotate_pdf(raw, {}), "Exam", "S1 · Ann", [], "")
    assert {pdf_mod.add_cover_page(pdf_mod.annotate_pdf(raw, {}), "Exam", "S1 · Ann", [], "") for _ in range(20)} == {once}
