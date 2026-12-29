"""Judgement after PHOTO_EVALUATION_BENCHMARK.md and PHOTO_TECHNICAL_BENCHMARK.md (1.1.0).

Twelve axes: E1–E5 for what a photo says, T1–T7 for what its delivery loses. A grade (0–4) is
the photographer's, made for one task. The program never grades: its measurements are proxies,
so it only leaves a cue on an axis ("look here" or "nothing seen") and says what it can't know.
Unknown stays unknown; it is never filled in with a middle value.

Grades are ordinal, so there is no total, no weight and no pass line. Two frames of one group
are compared axis by axis on the task's important axes: one is suggested over the other only if
it is nowhere worse and somewhere better. Everything else stays side by side. One visible defect
is one observation: it is noted on a single axis and only referred to from others.

Three kinds of numbers are shown, none of which needs steps to be equally far apart:

* ``attained``: how many of the task's important axes the photographer graded 3 or 4. A count.
* ``standing``: pairs won, lost and tied against the comparable photos of the group.
* ``measurements``: the proxies behind the cues, with their unit, next to the group's median.

They are never added up, weighted, turned into a percentage or used to grade an axis, and a
count says nothing between photos judged for different tasks.

What the photographer enters is kept per task in ``record["judgement"]["tasks"]``. Levels A–F
from the earlier trial standards stay beside it untouched; the two scales are not convertible.
"""

from __future__ import annotations

import re
from pathlib import Path
from statistics import median
from typing import NamedTuple

from .advice import HARD, NOTHING, advise, burst, megapixels
from .composition import summary as composition_summary
from .fusion import PRINCIPAL
from .library import UNCONFIRMED, effective_subject, flagged
from .review import evidence

SCALE = "1.1.0"  # version of the benchmarks a grade was made with, stored next to it
STANDARD = f"FrameSift 照片评价与技术基准 {SCALE}"
# key, name, what it asks, what the grades mean
AXES = (
    ("E1", "意图与内容", "约定的内容或感受能不能读到",
     "0 必需的对象或事件不可辨；1 要靠猜；2 可辨，但与别的解读竞争；3 能读到；4 某个细节增加了第二层意思"),
    ("E2", "取景与关系", "边界、重叠、留白和视线路径",
     "0 切掉了必需的关系；1 关键轮廓混淆；2 可认，但边缘或重叠有干扰；3 布局适合意图；4 能指出布局怎样组织读序"),
    ("E3", "光色与材质", "明暗、色彩或无彩怎样支持表达",
     "0 调性掩盖必需线索；1 只有局部可见；2 可读但支持不稳定；3 层次和材质实现意图；4 增加了情绪或关系"),
    ("E4", "时机与神态", "动作、表情、姿态或事件关系",
     "0 错过必需的瞬间；1 很难判定动作关系；2 可认，但关键手势部分被挡；3 捕捉到所需瞬间；4 一处呼应让多个要素相连"),
    ("E5", "组照贡献", "拿掉这张，整组少了什么",
     "0 与叙事目标抵触；1 价值只靠猜测；2 补充背景，可替代；3 承担说得清的角色；4 改变相邻照片的读法"),
    ("T1", "目标细节", "约定要看清的字、眼睛或结构",
     "0 不可辨；1 只剩大轮廓；2 可认，细处不稳；3 按交付尺寸可辨；4 更紧的裁切或第二种尺寸也查过"),
    ("T2", "运动表现", "冻结或拖影是否达到目的",
     "0 动作不可读；1 残影使姿态难辨；2 大体方向清楚；3 冻结或有意拖影达到目标；4 主体特征与速度感同时清楚"),
    ("T3", "明暗层次", "重要区域的层次和剪切",
     "0 关键层次缺失；1 大片关键部分混同；2 局部层次损失；3 关键区可分；4 极端明暗下仍保住约定细节"),
    ("T4", "噪声与纹理", "噪声、真实纹理与降噪涂抹",
     "0 必需纹理被毁；1 只剩粗结构；2 部分细节被遮住；3 目标尺寸下适配；4 低照或裁切后仍能分清真实细纹"),
    ("T5", "颜色还原", "白平衡和颜色对任务是否可靠",
     "0 必需的颜色区分失效；1 偏差妨碍识别；2 局部偏移可见；3 按参考或意图稳定；4 困难色或第二种媒介也验证过"),
    ("T6", "渲染伪影", "压缩、缩放和锐化留下的痕迹",
     "0 伪影抹掉信息；1 大面积干扰；2 局部妨碍关键区；3 交付条件下不干扰；4 另一种约定用途也查过"),
    ("T7", "几何与余量", "直线、边缘色散和裁切余量",
     "0 不满足指定几何或尺寸；1 严重误差；2 部分不满足；3 满足约定输出；4 更严的复用也实证满足"),
)
KEYS = tuple(axis[0] for axis in AXES)
GRADES = ("0 未达成", "1 明显受阻", "2 部分达成", "3 达成", "4 增益")
UNKNOWN, NOT_APPLICABLE = "unknown", "na"  # stored in place of a grade
STATES = ("通过", "待复核", "修后复核", "不符用途")
MET = 3  # the grade called 达成
NO_WARNING = "未见警告"  # the program's best state: finding nothing is not the same as "通过"
PICK, BESIDE, SPARE, CHECK = "首选", "并列保留", "补充帧", "待复核"


