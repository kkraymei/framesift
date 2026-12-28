"""Two scores after PHOTO_JUDGING_STANDARD.md (trial standard 2.0).

``usability``, always shown: can this photo be used, and with how much work. It starts at
100 and loses points only for what the advice (advice.py) found, so the number and the
suggestions always tell the same story. Within one kind of problem the worst finding counts
and the rest add little; a missed focus is not punished once per symptom.

``technical``, shown on request: how good the photo is technically, on four axes that photo
competitions judge and research has shown to be measurable. Every axis is the weighted mean
of indicators, each with its measured value. Axes keep the letters of the first standard:
A focus, B light and colour, C completeness, D composition and emphasis are measured; E
timing and F expression only a person can judge. They never enter the technical score; once
both are entered, ``overall`` combines all six.

The curves and weights are this project's own calibration, not a competition's points.
The photographer's entries (``record["judgement"]``, saved per photo) always win.
"""

from __future__ import annotations

import re

import numpy as np

from .advice import HARD, NOTHING, advise, burst
from .fusion import PRINCIPAL
from .library import flagged
from .review import evidence

STANDARD = "FrameSift 照片评价标准 · 试行稿 2.0"
AXES = (
    ("A", "焦点与动态", "关键部位清晰度、同组相对清晰度、跑焦与抖动"),
    ("B", "光色与成像", "噪点、反差、曝光、色彩"),
    ("C", "主体与内容完整性", "必需信息、遮挡、截断"),
    ("D", "构图与主体突出", "主体与背景的分离、背景简洁、占比与留白"),
    ("E", "时机与表现力", "表情、动作、互动，由你评"),
    ("F", "表达与辨识度", "主题、叙事、独特视角，由你评"),
)
MEASURED = ("A", "B", "C", "D")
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
# Bands follow the wording of PSA's interclub guide (8–9 outstanding, 7 very good, 6 competent,
# 4–5 several problems or one serious flaw). A resemblance in wording, not a PSA score.
TIERS = ((80, "突出"), (70, "优良"), (60, "合格"), (40, "有明显缺陷"), (0, "严重不足"))
SERIOUS, SERIOUS_CAP = 40, 59  # an axis below the first keeps the technical score at the second
UNCERTAIN = {"unmeasured", "missing", "uncertain", "blocked"}

# ----- usability -------------------------------------------------------------------------------
USABLE = ((85, "可直接使用"), (65, "基本可用"), (40, "谨慎使用"), (0, "不建议使用"))
# Share of the usefulness a finding costs. Second value: when a RAW file or an edit can recover part.
LOSS = {
    "cut": (0.45, 0.45), "cut_slight": (0.08, 0.08), "member_cut": (0.10, 0.10), "limb_cut": (0.20, 0.20),
    "missed_focus": (0.50, 0.50), "motion_blur": (0.50, 0.50), "shake": (0.50, 0.50), "blur": (0.50, 0.50),
    "group_soft": (0.45, 0.45), "soft_subject": (0.30, 0.30), "af_soft": (0.08, 0.08), "noise": (0.12, 0.12),
    "subject_bright": (0.35, 0.22), "subject_dark": (0.35, 0.22), "subject_dim": (0.08, 0.05),
    "overexposed": (0.30, 0.18), "underexposed": (0.18, 0.12), "small": (0.40, 0.40), "crop": (0.04, 0.04),
    "closed": (0.55, 0.55), "half": (0.30, 0.30), "soft_face": (0.25, 0.25),
    "unmeasured": (0.10, 0.10), "missing": (0.10, 0.10), "uncertain": (0.05, 0.05), "blocked": (0.10, 0.10),
}
_CLIPPED = {"overexposed": "highlight_ratio", "underexposed": "shadow_ratio"}
SEVERE_LOSS = 0.75  # group_soft beyond repair
NOTE_SHARE = 0.25  # what a remark ("提示") costs of a problem of the same kind


def genre_for(record: dict, choice: str = "") -> str:
    """The chosen genre, or one from the subject class when ``choice`` is empty (自动)."""
    if choice in GENRES:
        return choice
    subject = record.get("subject_override") or record.get("subject") or {}
    return AUTO_GENRE.get(subject.get("primary", ""), "通用摄影")


