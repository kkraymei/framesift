"""Judgement after the evaluation and technical benchmarks 1.1.0, and per-category problem marks."""

from __future__ import annotations

import csv
import re

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_ui import application, drain, four, make_scene  # noqa: F401  (shared fixtures)

from framesift import appearance, i18n, scanner
from framesift.advice import CATEGORIES, CATEGORY_MARKS, CATEGORY_OF
from framesift.judging import (
    AXES,
    BESIDE,
    CHECK,
    KEYS,
    MET,
    NO_WARNING,
    NOT_APPLICABLE,
    PICK,
    SCALE,
    SPARE,
    TASKS,
    UNKNOWN,
    Standing,
    attained,
    badge,
    dominance,
    judge,
    measurements,
    progress,
    recorded,
    role,
    standing,
    suggest,
    task_for,
    with_entries,
)
from framesift.library import Library, observations, problem_categories
from framesift.review import technical
from framesift.storage import Store
from framesift.studio import candidates


def photo(flags=(), detail=55.0, pixels=200, primary="飞机", luma=120, area=0.2, box=(0.3, 0.3, 0.7, 0.7),
          faces=None, judgement=None, **extra):
    return {
        "id": "a", "primary": "E:/DSC0001.ARW", "raw": "E:/DSC0001.ARW", "kind": "RAW",
        "analysis": {"width": 1616, "height": 1080, "sharpness": 40, "focus_measurable": True,
                     "blur": False, "overexposed": False, "underexposed": False,
                     "highlight_ratio": 0, "shadow_ratio": 0},
        "metadata": {"原始像素": "9504 × 6336", "曝光时间": "1/2000", "焦距": "400", "ISO": "100"},
        "subject": {"primary": primary, "review": {
            "flags": list(flags), "area": area, "box": list(box), "detail": detail, "subject_pixels": pixels,
            "completeness": {"main": {"sides": []}}, "exposure": {"subject": luma, "background": 150},
            "faces": faces or [],
        }},
        "judgement": judgement or {},
    } | extra


TASK = "航空摄影"


def graded(identity, *grades, task=TASK, **options):
    """A photo with grades on the important axes of ``task``, in their order."""
    keys = TASKS[task].important
    values = dict(zip(keys, grades, strict=False))
    return photo(id=identity, judgement=with_entries({}, task, values), **options)


def outcome(record, group, task=TASK):
    return suggest(record, group, judge(record, task))


def axes(result):
    return {a["key"]: a for a in result["axes"]}


def test_twelve_axes_and_tasks_that_name_them():
    assert KEYS == ("E1", "E2", "E3", "E4", "E5", "T1", "T2", "T3", "T4", "T5", "T6", "T7")
    assert all(f"{grade} " in axis[3] for axis in AXES for grade in range(5)), "every grade has its meaning"
    for task in TASKS.values():
        assert set(task.important) | set(task.skip) <= set(KEYS) and not set(task.important) & set(task.skip)
    assert task_for(photo()) == (TASK, False), "the subject only gives a guess"
    assert task_for(photo(primary="动物"))[0] == "鸟类及动物" and task_for(photo(primary="人物"))[0] == "通用摄影"
    assert task_for(photo(), "漫展人像") == ("漫展人像", True)
    assert task_for(photo(), "no longer offered") == (TASK, False)


def test_the_program_never_grades_and_has_no_total():
    for record in (photo(), photo(["missed_focus", "noise", "cut"]), photo(primary="其他")):
        result = judge(record, TASK)
        assert all(a["grade"] is None and a["source"] == "自动" for a in result["axes"])
        assert not {"usability", "technical", "overall", "score"} & result.keys()
    found = axes(judge(photo(), TASK))
    assert found["T1"]["signal"] == "clear" and found["T1"]["state"] == "unknown", "a cue is no grade"
    assert found["T5"]["signal"] is None, "without a reference colour can't be judged"
    assert axes(judge(photo(pixels=30)))["T1"]["signal"] is None, "too small to measure"


