import csv
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import moodle
from app.main import app
from app.models import Submission
from app.routes import moodle as routes
from tests.support import TestSession, client  # noqa: F401  (fixture reuse)
from tests.test_review import env  # noqa: F401  (a graded, unreviewed paper)

HEADER = ["Identifier", "Full name", "ID number", "Status", "Grade", "Maximum Grade", "Grade can be changed",
          "Last modified (grade)", "Feedback comments"]


def sheet(*rows) -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out).writerows([HEADER, *rows])
    return out.getvalue().encode("utf-8-sig")


def row(participant, sid, grade="", maximum="10.00", changeable="Yes", feedback="", name="Asha_Rao"):
    return [f"Participant {participant}", name, sid, "Submitted", grade, maximum, changeable, "-", feedback]


def student(env):
    with TestSession() as s:
        return s.get(Submission, env.sid).student.external_id


def post(env, what, data, query="", **form):
    return env.admin.post(f"/exams/{env.exam_id}/moodle/{what}{query}", files={"worksheet": ("g.csv", data, "text/csv")}, data=form)


def filled(r):
    assert r.status_code == 200, r.text
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))


def test_preview_shows_mismatches_and_unreviewed(env):
    data = sheet(row(11, student(env)), row(12, "nobody"))
    p = post(env, "preview", data).json()
    assert p["match_column"] == "ID number" and p["max_grade"] == {"worksheet": 10, "exam": 10}
    assert [(r["state"], r["reason"]) for r in p["rows"]] == [("skipped", "not reviewed yet"), ("skipped", "no paper in this exam")]
    assert [x["identifier"] for x in p["only_in_worksheet"]] == ["Participant 12"] and p["only_in_exam"] == []

    p = post(env, "preview", sheet(row(12, "nobody"))).json()
    assert p["match_column"] is None and [x["student_id"] for x in p["only_in_exam"]] == [student(env)] and p["warnings"]


def test_new_override_kept_and_locked(env):
    sid = student(env)

    def one(grade="", changeable="Yes", **form):
        p = post(env, "preview", sheet(row(11, sid, grade, changeable=changeable)), include_unreviewed="true", **form).json()
        return p["rows"][0]

    new = one()
    assert new["state"] == "new" and new["new_grade"] is not None and not new["reviewed"]
    assert one(f"{new['new_grade']:.2f}")["state"] == "unchanged"
    assert one("1.00")["state"] == "kept" and one("1.00")["current_grade"] == 1
    assert one("1.00", overwrite="true")["state"] == "override"
    assert one(changeable="No")["reason"] == "the grade is locked in Moodle"
    assert one(exclude="Participant 11")["reason"] == "excluded"


def test_worksheet_changes_only_grade_and_feedback(env):
    sid = student(env)
    data = sheet(row(11, sid), row(12, "nobody", grade="7.00", feedback="keep me"))
    out = post(env, "worksheet", data, include_unreviewed="true")
    assert out.content.startswith(b"\xef\xbb\xbf")
    first, second = filled(out)
    assert float(first["Grade"]) >= 0 and first["Feedback comments"].startswith("Q1 (")
    assert first["Last modified (grade)"] == "-" and first["Full name"] == "Asha_Rao"
    assert second["Grade"] == "7.00" and second["Feedback comments"] == "keep me"

    kept = filled(post(env, "worksheet", sheet(row(11, sid, "1.00", feedback="old")), include_unreviewed="true"))[0]
    assert kept["Grade"] == "1.00" and kept["Feedback comments"] == "old"


def test_chunks_and_zip(env, monkeypatch):
    data = sheet(row(11, student(env)))
    chunks = post(env, "chunks", data, include_unreviewed="true").json()
    assert [(c["part"], c["count"]) for c in chunks["parts"]] == [(1, 1)] and chunks["too_large"] == []

    r = post(env, "feedback.zip", data, "?part=1", include_unreviewed="true", plan=chunks["plan"])
    assert r.status_code == 200 and len(r.content) == chunks["parts"][0]["size_bytes"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        (name,) = zf.namelist()
        assert name.startswith("Asha Rao_11_assignsubmission_file_") and zf.read(name)[:4] == b"%PDF"

    assert post(env, "feedback.zip", data, "?part=2", include_unreviewed="true").status_code == 404
    assert post(env, "feedback.zip", data, "?part=1", plan=chunks["plan"]).status_code == 409

    monkeypatch.setattr(routes.moodle, "ZIP_LIMIT", 100)
    small = post(env, "chunks", data, include_unreviewed="true").json()
    assert small["parts"] == [] and small["too_large"][0]["identifier"] == "Participant 11"


def test_split_parts_fills_in_order():
    sizes = [("a.pdf", 400), ("b.pdf", 400), ("c.pdf", 2000), ("d.pdf", 400)]
    assert moodle.split_parts(sizes, limit=1100) == ([[0, 1], [3]], [2])


def test_matching_by_email_or_name():
    ids = {"21cs001": "21CS001"}
    for value in ("21CS001", "21cs001@uni.edu", "Asha Rao (21CS001)"):
        assert moodle.find_student(value, ids) == "21CS001"
    assert moodle.find_student("21CS0012", ids) is None


def test_bad_upload(env):
    assert post(env, "preview", b"a,b\n1,2\n").status_code == 422
    assert post(env, "preview", sheet(), match_column="Nope").status_code == 422


@pytest.mark.parametrize("route", ["preview", "worksheet", "chunks", "feedback.zip?part=1"])
def test_every_route_is_admin_only(env, route):
    url = f"/exams/{env.exam_id}/moodle/{route}"
    files = {"worksheet": ("g.csv", sheet(), "text/csv")}
    assert env.as_user("ta@x.io").post(url, files=files).status_code == 403  # even a TA assigned to the paper
    assert TestClient(app).post(url, files=files).status_code == 401