def _chosen_subject(record: dict) -> bool:
    """Whether the main subject is of a kind people frame a photo around. Any other object (a
    lamp, the sun read as a ball) may be small without the photo being about it."""
    subject = record.get("subject_override") or record.get("subject") or {}
    return subject.get("primary") in PRINCIPAL


def _names(items: list[dict]) -> str:
    return "、".join(dict.fromkeys(re.split("[：，（]", i["title"])[0] for i in items))


def _state(items: list[dict]) -> tuple[str, str]:
    problems = [i for i in items if i["level"] == "问题"]
    hard = [i for i in problems if i["fix"] == HARD]
    unsure = [i for i in items if i["key"] in UNCERTAIN or (i["level"] == "问题" and not i["fix"])]
    fixable = [i for i in problems if i["fix"] not in (HARD, NOTHING, "") and i not in unsure]
    if hard:
        return "待复核", f"有后期难以补救的问题（{_names(hard)}），确认是否影响本次用途；确认影响请改为“不符用途”"
    if unsure:
        return "待复核", "检测不确定（" + "、".join(dict.fromkeys(i["title"] for i in unsure)) + "），先人工查证"
    if fixable:
        return "修后复核", "有可行的修正方案，试修后按同一输出要求重评"
    return "通过", "未发现影响交付的问题；仍建议按目标尺寸看一遍"


def _usability(record: dict, items: list[dict]) -> tuple[int, list[tuple[str, int]]]:
    """The score and what each kind of finding cost, largest first."""
    severe = burst(record).get("severe")
    kinds: dict[str, list[float]] = {}
    for item in items:
        if item["fix"] == NOTHING:
            continue
        full, eased = LOSS.get(item["key"], (0.0, 0.0))
        loss = full if item["fix"] in (HARD, "") else eased
        if item["key"] == "group_soft" and severe:
            loss = SEVERE_LOSS
        elif item["key"] == "small" and not _chosen_subject(record):
            loss *= NOTE_SHARE
        elif item["key"] in _CLIPPED:
            # A few lost highlights can be lived with; a frame that is mostly white or black cannot.
            share = (record.get("analysis") or {}).get(_CLIPPED[item["key"]], 0)
            loss = max(loss, float(np.interp(share, (0.2, 0.7), (loss, 0.85))))
        elif item["level"] != "问题" and item["key"] not in UNCERTAIN and full > 0.1:
            loss *= NOTE_SHARE  # the burst shows it to be the setting, not this photo's mistake
        if loss:
            kinds.setdefault(item["category"], []).append(loss)
    score, costs = 100.0, []
    for category, losses in kinds.items():
        losses.sort(reverse=True)
        loss = min(0.9, losses[0] + 0.2 * sum(losses[1:]))
        costs.append((category, loss))
        score *= 1 - loss
    # Between photos without findings, crisper detail on the subject is still worth a little.
    detail = evidence(record).get("detail")
    if detail is not None and "清晰度" not in kinds:
        score *= 1 - 0.1 * float(np.interp(detail, (30, 50), (1, 0)))
    return round(score), [(c, round(100 * v)) for c, v in sorted(costs, key=lambda c: -c[1])]


def band(score: float, bands) -> str:
    return next(name for bound, name in bands if score >= bound)


# ----- technical -------------------------------------------------------------------------------
def _part(name: str, value: float, weight: float, text: str) -> dict:
    return {"name": name, "value": float(np.clip(value, 0, 100)), "weight": weight, "text": text}


def _curve(value: float, *points: tuple[float, float]) -> float:
    return float(np.interp(value, [p[0] for p in points], [p[1] for p in points]))


_WHOLE = ((20, 10), (32, 35), (60, 58), (85, 76), (100, 88), (110, 93))  # 32 is the scan's blur limit