def test_unknown_and_not_applicable_are_kept_apart():
    found = axes(judge(photo(judgement=with_entries({}, TASK, {"E1": UNKNOWN, "T5": NOT_APPLICABLE, "E2": 0})), TASK))
    assert (found["E1"]["state"], found["T5"]["state"]) == ("unknown", "not_applicable")
    assert found["E2"]["state"] == "scored" and found["E2"]["grade"] == 0
    assert found["E5"]["state"] == "not_applicable", "a single photo has no role in a series"
    assert axes(judge(photo(), "组照与叙事"))["E5"]["state"] == "unknown"
    assert axes(judge(photo(), "商品与目录"))["E4"]["state"] == "not_applicable"


def test_delivery_state_from_the_findings():
    clean = judge(photo())
    assert clean["state"] == NO_WARNING and "不等于合格" in clean["state_reason"], "no finding is no pass"
    assert judge(photo(["missed_focus"]))["state"] == CHECK, "the program never rejects"
    assert judge(photo(["noise"]))["state"] == "修后复核"
    assert judge(photo(["missing"], primary="人物"), "正式合照")["state"] == CHECK
    manual = judge(photo(["missed_focus"], judgement=with_entries({}, TASK, {"state": "不符用途"})), TASK)
    assert (manual["state"], manual["state_source"], manual["state_auto"]) == ("不符用途", "人工", CHECK)
    low = judge(graded("a", 3, 3, 1, 3), TASK)
    assert low["state"] == CHECK and "T1" in low["state_reason"]
    assert [role(r) for r in (clean, manual, low)] == ["teal", "red", None]


def test_a_grade_settles_the_finding_on_its_axis():
    record = photo(["missed_focus"])
    assert axes(judge(record, TASK))["T1"]["signal"] == "concern"
    record["judgement"] = with_entries(record, TASK, {"T1": 3})
    result = judge(record, TASK)
    assert result["state"] == NO_WARNING and "已评过" in result["state_reason"], "looked at and found good"
    record["judgement"] = with_entries(record, TASK, {"T1": UNKNOWN})
    assert judge(record, TASK)["state"] == CHECK, "can't tell settles nothing"


def test_closed_eyes_only_matter_where_open_eyes_were_asked_for():
    record = photo(["closed"], primary="人物")
    portrait, formal = judge(record, "漫展人像"), judge(record, "正式合照")
    assert portrait["state"] == NO_WARNING and axes(portrait)["E4"]["signal"] is None
    assert "不算这个用途的缺陷" in portrait["state_reason"]
    assert "闭眼" in axes(portrait)["E4"]["cue"], "still mentioned, without a verdict"
    assert formal["state"] == CHECK and axes(formal)["E4"]["signal"] == "concern"


def test_one_defect_is_noted_on_one_axis():
    soft = axes(judge(photo(["missed_focus", "soft_subject"]), TASK))
    assert [k for k, a in soft.items() if a["signal"] == "concern"] == ["T1"] and "T1" in soft["T2"]["cue"]
    streaks = axes(judge(photo(["motion_blur", "soft_subject"]), TASK))
    assert [k for k, a in streaks.items() if a["signal"] == "concern"] == ["T2"] and "T2" in streaks["T1"]["cue"]
    assert observations(photo(["missed_focus", "soft_subject", "cut"])) == 2
    assert observations(photo(["cut", "blocked"], primary="人物"), confirmed=True) == 1, "not made out is no defect"


def test_the_quick_reference_counts_softness_once():
    one, several = photo(["missed_focus"]), photo(["missed_focus", "shake", "soft_face"])
    assert technical(one) == technical(several) < technical(photo())
    assert technical(photo(["blocked", "missing"], primary="人物")) == technical(photo(primary="人物"))


def test_dominance_needs_every_axis_and_never_nets_out():
    def compare(a, b):
        return dominance(dict(zip("xy", a, strict=True)), dict(zip("xy", b, strict=True)))[0]

    assert compare((3, 3), (3, 2)) == "better" and compare((3, 2), (3, 3)) == "worse"
    assert compare((3, 3), (3, 3)) == "same"
    assert compare((4, 2), (0, 3)) == "mixed", "a lead on one axis does not pay for another"
    assert compare((4, None), (1, 1)) == "unknown", "unknown is no middle value"
    assert compare((3, NOT_APPLICABLE), (2, NOT_APPLICABLE)) == "better"
    assert compare((3, NOT_APPLICABLE), (2, 3)) == "unknown"
    assert compare((NOT_APPLICABLE,) * 2, (NOT_APPLICABLE,) * 2) == "unknown"