class Task(NamedTuple):
    """A purpose declares what matters before frames are compared."""

    important: tuple[str, ...]  # axes that decide between comparable frames
    look: str  # what to look at first
    beware: str  # what is no defect here
    skip: tuple[str, ...] = ()  # axes the task does not ask about
    mode: str = "single"  # single | series | fusion
    eyes: bool = False  # everyone has to be visible with open eyes


# Which axes matter is a FrameSift proposal, not a competition rule or a calibrated priority.
TASKS = {
    "通用摄影": Task(("E1", "E2", "E4", "T1"), "先写清给谁看、要看到什么，再比较", "居中、留白、朴素都不扣分"),
    "漫展人像": Task(("E1", "E2", "E4", "T1"), "神态、姿态、手与道具、角色关系", "闭眼、遮脸、背影、低调可以是有意的"),
    "正式合照": Task(("E1", "E2", "E4", "T1"), "人数、每个人的眼睛和遮挡", "程序漏检的人脸要人工补查", eyes=True),
    "航空摄影": Task(("E2", "E4", "T1", "T2"), "姿态、轮廓、标志、与背景的关系", "桨叶拖影、背景拉丝、主体偏侧不是失败"),
    "鸟类及动物": Task(("E1", "E4", "T1", "T2"), "可辨特征、行为、与环境的关系", "主体小、背景运动不是失败"),
    "纪实与活动": Task(("E1", "E2", "E4"), "谁与什么发生了关系，前后景交代了什么", "画面真实性不能由像素判断"),
    "体育与舞台": Task(("E2", "E4", "T2"), "动作阶段、方向、身体与器械的关系", "追焦的背景拖影可以成立"),
    "风景与低照度": Task(("E2", "E3", "T3"), "层次、光、尺度和时间", "中央地平线、雾、长曝和星轨可以是组织方法"),
    "建筑与室内": Task(("E2", "T1", "T7"), "结构、立面、物与空间", "透视收敛、正面居中、重复不是过错", ("E4",)),
    "微距与科学": Task(("E1", "T1", "T3"), "目标结构与焦平面；测量另需尺度", "浅景深可以孤立结构"),
    "商品与目录": Task(("E1", "E2", "T1"), "约定的面、标志、包装", "创意静物不套用白底要求", ("E4",)),
    "抽象与实验": Task(("E2", "E3"), "形、节奏、肌理和工艺", "不要求单一主体、写实颜色或水平线", ("T1", "T7")),
    "组照与叙事": Task(("E1", "E5"), "每张的角色：开场、转折、停顿、收束", "重复可以有意义，最锐的几张不等于完整叙事",
                  mode="series"),
    "多帧合成素材": Task((), "曝光或位置互补的整组输入", "单张偏亮、偏暗或偏软仍可能有用", mode="fusion"),
}
AUTO_TASK = {"飞机": "航空摄影", "动物": "鸟类及动物"}