def _focus(record: dict, flags: set[str]) -> tuple[list[dict], float, str]:
    review, group = evidence(record), burst(record)
    detail = review.get("detail")
    if review.get("box") is None:
        # A landscape or a scene: there is no key area, so the whole picture is what must be sharp.
        whole = record.get("analysis") or {}
        if not whole.get("sharpness") or whole.get("focus_measurable") is False:
            return [], 100, "没有主体，整图也缺少可测量的细节"
        parts = [_part("整图清晰度", _curve(whole["sharpness"], *_WHOLE), 1, f"清晰度 {whole['sharpness']:.0f}")]
        return parts, 35 if "blur" in flags else 100, "疑似整体不清晰" if "blur" in flags else "未识别到主体，按整图清晰度评价"
    if detail is None or (review.get("subject_pixels") or 0) < 48:
        return [], 100, "主体在预览中太小，无法测量清晰度"
    parts = [_part("关键部位清晰度", _curve(detail, (15, 10), (26, 40), (35, 58), (43, 72), (50, 84), (60, 95)), 70,
                   f"细节 {detail:.0f}")]
    ratio = group.get("detail_ratio")
    if ratio is not None:
        parts.append(_part("同组相对清晰度", _curve(ratio, (0.5, 10), (0.7, 40), (1.0, 75), (1.15, 92)), 30,
                           f"同组中位数的 {ratio:.0%}"))
    if "group_soft" in flags and group.get("severe"):
        return parts, 15, "比同组模糊很多，关键细节难以辨认"
    blurred = {"missed_focus": "跑焦", "motion_blur": "主体运动模糊", "shake": "机身抖动", "blur": "整体不清晰",
               "group_soft": "比同组模糊"}
    if found := flags & set(blurred):
        return parts, 35, "疑似" + "、".join(sorted(blurred[k] for k in found))
    if flags & {"soft_subject", "soft_target", "directional", "soft_face"}:
        return parts, 55, "关键部位细节偏低，但未见明确失焦"
    return parts, 100, ""


# Indicator weights within B are the rank correlations with overall quality that SPAQ (CVPR 2020,
# table 2) reports for noise, contrast, brightness and colourfulness.
_IMAGING = {"noise": 0.893, "contrast": 0.874, "exposure": 0.784, "colour": 0.844}


def _imaging(record: dict, flags: set[str], keys: set[str]) -> tuple[list[dict], float, str]:
    review, analysis = evidence(record), record.get("analysis") or {}
    exposure, look = review.get("exposure") or {}, record.get("appearance") or {}
    parts = []
    if review.get("noise") is not None:
        noise = review["noise"]
        parts.append(_part("噪点", _curve(noise, (0.7, 94), (1.3, 86), (3, 70), (6, 52), (12, 30), (20, 10)),
                           _IMAGING["noise"], f"噪声 {noise:.1f}"))
    counts = np.asarray(analysis.get("luma_histogram") or [], dtype=float)
    if counts.size == 256 and counts.sum() > 0:
        share = np.cumsum(counts) / counts.sum()
        spread = int(np.searchsorted(share, 0.95) - np.searchsorted(share, 0.05))
        parts.append(_part("反差", _curve(spread, (30, 25), (80, 50), (130, 70), (180, 86), (215, 90), (245, 72)),
                           _IMAGING["contrast"], f"影调跨度 {spread} 级"))
    luma = exposure.get("subject", analysis.get("mean_luma"))
    if luma is not None:
        tone = _curve(luma, (15, 10), (40, 38), (70, 62), (100, 86), (170, 88), (200, 72), (230, 45), (250, 20))
        lost = exposure.get("high", analysis.get("highlight_ratio", 0)) + exposure.get("low", analysis.get("shadow_ratio", 0))
        clipped = _curve(lost, (0, 100), (0.01, 94), (0.05, 72), (0.15, 40), (0.4, 10))
        parts.append(_part("主体曝光", min(tone, clipped), _IMAGING["exposure"], f"亮度 {luma:.0f} · 截断 {lost:.1%}"))
    colourful = look.get("colourful")
    if colourful is not None and colourful >= 4:  # below it is monochrome, where colour is no fault
        parts.append(_part("色彩", _curve(colourful, (4, 60), (15, 66), (33, 82), (50, 88), (75, 84), (100, 68), (140, 45)),
                           _IMAGING["colour"], f"色彩丰富度 {colourful:.0f}"))
    if "subject_dark" in flags and "subject_dark" in keys:
        return parts, 45, "主体逆光偏暗，层次损失明显"
    if "subject_bright" in flags:
        return parts, 45, "主体高光溢出"
    return parts, 100, ""


