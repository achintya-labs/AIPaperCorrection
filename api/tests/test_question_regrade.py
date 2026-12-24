"""Re-evaluating one question after the first full evaluation, and showing which rubric version each question was graded on."""

from app.grader.base import GraderError
from app.grader.fake import FakeProvider
from app.jobs import queue
from app.models import (
    Grade,
    GradeStatus,
    GradingRun,
    Question,
    Rubric,
    Submission,
    SubmissionStatus,
)
from tests.support import TestSession, client, login  # noqa: F401  (fixtures)
from tests.test_jobs import run, seed, storage, tables  # noqa: F401  (fixtures and helpers)


def graded_paper(storage, client):
    """One paper, fully evaluated on rubric v1 (Q1 /4 on page 1, Q2 /6 on page 2: the fake grader's layout)."""
    exam_id, (sid,) = seed(storage)
    run(storage)
    login(client, "admin@x.io")
    detail = client.get(f"/submissions/{sid}/detail").json()
    return exam_id, sid, {g["question_number"]: g for g in detail["grades"]}


def add_rubric_v2(exam_id, q1_max=8.0, with_q2=True):
    with TestSession() as s:
        qs = [Question(number="1", max_points=q1_max, position=0, text="new wording")]
        if with_q2:
            qs.append(Question(number="2", max_points=6, position=1))
        s.add(Rubric(exam_id=exam_id, version=2, questions=qs))
        s.commit()


class Spy(FakeProvider):
    def __init__(self):
        super().__init__()
        self.calls = []

    def _attempt(self, pages, rubric, model, feedback):
        self.calls.append(([p.index for p in pages], [q.number for q in rubric.questions]))
        return super()._attempt(pages, rubric, model, feedback)


