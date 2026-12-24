"""1:1 edge acuity in a small neighbourhood around the camera's AF point.

This is stored as numeric evidence only, never as an image.  Scores are meaningful when
compared at the same pixel scale, for example several frames of one burst; they must not
be compared with whole-preview sharpness or used as a single-frame focus verdict.
"""

from __future__ import annotations

import math

import numpy as np

from .analysis import _edge_evidence

VERSION = "af-patch-1"
PATCH_SHARE = 0.06  # square side as a share of the image's longer side, measured at 1:1


def _failed(exc: BaseException) -> dict:
    return {"version": VERSION, "measurable": False, "error": f"{type(exc).__name__}: {exc}"}


def measure(image, point) -> dict:
    """Measure the unscaled patch centred on a normalised ``point``.

    The image may be smaller near an edge: the square shifts inward to remain complete.
    The returned record carries the score, usable/total texture cells, noise estimate,
    patch side and the decoded image dimensions.  Exceptions become an unmeasurable
    record so one patch never fails a photo scan.
    """
    try:
        width, height = image.size
        x, y = (float(value) for value in point)
        if width <= 0 or height <= 0 or not all(math.isfinite(value) for value in (x, y)):
            raise ValueError("invalid image size or AF point")
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError("AF point outside the frame")
        side = min(width, height, max(16, round(max(width, height) * PATCH_SHARE)))
        if side < 8:
            return {"version": VERSION, "measurable": False, "reason": "too_small"}
        left = max(0, min(width - side, round(x * width - side / 2)))
        top = max(0, min(height - side, round(y * height - side / 2)))
        patch = image.crop((left, top, left + side, top + side)).convert("L")
        sharpness, usable, total, noise = _edge_evidence(np.asarray(patch))
        measurable = bool(usable > 0 and math.isfinite(sharpness) and sharpness > 0)
        return {
            "version": VERSION,
            "measurable": measurable,
            "sharpness": round(float(sharpness), 3),
            "usable": int(usable),
            "total": int(total),
            "noise": round(float(noise), 3),
            "side": int(side),
            "width": int(width),
            "height": int(height),
        }
    except Exception as exc:
        return _failed(exc)


def from_loader(loader, point) -> dict:
    """Load unscaled pixels lazily and measure them; decode failures stay local to the patch."""
    try:
        return measure(loader(), point)
    except Exception as exc:
        return _failed(exc)


def from_original(original, point) -> dict:
    """Measure through a ``decoder.Original``: reuse its full frame when another step already
    decoded it, otherwise convert only the patch from a region read.

    Either route yields the same pixels; a region that is unavailable or fails falls back to
    the full decode, whose own failure stays local to the patch.
    """
    if not original.loaded:
        try:
            with original.region() as region:
                if region is not None:
                    return measure(region, point)
        except Exception:
            pass
    return from_loader(original, point)


def current(record: dict) -> bool:
    return (record.get("af_patch") or {}).get("version") == VERSION
