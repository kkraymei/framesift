"""Dual-track judgement after PHOTO_JUDGING_STANDARD.md (trial standard 1.0).

Track one, ``state``: can the photo do its job — 通过 / 待复核 / 修后复核 / 不符用途 — with
the fixes that decide it. Track two, ``score``: how good it is, six axes A–F graded 0–4 and
weighted by genre, total = Σ(level × weight) ÷ 4 (out of 100).

The program only proposes what its evidence supports, as the standard asks: A–C from
measurements, D as a rough estimate, E only for people's eyes, F never. Anything without
evidence stays 待核实 and the total is then only an estimate that counts those axes as 2
(达标). Machines never set 不符用途 or a 4; the photographer's entries (``record["judgement"]``,
saved per photo) always win.
"""

from __future__ import annotations

import re

from .advice import HARD, NOTHING, advise, burst
from .library import flagged
from .review import evidence

STANDARD = "FrameShift 照片评价标准 · 试行稿 1.0"
AXES = (
    ("A", "焦点与动态", "关键部位、景深、动感"),
    ("B", "光色与成像", "层次、氛围、纹理"),
    ("C", "主体与内容完整性", "必需信息、遮挡、截断"),
    ("D", "构图与层次", "兴趣中心、留白、背景"),
    ("E", "时机与表现力", "表情、动作、互动"),
    ("F", "表达与辨识度", "主题、叙事、独特视角"),
)
GENRES = {
    "通用摄影": (20, 15, 15, 15, 20, 15),
    "漫展人像": (15, 15, 15, 15, 20, 20),
    "正式合照": (20, 15, 35, 10, 15, 5),
    "航空摄影": (25, 15, 15, 15, 20, 10),
    "鸟类及动物": (20, 15, 15, 15, 25, 10),
}
AUTO_GENRE = {"飞机": "航空摄影", "动物": "鸟类及动物"}
STATES = ("通过", "待复核", "修后复核", "不符用途")
LEVELS = ("0 落空", "1 干扰", "2 达标", "3 良好", "4 突出")
TIERS = ((85, "精修优先"), (70, "优选"), (50, "可用备选"), (0, "送人工复看"))
SHARP_DETAIL = 50.0  # subject detail at or above which a frame without burst peers counts as crisp
SHARP_RATIO = 1.0  # ...or the share of its burst's median detail that does
GOOD_LUMA = (70, 190)  # subject mean luma that reads with full tonal layers
GOOD_SHARE = (0.06, 0.6)  # subject area share that fills the frame without crowding it
EDGE_ROOM = 0.04  # subject box margin to every frame edge for a comfortable placement
UNCERTAIN = {"unmeasured", "missing", "uncertain", "blocked"}


def genre_for(record: dict, choice: str = "") -> str:
    """The chosen genre, or one from the subject class when ``choice`` is empty (自动)."""
    if choice in GENRES:
        return choice
    subject = record.get("subject_override") or record.get("subject") or {}
    return AUTO_GENRE.get(subject.get("primary", ""), "通用摄影")


def _state(items: list[dict]) -> tuple[str, str]:
    problems = [i for i in items if i["level"] == "问题"]
    hard = [i for i in problems if i["fix"] == HARD]
    unsure = [i for i in items if i["key"] in UNCERTAIN or (i["level"] == "问题" and not i["fix"])]
    fixable = [i for i in problems if i["fix"] not in (HARD, NOTHING, "") and i not in unsure]
    if hard:
        names = "、".join(dict.fromkeys(re.split("[：，（]", i["title"])[0] for i in hard))
        return "待复核", f"有后期难以补救的问题（{names}），确认是否影响本次用途；确认影响请改为“不符用途”"
    if unsure:
        return "待复核", "检测不确定（" + "、".join(dict.fromkeys(i["title"] for i in unsure)) + "），先人工查证"
    if fixable:
        return "修后复核", "有可行的修正方案，试修后按同一输出要求重评"
    return "通过", "未发现影响交付的问题；仍建议按目标尺寸看一遍"


def _focus(record: dict, flags: set[str]) -> tuple[int | None, str]:
    review, group = evidence(record), burst(record)
    if review.get("detail") is None or (review.get("subject_pixels") or 0) < 48:
        return None, "主体在预览中太小，无法测量清晰度"
    if "group_soft" in flags and group.get("severe"):
        return 0, f"比同组模糊很多（约 {group['detail_ratio']:.0%}），关键细节难以辨认"
    found = flags & {"missed_focus", "motion_blur", "shake", "blur", "group_soft"}
    if found:
        return 1, "疑似" + "、".join(sorted({"missed_focus": "跑焦", "motion_blur": "主体运动模糊", "shake": "机身抖动",
                                            "blur": "整体不清晰", "group_soft": "比同组模糊"}[k] for k in found))
    if flags & {"soft_subject", "soft_target", "directional", "soft_face"}:
        return 2, "关键部位细节偏低，但未见明确失焦"
    ratio = group.get("detail_ratio")
    if group.get("sharpest") or (ratio is not None and ratio >= SHARP_RATIO):
        return 3, "组内最清晰" if group.get("sharpest") else "清晰度达到或高于同组中位"
    if ratio is None and review["detail"] >= SHARP_DETAIL:
        return 3, "关键部位细节清楚"
    return 2, "关键部位清晰度达到基本要求"


