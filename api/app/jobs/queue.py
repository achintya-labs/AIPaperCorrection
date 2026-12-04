"""DB-backed job queue: a submission with status `queued` is a pending grading job."""

import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger("worker.queue")

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, selectinload

from app import pdf
from app.config import Settings
from app.db import is_sqlite
from app.grader.base import GraderProvider, PageImage, QuestionSpec, RubricSpec, apply_roster
from app.models import (
    Exam,
    Grade,
    GradeStatus,
    GradingRun,
    Page,
    Question,
    Rubric,
    SplitJob,
    SplitJobStatus,
    Submission,
    SubmissionStatus,
)
from app.storage import Storage


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _claim_sqlite(db: Session, model, queued, taken, worker_id: str | None):
    """SQLite has no row locks (FOR UPDATE is ignored), so claim with one conditional UPDATE instead: the WHERE
    re-checks the status, SQLite runs one writer at a time, so exactly one of several threads or processes wins."""
    for _ in range(5):  # lost the race for this row: look at the next oldest
        cand = db.scalar(select(model.id).where(model.status == queued).order_by(model.id).limit(1))
        if cand is None:
            return None
        won = db.execute(
            update(model)
            .where(model.id == cand, model.status == queued)
            .values(status=taken, claimed_at=utcnow(), claimed_by=worker_id, error=None)
        )
        db.commit()
        if won.rowcount == 1:
            return db.get(model, cand, populate_existing=True)
    return None