MONOCHROME = 4  # colourfulness (appearance.py) below which a photo reads as black and white
SOFT = {"missed_focus", "soft_subject", "soft_face", "blur", "group_soft"}
MOTION = {"motion_blur", "shake"}
EYES = {"closed": "E4", "half": "E4", "blocked": "E1", "missing": "E1", "uncertain": "E1"}
AXIS_OF = {  # finding (advice.advise key) -> the one axis it is noted on; SOFT and MOTION: see _sharpness_axis
    "unmeasured": "T1", "noise": "T4", "small": "T7",
    "cut": "E2", "cut_slight": "E2", "member_cut": "E2", "limb_cut": "E2",
    "subject_bright": "T3", "subject_dark": "T3", "overexposed": "T3", "underexposed": "T3", **EYES,
}
# Findings worded under one key although several flags lead to them.
_SOURCES = {"soft_subject": {"soft_subject", "soft_target"}, "motion_blur": {"motion_blur", "directional"}}


def task_for(record: dict, choice: str = "") -> tuple[str, bool]:
    """(task, whether the photographer declared it). Without a choice it is only a guess."""
    if choice in TASKS:
        return choice, True
    return AUTO_TASK.get(effective_subject(record)["primary"], "通用摄影"), False


def entries(record: dict, task: str) -> dict:
    """The photographer's entries for one task: grades by axis key, and maybe ``state``."""
    return ((record.get("judgement") or {}).get("tasks") or {}).get(task) or {}


def legacy(record: dict) -> dict[str, int]:
    """Levels A–F of the trial standards 1.0 and 2.0, shown as they were entered and never converted."""
    manual = record.get("judgement") or {}
    return {key: manual[key] for key in "ABCDEF" if _is_grade(manual.get(key))}


def with_entries(record: dict, task: str, values: dict) -> dict:
    """``record["judgement"]`` with the entries of one task replaced, everything else kept."""
    result = dict(record.get("judgement") or {})
    tasks = {k: v for k, v in (result.pop("tasks", None) or {}).items() if k != task}
    if values:
        tasks[task] = {"scale": SCALE, **values}
    if tasks:
        result["tasks"] = tasks
    return result