def test_suggestions_within_a_group():
    best, plain, other = graded("a", 3, 3, 3, 3), graded("b", 3, 3, 2, 3), graded("c", 2, 4, 3, 3)
    assert outcome(best, [best, plain])[0] == PICK and outcome(plain, [best, plain])[0] == SPARE
    assert [outcome(r, [best, other])[0] for r in (best, other)] == [BESIDE, BESIDE], "each has its strength"
    twins = [graded("a", 3, 3, 3, 3), graded("b", 3, 3, 3, 3)]
    assert [outcome(r, twins)[0] for r in twins] == [BESIDE, BESIDE], "a tie names no winner"
    assert outcome(best, [best]) == (None, "没有同组照片可比较")
    unrated = photo(id="d")
    assert outcome(unrated, [best, unrated])[0] == BESIDE and outcome(best, [best, unrated])[0] == BESIDE
    assert suggest(best, [best, plain], judge(best))[0] == BESIDE, "the purpose has to be chosen, not guessed"
    bird = graded("e", 2, 2, 2, 2, primary="动物")
    assert outcome(best, [best, bird])[0] == BESIDE, "another subject is another comparison"


def test_reasons_are_translated_in_full():
    best = graded("a", 3, 3, 3, 3)
    group = [best, graded("b", 3, 3, 2, 3), graded("c", 3, 3, 3, 3), graded("d", 2, 4, 3, 3), photo(id="e")]
    i18n.use("en")
    try:
        texts = [i18n.say(outcome(r, group)[1]) for r in group] + [i18n.say(judge(r, TASK)["state_reason"]) for r in group]
        texts += [i18n.say(a[f]) for t in TASKS for a in judge(group[0], t)["axes"] for f in ("name", "ask", "anchors", "cue")]
    finally:
        i18n.use("zh")
    assert not [t for t in texts if re.search("[\u4e00-\u9fff]", t)]


def test_suggestions_respect_what_the_photographer_decided():
    best = graded("a", 3, 3, 3, 3)
    for protected in ({"mark": "keep"}, {"mark": "review"}, {"rating": 4}):
        weaker = graded("b", 3, 3, 2, 3, **protected)
        before = dict(weaker)
        assert outcome(weaker, [best, weaker])[0] == BESIDE and weaker == before
    ignored = graded("b", 4, 4, 4, 4, mark="ignore")
    assert outcome(ignored, [best, ignored])[0] is None
    third = graded("c", 2, 3, 3, 3)
    assert outcome(best, [best, ignored, third])[0] == PICK, "ignored photos are left out"
    doubtful = graded("d", 4, 4, flags=["missed_focus"])
    assert outcome(doubtful, [best, doubtful])[0] == CHECK


def test_brackets_and_series_are_kept_whole():
    bracket = [graded(i, g, g, g, g, _group={"flags": [], "bracket": n, "size": 2})
               for n, (i, g) in enumerate((("a", 3), ("b", 2)))]
    assert [outcome(r, bracket)[0] for r in bracket] == [BESIDE, BESIDE]
    for task in ("组照与叙事", "多帧合成素材"):
        pair = [photo(id=i, judgement=with_entries({}, task, {"E1": g, "E5": g})) for i, g in (("a", 4), ("b", 2))]
        assert [outcome(r, pair, task)[0] for r in pair] == [BESIDE, BESIDE]
    assert {r["id"] for r, _ in candidates(bracket, [["a", "b"]], None, "best", 1, 0.24, (50, 30, 20))} == {"a", "b"}
    for record in bracket:
        record["_group"]["bracket"] = None
    assert len(list(candidates(bracket, [["a", "b"]], None, "best", 1, 0.24, (50, 30, 20)))) == 1


def test_entries_are_kept_per_task_with_their_scale():
    record = photo()
    record["judgement"] = with_entries(record, TASK, {"T1": 3})
    record["judgement"] = with_entries(record, "通用摄影", {"T1": 1})
    assert record["judgement"]["tasks"][TASK] == {"scale": SCALE, "T1": 3}
    assert axes(judge(record, "通用摄影"))["T1"]["grade"] == 1 and axes(judge(record, "漫展人像"))["T1"]["grade"] is None
    assert with_entries(record, TASK, {})["tasks"].keys() == {"通用摄影"}
    assert recorded(judge(record, TASK)) == "T1=3"


