import test from "node:test";
import assert from "node:assert/strict";
import { fieldErrors, rubricProblems } from "./rubricSchema.ts";

const q = (over: Record<string, unknown> = {}) => ({ number: "1", text: "", max_points: 5, expected_answer: "", criteria: [], ...over });

test("a valid rubric has no problems", () => {
  assert.deepEqual(
    rubricProblems([
      q(),
      q({
        number: "2",
        criteria: [
          { description: "a", points: 3 },
          { description: "b", points: -1 },
        ],
      }),
    ]),
    [],
  );
});

test("at least one question is required", () => {
  assert.deepEqual(rubricProblems([]), ["Add at least one question"]);
});

test("a question needs a number and numbers are unique", () => {
  assert.deepEqual(rubricProblems([q({ number: " " })]), ["Every question needs a number"]);
  assert.deepEqual(rubricProblems([q(), q()]), ["Question number 1 is used twice"]);
  assert.equal(fieldErrors([q(), q()])["questions.1.number"], "Question number 1 is used twice");
});

test("max points must be above 0", () => {
  assert.deepEqual(rubricProblems([q({ max_points: 0 })]), ["Question 1: max points must be above 0"]);
});

test("positive criteria may not add up to more than max points; deductions do not count", () => {
  const over = q({
    criteria: [
      { description: "a", points: 4 },
      { description: "b", points: 2 },
    ],
  });
  assert.deepEqual(rubricProblems([over]), ["Question 1: criteria add up to 6, above max 5"]);
  assert.equal(fieldErrors([over])["questions.0.max_points"], "Question 1: criteria add up to 6, above max 5");
  const ok = q({
    criteria: [
      { description: "a", points: 5 },
      { description: "b", points: -3 },
    ],
  });
  assert.deepEqual(rubricProblems([ok]), []);
});

test("a blank number input (NaN) is reported as a number problem", () => {
  assert.deepEqual(rubricProblems([q({ max_points: Number.NaN })]), ["Enter a number"]);
});
