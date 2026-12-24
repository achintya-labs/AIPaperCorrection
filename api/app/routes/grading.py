from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth import require_admin, require_permission
from app.db import get_db
from app.grader import GraderError, get_provider
from app.jobs.dispatch import enqueue_grading, enqueue_regrades
from app.models import (
    Exam,
    Grade,
    GradeStatus,
    Question,
    Rubric,
    Submission,
    SubmissionStatus,
)
from app.permissions import Permission

router = APIRouter(tags=["grading"])

papers_tab = Depends(require_permission(Permission.papers_manage))


class QueueResult(BaseModel):
    queued: int


class BulkGradeIn(BaseModel):
    submission_ids: list[int] = Field(min_length=1)
    force: bool = False  # allow discarding TA-reviewed grades


class BulkGradeResult(BaseModel):
    queued: int
    skipped: int  # already queued/being graded, or TA-reviewed (without force)


class RegradeIn(BaseModel):
    rubric_version: int | None = None  # None = latest at the time the job runs
    force: bool = False  # allow discarding TA-reviewed grades


def _require_rubric(db: Session, exam_ids: set[int]) -> None:
    for exam_id in exam_ids:
        if db.scalar(select(Rubric.id).where(Rubric.exam_id == exam_id).limit(1)) is None:
            raise HTTPException(409, "Create a rubric before grading papers")


@router.post("/exams/{exam_id}/queue", response_model=QueueResult, dependencies=[papers_tab])
def queue_exam(exam_id: int, db: Session = Depends(get_db)):
    """Grade everything that hasn't been graded: queue every submission that is uploaded or failed."""
    if not db.get(Exam, exam_id):
        raise HTTPException(404, "Exam not found")
    if db.scalar(select(Rubric.id).where(Rubric.exam_id == exam_id).limit(1)) is None:
        raise HTTPException(409, "Create a rubric before queueing submissions")
    result = db.execute(
        update(Submission)
        .where(
            Submission.exam_id == exam_id,
            Submission.status.in_([SubmissionStatus.uploaded, SubmissionStatus.failed]),
        )
        .values(status=SubmissionStatus.queued, error=None)
        .returning(Submission.id)
    )
    ids = list(result.scalars())
    enqueue_grading(db, ids)
    db.commit()
    return QueueResult(queued=len(ids))


@router.post("/submissions/bulk/grade", response_model=BulkGradeResult, dependencies=[papers_tab])
def grade_selected(body: BulkGradeIn, db: Session = Depends(get_db)):
    """Start grading (or regrading) the chosen papers with the latest rubric. Papers already queued or being
    graded are skipped, and so are papers with TA-reviewed grades unless force=true."""
    ids = set(body.submission_ids)
    subs = db.scalars(select(Submission).where(Submission.id.in_(ids))).all()
    if len(subs) != len(ids):
        raise HTTPException(404, "Submission not found")
    _require_rubric(db, {s.exam_id for s in subs})
    reviewed = set(
        db.scalars(
            select(Grade.submission_id).where(Grade.submission_id.in_(ids), Grade.status != GradeStatus.pending)
        )
    )
    queued: list[int] = []
    for sub in subs:
        if sub.status in (SubmissionStatus.queued, SubmissionStatus.grading):
            continue
        if sub.id in reviewed and not body.force:
            continue
        sub.rubric_id = None  # latest rubric at the time the job runs
        sub.status = SubmissionStatus.queued
        sub.error = None
        queued.append(sub.id)
    enqueue_grading(db, queued)
    db.commit()
    return BulkGradeResult(queued=len(queued), skipped=len(subs) - len(queued))