def claim_next(db: Session, worker_id: str | None = None) -> Submission | None:
    """Atomically take the oldest queued job. SKIP LOCKED lets many workers claim concurrently (Postgres);
    SQLite uses a conditional UPDATE."""
    if is_sqlite(db.get_bind()):
        return _claim_sqlite(db, Submission, SubmissionStatus.queued, SubmissionStatus.grading, worker_id)
    sub = db.scalar(
        select(Submission)
        .where(Submission.status == SubmissionStatus.queued)
        .order_by(Submission.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if sub is None:
        return None
    sub.status = SubmissionStatus.grading
    sub.claimed_at = utcnow()
    sub.claimed_by = worker_id
    sub.error = None
    db.commit()
    return sub


def recover_stale(db: Session, older_than: timedelta) -> int:
    """Requeue jobs whose worker died mid-grading or mid-splitting."""
    cutoff = utcnow() - older_than
    r1 = db.execute(
        update(Submission)
        .where(Submission.status == SubmissionStatus.grading, Submission.claimed_at < cutoff)
        .values(status=SubmissionStatus.queued, claimed_at=None, claimed_by=None)
    )
    r2 = db.execute(
        update(SplitJob)
        .where(SplitJob.status == SplitJobStatus.processing, SplitJob.claimed_at < cutoff)
        .values(status=SplitJobStatus.queued, claimed_at=None, claimed_by=None)
    )
    r3 = db.execute(
        update(Grade)
        .where(Grade.regrade_status == "processing", Grade.regrade_claimed_at < cutoff)
        .values(regrade_status="queued", regrade_claimed_at=None, regrade_claimed_by=None)
    )
    db.commit()
    return r1.rowcount + r2.rowcount + r3.rowcount


def recover_own(db: Session, worker_id: str) -> int:
    """At worker start-up: requeue jobs this worker had claimed before it was restarted.

    Safe because no thread of this worker is running yet. It relies on worker ids being unique per
    running worker (a container's hostname, or WORKER_ID). Anything else still falls back to the
    slower recover_stale.
    """
    r1 = db.execute(
        update(Submission)
        .where(Submission.status == SubmissionStatus.grading, Submission.claimed_by == worker_id)
        .values(status=SubmissionStatus.queued, claimed_at=None, claimed_by=None)
    )
    r2 = db.execute(
        update(SplitJob)
        .where(SplitJob.status == SplitJobStatus.processing, SplitJob.claimed_by == worker_id)
        .values(status=SplitJobStatus.queued, claimed_at=None, claimed_by=None)
    )
    r3 = db.execute(
        update(Grade)
        .where(Grade.regrade_status == "processing", Grade.regrade_claimed_by == worker_id)
        .values(regrade_status="queued", regrade_claimed_at=None, regrade_claimed_by=None)
    )
    db.commit()
    return r1.rowcount + r2.rowcount + r3.rowcount


def _rubric_for(db: Session, sub: Submission) -> Rubric | None:
    if sub.rubric_id:
        return db.get(Rubric, sub.rubric_id)
    return db.scalar(
        select(Rubric)
        .where(Rubric.exam_id == sub.exam_id)
        .options(selectinload(Rubric.questions))
        .order_by(Rubric.version.desc())
        .limit(1)
    )


def _fail(db: Session, sub: Submission, settings: Settings, provider: GraderProvider, model: str, msg: str):
    log.warning("submission %s failed (provider=%s model=%s): %s", sub.id, provider.name, model, msg)
    db.rollback()
    sub = db.merge(sub)
    sub.status = SubmissionStatus.failed
    sub.error = msg
    db.add(GradingRun(submission_id=sub.id, provider=provider.name, model=model, error=msg))
    db.commit()


def process(db: Session, sub: Submission, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Render, grade and persist one claimed submission. Never raises; failures mark it `failed`."""
    exam = db.get(Exam, sub.exam_id)
    model = (exam.model_override if exam else None) or settings.claude_model
    try:
        rubric = _rubric_for(db, sub)
        if rubric is None or not rubric.questions:
            return _fail(db, sub, settings, provider, model, "Exam has no rubric")
        spec = RubricSpec(
            questions=[
                QuestionSpec(
                    number=q.number,
                    text=q.text,
                    max_points=q.max_points,
                    expected_answer=q.expected_answer,
                    criteria=q.criteria or [],
                )
                for q in rubric.questions
            ]
        )
        question_ids = {q.number: q.id for q in rubric.questions}
        rubric_id = rubric.id
        pdf_bytes = storage.read(sub.pdf_path)
        images = [
            PageImage(index=i, png=png)
            for i, png in enumerate(pdf.render_pages(pdf_bytes, dpi=settings.render_dpi), start=1)
        ]
        # Don't sit in an open transaction for the minutes the model call can take.
        db.rollback()

        outcome = provider.grade(images, spec, model)
    except Exception as e:  # GraderError, PdfError, storage errors, ...
        return _fail(db, sub, settings, provider, model, str(e) or type(e).__name__)

    try:
        res = outcome.result
        page_keys = {}
        for img in images:
            key = f"pages/{sub.id}/{img.index}.png"
            storage.save(key, img.png)
            page_keys[img.index] = key

        sub = db.merge(sub)
        db.execute(delete(Page).where(Page.submission_id == sub.id))
        db.execute(delete(Grade).where(Grade.submission_id == sub.id))
        for p in res.pages:
            db.add(
                Page(
                    submission_id=sub.id,
                    index=p.page,
                    image_path=page_keys[p.page],
                    transcription=p.transcription,
                    question_numbers=p.question_numbers,
                    confidence=p.confidence,
                )
            )
        for q in res.questions:
            db.add(
                Grade(
                    submission_id=sub.id,
                    question_id=question_ids[q.question_number],
                    ai_score=q.score,
                    ai_feedback=q.feedback,
                    ai_note=q.note,
                    ai_confidence=q.confidence,
                )
            )
        db.add(
            GradingRun(
                submission_id=sub.id,
                provider=provider.name,
                model=outcome.model or model,
                raw_output=outcome.raw_output,
            )
        )
        sub.rubric_id = rubric_id
        sub.overall_confidence = res.overall_confidence
        sub.status = SubmissionStatus.ready_for_review
        sub.error = None
        db.commit()
    except Exception as e:
        _fail(db, sub, settings, provider, model, f"Saving results failed: {e}")


def claim_next_split(db: Session, worker_id: str | None = None) -> SplitJob | None:
    """Atomically take the oldest queued PDF auto-split job."""
    if is_sqlite(db.get_bind()):
        return _claim_sqlite(db, SplitJob, SplitJobStatus.queued, SplitJobStatus.processing, worker_id)
    job = db.scalar(
        select(SplitJob)
        .where(SplitJob.status == SplitJobStatus.queued)
        .order_by(SplitJob.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        return None
    job.status = SplitJobStatus.processing
    job.claimed_at = utcnow()
    job.claimed_by = worker_id
    job.error = None
    db.commit()
    return job


def process_split(db: Session, job: SplitJob, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Render pages and run Claude auto-split for one claimed SplitJob. Never raises."""
    job_id, exam_id, pdf_path = job.id, job.exam_id, job.pdf_path
    allowed_rolls = list(job.allowed_roll_numbers or [])
    roll_names = {k: v for k, v in dict(job.roll_names or {}).items() if v}
    exam = db.get(Exam, exam_id)
    model = settings.claude_split_model or (exam.model_override if exam else None) or settings.claude_model
    try:
        pdf_bytes = storage.read(pdf_path)
        images = [
            PageImage(index=i, png=png)
            for i, png in enumerate(pdf.render_pages(pdf_bytes, dpi=100), start=1)
        ]
        db.rollback()
        extra = {"roll_names": roll_names} if roll_names else {}
        result = provider.propose_split(images, model, allowed_roll_numbers=allowed_rolls or None, **extra)
        apply_roster(result, roll_names)
        fresh = db.get(SplitJob, job_id)
        if fresh is None:
            return
        fresh.splits = [sp.model_dump() for sp in result.splits]
        fresh.status = SplitJobStatus.ready
        fresh.error = None
        db.commit()
    except Exception as e:
        msg = str(e) or type(e).__name__
        log.warning("split job %s failed (exam=%s model=%s): %s", job_id, exam_id, model, msg)
        db.rollback()
        fresh = db.get(SplitJob, job_id)
        if fresh is None:
            return
        fresh.status = SplitJobStatus.failed
        fresh.error = msg
        db.commit()


def claim_next_regrade(db: Session, worker_id: str | None = None) -> Grade | None:
    """Atomically take the oldest queued single-question re-evaluation."""
    if is_sqlite(db.get_bind()):
        for _ in range(5):
            cand = db.scalar(select(Grade.id).where(Grade.regrade_status == "queued").order_by(Grade.id).limit(1))
            if cand is None:
                return None
            won = db.execute(
                update(Grade)
                .where(Grade.id == cand, Grade.regrade_status == "queued")
                .values(regrade_status="processing", regrade_claimed_at=utcnow(), regrade_claimed_by=worker_id, regrade_error=None)
            )
            db.commit()
            if won.rowcount == 1:
                return db.get(Grade, cand, populate_existing=True)
        return None
    g = db.scalar(
        select(Grade).where(Grade.regrade_status == "queued").order_by(Grade.id).with_for_update(skip_locked=True).limit(1)
    )
    if g is None:
        return None
    g.regrade_status = "processing"
    g.regrade_claimed_at = utcnow()
    g.regrade_claimed_by = worker_id
    g.regrade_error = None
    db.commit()
    return g


def _regrade_failed(db: Session, grade_id: int, sub_id: int, provider: GraderProvider, model: str, msg: str) -> None:
    log.warning("re-evaluation of grade %s failed (provider=%s model=%s): %s", grade_id, provider.name, model, msg)
    db.rollback()
    g = db.get(Grade, grade_id)
    if g is None:  # the paper was regraded or deleted meanwhile
        return
    # The grade keeps its old values; only the job is marked failed (the TA can try again).
    g.regrade_status = "failed"
    g.regrade_error = msg
    g.regrade_claimed_at = None
    g.regrade_claimed_by = None
    db.add(GradingRun(submission_id=sub_id, provider=provider.name, model=model, error=f"question re-evaluation: {msg}"))
    db.commit()


def process_regrade(db: Session, grade: Grade, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Evaluate ONE question again, on the pages the first full evaluation found it on, and against the rubric version the
    job names (the question with the same number there). Never raises; failures leave the grade as it was."""
    grade_id, sub_id = grade.id, grade.submission_id
    exam_id = db.scalar(select(Submission.exam_id).where(Submission.id == sub_id))
    exam = db.get(Exam, exam_id)
    model = (exam.model_override if exam else None) or settings.claude_model
    try:
        number = grade.question.number
        target_rubric_id = grade.regrade_rubric_id or grade.question.rubric_id
        target = db.scalar(select(Question).where(Question.rubric_id == target_rubric_id, Question.number == number))
        if target is None:
            return _regrade_failed(db, grade_id, sub_id, provider, model, f"Question {number} does not exist in that rubric version")
        target_id = target.id
        spec = RubricSpec(
            questions=[
                QuestionSpec(
                    number=target.number,
                    text=target.text,
                    max_points=target.max_points,
                    expected_answer=target.expected_answer,
                    criteria=target.criteria or [],
                )
            ]
        )
        pages = db.scalars(select(Page).where(Page.submission_id == sub_id).order_by(Page.index)).all()
        # Only the pages the full evaluation found this question on (all pages if it found none).
        chosen = [p for p in pages if number in (p.question_numbers or [])] or list(pages)
        if not chosen:
            return _regrade_failed(db, grade_id, sub_id, provider, model, "The paper has no pages")
        images = [PageImage(index=i, png=storage.read(p.image_path)) for i, p in enumerate(chosen, start=1)]
        db.rollback()  # no open transaction during the model call
        outcome = provider.grade(images, spec, model)
        q = next(x for x in outcome.result.questions if x.question_number == number)
    except Exception as e:
        return _regrade_failed(db, grade_id, sub_id, provider, model, str(e) or type(e).__name__)

    try:
        g = db.get(Grade, grade_id)
        if g is None:  # the whole paper was regraded or deleted meanwhile
            return
        g.question_id = target_id
        g.ai_score, g.ai_feedback, g.ai_note, g.ai_confidence = q.score, q.feedback, q.note, q.confidence
        g.final_score = g.final_feedback = g.reviewed_by = g.reviewed_at = None
        g.status = GradeStatus.pending
        g.version += 1  # an open review of the old values now gets the "changed by someone else" 409
        g.regrade_status = g.regrade_rubric_id = g.regrade_error = g.regrade_claimed_at = g.regrade_claimed_by = None
        sub = db.get(Submission, sub_id)
        if sub is not None and sub.status == SubmissionStatus.reviewed:
            sub.status = SubmissionStatus.ready_for_review  # a grade needs review again
        db.add(
            GradingRun(
                submission_id=sub_id,
                provider=provider.name,
                model=outcome.model or model,
                raw_output=f"question {number} re-evaluated on {len(images)} page(s)\n{outcome.raw_output}",
            )
        )
        db.commit()
    except Exception as e:
        _regrade_failed(db, grade_id, sub_id, provider, model, f"Saving results failed: {e}")