def test_levels_of_the_earlier_standard_are_kept_and_not_converted():
    old = {"A": 4, "E": 1, "state": "通过", "genre": "正式合照"}
    record = photo(["missed_focus"], judgement=dict(old))
    result = judge(record, TASK)
    assert result["legacy"] == {"A": 4, "E": 1} and result["task"] == TASK
    assert all(a["grade"] is None for a in result["axes"])
    assert result["state"] == "通过", "a state means the same in both"
    record["judgement"] = with_entries(record, TASK, {"state": ""})
    assert judge(record, TASK)["state"] == CHECK and judge(record, "漫展人像")["state"] == "通过"
    assert {k: v for k, v in record["judgement"].items() if k != "tasks"} == old


def test_photos_waiting_for_analysis_have_no_axes_yet():
    waiting = photo(deferred=True)
    waiting["subject"] = {}
    result = judge(waiting)
    assert result["axes"] == [] and "稍后" in result["state_reason"] and badge(result) == ""
    assert judge({"id": "x", "primary": "x.jpg", "error": "x"})["state"] == CHECK


def test_appearance_measures_what_it_names(tmp_path):
    pixels = np.full((200, 300, 3), 60, np.uint8)
    pixels[50:150, 100:200] = 180
    subject = {"detections": [{"label": "人物", "score": 0.9, "box": [1 / 3, 0.25, 2 / 3, 0.75]}]}
    grey = appearance.measure(Image.fromarray(pixels), subject)
    assert grey["colourful"] == 0 and grey["light"] == pytest.approx(np.log2(181 / 61), abs=0.01)
    assert grey["background"] == pytest.approx(100 / 4096, abs=0.01), "one colour"
    mixed = pixels.copy()
    for row, colour in enumerate(((200, 40, 40), (40, 200, 40), (40, 40, 200), (200, 200, 40))):
        mixed[row * 50 : (row + 1) * 50, :60] = colour
    varied = appearance.measure(Image.fromarray(mixed), subject)
    assert varied["background"] == pytest.approx(5 * 100 / 4096, abs=0.01) and varied["colourful"] > 10
    assert "light" not in appearance.measure(Image.fromarray(pixels), {}), "nothing to compare without a subject"
    assert "error" in appearance.from_thumbnail(tmp_path / "missing.jpg", subject)


def test_judgement_entries_survive_a_rescan(tmp_path):
    store = Store(tmp_path / "data")
    try:
        record = photo()
        store.save(tmp_path / "photos", "fp", record)
        store.set_judgement("a", {"state": "通过", "E": 3})
        store.save(tmp_path / "photos", "fp2", photo())  # a rescan replaces the stored record
        assert store.records(tmp_path / "photos")[0]["judgement"] == {"state": "通过", "E": 3}
        store.set_judgement("a", None)
        assert store.records(tmp_path / "photos")[0]["judgement"] == {}
    finally:
        store.close()


def test_every_category_has_its_own_mark_and_photos_list_their_kinds():
    assert set(CATEGORY_MARKS) == set(CATEGORIES)
    assert len({icon for icon, _ in CATEGORY_MARKS.values()}) == len(CATEGORIES)
    assert len({role for _, role in CATEGORY_MARKS.values()}) == len(CATEGORIES)
    assert set(CATEGORY_OF.values()) <= set(CATEGORIES)
    assert problem_categories(photo(["closed", "cut", "noise"], primary="人物")) == ["完整性", "清晰度", "人像"]
    assert problem_categories(photo()) == []


def test_sorting_by_suggestion_and_by_problems():
    library = Library()
    library.judging_task = TASK
    best, plain = graded("best", 3, 3, 3, 3), graded("plain", 3, 3, 2, 3)
    passed = photo(id="passed", judgement=with_entries({}, TASK, {"state": "通过"}))
    clean, noisy, broken = photo(id="clean"), photo(["noise"], id="noisy"), photo(["missed_focus"], id="broken")
    out = photo(id="out", judgement=with_entries({}, TASK, {"state": "不符用途"}))
    library.set_records([out, broken, plain, noisy, clean, passed, best])
    library.set_groups([["best", "plain"]])
    assert [r["id"] for r in library._sorted(library.records, "score")] == [
        "best", "passed", "clean", "noisy", "plain", "broken", "out"]
    library.set_records([photo(["missed_focus", "soft_subject"], id="one"), photo(["cut", "noise"], id="two")])
    assert [r["id"] for r in library._sorted(library.records, "issues")] == ["two", "one"]


