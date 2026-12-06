/** Pure maths for the scan viewer (components/PdfViewer.tsx): zoom limits, keeping a point fixed while zooming, canvas size caps. */

export const MIN_ZOOM = 1; // 1 = the page fits the pane's width
export const MAX_ZOOM = 5;
export const ZOOM_STEP = 1.25;

export function clampZoom(z: number): number {
  if (!Number.isFinite(z)) return MIN_ZOOM;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z));
}

export interface AnchorInput {
  scrollLeft: number;
  scrollTop: number;
  /** The point to keep still, in pixels from the top-left corner of the visible pane. */
  anchorX: number;
  anchorY: number;
  oldZoom: number;
  newZoom: number;
}

/** The scroll position that leaves the page point under the anchor where it was when the zoom changes. Never negative. */
export function anchoredScroll(a: AnchorInput): { left: number; top: number } {
  const k = a.newZoom / a.oldZoom;
  return {
    left: Math.max(0, (a.scrollLeft + a.anchorX) * k - a.anchorX),
    top: Math.max(0, (a.scrollTop + a.anchorY) * k - a.anchorY),
  };
}

export const MAX_SIDE = 4096; // pixels per side of the canvas
export const MAX_AREA = 16_000_000; // pixels in total (about 64 MB of RGBA)

/** The factor (at most 1) that brings a canvas of w x h pixels within the caps, so a phone is not asked for a huge bitmap. */
export function capScale(w: number, h: number, maxSide = MAX_SIDE, maxArea = MAX_AREA): number {
  if (w <= 0 || h <= 0) return 1;
  return Math.min(1, maxSide / Math.max(w, h), Math.sqrt(maxArea / (w * h)));
}

/** Zoom after a ctrl+wheel / pinch event: deltaY > 0 zooms out. Smooth for trackpads (small deltas), still quick for a mouse wheel. */
export function wheelZoom(zoom: number, deltaY: number): number {
  return clampZoom(zoom * Math.exp(-deltaY * 0.01));
}

/** Zoom for a two-finger pinch: scale by how much the distance between the fingers changed. */
export function pinchZoom(startZoom: number, startDist: number, dist: number): number {
  if (startDist <= 0) return clampZoom(startZoom);
  return clampZoom(startZoom * (dist / startDist));
}
