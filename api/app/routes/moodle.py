"""Moodle export. Nothing is stored: every call gets the worksheet and the options again and recomputes the same plan."""

import hashlib
import io
import zipfile
from collections import Counter, OrderedDict
from dataclasses import dataclass
from enum import Enum

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import moodle
from app.auth import require_permission
from app.db import get_db
from app.models import Exam, Grade, GradeStatus, Submission
from app.permissions import Permission
from app.routes.exams import latest_rubric
from app.routes.review import GRADED, _export_pdf, _safe_filename
from app.storage import Storage, get_storage

router = APIRouter(prefix="/exams/{exam_id}/moodle", tags=["moodle"], dependencies=[Depends(require_permission(Permission.papers_manage))])

MAX_WORKSHEET_BYTES = 5 * 1024 * 1024


class State(str, Enum):
    new = "new"
    unchanged = "unchanged"
    override = "override"
    kept = "kept"
    skipped = "skipped"


class RowOut(BaseModel):
    identifier: str
    name: str
    student_id: str
    submission_id: int | None
    state: State
    reason: str | None
    current_grade: float | None
    new_grade: float | None
    reviewed: bool


class WorksheetPerson(BaseModel):
    identifier: str
    name: str
    student_id: str


class ExamPerson(BaseModel):
    submission_id: int
    student_id: str
    name: str


class MaxGrade(BaseModel):
    worksheet: float | None
    exam: float


class Preview(BaseModel):
    columns: list[str]
    match_column: str | None
    max_grade: MaxGrade
    rows: list[RowOut]
    only_in_worksheet: list[WorksheetPerson]
    only_in_exam: list[ExamPerson]
    warnings: list[str]


class Part(BaseModel):
    part: int
    filename: str
    size_bytes: int
    count: int


class TooLarge(BaseModel):
    identifier: str
    name: str
    size_bytes: int


class Chunks(BaseModel):
    plan: str  # send back with a part download: it fails rather than silently shifting papers between parts
    parts: list[Part]
    too_large: list[TooLarge]


@dataclass
class Paper:
    """One PDF the ZIPs will hold."""

    identifier: str
    name: str
    filename: str
    sub: Submission


@dataclass
class Plan:
    exam: Exam
    preview: Preview
    worksheet: moodle.Worksheet  # already filled in
    papers: list[Paper]


def _score(g: Grade) -> float | None:
    return g.final_score if g.final_score is not None else g.ai_score


def _feedback(g: Grade) -> str:
    return (g.final_feedback if g.final_feedback is not None else g.ai_feedback) or ""


