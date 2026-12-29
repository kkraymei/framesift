"""Combine camera focus evidence with subject detections.

The recorded AF point is positional evidence from the camera, not a depth map.  Here it
only answers a deliberately narrow question: when several confident detections exist,
which one did the photographer focus on?  Fallback and pose logic stay in ``subjects``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

MAIN_SCORE = 0.45  # same confidence boundary as the recognizer's initial main subject
PRINCIPAL = frozenset({"人物", "飞机", "汽车", "动物"})  # categories people photograph as subjects
_HELD = 0.6  # share of an object's box inside a principal subject that makes it part of it


def _point(af) -> tuple[float, float] | None:
    """Accept an AF record, a whole cached record, or a bare normalised point."""
    if isinstance(af, Mapping):
        value = af.get("point")
        if value is None and isinstance(af.get("af"), Mapping):
            value = af["af"].get("point")
    else:
        value = af
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 2:
        return None
    try:
        x, y = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def _index(detections, af) -> int | None:
    from .subjects import category

    point = _point(af)
    if point is None:
        return None
    x, y = point
    best: tuple[bool, float, int] | None = None
    principal: list[tuple[int, tuple[float, float, float, float]]] = []
    for index, detection in enumerate(detections):
        try:
            score = float(detection.get("score", 0))
            left, top, right, bottom = (float(value) for value in detection["box"])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (score, left, top, right, bottom)):
            continue
        width, height = right - left, bottom - top
        if score < MAIN_SCORE or width <= 0 or height <= 0:
            continue
        generic = category(detection.get("label", "")) not in PRINCIPAL
        if not generic:
            principal.append((index, (left, top, right, bottom)))
        # Inclusive edges: a camera point on the boundary still belongs to the box.
        if left <= x <= right and top <= y <= bottom:
            # A tie, phone or prop under the point does not outrank the person wearing it.
            candidate = (generic, width * height, index)
            if best is None or candidate < best:
                best = candidate
    if best is None:
        return None
    generic, area, index = best
    if generic:
        # The point is on an object only: when most of it lies on a person (or vehicle,
        # animal), that is the subject, even if its box ends just beside the point.
        left, top, right, bottom = (float(value) for value in detections[index]["box"])
        shares = [
            (max(0.0, min(right, b[2]) - max(left, b[0])) * max(0.0, min(bottom, b[3]) - max(top, b[1])) / area, -i)
            for i, b in principal
        ]
        if shares and max(shares)[0] >= _HELD:
            return -max(shares)[1]
    return index


def choose_main(subject: dict, af) -> str:
    """Put the confident detection under the AF point first and return ``main_source``.

    ``subject`` is modified in place.  Multiple boxes under the point are narrowed to the
    smallest one, which is normally the individual inside a group or crowd; people,
    aircraft, vehicles and animals come before other objects.  Uncertain
    detections are ignored.  Without a usable point or containing box, the existing order
    is left untouched.  The caller is responsible for re-running pose and review evidence
    when this changes the primary subject.
    """
    detections = list(subject.get("detections") or [])
    chosen = _index(detections, af)
    if chosen is None:
        subject["main_source"] = "size"
        return "size"
    detection = detections.pop(chosen)
    detections.insert(0, detection)
    subject["detections"] = detections
    from .subjects import category

    subject["primary"] = category(detection.get("label", ""))
    subject["confidence"] = detection["score"]
    subject["main_source"] = "af"
    return "af"