@router.post("/submissions/{submission_id}/regrade", response_model=QueueResult, dependencies=[papers_tab])
def regrade(submission_id: int, body: RegradeIn, db: Session = Depends(get_db)):
    sub = db.get(Submission, submission_id)
    if not sub:
        raise HTTPException(404, "Submission not found")
    _require_rubric(db, {sub.exam_id})
    if sub.status in (SubmissionStatus.queued, SubmissionStatus.grading):
        raise HTTPException(409, "Submission is already queued or being graded")
    reviewed = db.scalar(
        select(Grade.id)
        .where(Grade.submission_id == sub.id, Grade.status != GradeStatus.pending)
        .limit(1)
    )
    if reviewed and not body.force:
        raise HTTPException(409, "TA-reviewed grades would be discarded; pass force=true to proceed")

    rubric_id = None
    if body.rubric_version is not None:
        rubric_id = db.scalar(
            select(Rubric.id).where(Rubric.exam_id == sub.exam_id, Rubric.version == body.rubric_version)
        )
        if rubric_id is None:
            raise HTTPException(422, f"No rubric version {body.rubric_version} for this exam")
    sub.rubric_id = rubric_id
    sub.status = SubmissionStatus.queued
    sub.error = None
    enqueue_grading(db, [sub.id])
    db.commit()
    return QueueResult(queued=1)


class QuestionRegradeIn(BaseModel):
    rubric_version: int | None = None  # None = the latest rubric version (the question with the same number in it)
    force: bool = False  # allow discarding a TA's review of this question


class QuestionRegradeOut(BaseModel):
    queued: int
    rubric_version: int


@router.post("/grades/{grade_id}/regrade", response_model=QuestionRegradeOut, dependencies=[papers_tab])
def regrade_question(grade_id: int, body: QuestionRegradeIn, db: Session = Depends(get_db)):
    """Evaluate ONE question again, after the paper's first full evaluation (that is what tells us which pages it is on).
    Only those pages are sent. The grade then belongs to the chosen rubric version, so a paper can mix versions.
    The AI result replaces the old one and the grade goes back to "pending" (needs review)."""
    grade = db.get(Grade, grade_id)
    if not grade:
        raise HTTPException(404, "Grade not found")
    sub = db.get(Submission, grade.submission_id)
    if sub is None:
        raise HTTPException(404, "Paper not found")
    if sub.status not in (SubmissionStatus.ready_for_review, SubmissionStatus.reviewed):
        raise HTTPException(409, f"The paper is {sub.status.value}: evaluate it fully first")
    if grade.regrade_status in ("queued", "processing"):
        raise HTTPException(409, "This question is already being re-evaluated")
    if grade.status != GradeStatus.pending and not body.force:
        raise HTTPException(409, "A TA-reviewed grade would be discarded; pass force=true to proceed")
    query = select(Rubric).where(Rubric.exam_id == sub.exam_id)
    rubric = db.scalar(query.where(Rubric.version == body.rubric_version) if body.rubric_version is not None else query.order_by(Rubric.version.desc()).limit(1))
    if rubric is None:
        raise HTTPException(422, f"No rubric version {body.rubric_version} for this exam" if body.rubric_version is not None else "Create a rubric first")
    if db.scalar(select(Question.id).where(Question.rubric_id == rubric.id, Question.number == grade.question.number)) is None:
        raise HTTPException(422, f"Question {grade.question.number} does not exist in rubric version {rubric.version}")
    grade.regrade_status = "queued"
    grade.regrade_rubric_id = rubric.id
    grade.regrade_error = None
    enqueue_regrades(db, [grade.submission_id])
    db.commit()
    return QuestionRegradeOut(queued=1, rubric_version=rubric.version)


class BulkQuestionRegradeIn(BaseModel):
    submission_ids: list[int] = Field(min_length=1)
    question_numbers: list[str] = Field(min_length=1)  # the questions to re-evaluate, in every selected paper
    rubric_version: int | None = None  # None = the latest
    force: bool = False  # allow discarding TA-reviewed grades of those questions


class BulkQuestionRegradeOut(BaseModel):
    queued: int  # questions queued
    skipped: int  # questions left alone (see the endpoint's description)
    papers: int  # papers that got at least one question queued
    rubric_version: int | None