def _content(record: dict, flags: set[str], items: dict) -> tuple[list[dict], float, str]:
    if evidence(record).get("box") is None:
        return [], 100, "未识别到主体，无法判断完整性"
    value, why = 90, "主体完整，未见出框"
    if "cut" in flags:
        value, why = 30, items.get("cut", {}).get("title", "主体被画面裁切")
    elif "limb_cut" in flags:
        value, why = 50, "肢体出框或裁在关节"
    elif flags & {"missing", "blocked"}:
        return [], 100, "可能有人脸漏检或被遮挡，需人工核对"
    elif "member_cut" in flags:
        value, why = 68, "主体完整，另有同类主体出框"
    elif "cut_slight" in flags:
        value, why = 72, "主体轻微出框"
    elif "framed" in items or "closeup" in items or "framing" in items:
        value, why = 82, "按有意特写或人像景别处理"
    if flags & {"closed", "half"}:
        value, why = min(value, 45), "疑似闭眼或半闭眼"
    return [_part("内容完整", value, 1, why)], 100, ""


def _emphasis(record: dict, flags: set[str]) -> tuple[list[dict], float, str]:
    review, look = evidence(record), record.get("appearance") or {}
    area, box = review.get("area"), review.get("box")
    if not area or not box:
        return [], 100, "未识别到主体，无法估计构图"
    closeup = ((review.get("completeness") or {}).get("main") or {}).get("closeup")
    parts = []
    if review.get("detail") is not None and review.get("background_detail") is not None:
        gap = review["detail"] - review["background_detail"]
        # The most discriminative single feature in Luo and Tang (2008), hence the largest weight.
        parts.append(_part("主体与背景清晰度差", _curve(gap, (-25, 40), (-10, 54), (0, 66), (12, 80), (28, 92)), 30,
                           f"相差 {gap:+.0f}"))
    if look.get("background") is not None:
        colours = look["background"]
        parts.append(_part("背景简洁", _curve(colours, (0.5, 95), (1.5, 88), (3, 77), (5, 64), (9, 44)), 20,
                           f"背景用色 {colours:.1f}%"))
    if look.get("light") is not None:
        light = abs(look["light"])
        parts.append(_part("主体与背景明暗差", _curve(light, (0, 56), (0.2, 68), (0.5, 80), (1.0, 90)), 15,
                           f"相差 {light:.1f} 档"))
    if not closeup:
        parts.append(_part("主体占比", _curve(area, (0.003, 20), (0.02, 45), (0.06, 66), (0.15, 84), (0.5, 86), (0.8, 70)), 15,
                           f"占画面 {area:.0%}"))
        room = max(0.0, min(box[0], box[1], 1 - box[2], 1 - box[3]))
        parts.append(_part("四周余地", _curve(room, (0, 62), (0.02, 74), (0.05, 86)), 12, f"最窄处 {room:.0%}"))
        found = {t["key"] for t in (record.get("composition") or {}).get("types", [])}
        if (record.get("composition") or {}).get("version"):
            # Research finds only a weak link between the rule of thirds and liking a photo
            # (Amirshahi et al. 2014), so placement can add a little and never costs much.
            known = found - {"space", "fill"}
            parts.append(_part("构图形式", 86 if known else 68, 8, "有可辨认的构图形式" if known else "未见典型构图形式"))
    if "small" in flags and _chosen_subject(record):
        return parts, 35, "主体过小，裁切后像素不足"
    return parts, 100, ""


def _axis(parts: list[dict], cap: float) -> float | None:
    if not parts:
        return None
    return min(cap, sum(p["value"] * p["weight"] for p in parts) / sum(p["weight"] for p in parts))