def test_results_follow_what_they_read():
    library = Library()
    library.judging_task = TASK
    library.set_records([graded("a", 3, 3, 3, 3), graded("b", 3, 3, 2, 3)])
    library.set_groups([["a", "b"]])
    first, second = library.records
    assert [library.scores(r)["suggestion"] for r in (first, second)] == [PICK, SPARE]
    second["judgement"] = with_entries(second, TASK, {**second["judgement"]["tasks"][TASK], "T1": 4})
    assert [library.scores(r)["suggestion"] for r in (first, second)] == [SPARE, PICK], "both sides are updated"
    first["mark"] = "keep"
    assert library.scores(first)["suggestion"] == BESIDE
    library.judging_task = "漫展人像"
    assert library.scores(first)["task"] == "漫展人像"


def test_alternatives_name_the_cleanest_photo_first():
    library = Library()
    library.set_records([photo(["closed"], id="a"), photo(["noise"], id="b"), photo(id="c")])
    library.set_groups([["a", "b", "c"]])
    assert [r["id"] for r in library.peers_without("a", {"closed"})] == ["c", "b"]


def assessed(identity, task=TASK, mark="", **grades):
    return photo(id=identity, mark=mark, judgement={"tasks": {task: {"scale": SCALE, **grades}}})


def test_the_count_covers_the_important_axes_and_never_adds_grades():
    important = TASKS[TASK].important  # E2 E4 T1 T2
    barely = judge(assessed("a", E2=3, E4=3, T1=3, T2=3), TASK)
    fully = judge(assessed("a", E2=4, E4=4, T1=4, T2=4), TASK)
    assert attained(barely) == attained(fully) == (4, 4, len(important)) and MET == 3
    assert progress(barely) == "达成 4／4"
    part = judge(assessed("a", E2=3, E4=UNKNOWN, T1=2, T3=4), TASK)
    assert attained(part) == (1, 2, 4), "T3 doesn't matter here, and what can't be told is no grade"
    assert progress(part) == "已评 2／4", "an axis without a grade must not read as one that failed"
    assert attained(judge(assessed("a", E2=3, E4=NOT_APPLICABLE, T1=3, T2=3), TASK)) == (3, 3, 3)
    assert progress(judge(photo(), TASK)) == ""
    assert attained(judge(photo(), "多帧合成素材")).asked == 0


def test_standing_counts_pairs_and_leaves_out_what_is_not_comparable():
    best, same, worse = (assessed(i, E2=3, E4=3, T1=g, T2=3) for i, g in (("a", 4), ("b", 4), ("c", 2)))
    mixed = assessed("d", E2=4, E4=3, T1=1, T2=3)
    waiting = assessed("e", E2=3)
    gone = assessed("f", mark="ignore", E2=0, E4=0, T1=0, T2=0)
    group = [best, same, worse, mixed, waiting, gone]
    assert standing(best, group, judge(best, TASK)) == Standing(won=1, lost=0, tied=1, open=2)
    assert standing(worse, group, judge(worse, TASK)) == Standing(won=0, lost=2, tied=0, open=2)
    assert standing(gone, group, judge(gone, TASK)) is None
    assert standing(best, [best], judge(best, TASK)) is None
    assert standing(best, group, judge(best)) is None, "without a declared purpose nothing is compared"
    series = judge(assessed("a", "组照与叙事", E1=4, E5=4), "组照与叙事")
    assert standing(best, group, series) is None


