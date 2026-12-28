"""Offline calibration report for human-labelled focus and subject boxes.

Run with the project's Python.  Original photos are only decoded for reading; the
library database is opened read-only and the report is written atomically elsewhere.
No prediction is added to the human annotation file and no app scoring rule changes.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from frameshift import evaluation, storage  # noqa: E402
from frameshift.annotation import AnnotationBook, outside  # noqa: E402


def _percent(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _summary(report: dict) -> list[str]:
    annotations = report["annotations"]
    lines = [
        f"人工标注：{annotations['counts']['total']} 张 · 已复核 {annotations['reviewed']} 张 · "
        f"有效评估 {annotations['evaluated']} 张 · 读取或推理失败 {len(report['selection_failures'])} 张"
    ]
    selection = report["selection"]
    boxed = selection["boxed"]
    if boxed["total"]:
        lines.append(
            f"主体选择（人工框，IoU≥{selection['iou_threshold']:.2f}）：{boxed['total']} 张；原权重选对 "
            f"{boxed['baseline_correct']}（{_percent(boxed['baseline_accuracy'])}），对焦融合选对 "
            f"{boxed['fused_correct']}（{_percent(boxed['fused_accuracy'])}）；纠正 {boxed['corrected']}，"
            f"改错 {boxed['regressed']}，两者都错 {boxed['both_wrong']}。"
        )
        lines.append(
            f"漏检：原权重无置信主体 {boxed['baseline_no_confident_subject']} 张，融合后 "
            f"{boxed['fused_no_confident_subject']} 张；由无置信主体纠正 {boxed['corrected_from_missing']} 张，"
            f"由选错框纠正 {boxed['corrected_from_wrong_box']} 张。"
        )
    else:
        lines.append("主体选择：没有已复核且有主体框的人工样本，尚不能计算选对率。")
    empty = selection["no_subject"]
    if empty["total"]:
        lines.append(
            f"人工标记无主体 {empty['total']} 张：原权重误报 {empty['baseline_false_positives']} 张，"
            f"融合后误报 {empty['fused_false_positives']} 张；减少 {empty['false_positives_removed']}，"
            f"新增 {empty['false_positives_introduced']}。"
        )
    local = selection["local_retry"]
    lines.append(
        f"局部补检：{local['attempted']} 张触发，共运行 {local['detector_passes']} 次检测，失败 {local['failed']} 张；"
        f"{local['recovered_photos']} 张找回（{local['recovered_boxes']} 个框），纠正 {local['corrected_after_recovery']} 张，"
        f"找回后仍错 {local['recovered_but_wrong']} 张，无主体上新增误报 "
        f"{local['recovered_false_positives_on_no_subject']} 张。"
    )
    calibration = report["af_calibration"]
    if not calibration.get("available"):
        lines.append(f"组内锐度校准：未运行 · {calibration.get('reason', '没有数据库')}")
        return lines
    groups, coverage = calibration["groups"], calibration["coverage"]
    lines.append(
        f"组内锐度校准：保存的相似组 {groups['total']} 个，完整且缓存为当前版本 {groups['complete']} 个，"
        f"待重新扫描 {groups['incomplete']} 个。"
    )
    lines.append(
        f"覆盖：{coverage['reviewed']} 张已复核中，对焦点小块可测 {coverage['measurable']}"
        f"（{_percent(coverage['measurable_rate'])}），进入可比值集合 {coverage['comparable']}"
        f"（{_percent(coverage['comparable_rate'])}）。不确定 {coverage['by_truth']['uncertain']['total']} 张，"
        f"其中可比较 {coverage['by_truth']['uncertain']['comparable']} 张，不计入误报或漏报。"
    )
    unmeasurable = coverage["patch_statuses"].get("unmeasurable", 0)
    lines.append(f"不可测小块 {unmeasurable} 张；其余未进入比较的原因见报告的 excluded_by_reason。")
    for row in calibration["thresholds"]:
        counts, rates = row["counts"], row["rates"]
        lines.append(
            f"阈值 {row['threshold']:+.2f} 档：共提示 {row['flagged']} 张；合焦误报 {counts['fp']} "
            f"（误报率 {_percent(rates['false_positive_rate'])}），不实/抖动漏报 {counts['fn']} "
            f"（漏报率 {_percent(rates['false_negative_rate'])}，检出率 {_percent(rates['recall_soft'])}），"
            f"不确定样本被提示 {counts['uncertain_flagged']} 张。"
        )
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="FrameShift: 用人工主体框与合焦标签离线评估主体选择、局部补检和组内锐度提示（不改原片）"
    )
    parser.add_argument("--annotations", type=Path, required=True,
                        help="annotate_focus.py 保存的人工标注 JSON（只读）")
    parser.add_argument("--output", type=Path, required=True, help="离线评估报告 JSON（原子写入）")
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="含当前版本扫描记录和已保存相似组的 FrameShift 数据目录；默认当前用户的数据目录")
    parser.add_argument("--mode", choices=("balanced", "precise", "fast"), default="balanced",
                        help="解码模式；应与待评估的照片库一致（默认 balanced）")
    parser.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2) - 1)),
                        help="并行解码与推理的照片数（默认 1–4）")
    parser.add_argument("--iou", type=float, default=0.5, help="预测主要框与人工正确主体框的匹配阈值（默认 0.50）")
    parser.add_argument("--thresholds", type=float, nargs="+", default=list(evaluation.DEFAULT_STOPS),
                        help="组内提示阈值，以相对中位数低多少档的负数给出（默认 -0.3 -0.5 -0.75）")
    options = parser.parse_args(argv)
    annotations_path = options.annotations.resolve()
    target = options.output.resolve()
    if not annotations_path.is_file():
        parser.error("--annotations 必须是已有的人工标注 JSON")
    if target == annotations_path:
        parser.error("--output 不能覆盖人工标注文件")
    if not math.isfinite(options.iou) or not 0 < options.iou <= 1:
        parser.error("--iou 必须在 (0, 1] 内")
    if options.workers < 1:
        parser.error("--workers 必须为正数")
    try:
        evaluation._negative_thresholds(options.thresholds)
        book = AnnotationBook(annotations_path, [])
    except ValueError as exc:
        parser.error(str(exc))
    photo_roots = [Path(item["path"]).parent for item in book.items.values() if item.get("path")]
    if not outside(target, photo_roots):
        parser.error("--output 必须位于照片目录之外")

    reviewed = {identity: dict(item) for identity, item in book.items.items()
                if item.get("reviewed") and item.get("box_state") in {"box", "none"}}
    failures: list[dict] = []
    if reviewed:
        try:
            from frameshift.subjects import SubjectRecognizer

            recognizer = SubjectRecognizer()
        except Exception as exc:
            print(f"无法加载主体识别模型：{type(exc).__name__}: {exc}", file=sys.stderr)
            return 2

        def progress(done: int, total: int, name: str):
            print(f"[{done}/{total}] {name}", file=sys.stderr, flush=True)

        selection, failures = evaluation.evaluate_selection(
            reviewed, recognizer, mode=options.mode, iou_threshold=options.iou, workers=options.workers,
            progress=progress,
        )
    else:
        selection = evaluation.summarize_selection([], options.iou)

    data_directory = (options.data_dir or storage.data_directory()).resolve()
    try:
        library = evaluation.read_library(data_directory)
    except ValueError as exc:
        calibration = {"available": False, "reason": str(exc), "data_directory": str(data_directory)}
    else:
        records = library["records"]
        from_prefix = {identity[:24]: identity for identity in records}
        links = {identity: from_prefix.get(identity) for identity in book.items}
        try:
            measured = evaluation.calibrate_af_hints(book.items, links, records, library["groups"],
                                                    options.thresholds)
        except ValueError as exc:
            parser.error(str(exc))
        calibration = {"available": True, "data_directory": str(data_directory),
                       "saved_group_sets": len(library["group_roots"]), **measured}

    report = {
        "version": 1,
        "annotations": {"file": str(annotations_path), "counts": book.counts(),
                        "reviewed": len(reviewed), "evaluated": selection["evaluated"],
                        "draft_skipped": book.counts()["total"] - len(reviewed)},
        "method": {"mode": options.mode, "preview_long_edge": evaluation.ANALYSIS_LIMIT,
                   "baseline": "仅模型权重排序；不传入相机对焦点，不运行局部补检",
                   "fused": "正式对焦点选主体；AF 明确落空或无置信主体时运行两次局部补检",
                   "selection_match": f"预测置信主要框与人工框 IoU≥{options.iou:.2f}",
                   "positive_score_boundary": 0.45},
        "selection": selection,
        "selection_failures": failures,
        "af_calibration": calibration,
    }
    try:
        evaluation.save_report(target, report)
    except OSError as exc:
        print(f"无法写入报告：{exc}", file=sys.stderr)
        return 2
    for line in _summary(report):
        print(line)
    print(f"报告：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
