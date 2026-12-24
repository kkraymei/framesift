"""Shooting intent read from a whole sequence group.

A burst shows what the photographer meant: a framing or exposure repeated through the
burst is a choice or the shooting condition, while one frame that differs from its
neighbours is a slip. Frames of one burst share light, distance and heat haze, so
comparing a frame with its own burst also finds soft frames that fixed thresholds miss.

``group_intent`` returns one context dict per member. The library keeps it on the record
as ``_group`` (memory only; Store.save skips "_" keys) where flags and advice read it.
"""

from __future__ import annotations

import math
from collections import Counter
from fractions import Fraction
from pathlib import Path

from . import afpoint, afsharp
from .advice import AT_REACH, SHARPNESS, size_flags
from .metadata import lens_reach
from .review import MOTION_RATIO, evidence
from .similarity import capture_time

CONSISTENT = 0.6  # share of a burst showing a finding for it to count as how the burst was shot
MIN_BURST = 3  # frames needed before a repeated finding says anything about intent
SOFT_RATIO = 0.7  # subject detail below this share of comparable frames' median: softer than its burst
SEVERE_RATIO = 0.55  # ...and below this, far softer (usually beyond saving)
SIZE_RANGE = (0.6, 1 / 0.6)  # subject size ratio within which two frames' detail is comparable
MIN_PIXELS = 48  # subject preview pixels below which detail is not measured
ZOOMED = 1.15  # longest / shortest focal length in a burst above which the photographer zoomed
BRACKET_SPREAD = 1.0  # EV between the brightest and darkest compensation of a bracketed burst
EXPOSURE = {"overexposed", "underexposed", "subject_dark", "subject_bright"}
_BASIC = ("blur", "overexposed", "underexposed")
AF_MIN_FRAMES = 3  # measurable, mutually comparable frames including this one
AF_SOFT_STOPS = 0.5  # at least half a stop below the peers' median at the AF point
AF_FOCAL_RANGE = (1 / 1.15, 1.15)  # within about 15% of the same focal length
AF_SIDE_RANGE = (0.95, 1 / 0.95)  # nearly identical 1:1 patch scale, never mixed resolutions
AF_ISO_STOPS = 1.0  # within one stop of ISO
AF_SUBJECTS = frozenset({"人物", "飞机", "汽车", "动物"})


def _value(text) -> float | None:
    try:
        return float(Fraction(str(text).split()[0]))
    except (ValueError, ZeroDivisionError, IndexError):
        return None


def base_flags(record: dict) -> set[str]:
    """Per-frame findings, before burst context and manual dismissal."""
    a = record.get("analysis") or {}
    return set(evidence(record).get("flags", [])) | set(size_flags(record)) | {k for k in _BASIC if a.get(k)}


def _primary(record: dict) -> str:
    subject = record.get("subject_override")
    if subject is None:
        subject = record.get("subject") or {}
    return subject.get("primary") or "待确认"


def _main_sides(record: dict) -> tuple[str, ...]:
    main = (evidence(record).get("completeness") or {}).get("main") or {}
    return tuple(main.get("sides") or ())


def _comparable(record: dict, other: dict) -> bool:
    a, b = evidence(record), evidence(other)
    if not a.get("detail") or not b.get("detail") or _primary(record) != _primary(other):
        return False
    pa, pb = a.get("subject_pixels") or 0, b.get("subject_pixels") or 0
    return pa >= MIN_PIXELS and pb >= MIN_PIXELS and SIZE_RANGE[0] <= pb / pa <= SIZE_RANGE[1]


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _af_candidate_detail(record: dict) -> tuple[dict | None, str]:
    """Numeric shape of one eligible frame, or the reason it cannot enter a comparison."""
    patch = record.get("af_patch") or {}
    if not (record.get("af") or {}).get("point"):
        return None, "no_camera_af_point"
    if patch.get("version") != afsharp.VERSION:
        return None, "patch_unavailable"
    if not patch.get("measurable"):
        return None, "unmeasurable_patch"
    try:
        score, usable, side = float(patch["sharpness"]), int(patch.get("usable", 0)), int(patch.get("side", 0))
    except (KeyError, TypeError, ValueError):
        return None, "invalid_patch_numbers"
    if not math.isfinite(score) or score <= 0 or usable <= 0 or side <= 0:
        return None, "invalid_patch_numbers"
    subject = record.get("subject") or {}
    try:
        if float(subject.get("confidence", 0)) < 0.45:
            return None, "low_subject_confidence"
    except (TypeError, ValueError):
        return None, "low_subject_confidence"
    found = afpoint.relation(record.get("af") or {}, subject)
    primary = _primary(record)
    if found is None or found[0] != "main":
        return None, "af_not_on_main_subject"
    if primary not in AF_SUBJECTS:
        return None, "unsupported_subject_category"
    meta = record.get("metadata") or {}
    focal, iso = _value(meta.get("焦距")), _value(meta.get("ISO"))
    area = evidence(record).get("area")
    try:
        area = float(area)
    except (TypeError, ValueError):
        return None, "invalid_subject_area"
    if not all(math.isfinite(value) for value in (focal or 0.0, iso or 0.0, area)):
        return None, "invalid_subject_area"
    if not focal or focal <= 0 or not iso or iso <= 0:
        return None, "missing_focal_or_iso"
    if area <= 0:
        return None, "invalid_subject_area"
    candidate = {"id": record["id"], "primary": primary, "score": score, "usable": usable, "side": side,
                 "focal": focal, "iso": iso, "area": area}
    return candidate, ""


