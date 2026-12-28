"""Offline evaluation of subject selection and tentative AF softness hints.

This module reads human labels; it never creates them.  Ground truth lives in the
annotation JSON produced by ``scripts/annotate_focus.py``.  Selection evaluation runs
both policies on the same decoded preview.  Hint calibration reads the complete,
persisted groups from the FrameShift library database, so unlabelled burst peers still
participate in the peer median exactly as they do in the application.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import afpoint, afsharp, fusion, intent, subjects
from .decoder import decode_asset
from .models import Asset

ANALYSIS_LIMIT = 1280
DEFAULT_STOPS = (-0.3, -0.5, -0.75)
FOCUS_TRUTH = ("sharp", "soft", "uncertain")


def _rate(numerator: int | float, denominator: int | float) -> float | None:
    return round(float(numerator) / float(denominator), 4) if denominator else None


def box_iou(first: Sequence[float], second: Sequence[float]) -> float:
    """Intersection over union of two normalised ``left, top, right, bottom`` boxes."""
    try:
        a = [float(value) for value in first]
        b = [float(value) for value in second]
    except (TypeError, ValueError):
        return 0.0
    if len(a) != 4 or len(b) != 4 or not all(math.isfinite(value) for value in (*a, *b)):
        return 0.0
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def predicted_main(result: Mapping | None) -> dict | None:
    """The confident detection the recognizer chose as primary, or None if it abstained."""
    detections = (result or {}).get("detections") or []
    for detection in detections:
        try:
            score = float(detection.get("score", 0.0))
            box = [float(value) for value in detection["box"]]
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(score) or score < fusion.MAIN_SCORE or len(box) != 4:
            continue
        if not all(math.isfinite(value) for value in box):
            continue
        return {"label": str(detection.get("label", "")), "score": round(score, 4),
                "box": [round(value, 5) for value in box]}
    return None


def _local_retry(result: Mapping | None) -> dict:
    found = (result or {}).get("local_retry")
    if not isinstance(found, Mapping):
        return {"attempted": False, "passes": 0, "recovered": 0, "failed": False}
    try:
        passes = max(0, int(found.get("passes", 0)))
        recovered = max(0, int(found.get("recovered", 0)))
    except (TypeError, ValueError):
        passes = recovered = 0
    return {"attempted": bool(found.get("attempted")) or passes > 0, "passes": passes,
            "recovered": recovered, "failed": bool(found.get("failed"))}


def score_selection_item(annotation: Mapping, baseline: Mapping, fused: Mapping,
                         iou_threshold: float = 0.5) -> dict:
    """Score one human-labelled photo under the baseline and production-fused policies."""
    truth = annotation.get("box_state")
    if truth not in {"box", "none"}:
        raise ValueError("selection truth needs box_state 'box' or 'none'")
    baseline_main, fused_main = predicted_main(baseline), predicted_main(fused)
    common = {"id": annotation.get("id"), "name": Path(str(annotation.get("path", ""))).name,
              "truth": truth, "focus": annotation.get("focus", ""),
              "baseline_main_source": (baseline or {}).get("main_source", ""),
              "fused_main_source": (fused or {}).get("main_source", ""),
              "local_retry": _local_retry(fused)}
    if truth == "none":
        base_status = "false_positive" if baseline_main else "rejected"
        fuse_status = "false_positive" if fused_main else "rejected"
        transition = {
            ("rejected", "rejected"): "both_rejected",
            ("false_positive", "false_positive"): "both_false_positive",
            ("false_positive", "rejected"): "false_positive_removed",
            ("rejected", "false_positive"): "false_positive_introduced",
        }[(base_status, fuse_status)]
        return {**common, "truth_box": None,
                "baseline": {"status": base_status, "prediction": baseline_main, "iou": None},
                "fused": {"status": fuse_status, "prediction": fused_main, "iou": None},
                "transition": transition}

    truth_box = annotation.get("box")

    def outcome(prediction: dict | None) -> tuple[str, float | None]:
        if prediction is None:
            return "missing", None
        overlap = box_iou(truth_box, prediction["box"])
        return ("correct" if overlap >= iou_threshold else "wrong"), round(overlap, 4)

    baseline_status, baseline_iou = outcome(baseline_main)
    fused_status, fused_iou = outcome(fused_main)
    if baseline_status == "correct":
        transition = "both_correct" if fused_status == "correct" else "regressed"
    else:
        transition = "corrected" if fused_status == "correct" else "both_wrong"
    return {**common, "truth_box": list(truth_box),
            "baseline": {"status": baseline_status, "prediction": baseline_main, "iou": baseline_iou},
            "fused": {"status": fused_status, "prediction": fused_main, "iou": fused_iou},
            "transition": transition}


def summarize_selection(cases: Sequence[Mapping], iou_threshold: float = 0.5) -> dict:
    """Aggregate per-photo decisions, keeping missed detections and local retry visible."""
    boxed = [case for case in cases if case["truth"] == "box"]
    empty = [case for case in cases if case["truth"] == "none"]
    transitions = Counter(case["transition"] for case in boxed)
    baseline_correct = sum(case["baseline"]["status"] == "correct" for case in boxed)
    fused_correct = sum(case["fused"]["status"] == "correct" for case in boxed)
    base_accuracy, fused_accuracy = _rate(baseline_correct, len(boxed)), _rate(fused_correct, len(boxed))
    improvement = round((fused_correct - baseline_correct) / len(boxed) * 100, 2) if boxed else None
    boxed_summary = {
        "total": len(boxed), "baseline_correct": baseline_correct, "fused_correct": fused_correct,
        "baseline_accuracy": base_accuracy, "fused_accuracy": fused_accuracy,
        "accuracy_change_percentage_points": improvement,
        "both_correct": transitions["both_correct"], "corrected": transitions["corrected"],
        "regressed": transitions["regressed"], "both_wrong": transitions["both_wrong"],
        "corrected_from_missing": sum(case["transition"] == "corrected"
                                      and case["baseline"]["status"] == "missing" for case in boxed),
        "corrected_from_wrong_box": sum(case["transition"] == "corrected"
                                        and case["baseline"]["status"] == "wrong" for case in boxed),
        "regressed_to_missing": sum(case["transition"] == "regressed"
                                    and case["fused"]["status"] == "missing" for case in boxed),
        "baseline_no_confident_subject": sum(case["baseline"]["status"] == "missing" for case in boxed),
        "fused_no_confident_subject": sum(case["fused"]["status"] == "missing" for case in boxed),
    }
    empty_transitions = Counter(case["transition"] for case in empty)
    baseline_rejected = sum(case["baseline"]["status"] == "rejected" for case in empty)
    fused_rejected = sum(case["fused"]["status"] == "rejected" for case in empty)
    empty_summary = {
        "total": len(empty), "baseline_rejected": baseline_rejected, "fused_rejected": fused_rejected,
        "baseline_rejection_rate": _rate(baseline_rejected, len(empty)),
        "fused_rejection_rate": _rate(fused_rejected, len(empty)),
        "baseline_false_positives": len(empty) - baseline_rejected,
        "fused_false_positives": len(empty) - fused_rejected,
        "both_rejected": empty_transitions["both_rejected"],
        "false_positives_removed": empty_transitions["false_positive_removed"],
        "false_positives_introduced": empty_transitions["false_positive_introduced"],
        "both_false_positive": empty_transitions["both_false_positive"],
    }
    attempted = [case for case in cases if case["local_retry"]["attempted"]]
    recovered = [case for case in cases if case["local_retry"]["recovered"] > 0]
    local_summary = {
        "attempted": len(attempted), "detector_passes": sum(case["local_retry"]["passes"] for case in cases),
        "failed": sum(case["local_retry"]["failed"] for case in cases),
        "recovered_photos": len(recovered),
        "recovered_boxes": sum(case["local_retry"]["recovered"] for case in cases),
        "attempted_without_recovery": sum(case["local_retry"]["recovered"] == 0 for case in attempted),
        "recovered_but_wrong": sum(case["truth"] == "box" and case["fused"]["status"] != "correct"
                                   for case in recovered),
        "recovered_false_positives_on_no_subject": sum(
            case["truth"] == "none" and case["fused"]["status"] == "false_positive" for case in recovered
        ),
        "corrected_after_recovery": sum(case["transition"] == "corrected" for case in recovered),
    }
    return {"iou_threshold": iou_threshold, "evaluated": len(cases), "boxed": boxed_summary,
            "no_subject": empty_summary, "local_retry": local_summary, "cases": list(cases)}


def _score_one(annotation: Mapping, recognizer, mode: str, af_reader: Callable, decoder: Callable):
    """Decode one annotated photo and obtain baseline and fused predictions, read-only."""
    primary = Path(annotation["path"])
    raw = Path(annotation["raw"]) if annotation.get("raw") else None
    asset = Asset((primary, raw) if raw else (primary,), primary, raw)
    decoded = decoder(asset, mode=mode, limit=ANALYSIS_LIMIT)
    image = decoded.image
    af = af_reader(asset) or {}
    point = af.get("point")
    baseline = recognizer.classify(image)
    if point is None:
        fused = baseline
    else:
        fused = recognizer.classify(image, af_point=point)
    return baseline, fused


def evaluate_selection(annotations: Mapping[str, Mapping], recognizer, *, mode: str = "balanced",
                       iou_threshold: float = 0.5, workers: int = 1,
                       af_reader: Callable = afpoint.safe_analyse,
                       decoder: Callable = decode_asset,
                       progress: Callable[[int, int, str], None] | None = None) -> tuple[dict, list[dict]]:
    """Run both policies on each reviewed annotation; return the selection report and failures."""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError("workers must be a positive integer")
    entries = [(identity, {**item, "id": identity}) for identity, item in annotations.items()
               if item.get("reviewed") and item.get("box_state") in {"box", "none"}]
    total = len(entries)

    def work(entry):
        identity, annotation = entry
        try:
            baseline, fused = _score_one(annotation, recognizer, mode, af_reader, decoder)
            return identity, annotation, baseline, fused, None
        except Exception as exc:  # one unreadable or failed photo must not discard the rest
            return identity, annotation, None, None, f"{type(exc).__name__}: {exc}"

    if workers == 1 or total < 2:
        completed = (work(entry) for entry in entries)
        iterator = completed
        pool = None
    else:
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="frameshift-eval")
        iterator = (future.result() for future in as_completed([pool.submit(work, entry) for entry in entries]))
    outcomes = []
    try:
        for done, outcome in enumerate(iterator, 1):
            outcomes.append(outcome)
            if progress is not None:
                progress(done, total, Path(str(outcome[1].get("path", ""))).name)
    finally:
        if pool is not None:
            pool.shutdown(wait=True)
    order = {identity: index for index, (identity, _) in enumerate(entries)}
    outcomes.sort(key=lambda outcome: order[outcome[0]])
    cases, failures = [], []
    for identity, annotation, baseline, fused, error in outcomes:
        if error is not None:
            failures.append({"id": identity, "name": Path(str(annotation.get("path", ""))).name,
                             "error": error})
            continue
        try:
            cases.append(score_selection_item(annotation, baseline, fused, iou_threshold))
        except Exception as exc:
            failures.append({"id": identity, "name": Path(str(annotation.get("path", ""))).name,
                             "error": f"{type(exc).__name__}: {exc}"})
    return summarize_selection(cases, iou_threshold), failures


def read_library(directory: Path) -> dict:
    """Read scanned records and persisted groups without creating or modifying the database."""
    directory = Path(directory).resolve()
    database = directory / "library.sqlite3"
    if not database.is_file():
        raise ValueError(f"FrameShift 数据库不存在：{database}")
    try:
        # ``immutable`` prevents SQLite from creating -wal/-shm sidecars just to read.
        # The offline report expects the desktop app to be closed, so the main database
        # file is the complete committed snapshot.
        connection = sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error as exc:
        raise ValueError(f"无法只读打开 FrameShift 数据库：{exc}") from exc
    try:
        rows = connection.execute(
            "SELECT a.id, a.record, s.value FROM assets a "
            "LEFT JOIN settings s ON s.key = 'subject_override:' || a.id ORDER BY a.id"
        ).fetchall()
        saved = connection.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'groups:%' ORDER BY key"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ValueError(f"无法读取 FrameShift 数据库：{exc}") from exc
    finally:
        connection.close()
    records: dict[str, dict] = {}
    for identity, raw, override in rows:
        try:
            record = json.loads(raw)
            if override is not None:
                record["subject_override"] = json.loads(override)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"FrameShift 数据库记录无法解析：{identity}: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"FrameShift 数据库记录格式无效：{identity}")
        record.setdefault("id", identity)
        records[str(record["id"])] = record
    groups, roots = [], []
    for key, raw in saved:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"FrameShift 相似组设置无法解析：{key}: {exc}") from exc
        if not isinstance(parsed, list):
            continue
        roots.append(str(key).split("groups:", 1)[-1])
        for group in parsed:
            if isinstance(group, list) and len(group) > 1:
                groups.append([str(identity) for identity in group])
    return {"records": records, "groups": groups, "group_roots": roots}


def _negative_thresholds(values: Sequence[float]) -> list[tuple[float, float]]:
    if not values:
        raise ValueError("至少需要一个负档数阈值，例如 -0.3 -0.5 -0.75")
    normalized: list[tuple[float, float]] = []
    seen: set[float] = set()
    for raw in values:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError("锐度提示阈值必须是负数，例如 -0.5")
        value = float(raw)
        if not math.isfinite(value) or value >= 0:
            raise ValueError("锐度提示阈值必须是负数，例如 -0.5")
        if value in seen:
            raise ValueError(f"锐度提示阈值重复：{value}")
        seen.add(value)
        normalized.append((value, -value))
    return normalized


def _patch_status(record: Mapping) -> str:
    if not (record.get("af") or {}).get("point"):
        return "no_camera_af_point"
    patch = record.get("af_patch") or {}
    if patch.get("version") != afsharp.VERSION:
        return "patch_unavailable"
    if not patch.get("measurable"):
        return "unmeasurable"
    try:
        score, usable, side = float(patch["sharpness"]), int(patch.get("usable", 0)), int(patch.get("side", 0))
    except (KeyError, TypeError, ValueError):
        return "unmeasurable"
    return "measurable" if math.isfinite(score) and score > 0 and usable > 0 and side > 0 else "unmeasurable"


def _stale_members(group: Sequence[str], records: Mapping[str, Mapping]) -> dict[str, int]:
    """Why a persisted group is not ready for current-version calibration."""
    stale = Counter()
    for identity in group:
        record = records.get(identity)
        if record is None:
            stale["missing_record"] += 1
            continue
        if record.get("error"):
            stale["scan_error"] += 1
        if (record.get("subject") or {}).get("version") != subjects.VERSION:
            stale["stale_or_missing_subject"] += 1
        af = record.get("af") or {}
        if af.get("version") != afpoint.VERSION:
            stale["stale_or_missing_af"] += 1
        if af.get("point") and (record.get("af_patch") or {}).get("version") != afsharp.VERSION:
            stale["stale_or_missing_patch"] += 1
    return dict(sorted(stale.items()))


def calibrate_af_hints(annotations: Mapping[str, Mapping], links: Mapping[str, str | None],
                       records: Mapping[str, Mapping], groups: Sequence[Sequence[str]],
                       thresholds: Sequence[float] = DEFAULT_STOPS) -> dict:
    """Cross-tabulate tentative AF hints against human focus labels at several thresholds.

    ``records`` and ``groups`` are the complete saved FrameShift library, keyed by its asset
    IDs.  ``links`` maps annotation IDs to those asset IDs.  An annotated photo enters
    the confusion matrix only when it has a current measurable AF patch, passes all
    production eligibility rules and has at least two mutually comparable peers in its
    full group.  Uncertain focus and excluded photos are reported outside TP/FP/TN/FN.
    """
    requested = _negative_thresholds(thresholds)
    reviewed = [(identity, item) for identity, item in annotations.items()
                if item.get("reviewed") and item.get("focus") in FOCUS_TRUTH
                and item.get("box_state") in {"box", "none"}]
    persisted: list[list[str]] = []
    for raw in groups:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        members = list(dict.fromkeys(str(value) for value in raw if isinstance(value, str)))
        if len(members) > 1:
            persisted.append(members)

    membership: dict[str, int] = {}
    comparisons: dict[str, dict] = {}
    declines: dict[str, str] = {}
    incomplete: dict[int, dict[str, int]] = {}
    for index, group in enumerate(persisted):
        for identity in group:
            membership.setdefault(identity, index)
        stale = _stale_members(group, records)
        if stale:
            incomplete[index] = stale
            continue
        found, excluded = intent.af_focus_comparisons([records[identity] for identity in group])
        comparisons.update(found)
        declines.update(excluded)

    patch_by_truth = {truth: Counter() for truth in FOCUS_TRUTH}
    excluded_by_truth = {truth: Counter() for truth in FOCUS_TRUTH}
    excluded_cases: list[dict] = []
    candidates: list[tuple[str, Mapping, Mapping]] = []

    def exclude(identity: str, item: Mapping, truth: str, reason: str):
        excluded_by_truth[truth][reason] += 1
        excluded_cases.append({"id": identity, "name": Path(str(item.get("path", ""))).name,
                               "truth": truth, "reason": reason})

    for identity, item in reviewed:
        truth = item["focus"]
        record_id = links.get(identity)
        if record_id is None or record_id not in records:
            patch_by_truth[truth]["not_in_library_record"] += 1
            exclude(identity, item, truth, "not_in_library_record")
            continue
        patch_by_truth[truth][_patch_status(records[record_id])] += 1
        group_index = membership.get(record_id)
        if group_index is None:
            exclude(identity, item, truth, "not_in_group")
        elif group_index in incomplete:
            exclude(identity, item, truth, "incomplete_group_cache")
        elif record_id not in comparisons:
            exclude(identity, item, truth, declines.get(record_id, "not_compared"))
        else:
            candidates.append((identity, item, comparisons[record_id]))

    by_truth = {}
    for truth in FOCUS_TRUTH:
        statuses = patch_by_truth[truth]
        total = sum(statuses.values())
        measurable = statuses["measurable"]
        comparable = sum(item["focus"] == truth for _, item, _ in candidates)
        by_truth[truth] = {"total": total, "measurable": measurable,
                           "measurable_rate": _rate(measurable, total), "comparable": comparable,
                           "comparable_rate": _rate(comparable, total),
                           "statuses": dict(sorted(statuses.items()))}
    statuses = sum(patch_by_truth.values(), Counter())
    total_reviewed = len(reviewed)
    excluded_by_reason = {}
    for reason in sorted({reason for truth in FOCUS_TRUTH for reason in excluded_by_truth[truth]}):
        counts = {truth: excluded_by_truth[truth][reason] for truth in FOCUS_TRUTH}
        excluded_by_reason[reason] = {"total": sum(counts.values()), **counts}
    coverage = {"reviewed": total_reviewed, "patch_statuses": dict(sorted(statuses.items())),
                "measurable": statuses["measurable"], "measurable_rate": _rate(statuses["measurable"], total_reviewed),
                "comparable": len(candidates), "comparable_rate": _rate(len(candidates), total_reviewed),
                "by_truth": by_truth, "excluded_by_reason": excluded_by_reason}

    matrix = []
    for threshold, stops in requested:
        counts = Counter()
        details = []
        for identity, item, compared in candidates:
            truth = item["focus"]
            flagged = compared["low_stops"] > stops
            if truth == "soft":
                counts["tp" if flagged else "fn"] += 1
            elif truth == "sharp":
                counts["fp" if flagged else "tn"] += 1
            else:
                counts["uncertain_flagged" if flagged else "uncertain_not_flagged"] += 1
            details.append({"id": identity, "name": Path(str(item.get("path", ""))).name,
                            "truth": truth, "flagged": flagged, "score": round(compared["score"], 3),
                            "peer_median": round(compared["median"], 3), "ratio": round(compared["ratio"], 4),
                            "low_stops": round(compared["low_stops"], 3), "compared": compared["compared"]})
        tp, fp, fn, tn = (counts[key] for key in ("tp", "fp", "fn", "tn"))
        matrix.append({"threshold": threshold, "rule": f"low_stops > {stops:g}",
                       "flagged": tp + fp + counts["uncertain_flagged"],
                       "counts": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                                  "uncertain_flagged": counts["uncertain_flagged"],
                                  "uncertain_not_flagged": counts["uncertain_not_flagged"]},
                       "rates": {"precision": _rate(tp, tp + fp), "false_positive_rate": _rate(fp, fp + tn),
                                 "recall_soft": _rate(tp, tp + fn), "false_negative_rate": _rate(fn, tp + fn)},
                       "cases": details})
    return {"method": {"scope": "数据库保存的完整相似组；不以已标注成员重建或裁剪",
                       "positive": "人工 focus=soft（对焦不实或抖动）", "negative": "人工 focus=sharp（合焦）",
                       "excluded_from_binary_metrics": ["focus=uncertain", "未进入可比集合的照片"]},
            "coverage": coverage, "groups": {"total": len(persisted), "complete": len(persisted) - len(incomplete),
                                              "incomplete": len(incomplete), "details": [
                                                  {"group": index + 1, "members": len(persisted[index]), "reasons": stale}
                                                  for index, stale in sorted(incomplete.items())]},
            "comparison_count_including_unlabelled": len(comparisons), "thresholds": matrix,
            "excluded_cases": excluded_cases}


def save_report(path: Path, report: Mapping) -> None:
    """Atomically write a local JSON report; no photo bytes or model inputs are included."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                         prefix=target.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