@router.post("/submissions/bulk/regrade-questions", response_model=BulkQuestionRegradeOut, dependencies=[papers_tab])
def regrade_questions_selected(body: BulkQuestionRegradeIn, db: Session = Depends(get_db)):
    """Re-evaluate the chosen questions (by number) in every selected paper, each on the rubric version given (default: latest).
    Questions are skipped when the paper isn't evaluated yet or is queued or being graded, when the question is already being
    re-evaluated or is absent from that rubric version, and, unless force=true, when a TA has reviewed it."""
    ids = set(body.submission_ids)
    subs = db.scalars(select(Submission).where(Submission.id.in_(ids))).all()
    if len(subs) != len(ids):
        raise HTTPException(404, "Submission not found")
    numbers = set(body.question_numbers)
    rubrics: dict[int, Rubric] = {}
    for exam_id in {s.exam_id for s in subs}:
        q = select(Rubric).where(Rubric.exam_id == exam_id)
        r = db.scalar(q.where(Rubric.version == body.rubric_version) if body.rubric_version is not None else q.order_by(Rubric.version.desc()).limit(1))
        if r is None:
            raise HTTPException(422, f"No rubric version {body.rubric_version} for this exam" if body.rubric_version is not None else "Create a rubric first")
        rubrics[exam_id] = r
    target_numbers = {
        rid: set(db.scalars(select(Question.number).where(Question.rubric_id == rid))) for rid in {r.id for r in rubrics.values()}
    }
    queued = skipped = 0
    touched: set[int] = set()
    ready = [s for s in subs if s.status in (SubmissionStatus.ready_for_review, SubmissionStatus.reviewed)]
    grades = db.scalars(
        select(Grade).join(Question, Grade.question_id == Question.id).where(Grade.submission_id.in_([s.id for s in subs]), Question.number.in_(numbers))
    ).all()
    exam_of = {s.id: s.exam_id for s in subs}
    ready_ids = {s.id for s in ready}
    for g in grades:
        rubric = rubrics[exam_of[g.submission_id]]
        if (
            g.submission_id not in ready_ids
            or g.regrade_status in ("queued", "processing")
            or (g.status != GradeStatus.pending and not body.force)
            or g.question.number not in target_numbers[rubric.id]
        ):
            skipped += 1
            continue
        g.regrade_status, g.regrade_rubric_id, g.regrade_error = "queued", rubric.id, None
        queued += 1
        touched.add(g.submission_id)
    enqueue_regrades(db, touched)
    db.commit()
    return BulkQuestionRegradeOut(
        queued=queued, skipped=skipped, papers=len(touched), rubric_version=next(iter(rubrics.values())).version if len({r.id for r in rubrics.values()}) == 1 else None
    )


class UsageWindow(BaseModel):
    key: str
    label: str
    used_percent: float | None  # 0-100; null when only a status is known
    resets_at: str | None  # ISO-8601
    status: str | None  # allowed | allowed_warning | rejected
    detail: str | None = None


class UsageOut(BaseModel):
    source: str  # "subscription" (plan limits: session + weekly) or "api_key" (per-minute API limits)
    model: str
    checked_at: str
    windows: list[UsageWindow]


@router.post("/grader/usage", response_model=UsageOut, dependencies=[Depends(require_admin)])
def grader_usage():
    """Check the remaining quota now. Sends one tiny Haiku request (through the runner), so it is a POST and the UI
    only calls it when an admin presses the button."""
    try:
        return get_provider().usage()
    except GraderError as e:
        raise HTTPException(502, str(e)) from e
    except ValueError as e:  # misconfiguration, as for /grader/status
        raise HTTPException(502, str(e)) from e


@router.get("/grader/status", dependencies=[Depends(require_admin)])
def grader_status():
    """Is the grading backend usable? (e.g. is Claude logged in?) Shown as a banner to admins."""
    try:
        return get_provider().status()
    except Exception as e:  # misconfiguration (missing token, unknown provider, ...)
        return {"ready": False, "detail": str(e)}