def _af_candidate(record: dict) -> dict | None:
    """Numeric shape of one frame eligible for the group's AF-point comparison, or None."""
    return _af_candidate_detail(record)[0]


def _af_comparable(first: dict, second: dict) -> bool:
    """Whether two frames' AF patches can be compared on equal optical/pixel terms."""
    if first["primary"] != second["primary"]:
        return False
    focal = second["focal"] / first["focal"]
    size = second["area"] / first["area"]
    side = second["side"] / first["side"]
    return (
        AF_FOCAL_RANGE[0] <= focal <= AF_FOCAL_RANGE[1]
        and SIZE_RANGE[0] <= size <= SIZE_RANGE[1]
        and AF_SIDE_RANGE[0] <= side <= AF_SIDE_RANGE[1]
        and abs(math.log2(second["iso"] / first["iso"])) <= AF_ISO_STOPS
    )


def af_focus_comparisons(records: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    """Raw per-frame AF comparisons for one complete group, plus exclusion reasons.

    The offline calibration tool consumes the same eligibility and comparability rules
    as the UI hint.  ``low_stops`` and ``ratio`` here stay unrounded so a threshold is
    applied to the measured values rather than to their display rounding.
    """
    candidates: dict[str, dict] = {}
    excluded: dict[str, str] = {}
    for record in records:
        candidate, reason = _af_candidate_detail(record)
        if candidate is None:
            excluded[record["id"]] = reason
        else:
            candidates[record["id"]] = candidate
    comparisons: dict[str, dict] = {}
    if len(candidates) < AF_MIN_FRAMES:
        excluded.update({identity: "fewer_than_3_eligible_frames" for identity in candidates})
        return comparisons, excluded
    by_id = {record["id"]: record for record in records}
    for own in candidates.values():
        peers = [
            other for other in candidates.values()
            if other["id"] != own["id"] and _af_comparable(own, other)
        ]
        if len(peers) + 1 < AF_MIN_FRAMES:
            excluded[own["id"]] = "fewer_than_3_comparable_frames"
            continue
        median = _median([other["score"] for other in peers])
        ratio = own["score"] / median if median > 0 else 0.0
        if ratio <= 0:
            excluded[own["id"]] = "invalid_peer_median"
            continue
        record = by_id[own["id"]]
        review = evidence(record)
        streak = review.get("directional")
        directional = bool(
            set(review.get("flags", [])) & {"shake", "motion_blur"}
            or (isinstance(streak, (list, tuple)) and streak and streak[0] < MOTION_RATIO)
        )
        best = max(peers, key=lambda other: other["score"])
        comparisons[own["id"]] = {"score": own["score"], "median": median, "ratio": ratio,
                                   "low_stops": -math.log2(ratio), "compared": len(peers),
                                   "side": own["side"], "directional": directional,
                                   "best": Path(by_id[best["id"]]["primary"]).name}
    return comparisons, excluded


def af_focus_hints(records: list[dict], stops: float = AF_SOFT_STOPS) -> dict[str, dict]:
    """Per-frame hints for one similar group; never adds quality flags or scores.

    ``stops`` is the positive number of stops below the peers' median.  The production
    UI always uses ``AF_SOFT_STOPS``; the parameter exists for offline calibration.
    """
    if isinstance(stops, bool) or not isinstance(stops, (int, float)):
        raise ValueError("AF softness threshold must be a positive number of stops")
    stops = float(stops)
    if not math.isfinite(stops) or stops <= 0:
        raise ValueError("AF softness threshold must be a positive number of stops")
    comparisons, _ = af_focus_comparisons(records)
    hints: dict[str, dict] = {}
    for identity, compared in comparisons.items():
        if compared["low_stops"] <= stops:
            continue
        ratio = compared["ratio"]
        hints[identity] = {"score": round(compared["score"], 2), "median": round(compared["median"], 2),
                           "ratio": round(ratio, 3), "percent": round(ratio * 100, 1),
                           "low_stops": round(compared["low_stops"], 2), "compared": compared["compared"],
                           "side": compared["side"], "directional": compared["directional"],
                           "best": compared["best"]}
    return hints


def group_intent(records: list[dict]) -> dict[str, dict]:
    """Context per member id: shared ``summary`` lines plus this frame's place in the burst."""
    records = [r for r in records if not r.get("error")]
    n = len(records)
    if n < 2:
        return {}
    flags = {r["id"]: base_flags(r) for r in records}
    af_hints = af_focus_hints(records)

    def count(key: str) -> int:
        return sum(key in found for found in flags.values())

    def consistent(key: str) -> bool:
        return n >= MIN_BURST and count(key) / n >= CONSISTENT

    times = [t for t in (capture_time(r) for r in records) if t is not None]
    span = max(times) - min(times) if len(times) >= 2 else None
    primaries = Counter(_primary(r) for r in records)
    majority, majority_count = primaries.most_common(1)[0]
    metas = [r.get("metadata") or {} for r in records]
    focals = [f for f in (_value(m.get("焦距")) for m in metas) if f]
    reaches = [lens_reach(m) for m in metas]
    pairs = [(f, r) for f, r in ((_value(m.get("焦距")), lens_reach(m)) for m in metas) if f and r]
    at_reach = len(pairs) == n and all(f >= r * AT_REACH for f, r in pairs)
    biases = [_value(m.get("曝光补偿")) for m in metas]
    known_bias = [b for b in biases if b is not None]
    bracket = len(set(known_bias)) >= 3 and max(known_bias) - min(known_bias) >= BRACKET_SPREAD

    cut_sides = Counter(s for r in records if "cut" in flags[r["id"]] for s in _main_sides(r))
    framed = consistent("cut") and bool(cut_sides)
    usual_sides = {s for s, k in cut_sides.items() if k >= CONSISTENT * count("cut")}

    summary: list[str] = []
    if span is not None:
        summary.append(f"连拍 {span:.0f} 秒" if span >= 1 else "1 秒内连拍")
    if majority_count / n >= CONSISTENT and majority != "待确认":
        summary.append(f"主体：{majority}")
    if focals and max(focals) / min(focals) > ZOOMED:
        summary.append(f"连拍中变焦 {min(focals):g}→{max(focals):g}mm")
    elif at_reach:
        summary.append(f"{max(focals):g}mm 已到镜头最长端")
    if framed:
        summary.append("整组同样贴边（有意构图或主体过大）")
    if consistent("subject_dark"):
        summary.append("整组逆光")
    if bracket:
        summary.append(f"包围曝光 {min(known_bias):+g}～{max(known_bias):+g} EV")

    result: dict[str, dict] = {}
    for record, meta, reach, bias in zip(records, metas, reaches, biases, strict=True):
        identity = record["id"]
        own = flags[identity]
        focal = _value(meta.get("焦距"))
        context: dict = {
            "size": n, "summary": summary, "flags": [], "waived": [],
            "counts": {key: count(key) for key in ("cut", "subject_dark", "small")},
            "framed": framed, "dark": consistent("subject_dark"), "small": consistent("small"),
            "majority": majority if majority_count / n >= CONSISTENT else None,
            "primary": _primary(record), "focal": focal, "longest": max(focals) if focals else None,
            "reach": reach if reach and focal and focal <= reach * 1.05 else None,
            "bracket": bias if bracket else None,
        }
        if framed and "cut" in own and set(_main_sides(record)) & usual_sides:
            main = (evidence(record).get("completeness") or {}).get("main") or {}
            if not main.get("problems"):  # a head cut repeated through a burst is still a cut
                context["waived"].append("cut")
        if bracket:
            context["waived"].extend(sorted(own & EXPOSURE))
        peers = [p for p in records if p is not record and _comparable(record, p)]
        if len(peers) >= 2:
            detail = evidence(record)["detail"]
            ratio = detail / _median([evidence(p)["detail"] for p in peers])
            best = max(peers, key=lambda p: evidence(p)["detail"])
            context["detail_ratio"] = round(ratio, 3)
            context["sharpest"] = detail >= evidence(best)["detail"] and n >= MIN_BURST
            if evidence(best)["detail"] > detail:
                context["best"] = Path(best["primary"]).name
            context["severe"] = ratio < SEVERE_RATIO
            if ratio < SOFT_RATIO and not own & SHARPNESS:
                context["flags"].append("group_soft")
        if identity in af_hints:
            context["af_soft"] = af_hints[identity]
        result[identity] = context
    return result


def describe(context: dict | None) -> str:
    """One line for the inspector: the burst's summary plus this frame's place in it."""
    if not context:
        return ""
    parts = list(context.get("summary", []))
    if context.get("majority") and context.get("primary") not in (context["majority"], "待确认"):
        parts.append(f"本张识别为{context['primary']}，与同组不同")
    if context.get("sharpest"):
        parts.append("本张为组内最清晰")
    elif context.get("detail_ratio") is not None and context["detail_ratio"] < SOFT_RATIO:
        parts.append(f"清晰度约为同组的 {context['detail_ratio']:.0%}")
    if focus := context.get("af_soft"):
        parts.append(
            f"对焦点处比同组其他照片软（约为中位数的 {focus['percent']:.0f}%，低 {focus['low_stops']:.2f} 档）"
        )
    if context.get("bracket") is not None:
        parts.append(f"本张 {context['bracket']:+g} EV")
    return " · ".join(parts)
