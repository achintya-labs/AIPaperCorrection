import test from "node:test";
import assert from "node:assert/strict";
import { splitFieldErrors, splitProblems } from "./splitSchema.ts";

const sp = (roll: string, a: number, b: number) => ({
  student_external_id: roll,
  student_name: "",
  first_page: a,
  last_page: b,
  ta_ids: [],
});

test("a clean split has no problems", () => {
  assert.deepEqual(splitProblems([sp("A", 1, 2), sp("B", 3, 4)], 4), []);
});

test("roll numbers are required and unique", () => {
  assert.deepEqual(splitProblems([sp(" ", 1, 2)], 2), ["Every paper needs a roll number / student ID."]);
  assert.deepEqual(splitProblems([sp("A", 1, 2), sp("A", 3, 4)], 4), ["Duplicate roll number: A"]);
  assert.equal(splitFieldErrors([sp("A", 1, 2), sp("A", 3, 4)], 4)["splits.1.student_external_id"], "Duplicate roll number: A");
});

test("page ranges stay inside the PDF and do not overlap", () => {
  assert.deepEqual(splitProblems([sp("A", 0, 2)], 4), ["Invalid page range 0-2 (1..4)."]);
  assert.deepEqual(splitProblems([sp("A", 3, 2)], 4), ["Invalid page range 3-2 (1..4)."]);
  assert.deepEqual(splitProblems([sp("A", 1, 5)], 4), ["Invalid page range 1-5 (1..4)."]);
  assert.deepEqual(splitProblems([sp("A", 1, 3), sp("B", 3, 4)], 4), ["Page range 3-4 overlaps another paper."]);
});

test("at least one paper, and a blank page input is reported", () => {
  assert.deepEqual(splitProblems([], 4), ["Add at least one paper"]);
  assert.deepEqual(splitProblems([sp("A", Number.NaN, 2)], 4), ["Enter a page number"]);
});
