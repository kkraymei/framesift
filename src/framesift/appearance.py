"""Colour and tone facts for the cues in judging.py, measured on the stored thumbnail.

The definitions follow published work, so that a value can be checked against its source:

* ``colourful``: the RGB metric of Hasler and Süsstrunk (2003).
* ``light``: how much brighter or darker the subject is than its background, after the
  lighting feature of Luo and Tang (ECCV 2008), here in stops of the 8-bit values.
* ``background``: the share in percent of 4096 quantised colours that the background uses,
  their simplicity feature (16 levels per channel, counts of at least 1% of the largest).

The thumbnail is enough for global colour statistics and lets a library from an earlier
version be completed quickly. Nothing here says whether a value is good, and judging.py only
describes them.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image

VERSION = "appearance-1"
MAIN_SCORE = 0.45  # detection confidence for the main subject (as in subject recognition)


def measure(image: Image.Image, subject: dict | None) -> dict:
    rgb = np.asarray(image.convert("RGB"))
    values = rgb.astype(np.float32)
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    first, second = red - green, 0.5 * (red + green) - blue
    result = {
        "version": VERSION,
        "colourful": round(float(np.hypot(first.std(), second.std()) + 0.3 * np.hypot(first.mean(), second.mean())), 1),
    }
    main = next(iter((subject or {}).get("detections") or []), None)
    if main is None or main.get("score", 0) < MAIN_SCORE:
        return result
    height, width = rgb.shape[:2]
    left, top, right, bottom = np.rint(np.clip(main["box"], 0, 1) * [width, height, width, height]).astype(int)
    inside = np.zeros((height, width), bool)
    inside[top:bottom, left:right] = True
    # With almost no background left there is nothing to set the subject against.
    if not inside.any() or (~inside).mean() < 0.05:
        return result
    luma = values @ np.array([0.299, 0.587, 0.114], np.float32)
    result["light"] = round(float(np.log2((luma[inside].mean() + 1) / (luma[~inside].mean() + 1))), 2)
    levels = (rgb >> 4).astype(np.int32)
    counts = np.bincount(((levels[..., 0] << 8) | (levels[..., 1] << 4) | levels[..., 2])[~inside], minlength=4096)
    result["background"] = round(float((counts >= 0.01 * counts.max()).sum() / 4096 * 100), 2)
    return result


def from_thumbnail(source: str | Path | bytes | None, subject: dict | None) -> dict:
    """``measure`` for a thumbnail file or its bytes; a failure is noted, never raised."""
    try:
        with Image.open(io.BytesIO(source) if isinstance(source, bytes) else source) as image:
            return measure(image, subject)
    except Exception as exc:
        return {"version": VERSION, "error": f"{type(exc).__name__}: {exc}"}


def current(record: dict) -> bool:
    return (record.get("appearance") or {}).get("version") == VERSION
