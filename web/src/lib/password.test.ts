import test from "node:test";
import assert from "node:assert/strict";
import { MIN_PASSWORD, passwordProblem } from "./password.ts";

test("a good change has no problem", () => {
  assert.equal(passwordProblem("old-secret", "new-secret-1", "new-secret-1"), "");
});

test("the first problem found is reported, in the order the form is filled", () => {
  assert.match(passwordProblem("", "new-secret-1", "new-secret-1"), /current password/);
  assert.match(passwordProblem("old", "short", "short"), new RegExp(`at least ${MIN_PASSWORD}`));
  assert.match(passwordProblem("same-secret", "same-secret", "same-secret"), /differ/);
  assert.match(passwordProblem("old-secret", "new-secret-1", "new-secret-2"), /don't match/);
});

test("exactly the minimum length is allowed and spaces count", () => {
  assert.equal(passwordProblem("o", "a".repeat(MIN_PASSWORD), "a".repeat(MIN_PASSWORD)), "");
  assert.equal(passwordProblem("o", " ".repeat(MIN_PASSWORD), " ".repeat(MIN_PASSWORD)), "");
  assert.notEqual(passwordProblem("o", "a".repeat(MIN_PASSWORD - 1), "a".repeat(MIN_PASSWORD - 1)), "");
});
