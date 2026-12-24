import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { client, unwrap, ApiError, errMsg } from "../lib/api";
import type { Grade, RubricVersion, SubmissionDetail } from "../lib/types";
import { can } from "../lib/access";
import { confirmBox } from "../lib/dialog";
import { pageKeyDirection } from "../lib/pageKeys";
import PdfViewer from "./PdfViewer";
import { withQuery } from "./QueryProvider";
import { Alert, ConfidenceBadge, NextIcon, PrevIcon, RegradeIcon, RubricBadge, StatusBadge, fmt } from "./ui";

interface Draft { score: string; feedback: string }
const LOW = 0.35;

const baseline = (g: Grade): Draft => ({
  score: String(g.final_score ?? g.ai_score ?? 0),
  feedback: g.final_feedback ?? g.ai_feedback,
});

export default withQuery(Review);

function Review({ id }: { id: number }) {
  const [detail, setDetail] = useState<SubmissionDetail | null>(null);
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [page, setPage] = useState(1);
  const [activeGrade, setActiveGrade] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<number | "complete" | null>(null);
  // Per-grade notice, e.g. "changed by someone else".
  const [notes, setNotes] = useState<Record<number, { tone: "bad" | "warn" | "ok"; text: string }>>({});
  // Re-evaluating a single question (admins): which grade has its panel open, and the rubric version chosen for it.
  const [rubricModal, setRubricModal] = useState<Grade | null>(null);

  useEffect(() => {
    if (!rubricModal) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setRubricModal(null); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [rubricModal]);

  const qc = useQueryClient();
  const detailKey = ["submissions", id, "detail"];
  const fetchDetail = () => unwrap(client.GET("/submissions/{submission_id}/detail", { params: { path: { submission_id: id } } })) as Promise<SubmissionDetail>;

  // While a question is being re-evaluated, look for the result every 3 s (and not otherwise). A grade that came back changed (a new
  // version) is replaced and its draft reset; the others only take over the re-evaluation status, so edits in progress are not lost.
  const detailRef = useRef<SubmissionDetail | null>(null);
  detailRef.current = detail;
  const waiting = detail?.grades.some((g) => g.regrade_status === "queued" || g.regrade_status === "processing") ?? false;
  const detailQ = useQuery({ queryKey: detailKey, queryFn: fetchDetail, refetchInterval: waiting ? 3000 : false });
  const appliedRef = useRef<SubmissionDetail | null>(null);
  useEffect(() => {
    const d = detailQ.data;
    if (!d || appliedRef.current === d) return;
    appliedRef.current = d;
    const cur = detailRef.current;
    if (!cur) {
      setDetail(d);
      setDrafts(Object.fromEntries(d.grades.map((g) => [g.id, baseline(g)])));
      return;
    }
    const changed = new Set<number>();
    const grades = d.grades.map((n) => {
      const old = cur.grades.find((g) => g.id === n.id);
      if (!old || old.version !== n.version) { changed.add(n.id); return n; }
      return { ...old, regrade_status: n.regrade_status, regrade_error: n.regrade_error, regrade_rubric_version: n.regrade_rubric_version };
    });
    setDetail({ ...cur, status: d.status, rubric_versions: d.rubric_versions, grades });
    if (changed.size) setDrafts((all) => ({ ...all, ...Object.fromEntries(grades.filter((g) => changed.has(g.id)).map((g) => [g.id, baseline(g)])) }));
  }, [detailQ.data]);
  const loadError = detailQ.error ? errMsg(detailQ.error) : "";

  const meQ = useQuery({ queryKey: ["auth", "me"], queryFn: () => unwrap(client.GET("/auth/me")), retry: false });
  const canManage = meQ.data ? can(meQ.data.permissions, "papers.manage") : false;
  const examId = detail?.exam_id;
  const versionsQ = useQuery({
    queryKey: ["exams", examId, "rubrics"],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubrics", { params: { path: { exam_id: examId! } } })),
    enabled: examId != null,
    retry: false,
  });
  const versions: RubricVersion[] = versionsQ.data ?? [];

  // The three writes. Callers keep the try/catch below, so a 409 reaches them as an ApiError carrying the current grade.
  const saveM = useMutation({
    mutationFn: ({ g, d }: { g: Grade; d: Draft }) =>
      unwrap(client.PATCH("/grades/{grade_id}", { params: { path: { grade_id: g.id } }, body: { version: g.version, final_score: Number(d.score), final_feedback: d.feedback } })) as Promise<Grade>,
  });
  const regradeM = useMutation({
    mutationFn: ({ g, target }: { g: Grade; target: number }) =>
      unwrap(client.POST("/grades/{grade_id}/regrade", { params: { path: { grade_id: g.id } }, body: { rubric_version: target, force: g.status !== "pending" } })),
  });
  const unapproveM = useMutation({
    mutationFn: (g: Grade) =>
      unwrap(client.POST("/grades/{grade_id}/unapprove", { params: { path: { grade_id: g.id } }, body: { version: g.version } })) as Promise<Grade>,
  });
  const completeM = useMutation({
    mutationFn: () => client.POST("/submissions/{submission_id}/complete", { params: { path: { submission_id: id } } }),
  });

  // A new page starts at its top, not wherever the previous one was scrolled to.
  const sheetRef = useRef<HTMLDivElement>(null);
  useEffect(() => { sheetRef.current?.scrollTo({ top: 0, left: 0 }); }, [page]);

  const gradeRefs = useRef<Record<number, HTMLElement | null>>({});
  const thumbsRef = useRef<HTMLDivElement>(null);
  const thumbRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const pageQsRef = useRef<HTMLDivElement>(null);
  const pageQRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const hasDetail = detail !== null;

  const keepInBar = (bar: HTMLElement | null, item: HTMLElement | null | undefined) => {
    if (!bar || !item) return;
    const left = item.offsetLeft;
    const right = left + item.offsetWidth;
    if (left < bar.scrollLeft) bar.scrollTo({ left: Math.max(0, left - 8), behavior: "smooth" });
    else if (right > bar.scrollLeft + bar.clientWidth) bar.scrollTo({ left: right - bar.clientWidth + 8, behavior: "smooth" });
  };

  useEffect(() => { if (hasDetail) keepInBar(thumbsRef.current, thumbRefs.current[page]); }, [page, hasDetail]);
  useEffect(() => { if (hasDetail && activeGrade != null) keepInBar(pageQsRef.current, pageQRefs.current[activeGrade]); }, [activeGrade, page, hasDetail]);

  const pageOf = useMemo(() => {
    const m: Record<string, number> = {};
    detail?.pages.forEach((p) => p.question_numbers.forEach((q) => { m[q] ??= p.index; }));
    return m;
  }, [detail]);

  // Left / Right turn the page. The handler reads the current page and dialog state through refs so the listener is added only once.
  const turnRef = useRef<(dir: "prev" | "next") => void>(() => {});
  const dialogOpenRef = useRef(false);
  dialogOpenRef.current = rubricModal !== null;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const open = dialogOpenRef.current || document.querySelector(".dialog-backdrop") !== null;
      const dir = pageKeyDirection(e, open);
      if (!dir) return;
      e.preventDefault();
      turnRef.current(dir);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  if ((error || loadError) && !detail) return <div className="review-screen"><Alert tone="bad">{error || loadError}</Alert></div>;
  if (!detail) return <div className="review-screen"><p className="muted">Loading…</p></div>;

  const locked = !!detail.locked; // the exam is locked for TAs: read-only
  const editable = !locked && (detail.status === "ready_for_review" || detail.status === "reviewed");
  const current = detail.pages.find((p) => p.index === page);
  const pending = detail.grades.filter((g) => g.status === "pending").length;
  const effective = (g: Grade) => g.final_score ?? g.ai_score ?? 0;
  const total = detail.grades.reduce((s, g) => s + effective(g), 0);
  const maxTotal = detail.grades.reduce((s, g) => s + g.max_points, 0);

  const setDraft = (g: Grade, patch: Partial<Draft>) =>
    setDrafts((d) => ({ ...d, [g.id]: { ...d[g.id], ...patch } }));
  const isDirty = (g: Grade) => {
    const b = baseline(g), d = drafts[g.id];
    return d.score !== b.score || d.feedback !== b.feedback;
  };
  const scoreError = (g: Grade): string => {
    const n = Number(drafts[g.id].score);
    if (drafts[g.id].score.trim() === "" || Number.isNaN(n)) return "Enter a number";
    if (n < -g.max_points || n > g.max_points) return `Must be between ${-g.max_points} and ${g.max_points}`;
    return "";
  };

  function replaceGrade(updated: Grade) {
    setDetail((d) => {
      if (!d) return d;
      const grades = d.grades.map((g) => (g.id === updated.id ? updated : g));
      const status = d.status === "ready_for_review" || d.status === "reviewed"
        ? (grades.some((g) => g.status === "pending") ? "ready_for_review" : "reviewed")
        : d.status;
      return { ...d, status, grades };
    });
  }

  async function save(g: Grade, d: Draft) {
    setBusy(g.id);
    setNotes((n) => { const { [g.id]: _, ...rest } = n; return rest; });
    try {
      const updated = await saveM.mutateAsync({ g, d });
      replaceGrade(updated);
      setDrafts((all) => ({ ...all, [g.id]: baseline(updated) }));
      setNotes((n) => ({ ...n, [g.id]: { tone: "ok", text: updated.status === "reviewed" ? "Approved" : "Saved your changes" } }));
    } catch (e) {
      const conflictCurrent =
        e instanceof ApiError && e.status === 409 && typeof e.detail === "object" && e.detail !== null && "current" in e.detail
          ? (e.detail as { current?: Grade }).current
          : undefined;
      if (conflictCurrent) {
        // Take the new version so the next save is deliberate, but keep the user's draft text.
        const cur = conflictCurrent;
        replaceGrade(cur);
        setNotes((n) => ({
          ...n,
          [g.id]: {
            tone: "warn",
            text: `Someone else changed this grade first (now ${fmt(cur.final_score)} pts: “${cur.final_feedback ?? ""}”). Your draft is kept below — save again to overwrite theirs, or reset to take theirs.`,
          },
        }));
      } else {
        setNotes((n) => ({ ...n, [g.id]: { tone: "bad", text: errMsg(e) } }));
      }
    } finally {
      setBusy(null);
    }
  }

  const latest = versions[0]?.version ?? null;

  /** Queue a re-evaluation of one question on the latest rubric version; the poll above picks the result up. */
  async function startRegrade(g: Grade) {
    const target = latest ?? g.rubric_version;
    const dirty = isDirty(g);
    if ((g.status !== "pending" || dirty) && !(await confirmBox({
      title: `Re-evaluate question ${g.question_number}?`,
      message: `This will re-evaluate on rubric version ${target} using only the page(s) this question is on.` +
        (g.status !== "pending" ? " Your review of this question will be discarded." : "") +
        (dirty ? " Your unsaved edits will be discarded." : ""),
      confirmLabel: "Re-evaluate",
      danger: true,
    }))) return;
    setBusy(g.id);
    setNotes((n) => { const { [g.id]: _, ...rest } = n; return rest; });
    try {
      const r = await regradeM.mutateAsync({ g, target });
      replaceGrade({ ...g, regrade_status: "queued", regrade_error: null, regrade_rubric_version: r.rubric_version });
    } catch (e) {
      setNotes((n) => ({ ...n, [g.id]: { tone: "bad", text: errMsg(e) } }));
    } finally {
      setBusy(null);
    }
  }

  /** Reset: drop the edits in the box and, if the grade was approved or changed, take that back too (pending again). */
  async function reset(g: Grade) {
    if (g.status === "pending") {
      setDrafts((all) => ({ ...all, [g.id]: baseline(g) }));
      return;
    }
    setBusy(g.id);
    setNotes((n) => { const { [g.id]: _, ...rest } = n; return rest; });
    try {
      const updated = await unapproveM.mutateAsync(g);
      replaceGrade(updated);
      setDrafts((all) => ({ ...all, [g.id]: baseline(updated) }));
    } catch (e) {
      const conflictCurrent =
        e instanceof ApiError && e.status === 409 && typeof e.detail === "object" && e.detail !== null && "current" in e.detail
          ? (e.detail as { current?: Grade }).current
          : undefined;
      if (conflictCurrent) {
        replaceGrade(conflictCurrent);
        setNotes((n) => ({
          ...n,
          [g.id]: {
            tone: "warn",
            text: `Someone else changed this grade first (now ${fmt(conflictCurrent.final_score)} pts). Review their edit and reset again if you still want to un-approve it.`,
          },
        }));
      } else {
        setNotes((n) => ({ ...n, [g.id]: { tone: "bad", text: errMsg(e) } }));
      }
    } finally {
      setBusy(null);
    }
  }

  async function complete() {
    const left = detail!.grades.filter((g) => g.status === "pending");
    const dirtyLeft = left.filter((g) => isDirty(g));
    if (!left.length || !(await confirmBox({
      title: "Complete review?",
      message: `${left.length} question(s) are not reviewed yet: ${left.map((g) => `Q${g.question_number}`).join(", ")}. ` +
        "Completing will approve Claude's grade for each of them as it stands." +
        (dirtyLeft.length ? `\n\nUnsaved edits on ${dirtyLeft.map((g) => `Q${g.question_number}`).join(", ")} will be discarded.` : ""),
      confirmLabel: "Approve all and complete",
    }))) return;
    setBusy("complete");
    try {
      await completeM.mutateAsync();
      const d = await qc.fetchQuery({ queryKey: detailKey, queryFn: fetchDetail, staleTime: 0 });
      appliedRef.current = d;
      setDetail(d);
      setDrafts(Object.fromEntries(d.grades.map((g) => [g.id, baseline(g)])));
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(null);
    }
  }

  const focusGrade = (g: Grade) => {
    setActiveGrade(g.id);
    if (!current?.question_numbers.includes(g.question_number) && pageOf[g.question_number]) {
      setPage(pageOf[g.question_number]);
    }
  };
  const activeQuestion = detail.grades.find((g) => g.id === activeGrade)?.question_number ?? null;
  const pageGrades = (current?.question_numbers ?? [])
    .map((qn) => detail.grades.find((g) => g.question_number === qn))
    .filter((g): g is Grade => g !== undefined);
  const jumpToGrade = (g: Grade) => {
    focusGrade(g);
    gradeRefs.current[g.id]?.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  const pageIdx = detail.pages.findIndex((p) => p.index === page);
  const prevPage = pageIdx > 0 ? detail.pages[pageIdx - 1].index : null;
  const nextPage = pageIdx >= 0 && pageIdx < detail.pages.length - 1 ? detail.pages[pageIdx + 1].index : null;
  turnRef.current = (dir) => {
    const to = dir === "prev" ? prevPage : nextPage;
    if (to != null) setPage(to);
  };

  const completeButton = (
    <button className="primary" onClick={complete} disabled={!editable || pending === 0 || busy !== null}
      title={pending ? `Approve the ${pending} remaining question(s)` : "Every question is reviewed"}>
      {pending === 0 ? "Review complete" : "Complete review"}
    </button>
  );

  return (
    <div className="review-screen">
      <div className="review-bar">
        <div className="review-bar-left">
          <a href="/" className="small" style={{ whiteSpace: "nowrap" }}>← My queue</a>
          <h1 className="review-title">
            {detail.student.external_id}
            {detail.student.name && <span className="muted"> · {detail.student.name}</span>}
          </h1>
          <StatusBadge status={detail.status} />
          <ConfidenceBadge value={detail.overall_confidence} label="overall" />
          <RubricBadge versions={detail.rubric_versions} latest={latest} />
        </div>
        <a className="brand review-brand" href="/" title="Back to My queue">
          <img src="/favicon.svg" alt="" width="20" height="20" />
          <span>Paper Grader</span>
        </a>
        <div className="review-bar-right">
          <strong className="small">{fmt(total)} / {fmt(maxTotal)} pts</strong>
          <span className="small muted">{pending ? `${pending} left to check` : "all checked"}</span>
          <div className="row" style={{ gap: ".55rem" }}>
            <a className="btn btn-compact" href={`/api/submissions/${id}/export.pdf`}>Export PDF</a>
            {completeButton}
          </div>
        </div>
      </div>

      {error && <Alert tone="bad">{error}</Alert>}
      {locked && <Alert tone="warn">This exam is locked. You can read this paper, but grading is closed.</Alert>}
      {!locked && !editable && <Alert tone="warn">This paper is {detail.status.replace(/_/g, " ")}{detail.error ? `: ${detail.error}` : ""}. It can't be reviewed right now.</Alert>}

      <div className="review">
        <section className="viewer card" aria-label="Scanned pages">
          <div className="thumbs-row">
            <div className="thumbs" ref={thumbsRef} role="group" aria-label="Pages">
              {detail.pages.map((p) => {
                const hasActive = activeQuestion !== null && p.question_numbers.includes(activeQuestion);
                const cls = [
                  (p.confidence ?? 1) < LOW ? "low" : "",
                  activeQuestion !== null ? (hasActive ? "match" : "dim") : "",
                ].filter(Boolean).join(" ");
                return (
                  <button key={p.index} ref={(el) => { thumbRefs.current[p.index] = el; }} aria-pressed={p.index === page}
                    className={cls} onClick={() => setPage(p.index)}
                    title={p.question_numbers.length ? `Questions ${p.question_numbers.join(", ")}` : "No questions found"}>
                    {p.index}{p.question_numbers.length ? ` · Q${p.question_numbers.join(",")}` : ""}
                  </button>
                );
              })}
            </div>
            {current && <ConfidenceBadge value={current.confidence} />}
          </div>
          {pageGrades.length > 0 && (
            <div className="page-questions" ref={pageQsRef} role="group" aria-label={`Questions on page ${page}`}>
              <span className="small muted">On this page:</span>
              {pageGrades.map((g) => (
                <button
                  key={g.id}
                  ref={(el) => { pageQRefs.current[g.id] = el; }}
                  type="button"
                  aria-pressed={activeGrade === g.id}
                  onClick={() => jumpToGrade(g)}
                  title={`Jump to Question ${g.question_number}`}
                >
                  Q{g.question_number}
                </button>
              ))}
            </div>
          )}
          {current ? (
            <div className="sheet-wrap">
              {detail.pages.length > 1 && (
                <>
                  <button
                    type="button"
                    className="page-nav prev"
                    disabled={prevPage == null}
                    aria-label="Previous page"
                    title="Previous page"
                    onClick={() => prevPage != null && setPage(prevPage)}
                  >
                    <PrevIcon />
                  </button>
                  <button
                    type="button"
                    className="page-nav next"
                    disabled={nextPage == null}
                    aria-label="Next page"
                    title="Next page"
                    onClick={() => nextPage != null && setPage(nextPage)}
                  >
                    <NextIcon />
                  </button>
                </>
              )}
              <PdfViewer src={`/api/submissions/${id}/view.pdf`} page={page} scrollRef={sheetRef} label={`Scanned page ${page}`} />
            </div>
          ) : (
            <p className="muted">No pages yet.</p>
          )}
        </section>

        <section className="stack grades" aria-label="Grades">
          {detail.grades.map((g) => {
            const d = drafts[g.id];
            const err = scoreError(g);
            const dirty = isDirty(g);
            const note = notes[g.id];
            const low = (g.ai_confidence ?? 1) < LOW && g.status === "pending";
            return (
              <article key={g.id} ref={(el) => { gradeRefs.current[g.id] = el; }}
                className={`card grade ${activeGrade === g.id ? "active" : ""} ${low ? "low" : ""}`}
                onClick={() => focusGrade(g)} onFocus={() => focusGrade(g)}>
                <div className="row between">
                  <h3 style={{ margin: 0 }}>Question {g.question_number} <span className="muted">· max {fmt(g.max_points)}</span></h3>
                  <div className="row">
                    <RubricBadge versions={[g.rubric_version]} latest={latest} />
                    <StatusBadge status={g.status} />
                    <ConfidenceBadge value={g.ai_confidence} />
                  </div>
                </div>
                {g.question_text && <p className="small muted" style={{ margin: ".35rem 0" }}>{g.question_text}</p>}
                {(g.expected_answer || g.criteria.length > 0) && (
                  <div className="small" style={{ margin: ".35rem 0" }}>
                    <button type="button" className="link" onClick={() => setRubricModal(g)}>
                      Rubric (version {g.rubric_version})
                    </button>{" "}
                    <a href={`/admin/exams/${detail.exam_id}#rubric`}>all versions</a>
                  </div>
                )}
                <div className="small" style={{ margin: ".5rem 0" }}>
                  <strong>Claude:</strong> {fmt(g.ai_score)} pts
                  <div className="multiline claude-feedback">{g.ai_feedback}</div>
                  {g.ai_note.trim() && (
                    <div className="reviewer-note" role="note">
                      <div className="reviewer-note-title">Note for you (not shown to the student)</div>
                      <div className="multiline">{g.ai_note}</div>
                    </div>
                  )}
                </div>

                <div>
                  <div className="grid2">
                    <div className="field">
                      <label htmlFor={`s-${g.id}`}>Score (out of {fmt(g.max_points)})</label>
                      <input id={`s-${g.id}`} type="number" step="0.5" min={-g.max_points} max={g.max_points} value={d.score}
                        disabled={!editable} aria-invalid={!!err} onChange={(e) => setDraft(g, { score: e.target.value })} />
                      {err && <span className="small" style={{ color: "var(--bad)" }}>{err}</span>}
                    </div>
                  </div>
                  <div className="field">
                    <label htmlFor={`f-${g.id}`}>Feedback</label>
                    <textarea id={`f-${g.id}`} value={d.feedback} disabled={!editable}
                      onChange={(e) => setDraft(g, { feedback: e.target.value })} />
                  </div>
                  {note && <div style={{ marginBottom: ".5rem" }}><Alert tone={note.tone}>{note.text}</Alert></div>}
                  {(g.regrade_status === "queued" || g.regrade_status === "processing") && (
                    <div style={{ marginBottom: ".5rem" }}>
                      <Alert>Re-evaluating this question on rubric version {g.regrade_rubric_version ?? "?"}{g.regrade_status === "processing" ? "…" : " (waiting for a worker)"}</Alert>
                    </div>
                  )}
                  {g.regrade_status === "failed" && (
                    <div style={{ marginBottom: ".5rem" }}><Alert tone="bad">The re-evaluation failed, the grade is unchanged: {g.regrade_error}</Alert></div>
                  )}
                  <div className="row">
                    <button className="primary" disabled={!editable || busy !== null || !!err || !dirty} onClick={() => save(g, d)}>
                      {busy === g.id ? "Saving…" : "Save changes"}
                    </button>
                    <button disabled={!editable || busy !== null || dirty || g.status !== "pending"}
                      title={dirty ? "Save or reset your edits first" : "Mark Claude's grade as checked and correct"}
                      onClick={() => save(g, { score: String(g.ai_score ?? 0), feedback: g.ai_feedback })}>
                      Approve AI grade
                    </button>
                    <button className="link" disabled={!editable || busy !== null || (!dirty && g.status === "pending")}
                      title={g.status === "pending" ? "Discard your edits" : "Discard your edits and un-approve this grade"}
                      onClick={() => reset(g)}>Reset</button>
                    {canManage && (
                      <button type="button" className="btn-icon-text" disabled={!editable || busy !== null || g.regrade_status === "queued" || g.regrade_status === "processing"}
                        title={`Re-evaluate this question on the latest rubric (v${latest ?? g.rubric_version})`}
                        onClick={() => startRegrade(g)}>
                        <RegradeIcon />
                        <span>{busy === g.id ? "Starting…" : "Re-evaluate"}</span>
                      </button>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </section>
      </div>
      {rubricModal && (
        <div className="dialog-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) setRubricModal(null); }}>
          <div className="card dialog" role="dialog" aria-modal="true" aria-labelledby="rubric-modal-title">
            <div className="row between">
              <h2 id="rubric-modal-title" style={{ margin: 0 }}>
                Question {rubricModal.question_number} · Rubric <span className="muted">v{rubricModal.rubric_version}</span>
              </h2>
              <span className="badge neutral">{fmt(rubricModal.max_points)} pts</span>
            </div>
            {rubricModal.question_text && (
              <div className="small muted multiline">{rubricModal.question_text}</div>
            )}
            {rubricModal.expected_answer && (
              <div>
                <span className="field-label">Expected answer</span>
                <div className="multiline small">{rubricModal.expected_answer}</div>
              </div>
            )}
            {rubricModal.criteria.length > 0 && (
              <div>
                <span className="field-label">Grading criteria</span>
                <ul className="small" style={{ margin: ".25rem 0 0", paddingLeft: "1.1rem" }}>
                  {rubricModal.criteria.map((c, i) => (
                    <li key={i}>{c.description} <span className="muted">({c.points > 0 ? "+" : ""}{fmt(c.points)})</span></li>
                  ))}
                </ul>
              </div>
            )}
            <div className="row between" style={{ marginTop: ".25rem" }}>
              <a className="small" href={`/admin/exams/${detail.exam_id}#rubric`}>All versions</a>
              <button type="button" className="primary" onClick={() => setRubricModal(null)}>Close</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