def test_measurements_have_a_unit_a_group_and_stay_out_of_the_grades():
    record = photo(detail=60, area=0.2, id="a")
    record["subject"]["review"]["exposure"].update(high=0.031, low=0.0)
    group = [record, photo(detail=70, area=0.1, id="b"), photo(detail=20, area=0.1, id="c"),
             photo(detail=99, primary="人物", id="d"), photo(detail=99, pixels=20, id="e")]
    found = measurements(record, group)
    assert found["T1"].text == "主体细节 60.0 · 同组第 2／3", "another subject and a tiny one are not comparable"
    assert found["E2"].text == "主体占画面 20.0%（同组中位 15.0%）"
    assert found["T3"].text == "主体过亮 3.1% · 过暗 0.0%"
    assert found["T7"].text == "像素 60.2 MP", "the same for the whole group, so not repeated"
    assert "T6" not in found and "E1" not in found and "E5" not in found
    assert measurements(record)["T1"].text == "主体细节 60.0"
    assert measurements(record | {"error": "x"}) == {}
    assert all(axis["grade"] is None for axis in judge(record, TASK)["axes"])
    faces = [{"state": s, "score": 50} for s in ("未见闭眼", "疑似闭眼", "遮挡或角度待查")]
    assert measurements(photo(primary="人物", faces=faces))["E4"].text == "睁眼 1／2 张脸"


def test_measurements_are_translated():
    record = photo(id="a")
    record["subject"]["review"].update(noise=2.0, directional=[0.6, 30], exposure={"high": 0.01, "low": 0.02})
    record["appearance"] = {"version": appearance.VERSION, "colourful": 30.0, "light": 0.5}
    other = photo(detail=20, area=0.4, id="b", faces=[{"state": "未见闭眼"}])
    other["metadata"] = {"原始像素": "3000 × 2000"}
    other["subject"]["review"].update(noise=9.0, directional=[0.2, 30], exposure={"high": 0.3, "low": 0.5})
    other["appearance"] = {"version": appearance.VERSION, "colourful": 90.0, "light": -2.5}
    i18n.use("en")
    try:
        for own in (record, other):
            for members in ([], [record, other]):
                for measure in measurements(own, members).values():
                    assert not re.search(r"[\u3400-\u9fff（）／]", i18n.say(measure.text) + i18n.say(measure.note)), measure
        assert i18n.say("达成 2／4") == "Met 2/4" and i18n.say("已评 1／4") == "Graded 1/4"
    finally:
        i18n.use("zh")


def test_grades_take_one_click_or_key(application, four):  # noqa: F811
    window, identities = four
    inspector, record = window.inspector, window.by_id[four[1][0]]
    window.judging_button.setChecked(True)
    window.set_judging_task(TASK)
    window.gallery.select([identities[0]], identities[0])
    drain(application, window)
    box = inspector.axis_boxes["E2"]

    def grades():
        return {k: v for k, v in (record.get("judgement") or {}).get("tasks", {}).get(TASK, {}).items() if k != "scale"}

    pick(box, 3)
    assert grades() == {"E2": 3} and "3" in box.accessibleDescription() and box.accessibleName().startswith("E2")
    pick(box, 3)
    assert grades() == {} and box.value() is None, "clicking the chosen grade again takes it back"
    QTest.keyClick(box, Qt.Key.Key_4)
    assert grades() == {"E2": 4} and not record.get("mark")
    QTest.keyClick(box, Qt.Key.Key_2)
    QTest.keyClick(box, Qt.Key.Key_2)
    assert grades() == {"E2": 2} and not record.get("mark"), "a digit in a grade doesn't mark the photo"
    QTest.keyClick(box, Qt.Key.Key_Backspace)
    assert grades() == {}


def test_only_the_axes_that_decide_are_unfolded(application, four):  # noqa: F811
    window, identities = four
    inspector = window.inspector
    window.judging_button.setChecked(True)
    window.gallery.select([identities[0]], identities[0])
    for task in (TASK, "风景与低照度"):
        window.set_judging_task(task)
        drain(application, window)
        shown = [key for key, row in inspector.axis_rows.items() if row.isVisibleTo(inspector)]
        assert shown == list(TASKS[task].important)
    inspector.axes_toggle.click()
    assert all(row.isVisibleTo(inspector) for row in inspector.axis_rows.values())
    assert window.store.get_setting("axes_shown") is True
    pick(inspector.axis_boxes["E2"], 3)
    assert inspector.metrics.columns[0][1].text() == "1/3" and inspector.metrics.columns[1][1].text() == "1/3"


