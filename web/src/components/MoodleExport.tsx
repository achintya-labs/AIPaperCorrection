import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, apiBlob, errMsg } from "../lib/api";
import {
  autoMatchLabel,
  buildMoodleFormData,
  filterRows,
  formatBytes,
  parseExcludeList,
  summarizeRows,
  toggleExcludeId,
  type MoodleOptions,
  type MoodleRowFilter,
} from "../lib/moodle";
import type { MoodleChunks, MoodlePreview, MoodleRowState } from "../lib/types";
import { saveBlob } from "../lib/uiHelpers";
import SearchBox, { NoMatches } from "./SearchBox";
import SelectMenu from "./SelectMenu";
import { Alert, DownloadIcon, fmt } from "./ui";

const STATE_TONE: Record<MoodleRowState, string> = {
  new: "ok",
  override: "warn",
  kept: "neutral",
  unchanged: "neutral",
  skipped: "bad",
};

export default function MoodleExport({ examId }: { examId: number }) {
  const [file, setFile] = useState<File | null>(null);
  const [opts, setOpts] = useState<MoodleOptions>({
    matchColumn: "",
    overwrite: false,
    includeUnreviewed: false,
    scale: false,
    exclude: "",
  });
  const [preview, setPreview] = useState<MoodlePreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [chunks, setChunks] = useState<MoodleChunks | null>(null);
  const [chunking, setChunking] = useState(false);
  const chunksAbortRef = useRef<AbortController | null>(null);
  const [downloading, setDownloading] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<MoodleRowFilter>("all");
  const [query, setQuery] = useState("");

  function abortChunks() {
    chunksAbortRef.current?.abort();
    chunksAbortRef.current = null;
    setChunking(false);
    setChunks(null);
  }

  useEffect(() => () => { chunksAbortRef.current?.abort(); }, []);

  function updateOpts(patch: Partial<MoodleOptions>) {
    setOpts((cur) => ({ ...cur, ...patch }));
    abortChunks();
  }

  function onFileChange(next: File | null) {
    setFile(next);
    setPreview(null);
    abortChunks();
    setError("");
    if (next) setOpts((cur) => ({ ...cur, matchColumn: "", exclude: "" }));
  }

  // Refresh preview whenever the worksheet file or any export option changes, discarding old ZIP chunks.
  useEffect(() => {
    if (!file) { setPreview(null); setPreviewing(false); return; }
    const ac = new AbortController();
    setPreviewing(true);
    setError("");
    const timer = setTimeout(async () => {
      try {
        const res = await api<MoodlePreview>(`/exams/${examId}/moodle/preview`, {
          method: "POST",
          body: buildMoodleFormData(file, opts),
          signal: ac.signal,
        });
        if (!ac.signal.aborted) setPreview(res);
      } catch (e) {
        if (!ac.signal.aborted) {
          setPreview(null);
          setError(errMsg(e));
        }
      } finally {
        if (!ac.signal.aborted) setPreviewing(false);
      }
    }, 200);
    return () => { ac.abort(); clearTimeout(timer); };
  }, [examId, file, opts]);

  async function downloadWorksheet() {
    if (!file) return;
    setError("");
    setDownloading("worksheet");
    try {
      const blob = await apiBlob(`/exams/${examId}/moodle/worksheet`, {
        method: "POST",
        body: buildMoodleFormData(file, opts),
      });
      const base = file.name.replace(/\.csv$/i, "");
      saveBlob(`${base}-filled.csv`, blob);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setDownloading(null);
    }
  }

  async function prepareChunks() {
    if (!file) return;
    chunksAbortRef.current?.abort();
    const ac = new AbortController();
    chunksAbortRef.current = ac;
    setError("");
    setChunking(true);
    try {
      const res = await api<MoodleChunks>(`/exams/${examId}/moodle/chunks`, {
        method: "POST",
        body: buildMoodleFormData(file, opts),
        signal: ac.signal,
      });
      if (!ac.signal.aborted) setChunks(res);
    } catch (e) {
      if (!ac.signal.aborted) setError(errMsg(e));
    } finally {
      if (chunksAbortRef.current === ac) {
        chunksAbortRef.current = null;
        setChunking(false);
      }
    }
  }

  async function downloadPart(part: number, filename: string) {
    if (!file || !chunks) return;
    setError("");
    setDownloading(`part-${part}`);
    try {
      const blob = await apiBlob(`/exams/${examId}/moodle/feedback.zip?part=${part}`, {
        method: "POST",
        body: buildMoodleFormData(file, opts, chunks.plan),
      });
      saveBlob(filename, blob);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setChunks(null);
      setError(errMsg(e));
    } finally {
      setDownloading(null);
    }
  }

  const counts = useMemo(() => summarizeRows(preview?.rows ?? []), [preview]);
  const excludedSet = useMemo(() => new Set(parseExcludeList(opts.exclude)), [opts.exclude]);
  const visibleRows = useMemo(
    () => (preview ? filterRows(preview.rows, filter, query) : []),
    [preview, filter, query],
  );

  const matchOptions = [
    { value: "", label: autoMatchLabel(opts.matchColumn, preview?.match_column ?? null) },
    ...(preview?.columns ?? []).map((c) => ({ value: c, label: c })),
  ];

  const filterTabs: [MoodleRowFilter, string, number][] = [
    ["all", "All", counts.total],
    ["override", "Override", counts.override],
    ["kept", "Kept", counts.kept],
    ["new", "New", counts.new],
    ["unchanged", "Unchanged", counts.unchanged],
    ["skipped", "Skipped", counts.skipped],
    ["unreviewed", "Unreviewed", counts.unreviewed],
  ];

  return (
    <div className="stack">
      <div>
        <a href={`/admin/exams/${examId}#papers`} className="small">← Back to exam papers</a>
        <h1 style={{ margin: ".25rem 0 0" }}>Moodle export</h1>
      </div>

      <section className="card import-card">
        <fieldset className="import-section">
          <legend className="section-title">1. Grading worksheet</legend>
          <div className="fields">
            <div className="field">
              <label htmlFor="moodle-csv">Moodle grading worksheet (CSV)</label>
              <input
                id="moodle-csv"
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
              />
              <span className="hint">Download the offline grading worksheet from your Moodle assignment, then upload it here.</span>
            </div>

            <div className="field">
              <span className="field-label">Student ID column</span>
              <SelectMenu
                ariaLabel="Match column"
                value={opts.matchColumn}
                options={matchOptions}
                disabled={!file || previewing}
                onChange={(v) => updateOpts({ matchColumn: v })}
                minWidth={180}
              />
              <span className="hint">
                {preview
                  ? preview.match_column
                    ? `Currently matching worksheet column “${preview.match_column}”.`
                    : "No column matched any student — choose the student ID column above."
                  : "Auto-detected from the uploaded CSV."}
              </span>
            </div>

            <div className="field">
              <label htmlFor="moodle-exclude">Exclude identifiers</label>
              <input
                id="moodle-exclude"
                type="text"
                value={opts.exclude}
                disabled={!file}
                placeholder="Comma-separated, e.g. Participant 12, Participant 34"
                onChange={(e) => updateOpts({ exclude: e.target.value })}
              />
              <span className="hint">Leave these worksheet rows untouched. You can also toggle rows below.</span>
            </div>
          </div>
        </fieldset>

        <fieldset className="import-section">
          <legend className="section-title">2. Export options</legend>
          <div className="stack" style={{ gap: ".85rem" }}>
          <label className="check">
            <input
              type="checkbox"
              checked={opts.overwrite}
              disabled={!file}
              onChange={(e) => updateOpts({ overwrite: e.target.checked })}
            />
            <span>Overwrite grades already present in the worksheet</span>
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={opts.includeUnreviewed}
              disabled={!file}
              onChange={(e) => updateOpts({ includeUnreviewed: e.target.checked })}
            />
            <span>Include papers not yet finished by a TA</span>
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={opts.scale}
              disabled={!file}
              onChange={(e) => updateOpts({ scale: e.target.checked })}
            />
            <span>
              Scale marks to worksheet maximum
              {preview?.max_grade && (preview.max_grade.exam != null || preview.max_grade.worksheet != null) && (
                <span className="muted small">
                  {" "}({fmt(preview.max_grade.exam)} in exam → {fmt(preview.max_grade.worksheet)} in worksheet)
                </span>
              )}
            </span>
          </label>
          </div>
        </fieldset>

        {file && (
          <div className="actionbar">
            <button
              type="button"
              className="primary btn-icon-text"
              disabled={previewing || !preview || downloading !== null}
              onClick={downloadWorksheet}
            >
              <DownloadIcon />
              <span>{downloading === "worksheet" ? "Downloading CSV…" : "Download filled worksheet (CSV)"}</span>
            </button>
            <button
              type="button"
              disabled={previewing || !preview || chunking || downloading !== null}
              onClick={prepareChunks}
            >
              {chunking ? "Building feedback ZIPs…" : chunks ? "Rebuild feedback ZIPs" : "Prepare feedback ZIPs"}
            </button>
            {previewing && <span className="small muted">Refreshing preview…</span>}
          </div>
        )}
      </section>

      {error && <Alert tone="bad">{error}</Alert>}

      {preview && preview.warnings.map((w, i) => (
        <Alert key={i} tone="warn">{w}</Alert>
      ))}

      {preview && (
        <div className="overview-kpis">
          <section className="card stat-card">
            <header className="stat-head">
              <span className="section-title">Worksheet rows</span>
              <span className="small muted">{counts.total} total</span>
            </header>
            <div className="stat-pair">
              <div className="stat-item">
                <div className="stat-label">New / Override</div>
                <div className="stat-value">{counts.new + counts.override}</div>
              </div>
              <div className="stat-item">
                <div className="stat-label">Kept / Skipped</div>
                <div className="stat-value">{counts.kept + counts.skipped}</div>
              </div>
            </div>
          </section>

          <section className="card stat-card">
            <header className="stat-head">
              <span className="section-title">Review status</span>
              {preview.max_grade.worksheet != null && (
                <span className="small muted">max {fmt(preview.max_grade.worksheet)}</span>
              )}
            </header>
            <div className="stat-pair">
              <div className="stat-item">
                <div className="stat-label">Unreviewed</div>
                <div className="stat-value">{counts.unreviewed}</div>
              </div>
              <div className="stat-item">
                <div className="stat-label">Unchanged</div>
                <div className="stat-value">{counts.unchanged}</div>
              </div>
            </div>
          </section>

          <section className="card stat-card">
            <header className="stat-head">
              <span className="section-title">Mismatches</span>
            </header>
            <div className="stat-pair">
              <div className="stat-item">
                <div className="stat-label">Worksheet only</div>
                <div className="stat-value">{preview.only_in_worksheet.length}</div>
              </div>
              <div className="stat-item">
                <div className="stat-label">Exam only</div>
                <div className="stat-value">{preview.only_in_exam.length}</div>
              </div>
            </div>
          </section>
        </div>
      )}

      {chunks && (
        <section className="card stack">
          <div className="row between">
            <h2 style={{ margin: 0 }}>Feedback PDF ZIPs</h2>
            <span className="small muted">
              {chunks.parts.length} part{chunks.parts.length === 1 ? "" : "s"} under Moodle's 100 MB limit
            </span>
          </div>
          {chunks.parts.length === 0 ? (
            <p className="muted small" style={{ margin: 0 }}>No PDFs fit into a ZIP for the current selection.</p>
          ) : (
            <div className="moodle-parts">
              {chunks.parts.map((p) => (
                <div key={p.part} className="moodle-part">
                  <div className="moodle-part-info">
                    <strong className="mono small">{p.filename}</strong>
                    <span className="small muted">
                      {formatBytes(p.size_bytes)} · {p.count} paper{p.count === 1 ? "" : "s"}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn-icon-text"
                    disabled={downloading !== null}
                    onClick={() => downloadPart(p.part, p.filename)}
                  >
                    <DownloadIcon />
                    <span>{downloading === `part-${p.part}` ? "Downloading…" : "Download"}</span>
                  </button>
                </div>
              ))}
            </div>
          )}
          {chunks.too_large.length > 0 && (
            <Alert tone="warn">
              <div>
                <strong>{chunks.too_large.length} PDF{chunks.too_large.length === 1 ? " is" : "s are"} too large to fit in a 100 MB ZIP:</strong>
                <ul style={{ margin: ".35rem 0 0", paddingLeft: "1.2rem" }}>
                  {chunks.too_large.map((item) => (
                    <li key={item.identifier} className="small">
                      <span className="mono">{item.identifier}</span> ({item.name}) — {formatBytes(item.size_bytes)}
                    </li>
                  ))}
                </ul>
              </div>
            </Alert>
          )}
        </section>
      )}

      {preview && (preview.only_in_worksheet.length > 0 || preview.only_in_exam.length > 0) && (
        <div className="grid2">
          <section className="card stack">
            <div className="row between">
              <h3 style={{ margin: 0 }}>In worksheet, no paper in exam</h3>
              <span className={`badge ${preview.only_in_worksheet.length ? "warn" : "neutral"}`}>
                {preview.only_in_worksheet.length}
              </span>
            </div>
            {preview.only_in_worksheet.length === 0 ? (
              <p className="small muted" style={{ margin: 0 }}>Every worksheet row matched a paper in this exam.</p>
            ) : (
              <div className="table-card compact" style={{ maxHeight: "16rem", overflowY: "auto" }}>
                <table>
                  <thead><tr><th>Identifier</th><th>Name</th><th>ID</th></tr></thead>
                  <tbody>
                    {preview.only_in_worksheet.map((w) => (
                      <tr key={w.identifier}>
                        <td className="mono small">{w.identifier}</td>
                        <td>{w.name}</td>
                        <td className="mono small">{w.student_id || "–"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card stack">
            <div className="row between">
              <h3 style={{ margin: 0 }}>In exam, not in worksheet</h3>
              <span className={`badge ${preview.only_in_exam.length ? "warn" : "neutral"}`}>
                {preview.only_in_exam.length}
              </span>
            </div>
            {preview.only_in_exam.length === 0 ? (
              <p className="small muted" style={{ margin: 0 }}>Every paper in this exam matched a worksheet row.</p>
            ) : (
              <div className="table-card compact" style={{ maxHeight: "16rem", overflowY: "auto" }}>
                <table>
                  <thead><tr><th>Student ID</th><th>Name</th><th></th></tr></thead>
                  <tbody>
                    {preview.only_in_exam.map((e) => (
                      <tr key={e.submission_id}>
                        <td className="mono small">{e.student_id}</td>
                        <td>{e.name || "–"}</td>
                        <td><a className="small" href={`/review/${e.submission_id}`}>Open paper</a></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {preview && (
        <section className="stack">
          <div className="tabs" role="tablist" aria-label="Filter worksheet rows">
            {filterTabs.map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={filter === key}
                onClick={() => setFilter(key)}
              >
                {label} <span className="muted small">({count})</span>
              </button>
            ))}
          </div>

          <SearchBox
            value={query}
            onChange={setQuery}
            label="Search worksheet rows"
            placeholder="Search identifier, name, ID, reason"
            shown={visibleRows.length}
            total={preview.rows.length}
          />

          <div className="card table-card">
            {visibleRows.length === 0 ? (
              <NoMatches query={query} onClear={() => { setQuery(""); setFilter("all"); }} />
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Identifier</th>
                    <th>Student</th>
                    <th>Change</th>
                    <th>Current grade</th>
                    <th>New grade</th>
                    <th>Notes</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((r) => {
                    const excluded = excludedSet.has(r.identifier);
                    return (
                      <tr key={r.identifier}>
                        <td className="mono small">{r.identifier}</td>
                        <td className="student-cell">
                          <div className="student-info" title={`${r.student_id} · ${r.name}`}>
                            <strong>{r.student_id || "–"}</strong>
                            {r.name && <span className="small muted student-name">{r.name}</span>}
                          </div>
                        </td>
                        <td>
                          <div className="row" style={{ gap: ".35rem" }}>
                            <span className={`badge ${STATE_TONE[r.state]}`}>{r.state}</span>
                            {!r.reviewed && <span className="badge warn">unreviewed</span>}
                          </div>
                        </td>
                        <td className="mono small">{fmt(r.current_grade)}</td>
                        <td className="mono small">
                          {r.state === "override"
                            ? <span>{fmt(r.current_grade)} → <strong>{fmt(r.new_grade)}</strong></span>
                            : r.state === "kept"
                              ? <span><strong>{fmt(r.current_grade)}</strong> <span className="muted">(stays; {fmt(r.new_grade)} not written)</span></span>
                              : fmt(r.new_grade)}
                        </td>
                        <td className="small muted wrap">{r.reason ?? "–"}</td>
                        <td>
                          <button
                            type="button"
                            className="btn-sm"
                            onClick={() => updateOpts({ exclude: toggleExcludeId(opts.exclude, r.identifier) })}
                          >
                            {excluded ? "Include" : "Exclude"}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