def build_plan(
    exam_id: int,
    worksheet: UploadFile = File(...),
    match_column: str | None = Form(None),
    overwrite: bool = Form(False),
    include_unreviewed: bool = Form(False),
    scale: bool = Form(False),
    exclude: str = Form(""),
    db: Session = Depends(get_db),
) -> Plan:
    exam = db.get(Exam, exam_id)
    if not exam:
        raise HTTPException(404, "Exam not found")
    data = worksheet.file.read(MAX_WORKSHEET_BYTES + 1)
    if len(data) > MAX_WORKSHEET_BYTES:
        raise HTTPException(413, "The worksheet is larger than 5 MB")
    try:
        ws = moodle.parse(data)
    except moodle.WorksheetError as e:
        raise HTTPException(422, str(e)) from e

    subs = db.scalars(
        select(Submission)
        .where(Submission.exam_id == exam_id)
        .options(
            selectinload(Submission.student),
            selectinload(Submission.pages),
            selectinload(Submission.grades).selectinload(Grade.question),
        )
        .order_by(Submission.id)
    ).all()
    by_id = {s.student.external_id: s for s in subs}
    ids = {x.strip().lower(): x for x in by_id}

    warnings: list[str] = []
    if match_column:
        if ws.index(match_column) is None:
            raise HTTPException(422, f"The worksheet has no column named {match_column}")
        match_column = ws.columns[ws.index(match_column)]
    else:
        match_column = moodle.detect_match_column(ws, ids)
        if match_column is None:
            warnings.append("No column of the worksheet matches any student of this exam. Choose the column that holds the student ID.")
    matches = [moodle.find_student(ws.cell(r, match_column), ids) if match_column else None for r in ws.rows]
    times = Counter(m for m in matches if m)

    rubric = latest_rubric(db, exam_id)
    exam_max = sum(q.max_points for q in rubric.questions) if rubric else 0.0
    maxima = set()
    for r in ws.rows:
        try:
            value = moodle.parse_grade(ws.cell(r, "Maximum Grade"))
        except ValueError:
            continue
        if value is not None:
            maxima.add(value)
    ws_max = max(maxima) if maxima else None
    if ws_max is None:
        if scale:
            warnings.append("The worksheet has no maximum grade, so marks are not rescaled.")
    elif not scale and exam_max and ws_max != exam_max:
        warnings.append(f"This exam is out of {exam_max:g} but the Moodle assignment is out of {ws_max:g}.")
    grade_col, feedback_col = ws.index("Grade"), ws.index("Feedback comments")
    if feedback_col is None:
        warnings.append("The worksheet has no 'Feedback comments' column, so only grades are filled in.")

    excluded = {x.strip().lower() for x in exclude.split(",") if x.strip()}
    rows: list[RowOut] = []
    papers: list[Paper] = []
    only_in_worksheet: list[WorksheetPerson] = []
    negative = unnamed = 0
    for cells, sid in zip(ws.rows, matches):
        identifier, name = ws.cell(cells, "Identifier"), ws.cell(cells, "Full name")
        sub = by_id.get(sid) if sid else None
        student_id = sid or (ws.cell(cells, match_column) if match_column else "")
        grades = sorted(sub.grades, key=lambda g: (g.question.position, g.question_id)) if sub else []
        reviewed = bool(grades) and all(g.status != GradeStatus.pending for g in grades)
        try:
            current, numeric = moodle.parse_grade(cells[grade_col]), True
        except ValueError:
            current, numeric = None, False
        row = RowOut(
            identifier=identifier, name=name, student_id=student_id, submission_id=sub.id if sub else None,
            state=State.skipped, reason=None, current_grade=current, new_grade=None, reviewed=reviewed,
        )
        rows.append(row)
        if sub is None:
            only_in_worksheet.append(WorksheetPerson(identifier=identifier, name=name, student_id=student_id))

        if identifier.strip().lower() in excluded:
            row.reason = "excluded"
        elif sub is None:
            row.reason = "no paper in this exam"
        elif times[sid] > 1:
            row.reason = "more than one worksheet row matches this paper"
        elif ws.cell(cells, "Grade can be changed").strip().lower() == "no":
            row.reason = "the grade is locked in Moodle"
        elif sub.status not in GRADED or not grades:
            row.reason = "not graded yet"
        elif not reviewed and not include_unreviewed:
            row.reason = "not reviewed yet"
        elif any(_score(g) is None for g in grades):
            row.reason = "some questions have no mark"
        elif not numeric:
            row.reason = "the grade already in the worksheet is not a number"
        if row.reason:
            continue

        total = sum(_score(g) for g in grades)
        out_of = sum(g.question.max_points for g in grades)
        if scale and ws_max is not None and out_of:
            total = total * ws_max / out_of
        if total < 0:
            total, negative = 0.0, negative + 1
        total = round(total, 2)
        row.new_grade = total
        row_max = ws_max
        if row_max is not None and total > row_max:
            row.reason = "above the Moodle maximum grade"
            continue

        if current is None:
            row.state = State.new
        elif round(current, 2) == total:
            row.state = State.unchanged
        else:
            row.state = State.override if overwrite else State.kept
        if row.state == State.kept:
            continue

        if current is None or row.state == State.override:
            cells[grade_col] = f"{total:.2f}"
        if feedback_col is not None and (overwrite or not cells[feedback_col].strip()):
            cells[feedback_col] = moodle.feedback_html(
                [(g.question.number, _score(g), g.question.max_points, _feedback(g)) for g in grades]
            )
        number = moodle.participant_number(identifier)
        if number is None:
            unnamed += 1
            continue
        stem = _safe_filename(sub.student.external_id, fallback=f"submission-{sub.id}")
        papers.append(Paper(identifier, name, moodle.feedback_filename(name, number, stem), sub))

    if negative:
        warnings.append(f"{negative} total(s) below zero are written as 0, because Moodle does not accept negative grades.")
    if unnamed:
        warnings.append(f"{unnamed} row(s) have no participant number in 'Identifier', so their PDF is left out of the ZIPs.")

    matched = {m for m in matches if m}
    preview = Preview(
        columns=ws.columns,
        match_column=match_column,
        max_grade=MaxGrade(worksheet=ws_max, exam=exam_max),
        rows=rows,
        only_in_worksheet=only_in_worksheet,
        only_in_exam=[
            ExamPerson(submission_id=s.id, student_id=s.student.external_id, name=s.student.name)
            for s in subs
            if s.student.external_id not in matched
        ],
        warnings=warnings,
    )
    return Plan(exam=exam, preview=preview, worksheet=ws, papers=papers)