def _is_grade(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 4


def _manual_state(record: dict, task: str) -> str:
    """A state set for this task, else one from the earlier standard; "" means automatic."""
    own = entries(record, task)
    value = own["state"] if "state" in own else (record.get("judgement") or {}).get("state")
    return value if value in STATES else ""


# ----- cues -------------------------------------------------------------------------------------
def _findings(record: dict, task: Task, peers) -> tuple[list[dict], bool]:
    """Current findings that bear on this task, and whether others were left out because they don't.
    Those the photographer has hidden are gone altogether."""
    current, dismissed = set(flagged(record)), set(record.get("dismissed") or [])
    result, aside = [], False
    for item in advise(record, peers):
        sources = _SOURCES.get(item["key"], {item["key"]})
        if sources & dismissed and not sources & current:
            continue
        # Closed or hidden eyes are a defect only where open eyes were asked for, and some small
        # object in a scene does not make the photo about that object.
        if (item["key"] in EYES and not task.eyes) or (
                item["key"] == "small" and effective_subject(record)["primary"] not in PRINCIPAL):
            aside = aside or item["level"] == "问题"
            continue
        result.append(item)
    return result, aside


def _sharpness_axis(problems: dict) -> str:
    """Softness and streaks are one observation; a visible direction makes it about motion."""
    return "T2" if problems.keys() & MOTION else "T1"


def _axis_of(key: str, problems: dict) -> str | None:
    return _sharpness_axis(problems) if key in SOFT | MOTION else AXIS_OF.get(key)


def _cues(record: dict, items: list[dict], problems: dict) -> dict[str, tuple[str | None, str]]:
    """Axis -> ("concern" | "clear" | None, text). None: the program has nothing to go by."""
    review, group = evidence(record), burst(record)
    cues: dict[str, tuple[str | None, str]] = {
        "E1": (None, "内容是否读得到，由你判断"),
        "E2": (None, "布局是否适合意图，由你判断"),
        "E3": (None, "光色是否支持表达，由你判断"),
        "E4": (None, "瞬间与神态由你判断"),
        "E5": (None, "在整组里的角色由你判断"),
        "T1": (None, "没有可测的主体细节"),
        "T2": (None, "拖影没有可靠的测量"),
        "T3": (None, "没有主体的明暗测量"),
        "T4": (None, "测得噪声低不等于纹理保真，请按交付尺寸看"),
        "T5": (None, "没有色彩参考，不判断准不准"),
        "T6": (None, "请按交付尺寸检查边缘和渐变"),
        "T7": (None, "没有约定的几何或输出尺寸"),
    }
    if types := composition_summary(record):
        cues["E2"] = (None, f"构图类型（只描述，不评价）：{types}")
    look = record.get("appearance") or {}
    if look.get("light") is not None and abs(look["light"]) >= 0.1:
        side = "亮" if look["light"] > 0 else "暗"
        cues["E3"] = (None, f"主体比背景{side}约 {abs(look['light']):.1f} 档（只描述，不评价）")
    if look.get("colourful") is not None and look["colourful"] < MONOCHROME:
        cues["T5"] = (None, "看起来是黑白或近单色，颜色还原可记为不适用")
    closed = set(review.get("flags", [])) & {"closed", "half"}
    if closed:
        cues["E4"] = (None, "疑似闭眼或半闭眼；是否有意由你判断")
    if review.get("detail") is not None and (review.get("subject_pixels") or 0) >= 48:
        cues["T1"] = ("clear", "组内细节最高，仍需按交付尺寸确认" if group.get("sharpest") else "未见偏软迹象，仍需按交付尺寸确认")
    if review.get("directional"):
        cues["T2"] = ("clear", "未见明显的方向性拖影")
    exposure = review.get("exposure") or {}
    if exposure.get("high") is not None and exposure.get("low") is not None:
        cues["T3"] = ("clear", "主体未见大片剪切（只看预览，不代表 RAW）")
    for item in items:  # notes explain, they raise no concern
        axis = _axis_of(item["key"], problems)
        if item["level"] != "问题" and axis:
            cues[axis] = (None, item["title"])
        elif item["key"] == "bracket":
            cues["T3"] = (None, item["title"])
    by_axis: dict[str, list[str]] = {}
    for key, item in problems.items():
        if axis := _axis_of(key, problems):
            by_axis.setdefault(axis, []).append(item["title"])
    for axis, titles in by_axis.items():
        cues[axis] = ("concern", "、".join(dict.fromkeys(titles)))
    if problems.keys() & (SOFT | MOTION):
        noted = _sharpness_axis(problems)
        cues["T1" if noted == "T2" else "T2"] = (None, f"同一现象已记在 {noted}，不重复计")
    return cues


# ----- delivery state ---------------------------------------------------------------------------
def _state(items: list[dict], low: list[str], settled: bool, aside: bool) -> tuple[str, str]:
    problems = [i for i in items if i["level"] == "问题"]
    hard = [i for i in problems if i["fix"] == HARD]
    unsure = [i for i in items if i["key"] in UNCONFIRMED or (i["level"] == "问题" and not i["fix"])]
    fixable = [i for i in problems if i["fix"] not in (HARD, NOTHING, "") and i not in unsure]
    if low:
        return CHECK, "重要轴 " + "、".join(low) + " 由你评为 0 或 1，确认是否仍符合用途"
    if hard:
        names = "、".join(dict.fromkeys(re.split("[：，（]", i["title"])[0] for i in hard))
        return CHECK, f"有后期难以补救的疑点（{names}），确认是否影响本次用途；有意为之可改为“通过”"
    if unsure:
        return CHECK, "检测不确定（" + "、".join(dict.fromkeys(i["title"] for i in unsure)) + "），先人工查证"
    if fixable:
        return "修后复核", "有可行的修正方案，试修后再看；有意为之可改为“通过”"
    if settled:
        return NO_WARNING, "程序提示的疑点你都已评过，没有其他疑点"
    if aside:
        return NO_WARNING, "有提示，但不算这个用途的缺陷；是否有意由你判断"
    return NO_WARNING, "程序没有发现疑点，但这不等于合格；请按目标尺寸看一遍"


# ----- comparison -------------------------------------------------------------------------------
def _values(record: dict, name: str) -> dict:
    """Entries on the important axes: a grade, NOT_APPLICABLE, or None while unknown."""
    own, task = entries(record, name), TASKS[name]
    return {
        key: own[key] if _is_grade(own.get(key)) or own.get(key) == NOT_APPLICABLE else None
        for key in task.important
    }


def dominance(first: dict, second: dict) -> tuple[str, list[str]]:
    """Compare two ``_values``: ("better" | "worse" | "same" | "mixed" | "unknown", deciding axes)."""
    pairs = [(key, first[key], second[key]) for key in first
             if not first[key] == second[key] == NOT_APPLICABLE]
    if not pairs or any(not (_is_grade(a) and _is_grade(b)) for _, a, b in pairs):
        return "unknown", []
    up, down = [k for k, a, b in pairs if a > b], [k for k, a, b in pairs if a < b]
    if up and down:
        return "mixed", up + down
    return ("better", up) if up else ("worse", down) if down else ("same", [])


def _compared(record: dict, members, name: str) -> list[tuple[dict, str, list[str]]]:
    """(other photo, outcome, deciding axes) for those of the group that take part."""
    own, subject = _values(record, name), effective_subject(record)["primary"]
    return [
        (other, *(dominance(own, _values(other, name)) if effective_subject(other)["primary"] == subject
                  else ("unknown", [])))
        for other in members or []
        if other["id"] != record["id"] and not other.get("error") and other.get("mark") != "ignore"
        and _manual_state(other, name) != "不符用途"
    ]


def suggest(record: dict, members, result: dict) -> tuple[str | None, str]:
    """A revocable suggestion within the group and its reason, from ``judge``'s result for the
    photo. Never a mark, never a rejection. Cheap: of the others it reads only what was entered."""
    name, declared, state = result["task"], result["declared"], result["state"]
    task = TASKS[name]
    if not result["axes"]:
        return None, ""
    if record.get("mark") == "ignore":
        return None, "你已标为忽略，不参与比较"
    if state == "不符用途":
        return None, "你已判为不符用途，不参与比较"
    group = [m for m in members or [] if m["id"] != record["id"] and not m.get("error")]
    if group and (task.mode == "fusion" or any(burst(m).get("bracket") is not None for m in [record, *group])):
        return BESIDE, "多帧互补，整组保留，不按单张淘汰"
    if group and task.mode == "series":
        return BESIDE, "组照看每张的角色，不选唯一一张"
    if state == CHECK:
        return CHECK, "先查证疑点，再参与比较"
    results = _compared(record, group, name)
    if not results:
        return None, "没有同组照片可比较"
    if not declared:
        return BESIDE, "在“逐项评价”里选定用途后，才按重要轴比较"
    own = _values(record, name)
    if waiting := [key for key, value in own.items() if value is None]:
        return BESIDE, "重要轴 " + "、".join(waiting) + " 待你评，先都保留"
    losing = [(other, axes) for other, outcome, axes in results if outcome == "worse"]
    if losing:
        other, axes = losing[0]
        why = f"{'、'.join(axes)} 不如 {Path(other['primary']).name}，其余重要轴相同"
        if record.get("mark") in ("keep", "review") or record.get("rating"):
            return BESIDE, why + "；你已标记或评星，照旧保留"
        return SPARE, why
    better = sum(outcome == "better" for _, outcome, _ in results)
    if better == len(results):
        axes = [k for k in own if any(k in found for _, _, found in results)]
        return PICK, f"重要轴都不差，{'、'.join(axes)} 更好（对比同组 {better} 张）"
    counts = {kind: sum(outcome == kind for _, outcome, _ in results) for kind in ("same", "mixed", "unknown")}
    parts = [f"优于 {better} 张"] if better else []
    parts += [f"{text} {counts[kind]} 张" for kind, text in
              (("same", "持平"), ("mixed", "各有长短"), ("unknown", "还不能比较")) if counts[kind]]
    return BESIDE, "，".join(parts)


# ----- numbers ----------------------------------------------------------------------------------
class Attained(NamedTuple):
    met: int  # graded 3 or 4
    graded: int
    asked: int  # important axes that apply

    @property
    def complete(self) -> bool:
        return 0 < self.asked == self.graded


def attained(result: dict, keys=None) -> Attained:
    """How many axes reach their aim: the important ones, or those of ``keys``."""
    axes = [a for a in result["axes"] if a["state"] != "not_applicable"
            and (a["important"] if keys is None else a["key"] in keys)]
    grades = [a["grade"] for a in axes if a["grade"] is not None]
    return Attained(sum(g >= MET for g in grades), len(grades), len(axes))


class Standing(NamedTuple):
    won: int
    lost: int
    tied: int  # the same grades throughout
    open: int  # each better somewhere, or not comparable yet


def standing(record: dict, members, result: dict) -> Standing | None:
    """Pairs within the group on the important axes; None where photos are not set against each other."""
    task = TASKS[result["task"]]
    if (not result["axes"] or not result["declared"] or task.mode != "single" or record.get("mark") == "ignore"
            or result["state"] == "不符用途" or any(burst(m).get("bracket") is not None for m in members or [])):
        return None
    outcomes = [outcome for _, outcome, _ in _compared(record, members, result["task"])]
    if not outcomes:
        return None
    won, lost, tied = (outcomes.count(kind) for kind in ("better", "worse", "same"))
    return Standing(won, lost, tied, len(outcomes) - won - lost - tied)


class Measure(NamedTuple):
    text: str  # "主体细节 41.2 · 同组第 1／3"
    note: str  # what was measured, and what it can't tell


def _exposed(key: str):
    def read(record):
        value = (evidence(record).get("exposure") or {}).get(key)
        return None if value is None else value * 100
    return read


def _fine_detail(record):
    review = evidence(record)
    return review.get("detail") if (review.get("subject_pixels") or 0) >= 48 else None


def _share(record):
    area = evidence(record).get("area")
    return None if area is None else area * 100


# axis -> [(name, how to read it, format, whether more of it can be ranked within a group)], note
_MEASURES = {
    "E2": ([("主体占画面", _share, "{:.1f}%", False)], "主体框占画面的面积，大小本身不分好坏"),
    "E3": ([("主体明暗差", lambda r: (r.get("appearance") or {}).get("light"), "{:+.1f} EV", False)],
           "主体与背景的平均亮度差，按预览的 8 位值估算"),
    "T1": ([("主体细节", _fine_detail, "{:.1f}", True)],
           "关键区域的边缘细节，0–100 的相对值，只宜同组比较；锐化和噪声也会抬高它"),
    "T2": ([("拖影方向比", lambda r: (evidence(r).get("directional") or [None])[0], "{:.2f}", False)],
           "最弱方向与最强方向的边缘清晰度之比，越低越像有方向的拖影；拖影也可能是有意的"),
    "T3": ([("主体过亮", _exposed("high"), "{:.1f}%", False), ("过暗", _exposed("low"), "{:.1f}%", False)],
           "主体里接近纯白和纯黑的像素比例，只看预览，不代表 RAW"),
    "T4": ([("噪声估计", lambda r: evidence(r).get("noise"), "{:.1f}", False)],
           "全图细小起伏的中位数（8 位码值），细密纹理也会抬高它；数值低不等于纹理保真"),
    "T5": ([("色彩丰富度", lambda r: (r.get("appearance") or {}).get("colourful"), "{:.0f}", False)],
           "Hasler–Süsstrunk 指标，只描述颜色多少，不判断准不准"),
    "T7": ([("像素", megapixels, "{:.1f} MP", False)], "原图像素，裁切余量由它和输出尺寸决定"),
}


def measurements(record: dict, members=None) -> dict[str, Measure]:
    """Axis -> what was measured, against the photos of the group with the same subject."""
    if record.get("error") or not record.get("analysis"):
        return {}
    subject = effective_subject(record)["primary"]
    peers = [m for m in members or [] if m["id"] != record["id"] and not m.get("error") and m.get("analysis")
             and effective_subject(m)["primary"] == subject]
    found = {}
    for axis, (readings, note) in _MEASURES.items():
        parts = []
        for name, read, form, ranked in readings:
            if (own := read(record)) is None:
                continue
            text = f"{name} {form.format(own)}"
            others = [v for m in peers if (v := read(m)) is not None]
            if others and ranked:
                text += f" · 同组第 {1 + sum(v > own for v in others)}／{len(others) + 1}"
            elif others and (middle := form.format(median([own, *others]))) != form.format(own):
                text += f"（同组中位 {middle}）"
            parts.append(text)
        if parts:
            found[axis] = Measure(" · ".join(parts), note)
    faces = [f.get("state") for f in evidence(record).get("faces") or []]
    if seen := [state for state in faces if state in ("未见闭眼", "疑似半闭眼", "疑似闭眼")]:
        found["E4"] = Measure(f"睁眼 {seen.count('未见闭眼')}／{len(seen)} 张脸",
                              "只数看得清双眼的脸；闭眼是否有意由你判断")
    return found


# ----- result -----------------------------------------------------------------------------------
def judge(record: dict, choice: str = "", peers=None) -> dict:
    """State and axes for one photo; ``suggest`` compares it with its group. See module docstring."""
    name, declared = task_for(record, choice)
    task = TASKS[name]
    result = {"task": name, "declared": declared, "legacy": legacy(record)}
    waiting = bool(record.get("deferred")) and not record.get("subject")
    if record.get("error") or not record.get("analysis") or waiting:
        manual = _manual_state(record, name)
        reason = "人工判定" if manual else "后台分析中，线索稍后显示" if waiting else "无法读取或尚未分析"
        return result | {"state": manual or CHECK, "state_auto": CHECK, "state_reason": reason,
                         "state_source": "人工" if manual else "自动", "fixes": [], "axes": [], "waiting": waiting}
    own = entries(record, name)
    items, aside = _findings(record, task, peers)
    problems = {i["key"]: i for i in items if i["level"] == "问题"}
    cues = _cues(record, items, problems)
    axes = []
    for key, title, ask, anchors in AXES:
        value = own.get(key)
        skipped = key in task.skip or (key == "E5" and task.mode != "series")
        signal, cue = (None, "这个用途不问这一项") if skipped else cues[key]
        if _is_grade(value):
            status, source = "scored", "人工"
        elif value in (UNKNOWN, NOT_APPLICABLE):
            status, source = ("unknown" if value == UNKNOWN else "not_applicable"), "人工"
        else:
            status, source = ("not_applicable" if skipped else "unknown"), "自动"
        axes.append({"key": key, "name": title, "ask": ask, "anchors": anchors, "state": status,
                     "grade": value if status == "scored" else None, "source": source,
                     "signal": signal, "cue": cue, "important": key in task.important})
    # A finding is settled once the photographer has graded the axis it is noted on.
    settled = {a["key"] for a in axes if a["source"] == "人工" and a["state"] != "unknown"}
    low = [a["key"] for a in axes if a["important"] and a["grade"] is not None and a["grade"] <= 1]
    open_items = [i for i in items if _axis_of(i["key"], problems) not in settled]
    answered = any(i["level"] == "问题" for i in items if i not in open_items)
    state, reason = _state(open_items, low, answered, aside)
    source = "自动"
    automatic = state
    if manual := _manual_state(record, name):
        state, reason, source = manual, "人工判定", "人工"
    return result | {"state": state, "state_reason": reason, "state_source": source, "state_auto": automatic,
                     "fixes": list(problems.values()), "axes": axes, "waiting": False}


def progress(result: dict) -> str:
    """The count for a tile. Until every important axis is graded it says how far that has come,
    so that an axis without a grade doesn't read as one that failed."""
    count = attained(result)
    if not count.graded:
        return ""
    return f"达成 {count.met}／{count.asked}" if count.complete else f"已评 {count.graded}／{count.asked}"


def badge(result: dict) -> str:
    """For a tile: the state, and a suggestion if it says more than "keep"; "" while analysis is pending."""
    if result["waiting"] and result["state_source"] == "自动":
        return ""
    return " · ".join([result["state"], *(s for s in [result.get("suggestion")] if s in (PICK, SPARE))])


def role(result: dict) -> str | None:
    """Palette colour of the state; None (neutral) where someone still has to look."""
    return {"通过": "green", NO_WARNING: "teal", "修后复核": "orange", "不符用途": "red"}.get(result["state"])


def recorded(result: dict) -> str:
    """The photographer's own entries as text for the exported list, e.g. "E1=3 T2=1"."""
    words = {"unknown": "?", "not_applicable": "n/a"}
    return " ".join(f"{a['key']}={words.get(a['state'], a['grade'])}" for a in result["axes"] if a["source"] == "人工")


def order(result: dict) -> int:
    """Position for sorting: suggestions and states only, photos of equal standing keep their order."""
    if result.get("suggestion") == PICK:
        return 0
    if result.get("suggestion") == SPARE:
        return 4
    return {"通过": 1, NO_WARNING: 2, "修后复核": 3, CHECK: 5, "不符用途": 6}[result["state"]]
