import { matchesQuery } from "./search.ts";
import type { MoodlePreviewRow, MoodleRowState } from "./types.ts";

export interface MoodleOptions {
  matchColumn: string;
  overwrite: boolean;
  includeUnreviewed: boolean;
  scale: boolean;
  exclude: string;
}

export type MoodleRowFilter = "all" | MoodleRowState | "unreviewed";

export interface MoodleCounts {
  total: number;
  new: number;
  unchanged: number;
  override: number;
  kept: number;
  skipped: number;
  unreviewed: number;
}

/** Human-readable byte size (base-1024 for KB/MB/GB so 100 MB Moodle limits read naturally). */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / 1024 ** idx;
  return `${idx === 0 ? Math.round(val) : Math.round(val * 10) / 10} ${units[idx]}`;
}

export function summarizeRows(rows: readonly MoodlePreviewRow[]): MoodleCounts {
  const counts: MoodleCounts = {
    total: rows.length,
    new: 0,
    unchanged: 0,
    override: 0,
    kept: 0,
    skipped: 0,
    unreviewed: 0,
  };
  for (const r of rows) {
    counts[r.state]++;
    if (!r.reviewed) counts.unreviewed++;
  }
  return counts;
}

export function filterRows(
  rows: readonly MoodlePreviewRow[],
  filter: MoodleRowFilter,
  query: string,
): MoodlePreviewRow[] {
  return rows.filter((r) => {
    if (filter === "unreviewed") {
      if (r.reviewed) return false;
    } else if (filter !== "all" && r.state !== filter) {
      return false;
    }
    return matchesQuery([r.identifier, r.name, r.student_id, r.reason ?? ""], query);
  });
}

export function parseExcludeList(csv: string): string[] {
  return csv
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

/** Add or remove a single worksheet identifier from the comma-separated exclude string. */
export function toggleExcludeId(csv: string, identifier: string): string {
  const id = identifier.trim();
  if (!id) return csv;
  const items = parseExcludeList(csv);
  const exists = items.includes(id);
  const next = exists ? items.filter((x) => x !== id) : [...items, id];
  return next.join(", ");
}

/** Label for the automatic match_column option: only show "Auto (x)" when x was actually auto-detected. */
export function autoMatchLabel(selectedMatchColumn: string, detectedMatchColumn: string | null): string {
  if (selectedMatchColumn.trim() === "" && detectedMatchColumn) return `Auto (${detectedMatchColumn})`;
  return "Auto-detect";
}

export function buildMoodleFormData(file: File, opts: MoodleOptions, plan?: string): FormData {
  const fd = new FormData();
  fd.append("worksheet", file);
  const mc = opts.matchColumn.trim();
  if (mc) fd.append("match_column", mc);
  fd.append("overwrite", String(opts.overwrite));
  fd.append("include_unreviewed", String(opts.includeUnreviewed));
  fd.append("scale", String(opts.scale));
  const ex = opts.exclude.trim();
  if (ex) fd.append("exclude", ex);
  if (plan) fd.append("plan", plan);
  return fd;
}
