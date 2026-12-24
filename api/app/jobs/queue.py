"""DB-backed job queue: a submission with status `queued` is a pending grading job."""

import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, selectinload

from app import pdf, telemetry
from app.config import Settings
from app.db import is_sqlite, rowcount
from app.grader.base import (
    GraderProvider,
    PageImage,
    QuestionSpec,
    RubricSpec,
    apply_roster,
)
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

log = logging.getLogger("worker.queue")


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
        if rowcount(won) == 1:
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


def _claim_id(db: Session, model, row_id: int, queued, taken, worker_id: str | None):
    """Take ONE named job (what a Procrastinate task does): the conditional UPDATE re-checks the status, so a job that was
    already taken, finished, deleted or requeued meanwhile is simply not claimed (None) and the task has nothing to do."""
    won = db.execute(
        update(model)
        .where(model.id == row_id, model.status == queued)
        .values(status=taken, claimed_at=utcnow(), claimed_by=worker_id, error=None)
    )
    db.commit()
    return db.get(model, row_id, populate_existing=True) if rowcount(won) == 1 else None


def claim_submission(db: Session, submission_id: int, worker_id: str | None = None) -> Submission | None:
    return _claim_id(db, Submission, submission_id, SubmissionStatus.queued, SubmissionStatus.grading, worker_id)


def claim_split_job(db: Session, job_id: int, worker_id: str | None = None) -> SplitJob | None:
    return _claim_id(db, SplitJob, job_id, SplitJobStatus.queued, SplitJobStatus.processing, worker_id)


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
    return rowcount(r1) + rowcount(r2) + rowcount(r3)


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
    return rowcount(r1) + rowcount(r2) + rowcount(r3)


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


def for_grader(images: list[PageImage], settings: Settings) -> list[PageImage]:
    """The pages as sent to the model: cleaned up when IMAGE_PREPROCESS is on, else the very same objects. Stored images stay as rendered."""
    if not settings.image_preprocess:
        return images
    from app.pdf.preprocess import preprocess_page

    return [PageImage(index=i.index, png=preprocess_page(i.png, max_edge=settings.image_max_edge)) for i in images]


