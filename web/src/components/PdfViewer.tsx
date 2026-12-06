import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type RefObject } from "react";
import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";
import { MAX_ZOOM, MIN_ZOOM, ZOOM_STEP, anchoredScroll, capScale, clampZoom, pinchZoom, wheelZoom } from "../lib/pdfZoom";

// The scan, one page at a time, drawn from the original PDF with PDF.js (loaded on demand, so it is only fetched on the review screen).
// Zoom is relative to "fit the pane's width". The page is resized at once with CSS and redrawn sharply a moment later, into a hidden
// canvas that is then copied over the visible one, so nothing flashes. Renders the `.sheet` scroll pane itself (the parent owns the ref).

type Status = "loading" | "ready" | "error";
const REDRAW_MS = 150;

const dist = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y);

export default function PdfViewer({ src, page, scrollRef, label }: {
  src: string;
  page: number;
  scrollRef: RefObject<HTMLDivElement>;
  label: string;
}) {
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [attempt, setAttempt] = useState(0);
  const [zoom, setZoom] = useState(MIN_ZOOM);
  const [width, setWidth] = useState(0); // the pane's usable width in CSS pixels
  const [aspect, setAspect] = useState(1.414); // page height / width
  const [shownPage, setShownPage] = useState<number | null>(null); // which page the canvas currently holds
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const pendingScroll = useRef<{ left: number; top: number } | null>(null);

  // Open the PDF (once per paper; Retry opens it again).
  useEffect(() => {
    let cancelled = false;
    let loading: { destroy: () => Promise<void> } | null = null;
    setStatus("loading");
    setDoc(null);
    setShownPage(null);
    (async () => {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = (await import("pdfjs-dist/build/pdf.worker.min.mjs?url")).default;
        const task = pdfjs.getDocument({ url: src });
        loading = task;
        const d = await task.promise;
        if (cancelled) { void d.destroy(); return; }
        setDoc(d);
      } catch {
        if (!cancelled) setStatus("error");
      }
    })();
    return () => { cancelled = true; void loading?.destroy(); };
  }, [src, attempt]);

  // The pane's width decides how large "fit" is.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [scrollRef]);

  // A new page starts fitted and at its top-left.
  useEffect(() => { setZoom(MIN_ZOOM); }, [page]);

  // Draw the current page. The first draw of a page is immediate; a zoom or resize waits for the gesture to settle.
  useEffect(() => {
    if (!doc || width <= 0) return;
    let stale = false;
    let task: RenderTask | null = null;
    const t = setTimeout(async () => {
      try {
        const p = await doc.getPage(page);
        if (stale) return;
        const base = p.getViewport({ scale: 1 });
        setAspect(base.height / base.width);
        let scale = (width * zoom / base.width) * (window.devicePixelRatio || 1);
        scale *= capScale(base.width * scale, base.height * scale);
        const viewport = p.getViewport({ scale });
        const off = document.createElement("canvas");
        off.width = Math.max(1, Math.floor(viewport.width));
        off.height = Math.max(1, Math.floor(viewport.height));
        task = p.render({ canvasContext: off.getContext("2d")!, viewport });
        await task.promise;
        const cv = canvasRef.current;
        if (stale || !cv) return;
        cv.width = off.width;
        cv.height = off.height;
        cv.getContext("2d")!.drawImage(off, 0, 0);
        setShownPage(page);
        setStatus("ready");
        // Parse the neighbours now so turning the page is instant.
        for (const n of [page + 1, page - 1]) if (n >= 1 && n <= doc.numPages) doc.getPage(n).catch(() => {});
      } catch (e) {
        if ((e as { name?: string })?.name === "RenderingCancelledException") return;
        if (!stale) setStatus("error");
      }
    }, shownPage === page ? REDRAW_MS : 0);
    return () => { stale = true; clearTimeout(t); task?.cancel(); };
  }, [doc, page, zoom, width]); // eslint-disable-line react-hooks/exhaustive-deps -- shownPage only picks the delay

  // After a zoom the page has its new size; only then can the scroll position that keeps the anchor still be applied.
  useLayoutEffect(() => {
    const el = scrollRef.current, s = pendingScroll.current;
    if (el && s) { el.scrollLeft = s.left; el.scrollTop = s.top; }
    pendingScroll.current = null;
  }, [zoom, scrollRef]);

  const applyZoom = useCallback((next: number, anchor?: { x: number; y: number }) => {
    const el = scrollRef.current;
    const nz = clampZoom(next), oz = zoomRef.current;
    if (!el || nz === oz) return;
    pendingScroll.current = anchoredScroll({
      scrollLeft: el.scrollLeft, scrollTop: el.scrollTop,
      anchorX: anchor?.x ?? el.clientWidth / 2, anchorY: anchor?.y ?? el.clientHeight / 2,
      oldZoom: oz, newZoom: nz,
    });
    setZoom(nz);
  }, [scrollRef]);

  // Ctrl + wheel (and a trackpad pinch, which browsers report the same way) zooms around the pointer. Needs a non-passive listener.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      applyZoom(wheelZoom(zoomRef.current, e.deltaY), { x: e.clientX - r.left, y: e.clientY - r.top });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [scrollRef, applyZoom]);

  // Mouse: drag to pan when zoomed. Touch: the browser pans natively; only the two-finger pinch is handled here (touch-action in the CSS).
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const pinch = useRef<{ dist: number; zoom: number } | null>(null);
  const [dragging, setDragging] = useState(false);

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    const el = scrollRef.current;
    if (!el) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (e.pointerType === "mouse") {
      if (e.button !== 0 || zoomRef.current <= MIN_ZOOM) return;
      const r = el.getBoundingClientRect();
      if (e.target === el && (e.clientX - r.left > el.clientWidth || e.clientY - r.top > el.clientHeight)) return;
      drag.current = { x: e.clientX, y: e.clientY, left: el.scrollLeft, top: el.scrollTop };
      el.setPointerCapture(e.pointerId);
      setDragging(true);
    } else if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { dist: dist(a, b), zoom: zoomRef.current };
    }
  };
  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const el = scrollRef.current;
    if (!el || !pointers.current.has(e.pointerId)) return;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (drag.current) {
      el.scrollLeft = drag.current.left - (e.clientX - drag.current.x);
      el.scrollTop = drag.current.top - (e.clientY - drag.current.y);
    } else if (pinch.current && pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const r = el.getBoundingClientRect();
      applyZoom(pinchZoom(pinch.current.zoom, pinch.current.dist, dist(a, b)), {
        x: (a.x + b.x) / 2 - r.left, y: (a.y + b.y) / 2 - r.top,
      });
    }
  };
  const onPointerEnd = (e: ReactPointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (drag.current) {
      drag.current = null;
      setDragging(false);
      const el = scrollRef.current;
      if (el?.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId);
    }
  };

  const onDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    applyZoom(zoomRef.current > MIN_ZOOM ? MIN_ZOOM : 2, { x: e.clientX - r.left, y: e.clientY - r.top });
  };

  const cssW = width * zoom;
  const turning = status === "ready" && shownPage !== page; // another page is being drawn; the old one stays until it is ready

  return (
    <>
      {status === "ready" && (
        <div className="zoom-bar" role="group" aria-label="Zoom">
          <button type="button" aria-label="Zoom out" title="Zoom out" disabled={zoom <= MIN_ZOOM} onClick={() => applyZoom(zoom / ZOOM_STEP)}>−</button>
          <button type="button" className="zoom-level" title="Fit to width" disabled={zoom === MIN_ZOOM} onClick={() => applyZoom(MIN_ZOOM)}>
            {Math.round(zoom * 100)}%
          </button>
          <button type="button" aria-label="Zoom in" title="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={() => applyZoom(zoom * ZOOM_STEP)}>+</button>
        </div>
      )}
      <div
        className={`sheet pdf-sheet${zoom > MIN_ZOOM ? " zoomed" : ""}${dragging ? " dragging" : ""}`}
        ref={scrollRef}
        tabIndex={0}
        aria-label={`${label}, scrollable`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
        onDoubleClick={onDoubleClick}
      >
        {status === "loading" && <div className="pdf-state" role="status">Loading scan…</div>}
        {status === "error" && (
          <div className="pdf-state" role="alert">
            <p>The scan could not be loaded.</p>
            <button type="button" onClick={() => setAttempt((a) => a + 1)}>Retry</button>
          </div>
        )}
        <div className="pdf-page" style={{ width: cssW, height: cssW * aspect, display: status === "ready" ? "block" : "none" }}>
          <canvas ref={canvasRef} role="img" aria-label={label} />
          {turning && <div className="pdf-busy" role="status">Loading page…</div>}
        </div>
      </div>
    </>
  );
}
