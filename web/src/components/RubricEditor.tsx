import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFieldArray, useForm, useWatch, type Control, type UseFormRegister } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { apiBlob, client, unwrap, ApiError, errMsg } from "../lib/api";
import type { Question, Rubric, RubricVersion } from "../lib/types";
import { fieldErrors, rubricProblems, rubricSchema, type QuestionForm, type RubricForm as RubricFormValues } from "../lib/rubricSchema";
import { downloadBlob, saveBlob } from "../lib/uiHelpers";
import { Alert, fmt } from "./ui";
import SelectMenu from "./SelectMenu";
import { withQuery } from "./QueryProvider";

const blank = (n: number): QuestionForm => ({ number: String(n), text: "", max_points: 1, expected_answer: "", criteria: [] });

/** The editable fields of a rubric's questions (server ids and the like are left out). */
const toForm = (list: Question[]): QuestionForm[] =>
  list.map(({ number, text, max_points, expected_answer, criteria }) => ({
    number, text, max_points, expected_answer,
    criteria: criteria.map(({ description, points }) => ({ description, points })),
  }));

/** What goes to the API / is compared with the last saved state. */
const strip = (list: readonly QuestionForm[]): QuestionForm[] => toForm(list as Question[]);

export default withQuery(RubricEditor);

function RubricEditor({ examId, canEdit = false }: { examId: number; canEdit?: boolean }) {
  if (!canEdit) return <RubricView examId={examId} />;
  return <RubricForm examId={examId} />;
}

