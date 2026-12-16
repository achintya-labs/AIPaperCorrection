import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, errMsg } from "../lib/api";
import type { Question, Rubric, RubricVersion, Submission, User } from "../lib/types";
import { deletePaperFlow } from "../lib/actions";
import { confirmBox, formBox } from "../lib/dialog";
import { Alert, ConfidenceBadge, DownloadIcon, EditIcon, Person, PlayIcon, RegradeIcon, ReviewIcon, RubricBadge, StatusBadge, TrashIcon, fmt } from "./ui";
import { matchesQuery } from "../lib/search";
import { ownsPaper } from "../lib/access";
import { useDismiss } from "../lib/uiHelpers";
import SearchBox, { NoMatches } from "./SearchBox";
import TaMultiSelect from "./TaMultiSelect";
import SelectMenu from "./SelectMenu";

/** canManage false = read-only view (a TA): marks, status and assigned TAs, but no grading, assignment, edits, deletion,
 * review links (a TA with `canDownload` gets ZIP buttons for their own papers). The API refuses those calls to such roles as well. */
export default function ExamSubmissions({ examId, canManage = false, canDownload = false, userId }: { examId: number; canManage?: boolean; canDownload?: boolean; userId?: number }) {
  const [subs, setSubs] = useState<Submission[] | null>(null);
  const [tas, setTas] = useState<User[]>([]);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<{ id: number; ids: Set<number> } | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [bulkTas, setBulkTas] = useState<number[]>([]);
  const [bulkMode, setBulkMode] = useState<"replace" | "add" | "remove" | "round_robin">("add");
  const [busy, setBusy] = useState(false);
  const [rubricVersions, setRubricVersions] = useState<RubricVersion[]>([]);
  const latestRubric = rubricVersions[0]?.version ?? null;
  // The bulk "re-evaluate questions" panel: which rubric version, which of its questions, and whether to override TA reviews.
  const [rq, setRq] = useState<{ version: number; rubric: Rubric | null; numbers: Set<string>; force: boolean } | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const exportBoxRef = useRef<HTMLDivElement>(null);
  const exportBtnRef = useRef<HTMLButtonElement>(null);
  const closeExport = useCallback(() => setExportOpen(false), []);
  useDismiss(exportOpen, exportBoxRef, closeExport, exportBtnRef);

  const load = useCallback(
    () => api<Submission[]>(`/submissions?exam_id=${examId}&scope=exam`).then(setSubs).catch((e) => setError(errMsg(e))),
    [examId],
  );
  useEffect(() => {
    let alive = true;
    api<Submission[]>(`/submissions?exam_id=${examId}&scope=exam`)
      .then((s) => { if (alive) setSubs(s); })
      .catch((e) => { if (alive) setError(errMsg(e)); });
    api<RubricVersion[]>(`/exams/${examId}/rubrics`)
      .then((v) => { if (alive) setRubricVersions(v); })
      .catch(() => {});  // only used to flag papers evaluated on an older version
    api<User[]>("/auth/people")
      .then((u) => { if (alive) setTas(u.filter((x) => x.role === "ta")); })
      .catch((e) => { if (alive) setError(errMsg(e)); });
    return () => { alive = false; };
  }, [examId]);

  // Poll while anything is in flight.
  const active = subs?.some((s) => s.status === "queued" || s.status === "grading" || s.regrading > 0);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [active, load]);

  const taOf = (id: number) => tas.find((t) => t.id === id);
  const taText = (id: number) => { const t = taOf(id); return t ? `${t.name} ${t.email}` : `#${id}`; };

  async function queueWaiting() {
    setError(""); setInfo("");
    if (!(await confirmBox({ title: "Grade all ungraded papers?", message: "Every paper that is uploaded or failed will be sent to Claude.", confirmLabel: "Grade all" }))) return;
    setBusy(true);
    try {
      const r = await api<{ queued: number }>(`/exams/${examId}/queue`, { method: "POST" });
      setInfo(`${r.queued} paper${r.queued === 1 ? "" : "s"} queued for grading.`);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function regrade(s: Submission) {
    setError(""); setInfo("");
    const first = s.status === "uploaded" || s.status === "failed";
    if (!first && !(await confirmBox({ title: `Regrade ${s.student.external_id}?`, message: "Claude's grades for this paper will be replaced.", confirmLabel: "Regrade" }))) return;
    setBusy(true);
    try {
      try {
        await api(`/submissions/${s.id}/regrade`, { method: "POST", json: {} });
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && /force/.test(e.message)) {
          if (!(await confirmBox({ title: "Discard TA edits?", message: "This paper has TA-reviewed grades. Regrading will DISCARD their edits.", confirmLabel: "Regrade anyway", danger: true }))) return;
          await api(`/submissions/${s.id}/regrade`, { method: "POST", json: { force: true } });
        } else {
          throw e;
        }
      }
      setInfo(`${s.student.external_id} queued for grading.`);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function removePaper(s: Submission) {
    setError(""); setInfo("");
    const label = s.student.name ? `${s.student.external_id} (${s.student.name})` : s.student.external_id;
    setBusy(true);
    try {
      if (await deletePaperFlow({ id: s.id, label })) {
        setPicked((p) => { const n = new Set(p); n.delete(s.id); return n; });
        setInfo(`Deleted the paper for ${label}.`);
        await load();
      }
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function saveAssignment() {
    if (!editing) return;
    setBusy(true);
    try {
      await api(`/submissions/${editing.id}/assignment`, { method: "PUT", json: { ta_ids: [...editing.ids] } });
      setEditing(null);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  const toggle = (id: number, on: boolean) =>
    setPicked((p) => { const n = new Set(p); if (on) n.add(id); else n.delete(id); return n; });

  async function gradeSelected() {
    setError(""); setInfo("");
    const ids = (subs ?? []).filter((x) => picked.has(x.id)).map((x) => x.id);
    const gradedBefore = (subs ?? []).filter((x) => picked.has(x.id) && !["uploaded", "failed"].includes(x.status)).length;
    if (!(await confirmBox({
      title: `Grade ${ids.length} selected paper${ids.length === 1 ? "" : "s"}?`,
      message: "They will be sent to Claude." + (gradedBefore ? `\n\n${gradedBefore} already graded; their Claude grades will be replaced.` : ""),
      confirmLabel: "Grade",
    }))) return;
    setBusy(true);
    try {
      type Res = { queued: number; skipped: number };
      let r = await api<Res>(`/submissions/bulk/grade`, { method: "POST", json: { submission_ids: ids } });
      const reviewed = (subs ?? []).filter((x) => picked.has(x.id) && x.grades_reviewed > 0).length;
      if (reviewed && await confirmBox({
        title: "Discard TA edits?",
        message: `${reviewed} selected paper${reviewed === 1 ? " has" : "s have"} TA-reviewed grades and ${reviewed === 1 ? "was" : "were"} skipped.\n\nRegrade anyway and DISCARD those edits?`,
        confirmLabel: "Regrade anyway", danger: true,
      })) {
        const r2 = await api<Res>(`/submissions/bulk/grade`, { method: "POST", json: { submission_ids: ids, force: true } });
        r = { queued: r.queued + r2.queued, skipped: r2.skipped };
      }
      setInfo(`${r.queued} paper${r.queued === 1 ? "" : "s"} queued for grading` + (r.skipped ? `, ${r.skipped} skipped (already queued, grading, or TA-reviewed).` : "."));
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  /** Open the panel on a rubric version (its questions are what can be chosen). */
  function openRq(version: number, keep?: Set<string>, force = false) {
    setRq({ version, rubric: null, numbers: keep ?? new Set(), force });
    api<Rubric>(`/exams/${examId}/rubrics/${version}`)
      .then((r) => setRq((cur) => cur && cur.version === version ? { ...cur, rubric: r, numbers: new Set([...cur.numbers].filter((n) => r.questions.some((q) => q.number === n))) } : cur))
      .catch((e) => { setRq(null); setError(errMsg(e)); });
  }

  async function regradeQuestionsSelected() {
    if (!rq || rq.numbers.size === 0) return;
    setError(""); setInfo("");
    const ids = (subs ?? []).filter((x) => picked.has(x.id)).map((x) => x.id);
    const numbers = (rq.rubric?.questions ?? []).map((q) => q.number).filter((n) => rq.numbers.has(n));
    if (!(await confirmBox({
      title: `Re-evaluate question${numbers.length === 1 ? "" : "s"} ${numbers.join(", ")} in ${ids.length} paper${ids.length === 1 ? "" : "s"}?`,
      message: `Each is graded again on rubric version ${rq.version}, using only the pages it is on. The questions then need review again.` +
        (rq.force ? "\n\nTA-reviewed questions are included: their reviews will be DISCARDED." : ""),
      confirmLabel: "Re-evaluate", danger: rq.force,
    }))) return;
    setBusy(true);
    try {
      const r = await api<{ queued: number; skipped: number; papers: number }>(`/submissions/bulk/regrade-questions`, {
        method: "POST", json: { submission_ids: ids, question_numbers: numbers, rubric_version: rq.version, force: rq.force },
      });
      setInfo(`${r.queued} question${r.queued === 1 ? "" : "s"} in ${r.papers} paper${r.papers === 1 ? "" : "s"} queued for re-evaluation` +
        (r.skipped ? `, ${r.skipped} skipped (paper not evaluated yet, already being re-evaluated, not in that rubric version${rq.force ? "" : ", or reviewed by a TA"}).` : "."));
      setRq(null);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function deleteSelected() {
    setError(""); setInfo("");
    const ids = (subs ?? []).filter((x) => picked.has(x.id)).map((x) => x.id);
    if (!(await confirmBox({
      title: `Delete ${ids.length} selected paper${ids.length === 1 ? "" : "s"}?`,
      message: "Their page images, Claude's grades and any TA review work are permanently deleted. The student records are kept. This can't be undone.",
      confirmLabel: "Delete", danger: true,
    }))) return;
    const del = (force: boolean) =>
      api<{ deleted: number }>(`/submissions/bulk/delete`, { method: "POST", json: { submission_ids: ids, force } });
    setBusy(true);
    try {
      let r;
      try { r = await del(false); }
      catch (e) {
        if (!(e instanceof ApiError && e.status === 409 && /force/.test(e.message))) throw e;
        if (!(await confirmBox({ title: "Delete anyway?", message: e.message, confirmLabel: "Delete anyway", danger: true }))) return;
        r = await del(true);
      }
      setPicked(new Set());
      setInfo(`Deleted ${r.deleted} paper${r.deleted === 1 ? "" : "s"}.`);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function editStudent(s: Submission) {
    setError(""); setInfo("");
    const v = await formBox({
      title: "Edit student",
      fields: [
        { name: "external_id", label: "Roll number", value: s.student.external_id, required: true },
        { name: "name", label: "Name", value: s.student.name },
      ],
    });
    if (!v) return;
    if (v.external_id.trim() === s.student.external_id && v.name.trim() === s.student.name) return;
    setBusy(true);
    try {
      await api(`/students/${s.student.id}`, { method: "PATCH", json: { external_id: v.external_id, name: v.name } });
      setInfo("Student updated.");
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  async function assignSelected() {
    setError(""); setInfo("");
    const ids = (subs ?? []).filter((x) => picked.has(x.id)).map((x) => x.id);
    if (bulkMode === "replace" && bulkTas.length === 0 && !(await confirmBox({ title: `Unassign everyone from ${ids.length} paper${ids.length === 1 ? "" : "s"}?`, confirmLabel: "Unassign", danger: true }))) return;
    setBusy(true);
    try {
      const r = await api<{ updated: number }>(`/submissions/bulk/assignment`, {
        method: "PUT", json: { submission_ids: ids, ta_ids: bulkTas, mode: bulkMode },
      });
      setInfo(`TAs ${{ replace: "set on", add: "added to", remove: "removed from", round_robin: "dealt round robin across" }[bulkMode]} ${r.updated} paper${r.updated === 1 ? "" : "s"}.`);
      await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  const visible = (subs ?? []).filter((s) =>
    matchesQuery([s.student.external_id, s.student.name, s.status.replace(/_/g, " "), ...s.rubric_versions.map((v) => `v${v}`), ...s.ta_ids.map(taText)], q),
  );

  const allVisiblePicked = visible.length > 0 && visible.every((s) => picked.has(s.id));
  const pickedCount = (subs ?? []).filter((s) => picked.has(s.id)).length;

  return (
    <div className="stack">
      <div className="row between">
        <h2 style={{ margin: 0 }}>Papers</h2>
        {!canManage && canDownload && <div className="row">
          <div ref={exportBoxRef} className="export-menu-wrap">
            <button
              ref={exportBtnRef}
              type="button"
              className="btn-icon-text"
              aria-expanded={exportOpen}
              aria-haspopup="menu"
              onClick={() => setExportOpen((o) => !o)}
            >
              <DownloadIcon />
              <span>Download</span>
              <span className="small muted">{exportOpen ? "▲" : "▼"}</span>
            </button>
            {exportOpen && (
              <div className="card menu export-menu" role="menu">
                <a className="menu-option" role="menuitem" href={`/api/exams/${examId}/export.zip`}
                  title="Your assigned papers, annotated where graded" onClick={closeExport}>
                  Download my papers (ZIP)
                </a>
                <a className="menu-option" role="menuitem" href={`/api/exams/${examId}/export.zip?raw=true`}
                  title="The original scans of your assigned papers" onClick={closeExport}>
                  Original scans (ZIP)
                </a>
              </div>
            )}
          </div>
        </div>}
        {canManage && <div className="row">
          <button type="button" className="primary" disabled={busy} onClick={queueWaiting} title="Grade every paper that is uploaded or failed">Grade all ungraded</button>
          <div ref={exportBoxRef} className="export-menu-wrap">
            <button
              ref={exportBtnRef}
              type="button"
              className="btn-icon-text"
              aria-expanded={exportOpen}
              aria-haspopup="menu"
              onClick={() => setExportOpen((o) => !o)}
            >
              <DownloadIcon />
              <span>Export</span>
              <span className="small muted">{exportOpen ? "▲" : "▼"}</span>
            </button>
            {exportOpen && (
              <div className="card menu export-menu" role="menu">
                <a className="menu-option" role="menuitem" href={`/api/exams/${examId}/export.tsv`} onClick={closeExport}>
                  Export grades (TSV)
                </a>
                <a className="menu-option" role="menuitem" href={`/api/exams/${examId}/export.zip`} onClick={closeExport}>
                  Export annotated PDFs (ZIP)
                </a>
                <a className="menu-option" role="menuitem" href={`/api/exams/${examId}/export.zip?raw=true`}
                  title="The original scans of every paper, graded or not" onClick={closeExport}>
                  Export raw PDFs (ZIP)
                </a>
                <a className="menu-option" role="menuitem" href={`/admin/exams/${examId}/moodle`} onClick={closeExport}>
                  Moodle export
                </a>
              </div>
            )}
          </div>
        </div>}
      </div>
      {error && <Alert tone="bad">{error}</Alert>}
      {info && <Alert tone="ok">{info}</Alert>}
      {subs && subs.length > 0 && (
        <SearchBox value={q} onChange={setQ} label="Search papers" placeholder="Search student, TA, status"
          shown={visible.length} total={subs.length} />
      )}
      {canManage && pickedCount > 0 && (
        <div className="card bulkbar">
          <div className="bulk-top">
            <div className="row" style={{ gap: ".6rem" }}>
              <strong>{pickedCount} selected</strong>
              <button className="link" onClick={() => setPicked(new Set())}>Clear</button>
            </div>
            <div className="row" style={{ gap: ".5rem" }}>
              <a className="btn" href={`/api/exams/${examId}/export.zip?ids=${(subs ?? []).filter((x) => picked.has(x.id)).map((x) => x.id).join(",")}`}>Export PDFs (ZIP)</a>
              <button type="button" className="primary" disabled={busy} onClick={gradeSelected}>Grade selected</button>
              <button type="button" disabled={busy || rubricVersions.length === 0} aria-expanded={rq !== null}
                title="Grade only some questions again, in all selected papers"
                onClick={() => rq ? setRq(null) : openRq(latestRubric ?? rubricVersions[0].version)}>Re-evaluate questions…</button>
              <button type="button" className="danger" disabled={busy} onClick={deleteSelected}>Delete selected</button>
            </div>
          </div>
          {rq && (
            <div className="stack" style={{ borderTop: "1px solid var(--border)", paddingTop: ".6rem" }}>
              <div className="row">
                <strong>Re-evaluate questions in {pickedCount} paper{pickedCount === 1 ? "" : "s"}, on rubric version</strong>
                <SelectMenu value={String(rq.version)} ariaLabel="Rubric version" minWidth={150}
                  onChange={(v) => openRq(Number(v), rq.numbers, rq.force)}
                  options={rubricVersions.map((v) => ({ value: String(v.version), label: `version ${v.version}${v.version === latestRubric ? " (latest)" : ""}` }))} />
              </div>
              {!rq.rubric ? <span className="muted small">Loading questions…</span> : (
                <>
                  <div className="row" style={{ gap: ".75rem" }}>
                    <div style={{ minWidth: 220 }}>
                      <QuestionMultiSelect
                        questions={rq.rubric.questions}
                        selected={rq.numbers}
                        onChange={(numbers) => setRq((cur) => cur && { ...cur, numbers })}
                      />
                    </div>
                    <label className="row" style={{ gap: ".4rem", margin: 0, color: "var(--text)" }}>
                      <input type="checkbox" checked={rq.force} onChange={(e) => setRq((cur) => cur && { ...cur, force: e.target.checked })} />
                      <span className="small">Include TA-reviewed questions (discards their review)</span>
                    </label>
                  </div>
                </>
              )}
              <div className="row">
                <button type="button" className="primary" disabled={busy || !rq.rubric || rq.numbers.size === 0} onClick={regradeQuestionsSelected}>
                  Re-evaluate {rq.numbers.size || ""} question{rq.numbers.size === 1 ? "" : "s"}
                </button>
                <button type="button" className="link" onClick={() => setRq(null)}>Cancel</button>
              </div>
            </div>
          )}
          <div className="bulk-assign">
            <div className="bulk-mode">
              <SelectMenu value={bulkMode} onChange={setBulkMode} ariaLabel="How to apply TAs" minWidth={130}
                options={[{ value: "add", label: "Add TAs" }, { value: "round_robin", label: "Round robin" }, { value: "replace", label: "Set TAs" }, { value: "remove", label: "Remove TAs" }]} />
            </div>
            <div className="bulk-ta"><TaMultiSelect tas={tas} selected={bulkTas} onChange={setBulkTas} /></div>
            <button type="button" onClick={assignSelected} disabled={busy || (bulkTas.length === 0 && bulkMode !== "replace")}>Apply</button>
          </div>
        </div>
      )}
      <div className="card table-card has-menu">
        {!subs ? <p className="muted" style={{ padding: "1rem" }}>Loading…</p> : subs.length === 0 ? (
          <p className="muted" style={{ padding: "1rem" }}>No papers imported yet.</p>
        ) : visible.length === 0 ? (
          <NoMatches query={q} onClear={() => setQ("")} />
        ) : (
          <table>
            <thead><tr>
              {canManage && <th style={{ width: 28 }}>
                <input type="checkbox" aria-label="Select all shown papers" checked={allVisiblePicked}
                  onChange={(e) => setPicked((p) => { const n = new Set(p); visible.forEach((v) => e.target.checked ? n.add(v.id) : n.delete(v.id)); return n; })} />
              </th>}<th>Student</th><th>Status</th><th title="Rubric version(s) the paper was evaluated on">Rubric</th><th>Marks</th><th>Min confidence</th><th>Overall</th><th>TAs</th>{(canManage || canDownload) && <th></th>}</tr></thead>
            <tbody>
              {visible.map((s) => (
                <tr key={s.id}>
                  {canManage && <td><input type="checkbox" aria-label={`Select ${s.student.external_id}`} checked={picked.has(s.id)} onChange={(e) => toggle(s.id, e.target.checked)} /></td>}
                  <td className="student-cell">
                    <div className="row" style={{ gap: ".35rem", flexWrap: "nowrap" }}>
                      <div className="student-info" title={s.student.name ? `${s.student.external_id} · ${s.student.name}` : s.student.external_id}>
                        <strong>{s.student.external_id}</strong>
                        {s.student.name && <span className="small muted student-name">{s.student.name}</span>}
                      </div>
                      {canManage && <button type="button" className="icon-btn" aria-label={`Edit ${s.student.external_id}`} title="Edit roll number / name"
                        disabled={busy} onClick={() => editStudent(s)}><EditIcon /></button>}
                    </div>
                  </td>
                  <td>
                    <StatusBadge status={s.status} />
                    {s.regrading > 0 && (
                      <div style={{ marginTop: ".25rem" }}><span className="badge warn" title="Claude is re-evaluating these questions; the grades change when it finishes">
                        re-evaluating {s.regrading} question{s.regrading === 1 ? "" : "s"}…
                      </span></div>
                    )}
                  </td>
                  <td><RubricBadge versions={s.rubric_versions} latest={latestRubric} /></td>
                  <td>{s.max_score != null ? `${fmt(s.score_total)} / ${fmt(s.max_score)}` : "–"}</td>
                  <td><ConfidenceBadge value={s.min_confidence} /></td>
                  <td><ConfidenceBadge value={s.overall_confidence} /></td>
                  <td className="tas-cell">
                    {canManage && editing?.id === s.id && editing ? (
                      <div className="stack" style={{ minWidth: 220 }}>
                        <TaMultiSelect
                          tas={tas}
                          selected={[...editing.ids]}
                          onChange={(ids) => setEditing({ id: s.id, ids: new Set(ids) })}
                        />
                        <div className="row">
                          <button type="button" className="primary" disabled={busy} onClick={saveAssignment}>Save</button>
                          <button type="button" disabled={busy} onClick={() => setEditing(null)}>Cancel</button>
                        </div>
                      </div>
                    ) : (
                      <div className="tas-view">
                        <div className="tas-list">
                          {s.ta_ids.length
                            ? s.ta_ids.map((id) => taOf(id) ? <Person key={id} user={taOf(id)} /> : <span key={id} className="muted">#{id}</span>)
                            : <span className="muted">unassigned</span>}
                        </div>
                        {canManage && <button type="button" className="icon-btn" aria-label={`Edit TAs for ${s.student.external_id}`} title="Edit assigned TAs"
                          disabled={busy} onClick={() => setEditing({ id: s.id, ids: new Set(s.ta_ids) })}><EditIcon /></button>}
                      </div>
                    )}
                  </td>
                  {!canManage && canDownload && <td>
                    <div className="actions-row">
                      {ownsPaper(s.ta_ids, userId) && ( // only the TA's own papers; the API refuses the rest
                        <a className="btn icon-action" href={`/api/submissions/${s.id}/export.pdf`}
                          aria-label={`Download PDF for ${s.student.external_id}`} title="Download PDF">
                          <DownloadIcon />
                        </a>
                      )}
                    </div>
                  </td>}
                  {canManage && <td>
                    <div className="actions-row">
                      {["ready_for_review", "reviewed"].includes(s.status) && (
                        <a
                          className="btn icon-action warn"
                          href={`/review/${s.id}`}
                          aria-label={s.status === "reviewed" ? `Open review for ${s.student.external_id}` : `Review ${s.student.external_id}`}
                          title={s.status === "reviewed" ? "Open review" : "Review paper"}
                        >
                          <ReviewIcon />
                        </a>
                      )}
                      <a
                        className="btn icon-action"
                        href={`/api/submissions/${s.id}/export.pdf`}
                        aria-label={`Export PDF for ${s.student.external_id}`}
                        title="Export PDF"
                      >
                        <DownloadIcon />
                      </a>
                      {!["queued", "grading"].includes(s.status) && (() => {
                        const initial = ["uploaded", "failed"].includes(s.status);
                        return (
                          <button
                            type="button"
                            className="icon-action"
                            disabled={busy}
                            aria-label={`${initial ? "Grade" : "Regrade"} ${s.student.external_id}`}
                            title={initial ? "Grade paper" : "Regrade paper"}
                            onClick={() => regrade(s)}
                          >
                            {initial ? <PlayIcon /> : <RegradeIcon />}
                          </button>
                        );
                      })()}
                      <button
                        type="button"
                        className="icon-action bad"
                        disabled={busy || s.status === "grading"}
                        aria-label={`Delete ${s.student.external_id}`}
                        title={s.status === "grading" ? "Being graded right now; try again when it finishes" : "Permanently delete this paper"}
                        onClick={() => removePaper(s)}
                      >
                        <TrashIcon />
                      </button>
                    </div>
                  </td>}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function QuestionMultiSelect({
  questions,
  selected,
  onChange,
}: {
  questions: Question[];
  selected: Set<string>;
  onChange: (next: Set<string>) => void;
}) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(open, boxRef, close, triggerRef);

  const picked = questions.filter((q) => selected.has(q.number));
  const label =
    picked.length === 0 ? <span className="muted">Select questions…</span>
      : picked.length === 1 ? `Q${picked[0].number} (${fmt(picked[0].max_points)} pts)`
      : `${picked.length} questions selected`;

  return (
    <div ref={boxRef} style={{ position: "relative" }}>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="multiselect-trigger"
      >
        <span className="multiselect-label">{label}</span>
        <span className="small muted">{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <div className="card menu" style={{ minWidth: 240 }}>
          <div className="row between" style={{ padding: "0 .3rem .25rem" }}>
            <button type="button" className="link small" onClick={() => onChange(new Set(questions.map((q) => q.number)))}>
              Select all
            </button>
            {selected.size > 0 && (
              <button type="button" className="link small" onClick={() => onChange(new Set())}>
                Clear
              </button>
            )}
          </div>
          <div style={{ display: "grid", gap: ".2rem" }}>
            {questions.map((q) => {
              const checked = selected.has(q.number);
              return (
                <label key={q.number} className={`check multiselect-option${checked ? " selected" : ""}`}>
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) => {
                      const next = new Set(selected);
                      if (e.target.checked) next.add(q.number);
                      else next.delete(q.number);
                      onChange(next);
                    }}
                  />
                  <span>Q{q.number} <span className="muted small">({fmt(q.max_points)} pts)</span></span>
                </label>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
