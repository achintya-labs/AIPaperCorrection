import test from "node:test";
import assert from "node:assert/strict";
import { MAX_ZOOM, MIN_ZOOM, anchoredScroll, capScale, clampZoom, pinchZoom, wheelZoom } from "./pdfZoom.ts";

test("zoom stays within its limits and ignores nonsense", () => {
  assert.equal(clampZoom(0.2), MIN_ZOOM);
  assert.equal(clampZoom(99), MAX_ZOOM);
  assert.equal(clampZoom(2.5), 2.5);
  assert.equal(clampZoom(NaN), MIN_ZOOM);
});

test("zooming keeps the point under the anchor still", () => {
  // Content point under the anchor before: (scroll + anchor) / zoom; after: the same.
  const before = { scrollLeft: 100, scrollTop: 300, anchorX: 200, anchorY: 150, oldZoom: 2, newZoom: 3 };
  const { left, top } = anchoredScroll(before);
  assert.equal((left + 200) / 3, (100 + 200) / 2);
  assert.equal((top + 150) / 3, (300 + 150) / 2);
});

test("zooming out never scrolls to a negative position", () => {
  const { left, top } = anchoredScroll({ scrollLeft: 0, scrollTop: 0, anchorX: 400, anchorY: 300, oldZoom: 3, newZoom: 1 });
  assert.deepEqual([left, top], [0, 0]);
});

test("a canvas within the caps is left alone, a huge one is scaled down inside both caps", () => {
  assert.equal(capScale(1200, 1600), 1);
  const k = capScale(8000, 12000);
  assert.ok(k < 1);
  assert.ok(8000 * k <= 4096 + 1e-9 && 12000 * k <= 4096 + 1e-9);
  assert.ok(8000 * k * 12000 * k <= 16_000_000 + 1);
  assert.equal(capScale(0, 10), 1);
});

test("wheel zoom: up zooms in, down zooms out, both clamped", () => {
  assert.ok(wheelZoom(2, -10) > 2);
  assert.ok(wheelZoom(2, 10) < 2);
  assert.equal(wheelZoom(1, 100), MIN_ZOOM);
  assert.equal(wheelZoom(5, -100), MAX_ZOOM);
});

test("pinch zoom scales with the finger distance", () => {
  assert.equal(pinchZoom(2, 100, 150), 3);
  assert.equal(pinchZoom(2, 100, 10), MIN_ZOOM);
  assert.equal(pinchZoom(2, 0, 50), 2);
});
