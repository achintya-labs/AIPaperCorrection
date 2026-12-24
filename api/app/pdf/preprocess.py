"""Optional clean-up of a rendered page before it is sent to the grader (grayscale, deskew, contrast, downscale).

Only what Claude sees changes: the page images stored for the review screen are the untouched renders.
cv2/numpy are imported inside the functions so the API process never pays for them.
"""

import io
import logging

log = logging.getLogger(__name__)

MIN_SKEW = 0.3  # degrees: below this the page is straight enough
MAX_SKEW = 10.0  # above this the estimate is more likely wrong than the scan


def estimate_skew(gray) -> float:
    """Skew in degrees (positive = text runs counter-clockwise, i.e. up to the right), from the minAreaRect of the ink pixels."""
    import cv2
    import numpy as np

    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    pts = cv2.findNonZero(ink)
    if pts is None or len(pts) < 50:
        return 0.0
    angle = cv2.minAreaRect(np.asarray(pts))[2]
    angle = (angle + 45) % 90 - 45  # the rect's angle is only defined modulo 90: fold to [-45, 45)
    return -float(angle)


def _rotate(img, degrees: float):
    import cv2

    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -degrees, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def preprocess_page(
    png: bytes,
    *,
    grayscale: bool = True,
    deskew: bool = True,
    enhance: bool = True,
    max_edge: int = 0,
    fmt: str = "PNG",
) -> bytes:
    """Return the page re-encoded after the steps asked for. `max_edge` 0 = no downscale. Falls back to the input on any failure."""
    try:
        import cv2
        import numpy as np
        from PIL import Image

        with Image.open(io.BytesIO(png)) as im:
            rgb = np.asarray(im.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        img = gray if grayscale else rgb
        if deskew:
            angle = estimate_skew(gray)
            if MIN_SKEW <= abs(angle) <= MAX_SKEW:
                img = _rotate(img, angle)
        if enhance and grayscale:  # contrast/denoise run on the gray image only
            img = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(cv2.fastNlMeansDenoising(img, None, 5, 7, 21))
        h, w = img.shape[:2]
        if max_edge and max(h, w) > max_edge:
            k = max_edge / max(h, w)
            img = cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
        out = Image.fromarray(img)
        buf = io.BytesIO()
        out.save(buf, format=fmt)
        return buf.getvalue()
    except Exception:
        log.warning("page preprocessing failed; sending the original", exc_info=True)
        return png