def judge(record: dict, genre: str = "", peers=None) -> dict:
    """Both scores for one photo; ``genre`` "" picks from the subject. See module docstring."""
    manual = record.get("judgement") or {}
    genre = genre_for(record, manual.get("genre") or genre)
    weights = dict(zip((a[0] for a in AXES), GENRES[genre], strict=True))
    result = {
        "genre": genre, "weights": GENRES[genre], "state": "待复核", "state_reason": "无法读取或尚未分析",
        "state_source": "自动", "usability": None, "usable": "待复核", "sure": False, "costs": [], "axes": [],
        "technical": None, "tier": "待复核", "missing": list(MEASURED), "overall": None, "limited": "",
    }
    waiting = bool(record.get("deferred")) and not record.get("subject")
    if record.get("error") or not record.get("analysis") or waiting:
        if waiting:
            result.update(state_reason="后台分析中，评分稍后显示", waiting=True)
        if manual.get("state") in STATES:
            result.update(state=manual["state"], state_reason="人工判定", state_source="人工")
        return result
    dismissed = set(record.get("dismissed") or [])
    items = [i for i in advise(record, peers) if i["key"] not in dismissed]
    by_key = {i["key"]: i for i in items}
    flags = set(flagged(record))

    state, reason = _state(items)
    source = "自动"
    usability, costs = _usability(record, items)
    usable = band(usability, USABLE)
    if manual.get("state") in STATES:
        state, reason, source = manual["state"], "人工判定", "人工"
        usable = {"通过": "可直接使用", "修后复核": "修后可用", "不符用途": "不符用途"}.get(state, usable)
    elif usable == "基本可用" and any(i["level"] == "问题" and i["fix"] not in (HARD, NOTHING, "") for i in items):
        usable = "修后可用"
    # Neither the subject nor the whole picture gave a sharpness: clean findings prove little.
    unknown = evidence(record).get("detail") is None and record["analysis"].get("focus_measurable") is False
    sure = source == "人工" or not (unknown or any(i["key"] in UNCERTAIN for i in items))

    automatic = {
        "A": _focus(record, flags), "B": _imaging(record, flags, set(by_key)),
        "C": _content(record, flags, by_key), "D": _emphasis(record, flags),
    }
    axes = []
    for key, name, hint in AXES:
        parts, cap, note = automatic.get(key, ([], 100, "由你评价，程序不判断"))
        measured = _axis(parts, cap)
        value, origin = measured, "自动" if measured is not None else "待核实"
        if isinstance(manual.get(key), int) and 0 <= manual[key] <= 4:
            value, origin = manual[key] * 25.0, "人工"
        axes.append({"key": key, "name": name, "hint": hint, "weight": weights[key], "value": value, "source": origin,
                     "auto": measured, "parts": parts, "note": note})
    counted = [a for a in axes if a["key"] in MEASURED and a["value"] is not None]
    technical, limited = None, ""
    # Without focus or without light there is no technical judgement worth a number.
    if len(counted) >= 2 and any(a["key"] in "AB" for a in counted):
        technical = sum(a["value"] * a["weight"] for a in counted) / sum(a["weight"] for a in counted)
        serious = [a for a in counted if a["value"] < SERIOUS]
        if serious and technical > SERIOUS_CAP:
            technical, limited = SERIOUS_CAP, "、".join(a["name"] for a in serious)
        technical = round(technical)
    overall = None
    if technical is not None and all(a["value"] is not None for a in axes[len(MEASURED):]):
        used = [a for a in axes if a["value"] is not None]
        overall = round(sum(a["value"] * a["weight"] for a in used) / sum(a["weight"] for a in used), 1)
    result.update(
        state=state, state_reason=reason, state_source=source, usability=usability, usable=usable, sure=sure,
        costs=costs, axes=axes, technical=technical, limited=limited, overall=overall,
        tier="待复核" if technical is None else band(technical, TIERS),
        missing=[a["key"] for a in axes if a["key"] in MEASURED and a["value"] is None],
    )
    return result


def usability_label(result: dict) -> str:
    """"92", or "≈78" while something about the photo still has to be checked by eye."""
    if result["usability"] is None:
        return "—"
    return ("" if result["sure"] else "≈") + str(result["usability"])


def technical_label(result: dict) -> str:
    """"78", or "≈78" when not all four axes could be measured."""
    if result["technical"] is None:
        return "—"
    return ("≈" if result["missing"] else "") + str(result["technical"])


def usability_order(result: dict) -> tuple:
    """Sort key: most usable first; photos ruled out by hand or without a score come last."""
    score = result["usability"]
    return (result["state"] == "不符用途", score is None, -(score or 0), -(result["technical"] or 0))


def usability_role(result: dict) -> str | None:
    """Palette colour of the score; None (neutral) while there is none."""
    if result["state"] == "不符用途":
        return "red"
    if result["usability"] is None:
        return None
    if result["state"] == "通过" and result["state_source"] == "人工":
        return "green"
    return {"可直接使用": "green", "不建议使用": "red"}.get(band(result["usability"], USABLE), "orange")


__all__ = ["AXES", "GENRES", "LEVELS", "MEASURED", "STANDARD", "STATES", "judge", "technical_label",
           "usability_label", "usability_order", "usability_role"]
