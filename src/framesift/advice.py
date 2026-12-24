"""Categorised quality findings with editing / reshoot suggestions.

Built at view time from stored measurements (``analysis``), local review evidence
(``subject.review``) and EXIF metadata, so wording can improve without rescanning.
Every item is guidance, not a verdict: causes are inferred from evidence and shooting
settings, and nothing here changes a photo.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from .metadata import lens_reach
from .review import evidence

CATEGORIES = ("完整性", "清晰度", "曝光", "构图", "人像")
# Flag key -> category, for filtering. Flags not listed belong to no category.
CATEGORY_OF = {
    "cut": "完整性", "cut_slight": "完整性", "member_cut": "完整性", "limb_cut": "完整性",
    "blur": "清晰度", "missed_focus": "清晰度", "motion_blur": "清晰度", "shake": "清晰度",
    "directional": "清晰度", "soft_subject": "清晰度", "soft_target": "清晰度", "noise": "清晰度",
    "group_soft": "清晰度",
    "overexposed": "曝光", "underexposed": "曝光", "subject_bright": "曝光", "subject_dark": "曝光",
    "small": "构图",
    "closed": "人像", "half": "人像", "blocked": "人像", "missing": "人像", "uncertain": "人像",
    "soft_face": "人像",
}
# Category -> (icon, palette colour): a distinct mark per kind of problem on tiles, in the
# inspector and in the filter list, so the kind is readable at a glance.
CATEGORY_MARKS = {
    "完整性": ("crop", "red"), "清晰度": ("focus", "purple"), "曝光": ("sun", "orange"),
    "构图": ("grid", "teal"), "人像": ("eye", "pink"),
}
SIDE_NAMES = {"left": "左侧", "top": "顶部", "right": "右侧", "bottom": "底部"}
CROP_TARGET = 1 / 9  # subject share of the frame a crop suggestion aims for
SMALL_AFTER_CROP = 4.0  # megapixels left at the crop target below which a subject is "too small"
SHARPNESS = {"missed_focus", "motion_blur", "shake", "blur", "soft_subject", "soft_target", "directional"}
AT_REACH = 0.97  # focal length share of the lens's longest end that counts as "zoomed all the way"
DARK_OK = 60  # subject luma at which a dark frame counts as a dark background, not a dark subject
FIXABLE, HARD, NOTHING = "后期可补救", "后期难以补救", "无需处理"


def _number(text) -> float | None:
    try:
        value = float(Fraction(str(text).strip()))
    except (ValueError, ZeroDivisionError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def shutter_label(seconds: float) -> str:
    return f"1/{round(1 / seconds)} 秒" if seconds < 1 else f"{seconds:g} 秒"


def megapixels(record: dict) -> float | None:
    text = (record.get("metadata") or {}).get("原始像素", "")
    parts = [p.strip() for p in str(text).replace("x", "×").split("×")]
    if len(parts) == 2 and all(p.isdigit() for p in parts):
        return int(parts[0]) * int(parts[1]) / 1e6
    a = record.get("analysis") or {}
    if a.get("width") and a.get("height"):
        return a["width"] * a["height"] / 1e6
    return None


def crop_plan(record: dict) -> tuple[float, float] | None:
    """(current subject share, megapixels left after cropping to CROP_TARGET), if a crop helps."""
    review = evidence(record)
    area, total = review.get("area"), megapixels(record)
    if not area or not total or area >= CROP_TARGET:
        return None
    if (review.get("completeness") or {}).get("main", {}).get("closeup"):
        return None
    return area, total * area / CROP_TARGET


def size_flags(record: dict) -> list[str]:
    """A subject too small even after cropping (needs EXIF size, so derived at view time)."""
    plan = crop_plan(record)
    return ["small"] if plan and plan[1] < SMALL_AFTER_CROP else []


def burst(record: dict) -> dict:
    """Sequence-group context set by the library (see intent.group_intent); empty outside groups."""
    return record.get("_group") or {}


def dynamic_flags(record: dict) -> list[str]:
    """Flags derived at view time: subject size and findings from comparing the burst."""
    return size_flags(record) + list(burst(record).get("flags", []))


def waived(record: dict) -> set[str]:
    """Per-frame findings the burst shows to be intended (same framing or a bracket throughout)."""
    return set(burst(record).get("waived", []))


def _ev(luma: float) -> float:
    """Stops between an 8-bit sRGB value and middle grey (118)."""

    def linear(value):
        value = max(value, 1) / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return math.log2(linear(118) / linear(luma))


def _item(category, key, title, fix="", suggestion="", level="问题") -> dict:
    return {"category": category, "key": key, "level": level, "title": title, "fix": fix, "suggestion": suggestion}


def advise(record: dict, peers: Callable[[set[str]], list[dict]] | None = None) -> list[dict]:
    """Findings for one photo, grouped by CATEGORIES order.

    ``peers(keys)`` may return same-group photos without any of ``keys``, best first; it
    lets a finding that editing cannot fix point at a usable alternative frame.
    """
    if record.get("error") or not record.get("analysis"):
        return []
    a = record["analysis"]
    review = evidence(record)
    flags = set(review.get("flags", [])) | {k for k in ("blur", "overexposed", "underexposed") if a.get(k)}
    flags |= set(dynamic_flags(record))
    group = burst(record)
    excused = waived(record) & flags
    flags -= excused
    meta = record.get("metadata") or {}
    shutter, focal = _number(meta.get("曝光时间")), _number(meta.get("焦距"))
    iso = _number(meta.get("ISO"))
    primary = (record.get("subject") or {}).get("primary", "")
    items: list[dict] = []

    def instead(keys: set[str], fallback: str) -> str:
        found = peers(keys) if peers else []
        if found:
            return f"同组有 {len(found)} 张没有此问题，可改用 {Path(found[0]['primary']).name}。"
        return fallback

    def portion(key: str) -> str:
        """"9/10" of the burst showing ``key``."""
        return f"{group['counts'].get(key, 0)}/{group['size']}"

    def rare(key: str, noun: str) -> str:
        """Points out a one-off in a burst that otherwise avoided it (a slip, not a choice)."""
        count, size = group.get("counts", {}).get(key, 0), group.get("size", 0)
        return f"同组 {size} 张中只有 {count} 张{noun}，属偶然失误。" if size >= 3 and 0 < count <= size / 3 else ""

    # ----- completeness
    report = review.get("completeness") or {}
    main = report.get("main") or {}
    sides = "、".join(SIDE_NAMES[s] for s in main.get("sides", []))
    if main.get("closeup"):
        items.append(_item("完整性", "closeup", "主体超出画面，按有意特写处理", NOTHING, level="提示"))
    elif "cut" in excused:
        items.append(_item(
            "完整性", "framed", f"主体{sides}贴边，整组 {portion('cut')} 张同样如此，按有意构图处理", NOTHING,
            "如果不是有意为之，说明主体对当前焦段过大，下次可稍微拉远。", level="提示",
        ))
    elif "cut" in flags and main.get("problems"):
        items.append(_item(
            "完整性", "cut", "人物" + "、".join(main["problems"]), HARD,
            instead({"cut"}, "拍摄时稍微拉远或调整机位，保留完整的头部和身体。"),
        ))
    elif "cut" in flags:
        amount = main.get("contact")
        if main.get("framing_unknown"):
            size = "（缺少姿态关键点，无法判断景别，可能是有意的半身构图）"
        elif amount is not None:
            size = f"，约 {amount:.0%} 的轮廓贴边"
        else:
            size = "（背景复杂，无法估计裁掉多少）"
        items.append(_item(
            "完整性", "cut", f"主体{sides}被画面裁切{size}", HARD,
            rare("cut", "出框") + instead({"cut", "cut_slight"}, "拍摄时稍微拉远焦段，或在运动方向多留空间。"),
        ))
    elif "cut_slight" in flags:
        items.append(_item(
            "完整性", "cut_slight", f"主体{sides}轻微出框（如翼尖、尾翼尖）", HARD,
            "轻微出框通常可以接受。" + instead({"cut", "cut_slight"}, ""), level="提示",
        ))
    elif main.get("framing") and main.get("sides") and "limb_cut" not in flags:
        items.append(_item(
            "完整性", "framing", f"人像构图：{main['framing']}，画面边缘裁在关节之间，按有意构图处理",
            NOTHING, level="提示",
        ))
    members = report.get("members") or []
    if "member_cut" in flags and members:
        where = "、".join(dict.fromkeys(SIDE_NAMES[s] for m in members for s in m["sides"]))
        items.append(_item(
            "完整性", "member_cut", f"另有 {len(members)} 个同类主体在{where}被画面裁切",
            "可裁切去除", "如果它不是拍摄重点，可裁掉出框的部分让画面更干净；编队照片可选同组完整的一张。",
        ))
    for limb in report.get("limbs") or []:
        joint = "处裁切" in limb
        items.append(_item(
            "完整性", "limb_cut", limb, HARD,
            "避免正好裁在关节：保留完整肢体，或裁在大腿、小腿、上臂中段。" if joint
            else instead({"limb_cut"}, "拍摄时稍微拉远或降低机位，保留完整肢体。"),
        ))

    # ----- sharpness
    pixels = review.get("subject_pixels")
    if pixels is not None and pixels < 48 and not main.get("closeup"):
        items.append(_item(
            "清晰度", "unmeasured", f"主体在预览中仅约 {pixels} 像素，无法从预览判断是否清晰", "",
            "用“原始像素”复核主体，或改用精细模式扫描。", level="提示",
        ))
    safe = 1 / (focal * (2 if (megapixels(record) or 0) >= 40 else 1)) if focal else None
    # Hint only when more than a stop slower than the conservative estimate (stabilisation ignored).
    stops = math.log2(shutter / safe) if shutter is not None and safe is not None else 0.0
    slow = stops > 1.05
    if "shake" in flags:
        cause = (f"快门 {shutter_label(shutter)} 慢于估算的安全快门 {shutter_label(safe)}（焦距 {focal:g}mm）。"
                 if slow else "")
        items.append(_item(
            "清晰度", "shake", "主体和背景同方向模糊，疑似机身抖动", HARD,
            cause + "提高快门速度、开启防抖或使用支撑。" + instead({"shake", "motion_blur", "blur"}, ""),
        ))
    if "motion_blur" in flags or "directional" in flags:
        advice = "提高快门速度。"
        if primary == "飞机":
            advice = "喷气机建议 1/1000 秒以上（螺旋桨飞机为保留桨叶动感可例外）。"
        elif primary == "人物":
            advice = "人物动作建议 1/500 秒以上。"
        current = f"当前快门 {shutter_label(shutter)}。" if shutter else ""
        items.append(_item(
            "清晰度", "motion_blur", "主体方向性模糊，疑似主体运动模糊", HARD,
            current + advice + instead({"motion_blur", "directional", "shake", "blur"}, ""),
        ))
    if "group_soft" in flags:
        best = group.get("best")
        items.append(_item(
            "清晰度", "group_soft",
            f"比同组明显模糊：主体细节约为同组的 {group.get('detail_ratio', 0):.0%}"
            + ("，基本无法挽救" if group.get("severe") else ""), HARD,
            "同组其他张在相同光线和距离下是清晰的，疑似跑焦或抖动。"
            + (f"改用同组最清晰的 {best}。" if best else instead({"group_soft", *SHARPNESS}, "")),
        ))
    if af_hint := group.get("af_soft"):
        # Display-only evidence: this is deliberately absent from dynamic_flags(), so it
        # does not change technical scores, dual-track judging, recommendations or filters.
        suggestion = (
            "只比较同组中主体类别、焦距、主体大小、ISO 和取样像素尺度相近，且相机对焦点落在主体上的照片。"
            "对焦点处较软可能是跑焦、抖动或主体运动；请在对比视图打开“相机对焦点”，"
            "选择“1:1 放大到对焦点”核实。"
        )
        if af_hint.get("directional"):
            suggestion += "本张同时有方向性模糊迹象，抖动或主体运动更值得怀疑。"
        if af_hint.get("best"):
            suggestion += f"可优先复核同组像素尺度下的 {af_hint['best']}。"
        suggestion += "若整组都软或都未合焦，这项比较发现不了。"
        items.append(_item(
            "清晰度", "af_soft",
            f"对焦点处比同组其他照片软：约为同组中位数的 {af_hint.get('percent', 0):.0f}%，"
            f"低 {af_hint.get('low_stops', 0):.2f} 档",
            "", suggestion, level="提示",
        ))
    if "missed_focus" in flags:
        items.append(_item(
            "清晰度", "missed_focus", "背景比主体清晰，疑似跑焦", HARD,
            "检查对焦点是否落在主体上；追拍移动主体建议用连续对焦加跟踪。"
            + instead({"missed_focus", "soft_subject", "soft_target", "blur"}, ""),
        ))
    elif flags & {"soft_subject", "soft_target"} and not flags & {"shake", "motion_blur", "directional"}:
        items.append(_item(
            "清晰度", "soft_subject", "主体细节偏低（原因不明确）", HARD,
            "用“原始像素”复核；可能是轻微跑焦、热扰动或镜头分辨力限制。"
            + instead({"soft_subject", "soft_target", "blur"}, ""),
        ))
    if "blur" in flags:
        items.append(_item("清晰度", "blur", "整幅画面边缘偏宽，疑似不清晰", HARD,
                           instead({"blur"}, "用“原始像素”复核。")))
    if slow and not flags & {"shake", "motion_blur", "directional"}:
        items.append(_item(
            "清晰度", "slow_shutter",
            f"快门 {shutter_label(shutter)} 比估算的安全快门 {shutter_label(safe)} 慢约 {stops:.1f} 档"
            f"（焦距 {focal:g}mm）",
            "", "有抖动风险，建议用“原始像素”复核；估算按高像素机身取焦距倒数的一半，未计入防抖。",
            level="提示",
        ))
    if "noise" in flags:
        high = iso is not None and iso >= 3200
        items.append(_item(
            "清晰度", "noise", f"噪点偏高{f'（ISO {iso:g}）' if iso else ''}", FIXABLE,
            "AI 降噪（如 Lightroom/ACR 的“降噪”）通常能明显改善。"
            + ("下次可在快门允许时降低 ISO。" if high else ""),
        ))

    # ----- exposure
    exposure = review.get("exposure") or {}
    has_raw = bool(record.get("raw"))
    if "subject_bright" in flags:
        items.append(_item(
            "曝光", "subject_bright", f"主体约 {exposure.get('high', 0):.0%} 的像素高光溢出",
            "RAW 可能恢复部分" if has_raw else HARD, "拍摄时降低曝光，或用点测光对准主体。",
        ))
    if "subject_dark" in flags:
        stops = _ev(exposure.get("subject", 40))
        tip = f"拍摄时曝光补偿约 +{min(3.0, stops - 1):.1f} EV，或对主体点测光（天空可能因此过曝）。"
        if group.get("dark"):
            items.append(_item(
                "曝光", "subject_dark", f"整组逆光（{portion('subject_dark')} 张）：主体约比中灰暗 {stops:.1f} 档",
                "RAW 提亮阴影可部分补救" if has_raw else "暗部细节有限，补救有限",
                "属拍摄环境，不是这一张的失误：选片时按清晰度和姿态挑，后期整组统一提亮。下次" + tip,
                level="提示",
            ))
        else:
            items.append(_item(
                "曝光", "subject_dark", f"逆光剪影：主体约比中灰暗 {stops:.1f} 档",
                "RAW 提亮阴影可部分补救" if has_raw else "暗部细节有限，补救有限", tip,
            ))
    elif exposure.get("subject") is not None and exposure["subject"] < 60 and not main.get("closeup") and (
        exposure.get("background") is not None and exposure["background"] - exposure["subject"] >= 50
    ):
        items.append(_item(
            "曝光", "subject_dim", f"主体偏暗，约比中灰暗 {_ev(exposure['subject']):.1f} 档", FIXABLE,
            "后期提亮阴影或主体局部提亮即可；RAW 余量更大。", level="提示",
        ))
    if excused & {"overexposed", "underexposed", "subject_dark", "subject_bright"}:
        bias = group.get("bracket")
        items.append(_item(
            "曝光", "bracket", f"包围曝光中的一张（{bias:+g} EV），偏亮或偏暗属有意", NOTHING,
            "可与同组其他曝光合成 HDR，或只保留曝光最合适的一张。", level="提示",
        ))
    if "overexposed" in flags:
        subject_ok = exposure.get("high") is not None and exposure["high"] < 0.01
        items.append(_item(
            "曝光", "overexposed", "高光截断" + ("仅在背景（如天空），主体正常" if subject_ok else ""),
            NOTHING if subject_ok else ("RAW 可能恢复部分" if has_raw else HARD),
            "" if subject_ok else "下次降低曝光或使用高光优先测光。",
            level="提示" if subject_ok else "问题",
        ))
    if "underexposed" in flags:
        subject_ok = exposure.get("subject") is not None and exposure["subject"] >= DARK_OK
        items.append(_item(
            "曝光", "underexposed", "暗部截断" + ("主要在背景（如夜空），主体正常" if subject_ok else ""),
            NOTHING if subject_ok else FIXABLE,
            "" if subject_ok else "后期提亮阴影；噪点会随之增加。",
            level="提示" if subject_ok else "问题",
        ))

    # ----- composition
    plan = crop_plan(record)
    if plan:
        share, left = plan
        if left >= SMALL_AFTER_CROP:
            items.append(_item(
                "构图", "crop", f"主体约占画面 {share:.1%}，可裁切放大", FIXABLE,
                f"裁到主体约占 1/9 画面时仍有约 {left:.0f} MP"
                + ("，适合屏幕和中等尺寸输出。" if left >= 8 else "，适合屏幕查看。"),
                level="提示",
            ))
        else:
            reach = lens_reach(meta)
            if reach and focal and focal >= reach * AT_REACH:
                tip = f"焦段已用到镜头最长端 {reach:g}mm，只能换更近的机位、更长的镜头或增距镜，或后期 AI 放大。"
            elif reach and focal and focal < reach:
                tip = f"镜头还能拉到 {reach:g}mm（当前 {focal:g}mm），拉满后主体面积约大 {(reach / focal) ** 2:.1f} 倍。"
            else:
                tip = "使用更长焦段或靠近拍摄。"
            whole = f"（整组 {group['counts']['small']}/{group['size']} 张都如此）" if group.get("small") else ""
            items.append(_item(
                "构图", "small", f"主体过小{whole}：约占画面 {share:.2%}，裁到 1/9 只剩约 {left:.1f} MP", HARD,
                tip + instead({"small"}, ""),
            ))

    # ----- people
    people = {
        "closed": ("疑似闭眼", "同组连拍多选一张；拍人像时多按几张。"),
        "half": ("疑似半闭眼", "同组连拍多选一张。"),
        "blocked": ("眼部被遮挡或角度过侧", "确认是否为有意的侧脸构图。"),
        "missing": ("可能有人脸未检出", "放大复核所有人物的表情和眼睛。"),
        "uncertain": ("眼部状态无法确认", "放大复核眼睛。"),
        "soft_face": ("面部细节偏低", "检查对焦是否落在眼睛上。"),
    }
    for key, (title, tip) in people.items():
        if key in flags:
            fix = HARD if key in ("closed", "half", "soft_face") else ""
            items.append(_item("人像", key, title, fix, instead({key}, tip) if fix else tip))

    order = {c: i for i, c in enumerate(CATEGORIES)}
    return sorted(items, key=lambda item: order[item["category"]])

