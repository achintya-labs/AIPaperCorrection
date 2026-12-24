#!/usr/bin/env python3
"""Regenerate gateway/branding/ from the app's icon (web/public/favicon.svg).

Tinyauth has no favicon setting, so the gateway serves these files on the login addresses instead of Tinyauth's own icons
(see `login_assets` in gateway/Caddyfile). Tinyauth's page links /favicon.svg, /favicon-96x96.png, /favicon.ico and /apple-touch-icon.png.
Needs PyMuPDF, which is intentionally NOT in uv.lock or any image (AGPL; the app itself uses pypdfium2 + reportlab). Run it with:
  uv run --with pymupdf python scripts/make-branding.py
"""
import shutil
import struct
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError as e:
    raise SystemExit("PyMuPDF is deliberately not in uv.lock or any image (it is AGPL). Run:  uv run --with pymupdf python scripts/make-branding.py") from e

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "web" / "public" / "favicon.svg"
OUT = ROOT / "gateway" / "branding"


def png(size: int) -> bytes:
    page = fitz.open(str(SRC))[0]
    scale = size / page.rect.width
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True).tobytes("png")


def ico(sizes: list[int]) -> bytes:
    """An .ico holding PNG images (every browser reads this)."""
    images = [(s, png(s)) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for s, img in images:
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset + len(data))
        data += img
    return head + entries + data


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SRC, OUT / "favicon.svg")
    (OUT / "favicon-96x96.png").write_bytes(png(96))
    (OUT / "apple-touch-icon.png").write_bytes(png(180))
    (OUT / "favicon.ico").write_bytes(ico([16, 32, 48]))
    for f in sorted(OUT.iterdir()):
        print(f"wrote {f.relative_to(ROOT)} ({f.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