def pick(box, value):
    """Click the segment as a person would."""
    index = next(i for i, (_, data) in enumerate(box.segments) if data == value)
    QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=box._rects()[index].center().toPoint())


def test_grading_in_the_inspector(application, four, tmp_path):  # noqa: F811
    window, identities = four
    inspector = window.inspector
    window.gallery.select([identities[0]], identities[0])
    drain(application, window)
    assert inspector.state_block.isVisibleTo(inspector) and not inspector.judging_card.isVisibleTo(inspector)
    assert inspector.state_box.currentText().startswith("自动") and "/ 100" not in inspector.state_reason.text()
    window.gallery.grab()
    window.judging_button.setChecked(True)
    drain(application, window)
    assert window.store.get_setting("judging") is True and inspector.judging_card.isVisibleTo(inspector)

    def choose(box, value):
        box.setCurrentIndex(next(i for i in range(box.count()) if box.itemData(i) == value))

    choose(inspector.task_box, "漫展人像")
    assert window.store.get_setting("judging_genre") == "漫展人像"
    record = window.by_id[identities[0]]
    for key, value in (("E1", 0), ("T5", NOT_APPLICABLE), ("E2", UNKNOWN)):
        pick(inspector.axis_boxes[key], value)
        assert inspector.axis_boxes[key].value() == value
    choose(inspector.state_box, "通过")
    expected = {"tasks": {"漫展人像": {"scale": SCALE, "E1": 0, "T5": "na", "E2": "unknown", "state": "通过"}}}
    assert record["judgement"] == expected
    assert {r["id"]: r["judgement"] for r in window.store.records(window.root)}[identities[0]] == expected
    window.gallery.grab()  # paints a tile with a state

    target = tmp_path / "list.csv"
    assert window.write_report(target) == target
    with target.open(encoding="utf-8-sig", newline="") as file:
        row = next(r for r in csv.DictReader(file) if r["交付状态"] == "通过")
    assert row["评价用途"] == "漫展人像" and row["逐项评价"] == "E1=0 E2=? T5=n/a"
    assert (row["重要轴数"], row["重要轴已评"], row["重要轴达成"]) == ("4", "1", "0")

    choose(inspector.task_box, TASK)
    assert inspector.axis_boxes["E1"].value() is None, "grades belong to the task they were made for"
    choose(inspector.task_box, "漫展人像")
    window.compare_selected()
    drain(application, window)
    assert "通过" in window.panels[0].score.text()
    window.show_library()
    inspector.judging_reset.click()
    assert record["judgement"] == {"tasks": {"漫展人像": {"scale": SCALE, "state": "通过"}}}
    choose(inspector.state_box, None)
    assert record["judgement"] == {}
    window.judging_button.setChecked(False)
    assert not inspector.judging_card.isVisibleTo(inspector) and inspector.state_block.isVisibleTo(inspector)


def test_an_earlier_state_can_be_set_back_and_old_levels_cleared(application, four):  # noqa: F811
    window, identities = four
    inspector, record = window.inspector, window.by_id[four[1][0]]
    record["judgement"] = {"A": 3, "state": "不符用途"}
    window.judging_button.setChecked(True)
    window.gallery.select([identities[0]], identities[0])
    drain(application, window)
    assert inspector.state_box.currentData() == "不符用途" and "A3" in inspector.legacy_levels.text()
    inspector.state_box.setCurrentIndex(0)
    assert inspector.state_box.currentData() is None
    assert record["judgement"]["state"] == "不符用途" and record["judgement"]["A"] == 3
    inspector.judging_reset.click()
    assert "A" not in record["judgement"] and record["judgement"]["state"] == "不符用途"


def test_a_library_without_appearance_is_completed_from_its_thumbnails(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_scene(photos / "a.jpg")
    first, _, _ = scanner.scan(photos, tmp_path / "data")
    store = Store(tmp_path / "data")
    store.save_fields(first[0]["id"], {"appearance": {}})
    store.close()
    again, _, _ = scanner.scan(photos, tmp_path / "data", defer=True)
    assert again[0]["deferred"]
    late = {}
    scanner.complete(tmp_path / "data", again, ready=late.__setitem__)
    assert late[first[0]["id"]] == {"appearance": first[0]["appearance"], "deferred": False}