@router.post("/preview", response_model=Preview)
def preview_export(plan: Plan = Depends(build_plan)):
    return plan.preview


@router.post("/worksheet")
def export_worksheet(exam_id: int, plan: Plan = Depends(build_plan)):
    return Response(
        moodle.serialize(plan.worksheet),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="exam-{exam_id}-moodle-grades.csv"'},
    )


# Annotated size of a paper, so that downloading part N does not render every other part again. The key covers all that goes into the PDF.
_sizes: OrderedDict[str, int] = OrderedDict()
_SIZES_MAX = 5000


def _render(plan: Plan, paper: Paper, storage: Storage) -> bytes:
    s = paper.sub
    if not storage.exists(s.pdf_path):
        raise HTTPException(409, f"The scan of {s.student.external_id} is missing; exclude that row to export the rest")
    return _export_pdf(s, plan.exam.name, storage.read(s.pdf_path), s.pages, s.grades)


def _size_key(plan: Plan, s: Submission) -> str:
    state = (
        plan.exam.name, s.id, s.pdf_path, s.student.external_id, s.student.name,
        [(p.index, p.question_numbers) for p in s.pages],
        sorted((g.id, g.version, g.status.value, _score(g), _feedback(g), g.question.number, g.question.max_points) for g in s.grades),
    )
    return hashlib.sha256(repr(state).encode()).hexdigest()


def _split(plan: Plan, storage: Storage) -> tuple[list[list[int]], list[int], list[int], str]:
    sizes = []
    for paper in plan.papers:
        key = _size_key(plan, paper.sub)
        size = _sizes.get(key)
        if size is None:
            size = _sizes[key] = len(_render(plan, paper, storage))
            while len(_sizes) > _SIZES_MAX:
                _sizes.popitem(last=False)
        sizes.append(size)
    parts, too_large = moodle.split_parts([(p.filename, n) for p, n in zip(plan.papers, sizes)], moodle.ZIP_LIMIT)
    layout = repr([[plan.papers[i].filename for i in part] for part in parts])
    return parts, too_large, sizes, hashlib.sha256(layout.encode()).hexdigest()[:16]


def _part_name(exam_id: int, number: int) -> str:
    return f"exam-{exam_id}-moodle-feedback-part{number}.zip"


@router.post("/chunks", response_model=Chunks)
def export_chunks(exam_id: int, plan: Plan = Depends(build_plan), storage: Storage = Depends(get_storage)):
    parts, too_large, sizes, plan_id = _split(plan, storage)
    return Chunks(
        plan=plan_id,
        parts=[
            Part(
                part=n,
                filename=_part_name(exam_id, n),
                size_bytes=22 + sum(moodle.entry_size(plan.papers[i].filename, sizes[i]) for i in part),
                count=len(part),
            )
            for n, part in enumerate(parts, 1)
        ],
        too_large=[TooLarge(identifier=plan.papers[i].identifier, name=plan.papers[i].name, size_bytes=sizes[i]) for i in too_large],
    )


@router.post("/feedback.zip")
def export_feedback_zip(
    exam_id: int,
    part: int = Query(..., ge=1),
    plan_id: str | None = Form(None, alias="plan"),
    plan: Plan = Depends(build_plan),
    storage: Storage = Depends(get_storage),
):
    parts, _, _, current = _split(plan, storage)
    if plan_id and plan_id != current:
        raise HTTPException(409, "Marks or papers changed since the ZIP parts were prepared; prepare them again")
    if part > len(parts):
        raise HTTPException(404, "No such part")
    buf = io.BytesIO()
    # Stored, not deflated: the scans are already compressed, and the part sizes are then exact.
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in parts[part - 1]:
            zf.writestr(plan.papers[i].filename, _render(plan, plan.papers[i], storage))
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{_part_name(exam_id, part)}"'},
    )
