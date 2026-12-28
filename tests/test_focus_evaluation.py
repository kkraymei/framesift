"""Offline human-label evaluation: selection decisions and AF-softness calibration."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image

from frameshift import afpoint, afsharp, evaluation, subjects
from frameshift.annotation import AnnotationBook
from frameshift.models import Asset
from frameshift.storage import Store

ROOT = Path(__file__).resolve().parents[1]
GOOD = [0.10, 0.10, 0.40, 0.50]
OTHER = [0.60, 0.10, 0.90, 0.50]


def detection(box, score=0.9, label="人物"):
    return {"label": label, "score": score, "box": list(box)}


def prediction(*detections, main_source="size", local_retry=None):
    result = {"primary": "人物" if detections else "其他", "detections": list(detections),
              "main_source": main_source}
    if local_retry is not None:
        result["local_retry"] = local_retry
    return result


def annotation(identity, *, truth="box", focus="sharp", box=GOOD):
    return {"id": identity, "path": f"E:/Photos/{identity}.JPG", "raw": None, "box": list(box) if box else None,
            "box_state": truth, "focus": focus, "notes": "", "reviewed": True}


def test_selection_summary_counts_accuracy_corrections_regressions_and_missing_detections():
    details = {
        "a": (prediction(detection(GOOD)), prediction(detection(GOOD))),
        "b": (prediction(detection(OTHER)), prediction(detection(GOOD), main_source="af")),
        "c": (prediction(detection(GOOD, 0.44)),
              prediction(detection(GOOD), main_source="af", local_retry={
                  "attempted": True, "passes": 2, "recovered": 1, "failed": False})),
        "d": (prediction(detection(GOOD)), prediction(detection(OTHER))),
        "e": (prediction(detection(OTHER)), prediction()),
    }
    cases = [evaluation.score_selection_item(annotation(name), baseline, fused)
             for name, (baseline, fused) in details.items()]
    report = evaluation.summarize_selection(cases)
    assert report["boxed"] == {
        "total": 5, "baseline_correct": 2, "fused_correct": 3,
        "baseline_accuracy": 0.4, "fused_accuracy": 0.6, "accuracy_change_percentage_points": 20.0,
        "both_correct": 1, "corrected": 2, "regressed": 1, "both_wrong": 1,
        "corrected_from_missing": 1, "corrected_from_wrong_box": 1, "regressed_to_missing": 0,
        "baseline_no_confident_subject": 1, "fused_no_confident_subject": 1,
    }
    assert report["local_retry"] == {
        "attempted": 1, "detector_passes": 2, "failed": 0, "recovered_photos": 1, "recovered_boxes": 1,
        "attempted_without_recovery": 0, "recovered_but_wrong": 0,
        "recovered_false_positives_on_no_subject": 0, "corrected_after_recovery": 1,
    }
    assert [case["transition"] for case in cases] == ["both_correct", "corrected", "corrected", "regressed", "both_wrong"]
    assert cases[2]["baseline"]["status"] == "missing" and cases[2]["baseline"]["iou"] is None
    assert cases[1]["fused"]["iou"] == 1.0
    assert evaluation.box_iou(GOOD, OTHER) == 0.0


def test_explicit_no_subject_and_local_retry_false_positives_are_kept_separate():
    rejected = prediction()
    confident = prediction(detection(GOOD), local_retry={
        "attempted": True, "passes": 2, "recovered": 0, "failed": False})
    recovered = prediction(detection(GOOD), main_source="af", local_retry={
        "attempted": True, "passes": 2, "recovered": 1, "failed": False})
    cases = [
        evaluation.score_selection_item(annotation("removed", truth="none", box=None), confident, rejected),
        evaluation.score_selection_item(annotation("introduced", truth="none", box=None), rejected, recovered),
        evaluation.score_selection_item(annotation("clean", truth="none", box=None), rejected, rejected),
        evaluation.score_selection_item(annotation("still", truth="none", box=None), confident, recovered),
    ]
    report = evaluation.summarize_selection(cases)
    assert report["boxed"]["total"] == 0 and report["boxed"]["baseline_accuracy"] is None
    assert report["no_subject"] == {
        "total": 4, "baseline_rejected": 2, "fused_rejected": 2,
        "baseline_rejection_rate": 0.5, "fused_rejection_rate": 0.5,
        "baseline_false_positives": 2, "fused_false_positives": 2,
        "both_rejected": 1, "false_positives_removed": 1, "false_positives_introduced": 1,
        "both_false_positive": 1,
    }
    assert report["local_retry"]["recovered_false_positives_on_no_subject"] == 2
    assert report["local_retry"]["corrected_after_recovery"] == 0
    assert [case["transition"] for case in cases] == [
        "false_positive_removed", "false_positive_introduced", "both_rejected", "both_false_positive"
    ]


def library_frame(identity, score, *, truth="sharp", measurable=True):
    return {
        "id": identity, "primary": f"E:/Bursts/{identity}.JPG", "error": None,
        "metadata": {"焦距": "400", "ISO": "100"},
        "af": {"version": afpoint.VERSION, "point": [0.5, 0.5]},
        "af_patch": {"version": afsharp.VERSION, "measurable": measurable, "sharpness": score,
                     "usable": 16 if measurable else 0, "total": 16, "noise": 1.0, "side": 570,
                     "width": 9504, "height": 6336},
        "subject": {"version": subjects.VERSION, "primary": "飞机", "confidence": 0.9,
                    "main_source": "af", "detections": [{"label": "飞机", "score": 0.9, "box": [0.35, 0.35, 0.65, 0.65]}],
                    "review": {"area": 0.05, "flags": []}},
    }


def labels_for(records, truth_by_id):
    annotations = {}
    for identity, truth in truth_by_id.items():
        item = annotation(identity, focus=truth)
        item["path"] = records[identity]["primary"]
        annotations[identity] = item
    return annotations


def test_calibration_uses_every_peer_in_the_complete_group_and_reports_each_threshold():
    scores = {"r0": 40.0, "r1": 60.0, "r2": 75.0, "r3": 100.0, "r4": 100.0}
    records = {identity: library_frame(identity, score) for identity, score in scores.items()}
    annotations = labels_for(records, {"r0": "soft", "r1": "sharp", "r2": "soft", "r3": "sharp"})
    links = {identity: identity for identity in annotations}
    report = evaluation.calibrate_af_hints(annotations, links, records, [["r0", "r1", "r2", "r3", "r4"]])
    assert report["groups"] == {"total": 1, "complete": 1, "incomplete": 0, "details": []}
    assert report["comparison_count_including_unlabelled"] == 5, "unlabelled r4 still contributes to peer medians"
    assert report["coverage"]["reviewed"] == 4
    assert report["coverage"]["measurable"] == 4 and report["coverage"]["measurable_rate"] == 1.0
    assert report["coverage"]["comparable"] == 4 and report["coverage"]["comparable_rate"] == 1.0

    rows = report["thresholds"]
    assert [row["threshold"] for row in rows] == [-0.3, -0.5, -0.75]
    assert [row["counts"] for row in rows[:2]] == [
        {"tp": 1, "fp": 1, "fn": 1, "tn": 1, "uncertain_flagged": 0, "uncertain_not_flagged": 0},
        {"tp": 1, "fp": 1, "fn": 1, "tn": 1, "uncertain_flagged": 0, "uncertain_not_flagged": 0},
    ]
    assert rows[0]["rates"] == {"precision": 0.5, "false_positive_rate": 0.5, "recall_soft": 0.5,
                               "false_negative_rate": 0.5}
    assert rows[2]["counts"] == {"tp": 1, "fp": 0, "fn": 1, "tn": 2,
                                  "uncertain_flagged": 0, "uncertain_not_flagged": 0}
    assert rows[2]["rates"] == {"precision": 1.0, "false_positive_rate": 0.0, "recall_soft": 0.5,
                               "false_negative_rate": 0.5}
    by_name = {case["name"]: case for case in rows[2]["cases"]}
    assert by_name["r0.JPG"]["flagged"] and by_name["r1.JPG"]["flagged"] is False
    assert by_name["r0.JPG"]["low_stops"] == pytest.approx(1.129, abs=0.001)
    assert by_name["r1.JPG"]["low_stops"] == pytest.approx(0.544, abs=0.001)


def test_calibration_keeps_uncertain_and_unmeasurable_outside_the_binary_matrix():
    records = {"r0": library_frame("r0", 40.0), "r1": library_frame("r1", 100.0),
               "r2": library_frame("r2", 30.0), "r3": library_frame("r3", 100.0, measurable=False)}
    annotations = labels_for(records, {"r0": "soft", "r1": "sharp", "r2": "uncertain", "r3": "sharp"})
    report = evaluation.calibrate_af_hints(annotations, {name: name for name in annotations}, records,
                                           [["r0", "r1", "r2", "r3"]])
    coverage = report["coverage"]
    assert coverage["patch_statuses"] == {"measurable": 3, "unmeasurable": 1}
    assert coverage["by_truth"]["uncertain"] == {
        "total": 1, "measurable": 1, "measurable_rate": 1.0, "comparable": 1, "comparable_rate": 1.0,
        "statuses": {"measurable": 1},
    }
    assert coverage["by_truth"]["sharp"]["comparable"] == 1 and coverage["by_truth"]["sharp"]["total"] == 2
    assert coverage["excluded_by_reason"]["unmeasurable_patch"] == {
        "total": 1, "sharp": 1, "soft": 0, "uncertain": 0,
    }
    assert report["excluded_cases"] == [{"id": "r3", "name": "r3.JPG", "truth": "sharp", "reason": "unmeasurable_patch"}]

    middle, strict = report["thresholds"][1:]
    assert middle["counts"] == {"tp": 1, "fp": 0, "fn": 0, "tn": 1,
                                 "uncertain_flagged": 1, "uncertain_not_flagged": 0}
    assert middle["rates"]["precision"] == 1.0 and middle["rates"]["false_positive_rate"] == 0.0
    assert strict["counts"] == {"tp": 0, "fp": 0, "fn": 1, "tn": 1,
                                 "uncertain_flagged": 1, "uncertain_not_flagged": 0}
    assert strict["rates"] == {"precision": None, "false_positive_rate": 0.0, "recall_soft": 0.0,
                               "false_negative_rate": 1.0}


def test_stale_group_is_skipped_whole_and_ungrouped_or_unlinked_labels_are_reported():
    records = {identity: library_frame(identity, score) for identity, score in
               {"r0": 40.0, "r1": 100.0, "r2": 100.0, "outside": 40.0}.items()}
    records["r1"]["af_patch"]["version"] = "af-patch-old"
    annotations = labels_for(records, {"r0": "soft", "r1": "sharp", "r2": "sharp", "outside": "soft"})
    annotations["detached"] = annotation("detached", focus="uncertain")
    links = {identity: identity for identity in records} | {"detached": None}
    report = evaluation.calibrate_af_hints(annotations, links, records, [["r0", "r1", "r2"]])
    assert report["groups"]["complete"] == 0 and report["groups"]["incomplete"] == 1
    assert report["groups"]["details"][0]["reasons"] == {"stale_or_missing_patch": 1}
    assert report["comparison_count_including_unlabelled"] == 0
    assert report["coverage"]["comparable"] == 0 and report["coverage"]["comparable_rate"] == 0.0
    reasons = report["coverage"]["excluded_by_reason"]
    assert reasons["incomplete_group_cache"] == {"total": 3, "sharp": 2, "soft": 1, "uncertain": 0}
    assert reasons["not_in_group"]["soft"] == 1
    assert reasons["not_in_library_record"]["uncertain"] == 1
    for row in report["thresholds"]:
        assert row["flagged"] == 0 and row["rates"] == {
            "precision": None, "false_positive_rate": None, "recall_soft": None, "false_negative_rate": None,
        }


@pytest.mark.parametrize("thresholds", [[], [0], [0.5], [float("nan")], [-0.5, -0.5], ["-0.3"]])
def test_calibration_rejects_invalid_thresholds(thresholds):
    with pytest.raises(ValueError):
        evaluation.calibrate_af_hints({}, {}, {}, [], thresholds)


def test_read_library_is_read_only_and_restores_saved_groups_and_manual_overrides(tmp_path):
    directory = tmp_path / "app-data"
    source = tmp_path / "photos"
    source.mkdir()
    store = Store(directory)
    try:
        for identity in ("r0", "r1"):
            store.save(source, f"fingerprint-{identity}", library_frame(identity, 50.0))
        store.override_subject("r0", {"primary": "人物", "action": "站立"})
        store.set_setting(f"groups:{source.resolve()}", [["r0", "r1"]])
    finally:
        store.close()
    database = directory / "library.sqlite3"
    before = (hashlib.sha256(database.read_bytes()).hexdigest(), database.stat().st_mtime_ns)
    files_before = sorted(path.name for path in directory.iterdir())
    library = evaluation.read_library(directory)
    assert set(library["records"]) == {"r0", "r1"}
    assert library["records"]["r0"]["subject_override"] == {"primary": "人物", "action": "站立"}
    assert library["groups"] == [["r0", "r1"]] and library["group_roots"] == [str(source.resolve())]
    assert (hashlib.sha256(database.read_bytes()).hexdigest(), database.stat().st_mtime_ns) == before
    assert sorted(path.name for path in directory.iterdir()) == files_before
    with pytest.raises(ValueError, match="数据库不存在"):
        evaluation.read_library(tmp_path / "missing")


def test_evaluate_selection_decodes_read_only_and_runs_baseline_then_af_policy(tmp_path):
    photo = tmp_path / "photo.png"
    Image.new("RGB", (160, 120), "#708090").save(photo)
    before = (photo.read_bytes(), photo.stat().st_mtime_ns)

    class FakeRecognizer:
        def __init__(self):
            self.calls = []

        def classify(self, image, full=None, af_point=None):
            self.calls.append(af_point)
            if af_point is None:
                return prediction(detection(OTHER))
            return prediction(detection(GOOD), main_source="af", local_retry={
                "attempted": True, "passes": 2, "recovered": 1, "failed": False})

    recognizer = FakeRecognizer()
    items = {"one": annotation("one")}
    items["one"]["path"] = str(photo.resolve())
    report, failures = evaluation.evaluate_selection(
        items, recognizer, workers=1, af_reader=lambda asset: {"point": [0.5, 0.5]},
    )
    assert failures == [] and report["boxed"]["corrected"] == 1
    assert report["boxed"]["baseline_correct"] == 0 and report["boxed"]["fused_correct"] == 1
    assert report["local_retry"]["corrected_after_recovery"] == 1
    assert recognizer.calls == [None, [0.5, 0.5]], "baseline never receives the AF point"
    assert (photo.read_bytes(), photo.stat().st_mtime_ns) == before


def load_evaluator():
    spec = importlib.util.spec_from_file_location("frameshift_evaluate_focus", ROOT / "scripts" / "evaluate_focus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_writes_a_local_report_for_drafts_without_loading_models(tmp_path, capsys):
    photos = tmp_path / "photos"
    photos.mkdir()
    photo = photos / "draft.jpg"
    photo.write_bytes(b"not decoded because this annotation is still a draft")
    annotations = tmp_path / "labels" / "set.json"
    book = AnnotationBook(annotations, [photos])
    book.add_asset(Asset((photo,), photo))
    book.save()
    output = tmp_path / "reports" / "evaluation.json"
    module = load_evaluator()
    code = module.main(["--annotations", str(annotations), "--output", str(output),
                        "--data-dir", str(tmp_path / "no-library"), "--thresholds", "-0.3", "-0.5", "-0.75"])
    assert code == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["annotations"]["counts"]["reviewed"] == 0
    assert report["annotations"]["draft_skipped"] == 1 and report["selection"]["evaluated"] == 0
    assert report["af_calibration"]["available"] is False
    assert "数据库不存在" in report["af_calibration"]["reason"]
    assert "尚不能计算选对率" in capsys.readouterr().out
    assert not list(output.parent.glob("*.tmp"))