def test_each_grade_and_the_paper_say_which_rubric_they_used(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    assert {g["rubric_version"] for g in grades.values()} == {1}
    assert client.get(f"/submissions/{sid}/detail").json()["rubric_versions"] == [1]
    assert client.get(f"/submissions?exam_id={exam_id}").json()[0]["rubric_versions"] == [1]


def test_reevaluating_one_question_on_a_newer_rubric(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    r = client.post(f"/grades/{grades['1']['id']}/regrade", json={})
    assert r.status_code == 200 and r.json() == {"queued": 1, "rubric_version": 2}
    g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}
    assert g["1"]["regrade_status"] == "queued" and g["1"]["regrade_rubric_version"] == 2 and g["1"]["rubric_version"] == 1

    spy = Spy()
    assert run(storage, spy) is True
    assert spy.calls == [([1], ["1"])]  # only page 1, where question 1 was found, and only that question
    detail = client.get(f"/submissions/{sid}/detail").json()
    g = {x["question_number"]: x for x in detail["grades"]}
    assert g["1"]["rubric_version"] == 2 and g["1"]["max_points"] == 8 and g["1"]["ai_score"] == 4 and g["1"]["question_text"] == "new wording"
    assert g["1"]["regrade_status"] is None and g["1"]["version"] == 2 and g["1"]["status"] == "pending"
    assert g["2"]["rubric_version"] == 1 and g["2"]["ai_score"] == g["2"]["ai_score"] and g["2"]["version"] == 1  # untouched
    assert detail["rubric_versions"] == [1, 2]
    assert client.get(f"/submissions?exam_id={exam_id}").json()[0]["rubric_versions"] == [1, 2]
    with TestSession() as s:
        assert s.query(GradingRun).filter_by(submission_id=sid).count() == 2
        assert s.get(Submission, sid).rubric_id is not None
    assert run(storage) is False


def test_a_specific_old_version_can_be_chosen_and_a_reviewed_grade_needs_force(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    gid = grades["2"]["id"]
    with TestSession() as s:
        g = s.get(Grade, gid)
        g.status, g.final_score, g.final_feedback = GradeStatus.overridden, 1.0, "ta"
        s.commit()
    assert client.post(f"/grades/{gid}/regrade", json={"rubric_version": 1}).status_code == 409
    assert client.post(f"/grades/{gid}/regrade", json={"rubric_version": 1, "force": True}).json()["rubric_version"] == 1
    assert client.post(f"/grades/{gid}/regrade", json={}).status_code == 409  # already queued
    run(storage)
    g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}["2"]
    assert g["rubric_version"] == 1 and g["status"] == "pending" and g["final_score"] is None and g["version"] == 2


def test_completed_paper_goes_back_to_review(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    with TestSession() as s:
        for g in s.query(Grade).filter_by(submission_id=sid):
            g.status = GradeStatus.reviewed
        s.get(Submission, sid).status = SubmissionStatus.reviewed
        s.commit()
    assert client.post(f"/grades/{grades['1']['id']}/regrade", json={"force": True}).status_code == 200
    run(storage)
    with TestSession() as s:
        assert s.get(Submission, sid).status == SubmissionStatus.ready_for_review


def test_refusals(storage, client):
    exam_id, (sid,) = seed(storage)  # not graded yet
    login(client, "admin@x.io")
    assert client.post("/grades/999/regrade", json={}).status_code == 404
    run(storage)
    gid = client.get(f"/submissions/{sid}/detail").json()["grades"][0]["id"]
    assert client.post(f"/grades/{gid}/regrade", json={"rubric_version": 7}).status_code == 422
    add_rubric_v2(exam_id, with_q2=False)
    q2 = next(g["id"] for g in client.get(f"/submissions/{sid}/detail").json()["grades"] if g["question_number"] == "2")
    assert client.post(f"/grades/{q2}/regrade", json={}).status_code == 422  # question 2 is not in the latest rubric
    with TestSession() as s:
        s.get(Submission, sid).status = SubmissionStatus.queued
        s.commit()
    assert client.post(f"/grades/{gid}/regrade", json={}).status_code == 409  # a full evaluation is pending
    login(client, "ta@x.io")
    assert client.post(f"/grades/{gid}/regrade", json={}).status_code == 403  # grading is an admin action


class Boom(FakeProvider):
    def _attempt(self, *a, **k):
        raise GraderError("model exploded")


def test_failure_keeps_the_old_grade_and_can_be_retried(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    gid = grades["1"]["id"]
    client.post(f"/grades/{gid}/regrade", json={})
    run(storage, Boom())
    g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}["1"]
    assert g["regrade_status"] == "failed" and "model exploded" in g["regrade_error"]
    assert g["rubric_version"] == 1 and g["ai_score"] == grades["1"]["ai_score"] and g["version"] == 1
    assert client.post(f"/grades/{gid}/regrade", json={}).status_code == 200  # try again
    run(storage)
    g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}["1"]
    assert g["regrade_status"] is None and g["rubric_version"] == 2


def test_orphaned_reevaluations_are_requeued(storage, client):
    from datetime import timedelta

    exam_id, sid, grades = graded_paper(storage, client)
    client.post(f"/grades/{grades['1']['id']}/regrade", json={})
    with TestSession() as s:
        assert [g.regrade_status for g in queue.claim_next_regrade(s, "w1")] == ["processing"]
        assert queue.recover_own(s, "w1") == 1
        assert queue.claim_next_regrade(s, "w2")
        assert queue.recover_stale(s, timedelta(seconds=-1)) == 1


def test_old_rubric_versions_can_be_listed_and_read(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    versions = client.get(f"/exams/{exam_id}/rubrics").json()
    assert [(v["version"], v["questions"], v["total_points"], v["papers"]) for v in versions] == [(2, 2, 14.0, 0), (1, 2, 10.0, 1)]
    old = client.get(f"/exams/{exam_id}/rubrics/1").json()
    assert old["version"] == 1 and [q["max_points"] for q in old["questions"]] == [4, 6]
    assert client.get(f"/exams/{exam_id}/rubrics/9").status_code == 404
    assert client.get("/exams/999/rubrics").status_code == 404
    login(client, "ta@x.io")  # a TA sees rubrics only of exams they are assigned to
    assert client.get(f"/exams/{exam_id}/rubrics").status_code == 404


def test_bulk_reevaluation_of_chosen_questions_across_papers(storage, client):
    exam_id, sids = seed(storage, n_subs=3)
    for _ in sids:
        run(storage)
    login(client, "admin@x.io")
    add_rubric_v2(exam_id)
    with TestSession() as s:  # a TA already reviewed question 1 of the first paper; the third paper is not evaluated
        g = s.query(Grade).filter(Grade.submission_id == sids[0]).join(Question).filter(Question.number == "1").one()
        g.status = GradeStatus.reviewed
        s.get(Submission, sids[2]).status = SubmissionStatus.uploaded
        s.commit()
    body = {"submission_ids": sids, "question_numbers": ["1"]}
    r = client.post("/submissions/bulk/regrade-questions", json=body)
    assert r.json() == {"queued": 1, "skipped": 2, "papers": 1, "rubric_version": 2}  # reviewed one and the unevaluated paper skipped
    r = client.post("/submissions/bulk/regrade-questions", json={**body, "force": True})
    assert r.json()["queued"] == 1 and r.json()["skipped"] == 2  # now the reviewed one; the first is already queued, the third not evaluated
    spy = Spy()
    while run(storage, spy):
        pass
    assert len(spy.calls) == 2 and all(c[1] == ["1"] for c in spy.calls)
    for sid in sids[:2]:
        g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}
        assert g["1"]["rubric_version"] == 2 and g["2"]["rubric_version"] == 1
    # both questions, on the old version, on one paper
    r = client.post("/submissions/bulk/regrade-questions", json={"submission_ids": sids[:1], "question_numbers": ["1", "2"], "rubric_version": 1, "force": True})
    assert r.json()["queued"] == 2 and r.json()["rubric_version"] == 1
    assert client.post("/submissions/bulk/regrade-questions", json={**body, "rubric_version": 9}).status_code == 422
    assert client.post("/submissions/bulk/regrade-questions", json={**body, "submission_ids": [999]}).status_code == 404
    assert client.post("/submissions/bulk/regrade-questions", json={**body, "question_numbers": []}).status_code == 422


def test_several_questions_of_one_paper_are_evaluated_in_one_call(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    r = client.post("/submissions/bulk/regrade-questions", json={"submission_ids": [sid], "question_numbers": ["1", "2"]})
    assert r.json()["queued"] == 2
    spy = Spy()
    assert run(storage, spy) is True
    assert spy.calls == [([1, 2], ["1", "2"])]  # one call: each page sent once, both questions together
    g = {x["question_number"]: x for x in client.get(f"/submissions/{sid}/detail").json()["grades"]}
    assert all(x["regrade_status"] is None and x["rubric_version"] == 2 and x["version"] == 2 for x in g.values())
    assert run(storage) is False


def test_paper_list_shows_how_many_questions_are_being_reevaluated(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    def listed():
        return client.get(f"/submissions?exam_id={exam_id}").json()[0]["regrading"]

    assert listed() == 0
    client.post(f"/grades/{grades['1']['id']}/regrade", json={})
    assert listed() == 1
    run(storage)
    assert listed() == 0


def test_forced_bulk_reevaluation_clears_ta_override_and_reopens_the_paper(storage, client):
    exam_id, sid, grades = graded_paper(storage, client)
    add_rubric_v2(exam_id)
    with TestSession() as s:  # Q1 overridden by a TA, Q2 reviewed as is; the paper is complete
        for g in s.query(Grade).filter_by(submission_id=sid).join(Question):
            if g.question.number == "1":
                g.status, g.final_score, g.final_feedback, g.reviewed_by = GradeStatus.overridden, 1.0, "ta text", 1
            else:
                g.status = GradeStatus.reviewed
        s.get(Submission, sid).status = SubmissionStatus.reviewed
        s.commit()
    body = {"submission_ids": [sid], "question_numbers": ["1"]}
    r = client.post("/submissions/bulk/regrade-questions", json=body)  # without force the TA's work is protected
    assert r.json()["queued"] == 0 and r.json()["skipped"] == 1
    assert client.post("/submissions/bulk/regrade-questions", json={**body, "force": True}).json()["queued"] == 1
    run(storage)
    with TestSession() as s:
        by_q = {g.question.number: g for g in s.query(Grade).filter_by(submission_id=sid).join(Question)}
        q1, q2 = by_q["1"], by_q["2"]
        assert q1.status == GradeStatus.pending and q1.final_score is None and q1.final_feedback is None
        assert q1.reviewed_by is None and q1.reviewed_at is None and q1.ai_score is not None
        assert q2.status == GradeStatus.reviewed  # the other question keeps its review
        assert s.get(Submission, sid).status == SubmissionStatus.ready_for_review


def test_failed_reevaluation_of_a_deleted_paper_does_not_crash_the_worker(storage, client):
    """Deleting a paper does not wait for a question re-evaluation: when that one then fails, nothing may point at the gone paper."""
    _, sid, grades = graded_paper(storage, client)
    assert client.post(f"/grades/{grades['1']['id']}/regrade", json={}).status_code == 200
    with TestSession() as s:
        claimed = queue.claim_next_regrade(s, "w")
        assert [g.id for g in claimed] == [grades["1"]["id"]]
        assert client.delete(f"/submissions/{sid}").status_code == 204

        class Fails(FakeProvider):
            def _attempt(self, *a, **kw):
                raise GraderError("model down")

        queue.process_regrade(s, claimed, Fails(), storage, queue.Settings())
    with TestSession() as s:
        assert s.query(GradingRun).filter_by(submission_id=sid).count() == 0
