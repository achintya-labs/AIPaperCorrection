import test from "node:test";
import assert from "node:assert/strict";
import { pageKeyDirection, type KeyLike } from "./pageKeys.ts";

const ev = (over: Partial<KeyLike> = {}): KeyLike => ({
  key: "ArrowRight", ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, defaultPrevented: false,
  target: { tagName: "BODY" }, ...over,
});

test("left and right turn the page", () => {
  assert.equal(pageKeyDirection(ev(), false), "next");
  assert.equal(pageKeyDirection(ev({ key: "ArrowLeft" }), false), "prev");
});

test("other keys do nothing", () => {
  assert.equal(pageKeyDirection(ev({ key: "ArrowDown" }), false), null);
  assert.equal(pageKeyDirection(ev({ key: "a" }), false), null);
});

test("typing in a field keeps its arrow keys", () => {
  for (const tagName of ["INPUT", "textarea", "SELECT"]) assert.equal(pageKeyDirection(ev({ target: { tagName } }), false), null);
  assert.equal(pageKeyDirection(ev({ target: { tagName: "DIV", isContentEditable: true } }), false), null);
});

test("an open dialog, a modifier or a handled event leaves the keys alone", () => {
  assert.equal(pageKeyDirection(ev(), true), null);
  for (const m of ["ctrlKey", "altKey", "metaKey", "shiftKey"] as const) assert.equal(pageKeyDirection(ev({ [m]: true }), false), null);
  assert.equal(pageKeyDirection(ev({ defaultPrevented: true }), false), null);
});

test("buttons and the page body still take the keys", () => {
  assert.equal(pageKeyDirection(ev({ target: { tagName: "BUTTON" } }), false), "next");
  assert.equal(pageKeyDirection(ev({ target: null }), false), "next");
});
