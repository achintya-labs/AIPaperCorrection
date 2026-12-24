import { useEffect, useState } from "react";
import { client, unwrap, errMsg } from "../lib/api";
import { deleteExamFlow } from "../lib/actions";
import { confirmBox } from "../lib/dialog";
import type { Exam } from "../lib/types";
import { Alert } from "./ui";
import ExamSubmissions from "./ExamSubmissions";
import ImportWizard from "./ImportWizard";
import RubricEditor from "./RubricEditor";

import ExamOverview from "./ExamOverview";
import { can, pickTab as chooseTab, visibleTabs, type ExamTab } from "../lib/access";

export default function ExamAdmin({ id, permissions = [], userId }: { id: number; permissions?: string[]; userId?: number }) {
  const TABS = visibleTabs(permissions); // only the tabs this person's role allows; the API refuses the rest as well
  const mayDelete = can(permissions, "exams.delete");
  const [exam, setExam] = useState<Exam | null>(null);
  const [model, setModel] = useState("");
  const [tab, setTab] = useState<ExamTab | null>(null);
  const [tabReady, setTabReady] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [name, setName] = useState("");
  const [nameSaved, setNameSaved] = useState(false);
  const [lockBusy, setLockBusy] = useState(false);

  // Keep the chosen tab across reloads (and in the URL): #papers, #import, ...
  useEffect(() => {
    setTab(chooseTab(window.location.hash, permissions));
    setTabReady(true);
  }, [permissions.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  const pickTab = (t: ExamTab) => {
    setTab(t);
    window.history.replaceState(null, "", `#${t}`);
  };

  useEffect(() => {
    let alive = true;
    unwrap(client.GET("/exams"))
      .then((list) => {
        if (!alive) return;
        const e = list.find((x) => x.id === id);
        if (!e) return setError("Exam not found");
        setExam(e); setModel(e.model_override ?? ""); setName(e.name);
      })
      .catch((e) => { if (alive) setError(errMsg(e)); });
    return () => { alive = false; };
  }, [id]);

  async function saveModel() {
    if (!exam) return;
    setError(""); setSaved(false);
    try {
      setExam(await unwrap(client.PATCH("/exams/{exam_id}", { params: { path: { exam_id: id } }, body: { name: exam.name, model_override: model.trim() || null } })));
      setSaved(true);
    } catch (e) { setError(errMsg(e)); }
  }

  async function toggleLock(locked: boolean) {
    if (!exam || lockBusy) return;
    if (locked && !(await confirmBox({
      title: `Lock “${exam.name}”?`,
      message: "Its papers will leave TAs' queues and they will no longer be able to edit or approve grades, though they can still view and download papers.",
      confirmLabel: "Lock exam",
    }))) return;
    setError(""); setLockBusy(true);
    try {
      setExam(await unwrap(client.PATCH("/exams/{exam_id}", { params: { path: { exam_id: id } }, body: { name: exam.name, model_override: exam.model_override, ta_locked: locked } })));
    } catch (e) { setError(errMsg(e)); } finally { setLockBusy(false); }
  }

  async function saveName() {
    if (!exam) return;
    const next = name.trim();
    if (!next) return setError("The exam needs a name");
    setError(""); setNameSaved(false);
    try {
      // PATCH replaces both fields, so send the model override as it is saved, not the unsaved draft.
      const updated = await unwrap(client.PATCH("/exams/{exam_id}", { params: { path: { exam_id: id } }, body: { name: next, model_override: exam.model_override } }));
      setExam(updated); setName(updated.name); setNameSaved(true);
    } catch (e) { setError(errMsg(e)); }
  }

  async function removeExam() {
    if (!exam) return;
    setError("");
    try {
      if (await deleteExamFlow(exam)) window.location.href = "/admin/exams";
    } catch (e) { setError(errMsg(e)); }
  }

  if (error && !exam) return <Alert tone="bad">{error}</Alert>;
  if (!exam) return <p className="muted">Loading…</p>;

  return (
    <div className="stack">
      <div>
        <a href="/admin/exams" className="small">← Exams</a>
        <h1 style={{ margin: ".25rem 0 0" }}>{exam.name}</h1>
      </div>
      {error && <Alert tone="bad">{error}</Alert>}
      <div className="tabs" role="tablist">
        {TABS.map(({ key, label }) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => pickTab(key)}>{label}</button>
        ))}
      </div>
      {tabReady && tab === "rubric" && <RubricEditor examId={id} canEdit={can(permissions, "rubric.edit")} />}
      {tabReady && tab === "import" && <ImportWizard examId={id} />}
      {tabReady && tab === "papers" && <ExamSubmissions examId={id} canManage={can(permissions, "papers.manage")} canDownload={can(permissions, "papers.download")} userId={userId} />}
      {tabReady && tab === "overview" && <ExamOverview examId={id} canExport={can(permissions, "overview.export")} />}
      {tabReady && !tab && <Alert tone="warn">Your role can't open any part of this exam.</Alert>}
      {tabReady && tab === "advanced" && (
        <div className="stack">
          <div className="card row" style={{ alignItems: "flex-end" }}>
            <div className="grow" style={{ maxWidth: 360 }}>
              <label htmlFor="exam-name">Exam name</label>
              <input id="exam-name" type="text" value={name} maxLength={255} onChange={(e) => { setName(e.target.value); setNameSaved(false); }} />
            </div>
            <button onClick={saveName} disabled={!name.trim() || name.trim() === exam.name}>Save</button>
            {nameSaved && <span className="small" style={{ color: "var(--ok)" }}>Renamed. Only the label changes; papers, rubric and grades stay as they are.</span>}
          </div>
          <div className="card row" style={{ alignItems: "flex-end" }}>
            <div className="grow" style={{ maxWidth: 360 }}>
              <label htmlFor="model">Grading model for this exam</label>
              <input id="model" type="text" className="mono" value={model} placeholder="Server default" onChange={(e) => { setModel(e.target.value); setSaved(false); }} />
            </div>
            <button onClick={saveModel} disabled={(exam.model_override ?? "") === model.trim()}>Save</button>
            {saved && <span className="small" style={{ color: "var(--ok)" }}>Saved. Applies to papers graded from now on.</span>}
          </div>
          <div className="card row between">
            <div className="grow" style={{ minWidth: 0 }}>
              <strong>Lock exam</strong>
              <div className="small muted">Stops TAs from grading this exam. Its papers leave their queue and they can no longer edit or approve grades, but they can still view the papers and download them. Papers, grades and the grading queue are kept, and admins are unaffected. Unlock to let TAs grade again.</div>
            </div>
            <label className="check" style={{ flex: "none" }}>
              <input type="checkbox" checked={!!exam.ta_locked} disabled={lockBusy} onChange={(e) => toggleLock(e.target.checked)} />
              <span>{lockBusy ? "Saving…" : exam.ta_locked ? "Locked" : "Open"}</span>
            </label>
          </div>
          {mayDelete && <div className="card row between">
            <div>
              <strong>Delete exam</strong>
              <div className="small muted">Permanently removes all rubric versions, papers, and grades in this exam.</div>
            </div>
            <button className="danger" onClick={removeExam}>Delete exam</button>
          </div>}
        </div>
      )}
    </div>
  );
}