def process(db: Session, sub: Submission, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Render, grade and persist one claimed submission. Never raises; failures mark it `failed`."""
    # job_id is the submission id here (a queued submission is the job); log lines from this thread carry these until it ends
    with structlog.contextvars.bound_contextvars(job_id=sub.id, submission_id=sub.id, exam_id=sub.exam_id), telemetry.job_span(
        "grade_submission", job_id=sub.id, submission_id=sub.id, exam_id=sub.exam_id
    ):
        _process(db, sub, provider, storage, settings)


def _process(db: Session, sub: Submission, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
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

        outcome = provider.grade(for_grader(images, settings), spec, model)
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


SPLIT_HEARTBEAT_SECONDS = 60.0


@contextmanager
def _heartbeat(db: Session, job_id: int, claimed_by: str | None, every: float = SPLIT_HEARTBEAT_SECONDS):
    """While a split job runs, keep moving its claimed_at forward (in its own session), so recover_stale does not take a long job for an
    orphaned one. A long PDF is several model calls (claude_cli.propose_split cuts it into chunks), each up to the timeout times the
    attempts: together far more than the stale cutoff, which is sized for ONE grading call."""
    stop = threading.Event()

    def beat():
        while not stop.wait(every):
            try:
                with Session(bind=db.get_bind()) as s:
                    s.execute(
                        update(SplitJob)
                        .where(SplitJob.id == job_id, SplitJob.status == SplitJobStatus.processing, SplitJob.claimed_by.is_(claimed_by) if claimed_by is None else SplitJob.claimed_by == claimed_by)
                        .values(claimed_at=utcnow())
                    )
                    s.commit()
            except Exception:  # a missed beat only risks a duplicate run later; never kill the job for it
                log.warning("split job %s: heartbeat failed", job_id, exc_info=True)

    t = threading.Thread(target=beat, name=f"split-{job_id}-heartbeat", daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()


def process_split(db: Session, job: SplitJob, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Render pages and run Claude auto-split for one claimed SplitJob. Never raises."""
    with structlog.contextvars.bound_contextvars(job_id=job.id, exam_id=job.exam_id), telemetry.job_span(
        "split_pdf", job_id=job.id, exam_id=job.exam_id
    ), _heartbeat(db, job.id, job.claimed_by):
        _process_split(db, job, provider, storage, settings)


def _process_split(db: Session, job: SplitJob, provider: GraderProvider, storage: Storage, settings: Settings) -> None:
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


def _claim_one_regrade(db: Session, worker_id: str | None, submission_id: int | None = None) -> Grade | None:
    """Atomically take the oldest queued single-question re-evaluation (of one paper, when named)."""
    if is_sqlite(db.get_bind()) or submission_id is not None:  # conditional UPDATE: correct on Postgres too (row lock, re-checked)
        for _ in range(5):
            cond = [Grade.regrade_status == "queued"] + ([Grade.submission_id == submission_id] if submission_id is not None else [])
            cand = db.scalar(select(Grade.id).where(*cond).order_by(Grade.id).limit(1))
            if cand is None:
                return None
            won = db.execute(
                update(Grade)
                .where(Grade.id == cand, Grade.regrade_status == "queued")
                .values(regrade_status="processing", regrade_claimed_at=utcnow(), regrade_claimed_by=worker_id, regrade_error=None)
            )
            db.commit()
            if rowcount(won) == 1:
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


def claim_next_regrade(db: Session, worker_id: str | None = None, submission_id: int | None = None) -> list[Grade]:
    """Atomically take the oldest queued re-evaluation (of the named paper, for a Procrastinate task) plus every other queued one
    of the same paper on the same rubric version, so a bulk re-evaluation sends each paper's pages to the model once, not once
    per question."""
    first = _claim_one_regrade(db, worker_id, submission_id)
    if first is None:
        return []
    claimed = [first]
    sibling_ids = db.scalars(
        select(Grade.id)
        .where(
            Grade.submission_id == first.submission_id,
            Grade.regrade_status == "queued",
            Grade.regrade_rubric_id == first.regrade_rubric_id,
        )
        .order_by(Grade.id)
    ).all()
    for gid in sibling_ids:
        won = db.execute(
            update(Grade)
            .where(Grade.id == gid, Grade.regrade_status == "queued")
            .values(regrade_status="processing", regrade_claimed_at=utcnow(), regrade_claimed_by=worker_id, regrade_error=None)
        )
        db.commit()
        if rowcount(won) == 1:
            g = db.get(Grade, gid, populate_existing=True)
            if g is not None:
                claimed.append(g)
    return claimed


def _regrade_failed(db: Session, grade_ids: list[int], sub_id: int, provider: GraderProvider, model: str, msg: str) -> None:
    log.warning("re-evaluation of grade(s) %s failed (provider=%s model=%s): %s", grade_ids, provider.name, model, msg)
    db.rollback()
    for gid in grade_ids:
        g = db.get(Grade, gid)
        if g is None:  # the paper was regraded or deleted meanwhile
            continue
        # The grade keeps its old values; only the job is marked failed (the TA can try again).
        g.regrade_status = "failed"
        g.regrade_error = msg
        g.regrade_claimed_at = None
        g.regrade_claimed_by = None
    # Deleting a paper does not wait for a question re-evaluation (only for full grading): its history row would point nowhere.
    if db.get(Submission, sub_id) is not None:
        db.add(GradingRun(submission_id=sub_id, provider=provider.name, model=model, error=f"question re-evaluation: {msg}"))
    db.commit()


def process_regrade(db: Session, grades: list[Grade], provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    """Evaluate the given questions of ONE paper again in a single model call (all on the same rubric version, named by the
    jobs; each question is matched by number there). Only the pages the full evaluation found those questions on are sent,
    each once. Never raises; failures leave the grades as they were."""
    with structlog.contextvars.bound_contextvars(job_id=grades[0].submission_id, submission_id=grades[0].submission_id), telemetry.job_span(
        "regrade_questions", submission_id=grades[0].submission_id, questions=len(grades)
    ):
        _process_regrade(db, grades, provider, storage, settings)


def _process_regrade(db: Session, grades: list[Grade], provider: GraderProvider, storage: Storage, settings: Settings) -> None:
    grade_ids = [g.id for g in grades]
    sub_id = grades[0].submission_id
    exam_id = db.scalar(select(Submission.exam_id).where(Submission.id == sub_id))
    exam = db.get(Exam, exam_id) if exam_id is not None else None  # None: the paper was deleted meanwhile
    model = (exam.model_override if exam else None) or settings.claude_model
    try:
        numbers = [g.question.number for g in grades]
        target_rubric_id = grades[0].regrade_rubric_id or grades[0].question.rubric_id
        targets = {
            t.number: t
            for t in db.scalars(select(Question).where(Question.rubric_id == target_rubric_id, Question.number.in_(numbers)))
        }
        missing = [n for n in numbers if n not in targets]
        if missing:
            return _regrade_failed(
                db, grade_ids, sub_id, provider, model, f"Question {', '.join(missing)} does not exist in that rubric version"
            )
        target_ids = {n: t.id for n, t in targets.items()}
        spec = RubricSpec(
            questions=[
                QuestionSpec(
                    number=targets[n].number,
                    text=targets[n].text,
                    max_points=targets[n].max_points,
                    expected_answer=targets[n].expected_answer,
                    criteria=targets[n].criteria or [],
                )
                for n in numbers
            ]
        )
        pages = db.scalars(select(Page).where(Page.submission_id == sub_id).order_by(Page.index)).all()
        # The union of the pages the full evaluation found these questions on; a question it found nowhere needs every page.
        found_any = {n: any(n in (p.question_numbers or []) for p in pages) for n in numbers}
        if all(found_any.values()):
            chosen = [p for p in pages if any(n in (p.question_numbers or []) for n in numbers)]
        else:
            chosen = list(pages)
        if not chosen:
            return _regrade_failed(db, grade_ids, sub_id, provider, model, "The paper has no pages")
        images = [PageImage(index=i, png=storage.read(p.image_path)) for i, p in enumerate(chosen, start=1)]
        db.rollback()  # no open transaction during the model call
        outcome = provider.grade(for_grader(images, settings), spec, model)
        results = {x.question_number: x for x in outcome.result.questions}
        for n in numbers:
            results[n]  # raises KeyError if the model skipped one
    except Exception as e:
        return _regrade_failed(db, grade_ids, sub_id, provider, model, str(e) or type(e).__name__)

    try:
        saved = 0
        for gid, n in zip(grade_ids, numbers):
            g = db.get(Grade, gid)
            if g is None:  # the whole paper was regraded or deleted meanwhile
                continue
            q = results[n]
            g.question_id = target_ids[n]
            g.ai_score, g.ai_feedback, g.ai_note, g.ai_confidence = q.score, q.feedback, q.note, q.confidence
            g.final_score = g.final_feedback = g.reviewed_by = g.reviewed_at = None
            g.status = GradeStatus.pending
            g.version += 1  # an open review of the old values now gets the "changed by someone else" 409
            g.regrade_status = g.regrade_rubric_id = g.regrade_error = g.regrade_claimed_at = g.regrade_claimed_by = None
            saved += 1
        if not saved:
            return
        sub = db.get(Submission, sub_id)
        if sub is not None and sub.status == SubmissionStatus.reviewed:
            sub.status = SubmissionStatus.ready_for_review  # a grade needs review again
        db.add(
            GradingRun(
                submission_id=sub_id,
                provider=provider.name,
                model=outcome.model or model,
                raw_output=f"question(s) {', '.join(numbers)} re-evaluated on {len(images)} page(s)\n{outcome.raw_output}",
            )
        )
        db.commit()
    except Exception as e:
        _regrade_failed(db, grade_ids, sub_id, provider, model, f"Saving results failed: {e}")
