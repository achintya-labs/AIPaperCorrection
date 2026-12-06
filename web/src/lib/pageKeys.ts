/** Left / Right turn the page on the review screen, unless the keys belong to something else (typing, a dialog, a shortcut). */

export interface KeyLike {
  key: string;
  ctrlKey: boolean;
  altKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
  defaultPrevented: boolean;
  target: EventTarget | { tagName?: string; isContentEditable?: boolean } | null;
}

const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);

export function pageKeyDirection(e: KeyLike, dialogOpen: boolean): "prev" | "next" | null {
  if (e.defaultPrevented || dialogOpen) return null;
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return null;
  const t = e.target as { tagName?: string; isContentEditable?: boolean } | null;
  if (t && (TYPING.has((t.tagName ?? "").toUpperCase()) || t.isContentEditable)) return null;
  if (e.key === "ArrowLeft") return "prev";
  if (e.key === "ArrowRight") return "next";
  return null;
}
