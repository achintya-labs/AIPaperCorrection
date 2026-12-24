import test from "node:test";
import assert from "node:assert/strict";
import { autoMatchLabel, filterRows, formatBytes, parseExcludeList, summarizeRows, toggleExcludeId } from "./moodle.ts";
import type { MoodlePreviewRow } from "./types.ts";

const ROWS: MoodlePreviewRow[] = [
  { identifier: "P1", name: "Ada Lovelace", student_id: "101", state: "new", reason: null, current_grade: null, new_grade: 42, reviewed: true, submission_id: null },
  { identifier: "P2", name: "Alan Turing", student_id: "102", state: "override", reason: null, current_grade: 30, new_grade: 45, reviewed: true, submission_id: null },
  { identifier: "P3", name: "Grace Hopper", student_id: "103", state: "kept", reason: "overwrite is off", current_grade: 35, new_grade: 40, reviewed: true, submission_id: null },
  { identifier: "P4", name: "Edsger Dijkstra", student_id: "104", state: "unchanged", reason: null, current_grade: 38, new_grade: 38, reviewed: true, submission_id: null },
  { identifier: "P5", name: "Barbara Liskov", student_id: "105", state: "skipped", reason: "not reviewed yet", current_grade: null, new_grade: null, reviewed: false, submission_id: null },
];

test("formatBytes formats bytes, KB, MB cleanly", () => {
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(96 * 1024 * 1024), "96 MB");
});

test("summarizeRows counts each state and unreviewed rows", () => {
  assert.deepEqual(summarizeRows(ROWS), {
    total: 5,
    new: 1,
    unchanged: 1,
    override: 1,
    kept: 1,
    skipped: 1,
    unreviewed: 1,
  });
});

test("filterRows filters by state, unreviewed, and search query", () => {
  assert.equal(filterRows(ROWS, "all", "").length, 5);
  assert.deepEqual(filterRows(ROWS, "override", "").map((r) => r.identifier), ["P2"]);
  assert.deepEqual(filterRows(ROWS, "unreviewed", "").map((r) => r.identifier), ["P5"]);
  assert.deepEqual(filterRows(ROWS, "all", "hopper").map((r) => r.identifier), ["P3"]);
  assert.deepEqual(filterRows(ROWS, "skipped", "not reviewed").map((r) => r.identifier), ["P5"]);
  assert.deepEqual(filterRows(ROWS, "new", "turing"), []);
});

test("parseExcludeList and toggleExcludeId add/remove identifiers cleanly", () => {
  assert.deepEqual(parseExcludeList(" P1 , , P2 "), ["P1", "P2"]);
  assert.equal(toggleExcludeId("", "P1"), "P1");
  assert.equal(toggleExcludeId("P1, P2", "P3"), "P1, P2, P3");
  assert.equal(toggleExcludeId("P1, P2, P3", "P2"), "P1, P3");
});

test("autoMatchLabel only shows Auto (x) when x was auto-detected", () => {
  assert.equal(autoMatchLabel("", "ID number"), "Auto (ID number)");
  assert.equal(autoMatchLabel("", null), "Auto-detect");
  assert.equal(autoMatchLabel("Identifier", "Identifier"), "Auto-detect");
});