/** The questions of one rubric version, read-only. */
function RubricQuestions({ rubric }: { rubric: Rubric }) {
  return (
    <>
      {rubric.questions.map((q) => (
        <div className="card stack" key={q.id ?? q.number}>
          <div className="row between"><strong>Question {q.number}</strong><span className="badge neutral">{fmt(q.max_points)} pts</span></div>
          {q.text && <div><span className="field-label">Question text</span><div style={{ whiteSpace: "pre-wrap" }}>{q.text}</div></div>}
          {q.expected_answer && <div><span className="field-label">Model answer</span><div style={{ whiteSpace: "pre-wrap" }}>{q.expected_answer}</div></div>}
          {q.criteria.length > 0 && (
            <div>
              <span className="field-label">Grading criteria</span>
              <ul style={{ margin: ".25rem 0 0", paddingLeft: "1.1rem" }}>
                {q.criteria.map((c, i) => <li key={i}>{c.description} <span className="muted">({c.points > 0 ? "+" : ""}{fmt(c.points)})</span></li>)}
              </ul>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

/** Every version of the exam's rubric: pick one to read it (old versions are immutable, so this is exactly what papers were evaluated on).
 * `onLoad` (the editor) adds a button that copies the shown version into the editor as the basis of a new version. `refreshKey` reloads the list. */
function RubricVersions({ examId, refreshKey, onLoad }: {
  examId: number; refreshKey?: unknown; onLoad?: (r: Rubric) => void;
}) {
  const [picked, setPicked] = useState<number | null>(null);
  const listQ = useQuery({
    queryKey: ["exams", examId, "rubrics", refreshKey],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubrics", { params: { path: { exam_id: examId } } })),
  });
  const list = listQ.data ?? null;
  useEffect(() => {
    if (listQ.data) setPicked((p) => p ?? listQ.data[0]?.version ?? null);
  }, [listQ.data]);
  const shownQ = useQuery({
    queryKey: ["exams", examId, "rubrics", picked],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubrics/{version}", { params: { path: { exam_id: examId, version: picked! } } })),
    enabled: picked != null,
  });
  const shown: Rubric | null = picked == null ? null : (shownQ.data ?? null);
  const loadError = listQ.error ?? shownQ.error;
  const error = loadError ? errMsg(loadError) : "";

  if (error) return <Alert tone="bad">{error}</Alert>;
  if (!list) return <p className="muted">Loading…</p>;
  if (list.length === 0) return <p className="muted">No rubric yet.</p>;
  const latest = list[0].version;
  return (
    <div className="stack">
      <div className="row between">
        <div className="row" style={{ gap: ".6rem" }}>
          <h2 style={{ margin: 0 }}>Rubric</h2>
          <SelectMenu
            ariaLabel="Rubric version"
            value={String(picked ?? latest)}
            minWidth={210}
            onChange={(v) => setPicked(Number(v))}
            options={list.map((v) => ({
              value: String(v.version),
              label: `version ${v.version}${v.version === latest ? " (latest)" : ""} · ${v.papers} paper${v.papers === 1 ? "" : "s"}`,
            }))}
          />
        </div>
        {shown && (
          <div className="row">
            <span className="muted small">{shown.questions.length} questions · {fmt(shown.questions.reduce((s, q) => s + q.max_points, 0))} pts</span>
            {onLoad && <button type="button" onClick={() => onLoad(shown)} title="Copy this version into the editor, then save it as a new version">Load into editor</button>}
          </div>
        )}
      </div>
      {shown && <RubricQuestions rubric={shown} />}
    </div>
  );
}

/** Read-only: every version, the latest first. No editing, import/export or downloads. */
function RubricView({ examId }: { examId: number }) {
  return <RubricVersions examId={examId} />;
}

function RubricForm({ examId }: { examId: number }) {
  const qc = useQueryClient();
  const [version, setVersion] = useState<number | null>(null);
  const [viewing, setViewing] = useState<number | null>(null);
  const [saved, setSaved] = useState<string>("[]");
  const [error, setError] = useState("");
  const [ok, setOk] = useState("");
  const [busy, setBusy] = useState(false);

  // The questions live in the form (react-hook-form); dirty-tracking still compares them with the last saved JSON, as before.
  const form = useForm<RubricFormValues>({ resolver: zodResolver(rubricSchema), defaultValues: { questions: [] } });
  const { control, register, reset, getValues } = form;
  const { fields, append, remove } = useFieldArray({ control, name: "questions" });
  const qs = (useWatch({ control, name: "questions" }) ?? []) as QuestionForm[];

  // The current rubric (404 = none yet: start with one blank question) fills the form once.
  const currentQ = useQuery({
    queryKey: ["exams", examId, "rubric"],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubric", { params: { path: { exam_id: examId } } })),
    retry: false,
    staleTime: Infinity,
  });
  const initDone = useRef(false);
  useEffect(() => {
    if (initDone.current) return;
    if (currentQ.data) {
      initDone.current = true;
      const vals = toForm(currentQ.data.questions);
      reset({ questions: vals });
      setVersion(currentQ.data.version); setViewing(currentQ.data.version); setSaved(JSON.stringify(vals));
    } else if (currentQ.error) {
      initDone.current = true;
      if (!(currentQ.error instanceof ApiError && currentQ.error.status === 404)) setError(errMsg(currentQ.error));
      else reset({ questions: [blank(1)] });
    }
  }, [currentQ.data, currentQ.error, reset]);

  const versionsQ = useQuery({
    queryKey: ["exams", examId, "rubrics"],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubrics", { params: { path: { exam_id: examId } } })),
    retry: false,
  });
  const versions: RubricVersion[] = versionsQ.data ?? [];

  const viewingOlder = version != null && viewing != null && viewing !== version;
  const olderQ = useQuery({
    queryKey: ["exams", examId, "rubrics", viewing],
    queryFn: () => unwrap(client.GET("/exams/{exam_id}/rubrics/{version}", { params: { path: { exam_id: examId, version: viewing! } } })),
    enabled: viewingOlder,
  });
  const olderRubric: Rubric | null = viewingOlder ? (olderQ.data ?? null) : null;
  const shownError = error || (olderQ.error && viewingOlder ? errMsg(olderQ.error) : "");

  function loadVersion(r: Rubric) {
    reset({ questions: toForm(r.questions) });
    setViewing(version);
    setError(""); setOk(`Loaded version ${r.version} into the editor: change what you need, then save it as a new version.`);
    window.scrollTo({ top: 0 });
  }

  const problems = rubricProblems(qs);
  const inline = fieldErrors(qs);
  const dirty = JSON.stringify(strip(qs)) !== saved;
  const totalPts = qs.reduce((s, q) => s + (Number(q.max_points) || 0), 0);

  const save = form.handleSubmit(async () => {
    setBusy(true); setError(""); setOk("");
    try {
      const r = await unwrap(client.POST("/exams/{exam_id}/rubrics", { params: { path: { exam_id: examId } }, body: { questions: strip(getValues("questions")) } }));
      const vals = toForm(r.questions);
      reset({ questions: vals });
      setVersion(r.version); setViewing(r.version); setSaved(JSON.stringify(vals));
      qc.invalidateQueries({ queryKey: ["exams", examId, "rubrics"] });
      setOk(`Saved as version ${r.version}. Papers graded earlier keep the version they used; regrade them to apply this one.`);
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  });

  /** A blank starting point: fill it in, then Import JSON. */
  function downloadTemplate() {
    const template = {
      questions: [
        {
          number: "1",
          text: "The question as printed (optional)",
          max_points: 5,
          expected_answer: "The model answer and any marking notes Claude should follow",
          criteria: [
            { description: "What earns these marks", points: 3 },
            { description: "Another thing that earns marks", points: 2 },
            { description: "A deduction (negative points)", points: -1 },
          ],
        },
        { number: "2", text: "", max_points: 2, expected_answer: "", criteria: [] },
      ],
    };
    downloadBlob("rubric-template.json", JSON.stringify(template, null, 2), "application/json");
  }

  /** The PDF is generated from what is in the editor right now, saved or not. */
  async function downloadPdf() {
    setError("");
    try {
      const blob = await apiBlob(`/exams/${examId}/rubric.pdf`, {
        method: "POST",
        json: { version: dirty ? null : version, questions: strip(qs) },
      });
      saveBlob(`rubric-exam-${examId}${dirty || !version ? "-draft" : `-v${version}`}.pdf`, blob);
    } catch (e) { setError(errMsg(e)); }
  }

  function exportJson() {
    downloadBlob(`rubric-exam-${examId}.json`, JSON.stringify({ questions: strip(qs) }, null, 2), "application/json");
  }
  async function importJson(file: File | undefined) {
    if (!file) return;
    try {
      const data: unknown = JSON.parse(await file.text());
      const list = Array.isArray(data)
        ? data
        : typeof data === "object" && data !== null && "questions" in data && Array.isArray((data as { questions: unknown }).questions)
          ? (data as { questions: unknown[] }).questions
          : null;
      if (!list || !list.length) throw new Error("Expected {\"questions\": [...]}");
      reset({
        questions: list.map((raw) => {
          const q = (typeof raw === "object" && raw !== null ? raw : {}) as Record<string, unknown>;
          const rawCrit = Array.isArray(q.criteria) ? q.criteria : [];
          return {
            number: String(q.number ?? ""),
            text: String(q.text ?? ""),
            max_points: Number(q.max_points) || 0,
            expected_answer: String(q.expected_answer ?? ""),
            criteria: rawCrit.map((rc) => {
              const c = (typeof rc === "object" && rc !== null ? rc : {}) as Record<string, unknown>;
              return { description: String(c.description ?? ""), points: Number(c.points) || 0 };
            }),
          };
        }),
      });
      setError(""); setOk("Imported into the editor — review it, then save.");
    } catch (e) { setError(`Could not read that file: ${errMsg(e)}`); }
  }

  return (
    <div className="stack">
      <div className="row between">
        <div className="row" style={{ gap: ".6rem" }}>
          <h2 style={{ margin: 0 }}>Rubric</h2>
          {version != null ? (
            <SelectMenu
              ariaLabel="Rubric version"
              value={String(viewing ?? version)}
              minWidth={210}
              onChange={(v) => setViewing(Number(v))}
              options={(versions.length ? versions : [{ version, papers: 0 } as RubricVersion]).map((v) => ({
                value: String(v.version),
                label: `version ${v.version}${v.version === version ? " (latest)" : ""} · ${v.papers} paper${v.papers === 1 ? "" : "s"}`,
              }))}
            />
          ) : (
            <span className="muted">· none yet</span>
          )}
          {viewingOlder && <span className="badge neutral">read-only</span>}
        </div>
        {viewingOlder ? (
          olderRubric && (
            <div className="row">
              <span className="muted small">{olderRubric.questions.length} questions · {fmt(olderRubric.questions.reduce((s, q) => s + q.max_points, 0))} pts</span>
              <button type="button" onClick={() => loadVersion(olderRubric)} title="Copy this version into the editor, then save it as a new version">
                Load into editor
              </button>
            </div>
          )
        ) : (
          <div className="row">
            <span className="muted small">{qs.length} questions · {fmt(totalPts)} pts</span>
            <button type="button" onClick={downloadPdf} disabled={problems.length > 0 || qs.length === 0} title="A PDF of the rubric as it is in the editor now">Download PDF</button>
            <button type="button" onClick={exportJson}>Export JSON</button>
            <label className="btn" style={{ margin: 0, color: "var(--text)" }}>
              Import JSON
              <input type="file" accept="application/json,.json" hidden onChange={(e) => { importJson(e.target.files?.[0]); e.target.value = ""; }} />
            </label>
            <button type="button" className="primary" onClick={downloadTemplate} title="A blank rubric JSON to fill in and import">JSON template</button>
          </div>
        )}
      </div>
      {shownError && <Alert tone="bad">{shownError}</Alert>}
      {ok && <Alert tone="ok">{ok}</Alert>}
      {viewingOlder ? (
        olderRubric ? <RubricQuestions rubric={olderRubric} /> : <p className="muted">Loading…</p>
      ) : (
        <form onSubmit={save} noValidate className="stack">
          {problems.length > 0 && <Alert tone="warn"><ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{problems.map((e, i) => <li key={i}>{e}</li>)}</ul></Alert>}

          {fields.map((f, i) => (
            <QuestionCard key={f.id} index={i} control={control} register={register} errors={inline} onRemove={() => remove(i)} />
          ))}

          <div className="row">
            <button type="button" onClick={() => append(blank(fields.length + 1))}>+ Add question</button>
            <button type="submit" className="primary" disabled={busy || !dirty || problems.length > 0 || qs.length === 0}>
              {busy ? "Saving…" : version ? "Save as new version" : "Save rubric"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

const errStyle = { color: "var(--bad)" } as const;

/** One question of the editor: its fields and its criteria (a nested field array). */
function QuestionCard({ index: i, control, register, errors, onRemove }: {
  index: number;
  control: Control<RubricFormValues>;
  register: UseFormRegister<RubricFormValues>;
  errors: Record<string, string>;
  onRemove: () => void;
}) {
  const { fields, append, remove } = useFieldArray({ control, name: `questions.${i}.criteria` });
  const numErr = errors[`questions.${i}.number`];
  const maxErr = errors[`questions.${i}.max_points`];
  const base = `q${i}`;
  return (
    <div className="card">
      <div className="row" style={{ alignItems: "flex-end" }}>
        <div style={{ width: 110 }}>
          <label htmlFor={`${base}-n`}>Number</label>
          <input id={`${base}-n`} type="text" aria-invalid={!!numErr} {...register(`questions.${i}.number`)} />
        </div>
        <div style={{ width: 130 }}>
          <label htmlFor={`${base}-m`}>Max points</label>
          <input id={`${base}-m`} type="number" min={0} step="0.5" aria-invalid={!!maxErr} {...register(`questions.${i}.max_points`, { valueAsNumber: true })} />
        </div>
        <div className="grow" />
        <button type="button" className="danger" onClick={onRemove}>Remove</button>
      </div>
      {(numErr || maxErr) && <div className="small" style={{ ...errStyle, marginTop: ".35rem" }} role="alert">{[numErr, maxErr].filter(Boolean).join(" · ")}</div>}
      <div className="field" style={{ marginTop: ".75rem" }}>
        <label htmlFor={`${base}-t`}>Question text</label>
        <textarea id={`${base}-t`} {...register(`questions.${i}.text`)} />
      </div>
      <div className="field">
        <label htmlFor={`${base}-e`}>Model answer</label>
        <textarea id={`${base}-e`} {...register(`questions.${i}.expected_answer`)} />
      </div>
      <span className="field-label">Grading criteria</span>
      {fields.map((c, k) => (
        <div className="row" key={c.id} style={{ marginBottom: ".4rem" }}>
          <input className="grow" type="text" aria-label="Criterion description" placeholder="What earns these points"
            {...register(`questions.${i}.criteria.${k}.description`)} />
          <input style={{ width: 90 }} type="number" step="0.5" aria-label="Criterion points (negative = deduction)"
            {...register(`questions.${i}.criteria.${k}.points`, { valueAsNumber: true })} />
          <button type="button" className="danger" aria-label="Remove criterion" onClick={() => remove(k)}>×</button>
        </div>
      ))}
      <button type="button" onClick={() => append({ description: "", points: 1 })}>+ Criterion</button>
    </div>
  );
}