def _light(record: dict, flags: set[str], items: dict) -> tuple[int | None, str]:
    exposure = evidence(record).get("exposure") or {}
    if "subject_dark" in flags:
        return 1, "主体逆光偏暗，层次损失明显"
    if "subject_bright" in flags:
        return 1, "主体高光溢出"
    if any(items.get(k, {}).get("level") == "问题" for k in ("overexposed", "underexposed")):
        return 1, "主体处明暗信息截断"
    if "noise" in flags or "subject_dim" in items:
        return 2, "噪点或主体偏暗，后期可改善"
    luma = exposure.get("subject")
    if luma is not None and GOOD_LUMA[0] <= luma <= GOOD_LUMA[1] and not {"overexposed", "underexposed"} & flags:
        return 3, "主体曝光适中，无截断"
    return 2, "主体层次和噪声可接受"


def _content(record: dict, flags: set[str], items: dict) -> tuple[int | None, str]:
    if "cut" in flags:
        return 1, items.get("cut", {}).get("title", "主体被画面裁切")
    if "limb_cut" in flags:
        return 1, "肢体出框或裁在关节"
    if "missing" in flags or "blocked" in flags:
        return None, "可能有人脸漏检或被遮挡，需人工核对"
    if flags & {"member_cut", "cut_slight"} or "framed" in items:
        return 2, "主体可辨，有轻微出框或同类主体出框"
    if "closeup" in items or "framing" in items:
        return 2, "按有意特写或人像景别处理"
    return 3, "主体完整，未见出框"


def _composition(record: dict, flags: set[str]) -> tuple[int | None, str]:
    review = evidence(record)
    if "small" in flags:
        return 1, "主体过小，裁切后像素不足"
    area, box = review.get("area"), review.get("box")
    if not area or not box:
        return None, "未识别到主体，无法估计构图"
    if area < GOOD_SHARE[0]:
        return 2, "主体偏小，需裁切突出（粗估）"
    room = min(box[0], box[1], 1 - box[2], 1 - box[3])
    if area <= GOOD_SHARE[1] and room >= EDGE_ROOM and "member_cut" not in flags:
        return 3, "主体占比适中，四周留有余地（粗估，背景与线条请人工判断）"
    return 2, "视觉中心明确（粗估）"


def _timing(record: dict, flags: set[str]) -> tuple[int | None, str]:
    if flags & {"closed", "half"}:
        return 1, "疑似闭眼或半闭眼"
    subject = record.get("subject_override") or record.get("subject") or {}
    if subject.get("primary") == "人物" and evidence(record).get("faces") and not flags & UNCERTAIN:
        return 2, "眼睛睁开；表情和瞬间请人工评价"
    return None, "瞬间与动作需人工评价"


def judge(record: dict, genre: str = "", peers=None) -> dict:
    """Both tracks for one photo; ``genre`` "" picks from the subject. See module docstring."""
    manual = record.get("judgement") or {}
    genre = genre_for(record, manual.get("genre") or genre)
    weights = GENRES[genre]
    if record.get("error") or not record.get("analysis"):
        return {"genre": genre, "weights": weights, "state": "待复核", "state_reason": "无法读取或尚未分析",
                "state_source": "自动", "fixes": [], "axes": [], "score": None, "estimate": None,
                "missing": [a[0] for a in AXES], "tier": "待复核"}
    items = advise(record, peers)
    by_key = {i["key"]: i for i in items}
    flags = set(flagged(record))
    state, reason = _state(items)
    source = "自动"
    if manual.get("state") in STATES:
        state, reason, source = manual["state"], "人工判定", "人工"
    automatic = {
        "A": _focus(record, flags), "B": _light(record, flags, by_key), "C": _content(record, flags, by_key),
        "D": _composition(record, flags), "E": _timing(record, flags), "F": (None, "表达与叙事由摄影师评价"),
    }
    axes = []
    for (key, name, hint), weight in zip(AXES, weights, strict=True):
        level, why = automatic[key]
        origin = "自动" if level is not None else "待核实"
        if isinstance(manual.get(key), int) and 0 <= manual[key] <= 4:
            level, origin = manual[key], "人工"
        axes.append({"key": key, "name": name, "hint": hint, "weight": weight, "level": level,
                     "source": origin, "auto": automatic[key][0], "reason": why})
    missing = [a["key"] for a in axes if a["level"] is None]
    estimate = sum((2 if a["level"] is None else a["level"]) * a["weight"] for a in axes) / 4
    score = None if missing else estimate
    low = [a["key"] for a in axes if a["level"] is not None and a["level"] < 2]
    if state != "通过":
        tier = state
    elif low:
        tier = "有低分项，需复核"
    elif missing:
        tier = "待补评 " + "、".join(missing)
    else:
        tier = next(name for bound, name in TIERS if score >= bound)
    fixes = [i for i in items if i["level"] == "问题"]
    return {"genre": genre, "weights": weights, "state": state, "state_reason": reason, "state_source": source,
            "fixes": fixes, "axes": axes, "score": score, "estimate": estimate, "missing": missing,
            "low": low, "tier": tier}


def score_label(result: dict) -> str:
    """Compact tile text: "78.8", or "≈62.5" while axes still wait for the photographer."""
    if result["score"] is not None:
        return f"{result['score']:.1f}"
    return f"≈{result['estimate']:.1f}" if result.get("estimate") is not None else "—"

