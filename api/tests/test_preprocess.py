import io

import cv2
import numpy as np
from PIL import Image

from app.config import Settings
from app.grader.base import PageImage
from app.jobs import queue
from app.pdf import preprocess


def page_png(angle: float = 0.0, size=(1200, 1600)) -> bytes:
    """White page, black text-like lines, rotated by `angle` degrees."""
    img = np.full((size[1], size[0], 3), 255, np.uint8)
    for y in range(200, size[1] - 200, 60):
        cv2.line(img, (150, y), (size[0] - 150, y), (0, 0, 0), 6)
    if angle:
        m = cv2.getRotationMatrix2D((size[0] / 2, size[1] / 2), angle, 1.0)
        img = cv2.warpAffine(img, m, size, borderValue=(255, 255, 255))
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, format="PNG")
    return buf.getvalue()


def gray_of(png: bytes):
    return cv2.cvtColor(np.asarray(Image.open(io.BytesIO(png)).convert("RGB")), cv2.COLOR_RGB2GRAY)


def test_deskew_reduces_angle():
    before = abs(preprocess.estimate_skew(gray_of(page_png(4.0))))
    assert 3.0 < before < 5.0
    out = preprocess.preprocess_page(page_png(4.0), enhance=False)
    assert abs(preprocess.estimate_skew(gray_of(out))) < 1.0


def test_straight_or_extreme_pages_are_not_rotated():
    straight = page_png(0.0)
    assert abs(preprocess.estimate_skew(gray_of(straight))) < preprocess.MIN_SKEW
    steep = page_png(20.0)
    out = preprocess.preprocess_page(steep, enhance=False)
    assert abs(preprocess.estimate_skew(gray_of(out))) > 15  # beyond MAX_SKEW: left alone


def test_downscale_respects_max_edge():
    out = Image.open(io.BytesIO(preprocess.preprocess_page(page_png(), max_edge=800)))
    assert max(out.size) == 800
    assert out.size == (600, 800)
    assert Image.open(io.BytesIO(preprocess.preprocess_page(page_png(), max_edge=0))).size == (1200, 1600)
    assert Image.open(io.BytesIO(preprocess.preprocess_page(page_png(), max_edge=5000))).size == (1200, 1600)


def test_garbage_input_falls_back_to_original():
    assert preprocess.preprocess_page(b"not an image") == b"not an image"


def test_worker_path_calls_it_only_when_enabled(monkeypatch):
    calls = []
    monkeypatch.setattr(preprocess, "preprocess_page", lambda png, **kw: calls.append(kw) or b"cleaned")
    pages = [PageImage(index=1, png=b"raw")]
    off = queue.for_grader(pages, Settings(image_preprocess=False))
    assert off is pages and not calls and off[0].png == b"raw"
    on = queue.for_grader(pages, Settings(image_preprocess=True, image_max_edge=1234))
    assert [p.png for p in on] == [b"cleaned"] and on[0].index == 1
    assert calls == [{"max_edge": 1234}]
    assert pages[0].png == b"raw"  # the originals (what gets stored) are untouched

