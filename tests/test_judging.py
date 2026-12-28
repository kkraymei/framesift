"""Dual-track judgement (PHOTO_JUDGING_STANDARD.md) and per-category problem marks."""

from __future__ import annotations

import pytest
from test_ui import application, drain, four  # noqa: F401  (shared fixtures)

from frameshift.advice import CATEGORIES, CATEGORY_MARKS, CATEGORY_OF
from frameshift.judging import GENRES, genre_for, judge
from frameshift.library import Library, problem_categories
from frameshift.storage import Store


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


def levels(result):
    return {a["key"]: a["level"] for a in result["axes"]}


def test_genre_weights_follow_the_standard_and_the_subject():
    assert all(sum(w) == 100 for w in GENRES.values())
    assert genre_for(photo()) == "航空摄影"
    assert genre_for(photo(primary="动物")) == "鸟类及动物"
    assert genre_for(photo(primary="人物")) == "通用摄影"
    assert genre_for(photo(), "漫展人像") == "漫展人像"


def test_usability_track_from_the_findings():
    clean = judge(photo())
    assert clean["state"] == "通过" and clean["fixes"] == [] and clean["state_source"] == "自动"
    hard = judge(photo(["missed_focus"]))
    assert hard["state"] == "待复核" and "后期难以补救" in hard["state_reason"] and hard["fixes"]
    assert "不符用途" in hard["state_reason"]  # the program suggests it, the photographer decides
    assert judge(photo(["noise"]))["state"] == "修后复核"
    assert judge(photo(["missing"], primary="人物"))["state"] == "待复核"
    manual = judge(photo(["missed_focus"], judgement={"state": "不符用途"}))
    assert manual["state"] == "不符用途" and manual["state_source"] == "人工"


def test_work_axes_take_only_what_the_evidence_supports():
    assert levels(judge(photo())) == {"A": 3, "B": 3, "C": 3, "D": 3, "E": None, "F": None}
    assert levels(judge(photo(["missed_focus"])))["A"] == 1
    assert levels(judge(photo(["soft_target"])))["A"] == 2
    assert levels(judge(photo(detail=40.0)))["A"] == 2
    assert levels(judge(photo(pixels=30)))["A"] is None
    assert levels(judge(photo(["subject_dark"], luma=30)))["B"] == 1
    assert levels(judge(photo(luma=230)))["B"] == 2
    assert levels(judge(photo(["cut"])))["C"] == 1
    assert levels(judge(photo(["cut_slight"])))["C"] == 2
    assert levels(judge(photo(area=0.002)))["D"] == 1  # too small even after cropping
    assert levels(judge(photo(box=(0.0, 0.3, 0.4, 0.7))))["D"] == 2  # touching the edge
    eyes = [{"eyes": []}]
    assert levels(judge(photo(primary="人物", faces=eyes)))["E"] == 2
    assert levels(judge(photo(["closed"], primary="人物", faces=eyes)))["E"] == 1
    soft = photo(_group={"flags": ["group_soft"], "severe": True, "detail_ratio": 0.4, "size": 5})
    assert levels(judge(soft))["A"] == 0
    assert levels(judge(photo(detail=40.0, _group={"sharpest": True, "detail_ratio": 1.2})))["A"] == 3
    assert all(a["level"] in (None, 0, 1, 2, 3) for a in judge(photo())["axes"])  # never an automatic 4


def test_score_is_weighted_sum_over_four_and_waits_for_unrated_axes():
    auto = judge(photo())
    # 航空摄影 25/15/15/15/20/10; E and F wait, so only an estimate counting them as 2.
    assert auto["score"] is None and auto["missing"] == ["E", "F"]
    assert auto["estimate"] == pytest.approx((3 * 25 + 3 * 15 + 3 * 15 + 3 * 15 + 2 * 20 + 2 * 10) / 4)
    assert auto["tier"].startswith("待补评")
    # The standard's worked example (漫展人像): 甲 68.75, 乙 85.
    first = judge(photo(judgement=dict(zip("ABCDEF", (4, 3, 3, 3, 2, 2), strict=True), state="通过")), "漫展人像")
    second = judge(photo(judgement=dict(zip("ABCDEF", (3, 3, 3, 3, 4, 4), strict=True), state="通过")), "漫展人像")
    assert first["score"] == pytest.approx(68.75) and first["tier"] == "可用备选"
    assert second["score"] == pytest.approx(85) and second["tier"] == "精修优先"
    low = judge(photo(judgement=dict(zip("ABCDEF", (1, 3, 3, 3, 4, 4), strict=True))))
    assert low["tier"] == "有低分项，需复核"
    assert judge(photo(["missed_focus"], judgement={"E": 3, "F": 3}))["tier"] == "待复核"
    assert judge(photo(judgement={"genre": "正式合照"}), "航空摄影")["genre"] == "正式合照"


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


def test_score_sort_puts_usable_and_better_photos_first():
    library = Library()
    good = photo(id="good", judgement={"E": 3, "F": 3})
    plain = photo(id="plain")
    broken = photo(["missed_focus"], id="broken", judgement={"E": 4, "F": 4})
    library.set_records([broken, plain, good])
    assert [r["id"] for r in library._sorted(library.records, "score")] == ["good", "plain", "broken"]


def test_toolbar_toggle_shows_scores_and_saves_manual_levels(application, four):  # noqa: F811
    window, identities = four
    assert window.gallery.judge is None and not window.inspector.judging_card.isVisibleTo(window.inspector)
    window.gallery.select([identities[0]], identities[0])
    window.judging_button.setChecked(True)
    drain(application, window)
    assert window.gallery.judge is not None and window.store.get_setting("judging") is True
    assert window.inspector.judging_card.isVisibleTo(window.inspector)
    box = window.inspector.axis_boxes["F"]
    box.setCurrentIndex(box.findData(3))
    record = window.by_id[identities[0]]
    assert record["judgement"]["F"] == 3
    stored = {r["id"]: r["judgement"] for r in window.store.records(window.root)}
    assert stored[identities[0]] == {"F": 3}
    window.inspector.genre_box.setCurrentIndex(window.inspector.genre_box.findData("漫展人像"))
    assert window.store.get_setting("judging_genre") == "漫展人像"
    assert "漫展人像" in window.inspector.score_tier.text()
    window.gallery.grab()  # paints tiles with the score pill
    window.judging_button.setChecked(False)
    assert window.gallery.judge is None and not window.inspector.judging_card.isVisibleTo(window.inspector)
