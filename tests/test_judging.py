"""Dual-track judgement (PHOTO_JUDGING_STANDARD.md) and per-category problem marks."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from test_ui import application, drain, four, make_scene  # noqa: F401  (shared fixtures)

from framesift import appearance, scanner
from framesift.advice import CATEGORIES, CATEGORY_MARKS, CATEGORY_OF
from framesift.judging import (
    GENRES,
    MEASURED,
    genre_for,
    judge,
    technical_label,
    usability_label,
    usability_order,
    usability_role,
)
from framesift.library import Library, problem_categories
from framesift.storage import Store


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


def values(result):
    return {a["key"]: a["value"] for a in result["axes"]}


def test_genre_weights_follow_the_standard_and_the_subject():
    assert all(sum(w) == 100 for w in GENRES.values())
    assert genre_for(photo()) == "航空摄影"
    assert genre_for(photo(primary="动物")) == "鸟类及动物"
    assert genre_for(photo(primary="人物")) == "通用摄影"
    assert genre_for(photo(), "漫展人像") == "漫展人像"


def test_delivery_state_from_the_findings():
    clean = judge(photo())
    assert clean["state"] == "通过" and clean["state_source"] == "自动"
    hard = judge(photo(["missed_focus"]))
    assert hard["state"] == "待复核" and "后期难以补救" in hard["state_reason"]
    assert "不符用途" in hard["state_reason"]  # the program suggests it, the photographer decides
    assert judge(photo(["noise"]))["state"] == "修后复核"
    assert judge(photo(["missing"], primary="人物"))["state"] == "待复核"
    manual = judge(photo(["missed_focus"], judgement={"state": "不符用途"}))
    assert manual["state"] == "不符用途" and manual["state_source"] == "人工"


def test_usability_follows_the_advice():
    def score(*flags, **options):
        return judge(photo(flags, **options))["usability"]

    clean = judge(photo())
    assert (clean["usability"], clean["usable"], clean["costs"], clean["sure"]) == (100, "可直接使用", [], True)
    assert 88 <= score(detail=35.0) < 100, "without findings only detail tells photos apart, and only a little"
    assert score() > score("noise") > score("half", primary="人物") > score("missed_focus") > 40
    assert judge(photo(["noise"]))["usable"] == "可直接使用"
    assert judge(photo(["subject_bright"]))["usable"] == "修后可用", "a RAW file may bring the highlights back"
    # Several names for one failure are one problem, a second kind of problem is another.
    assert score("missed_focus", "soft_subject") >= score("missed_focus") - 15
    assert score("missed_focus", "closed", primary="人物") < score("missed_focus") * 0.5
    ruined = judge(photo(_group={"flags": ["group_soft"], "severe": True, "detail_ratio": 0.4, "size": 5}))
    assert ruined["usability"] < 40 and ruined["usable"] == "不建议使用" and usability_role(ruined) == "red"
    unsure = judge(photo(["blocked"], primary="人物"))
    assert not unsure["sure"] and usability_label(unsure).startswith("≈")
    # What the burst shows to be the setting, or the user has dismissed, is not held against a photo.
    backlit = {"flags": [], "dark": True, "size": 5, "counts": {"subject_dark": 5}}
    assert score("subject_dark", luma=30, _group=backlit) > score("subject_dark", luma=30) + 15
    assert score("cut", dismissed=["cut"]) == 100


def test_a_mostly_black_or_white_frame_is_not_usable():
    def clipped(flag, key, share):
        record = photo()
        record["subject"] = {"primary": "其他", "review": {"flags": []}}
        record["analysis"].update({flag: True, key: share})
        return judge(record)["usability"]

    for flag, key in (("underexposed", "shadow_ratio"), ("overexposed", "highlight_ratio")):
        assert clipped(flag, key, 0.2) > 65 and clipped(flag, key, 0.8) < 25


def test_scenes_without_a_subject_are_judged_as_a_whole():
    scene = photo(primary="其他")
    scene["subject"]["review"] = {"flags": [], "noise": 0.8}
    scene["analysis"]["sharpness"] = 95
    result = judge(scene)
    assert result["missing"] == ["C", "D"] and result["technical"] >= 70 and technical_label(result).startswith("≈")
    soft = judge({**scene, "analysis": {**scene["analysis"], "sharpness": 25, "blur": True}})
    assert values(soft)["A"] <= 35 and soft["technical"] <= 59
    flat = {**scene, "analysis": {**scene["analysis"], "focus_measurable": False}}
    assert usability_label(judge(flat)).startswith("≈"), "nothing measurable is no proof of quality"
    # Some small object in it does not make the photo about that object.
    sun, plane = photo(area=0.002, primary="其他"), photo(area=0.002)
    assert judge(sun)["usability"] >= 85 > 65 > judge(plane)["usability"]


def test_the_photographers_verdict_comes_first():
    ruled_out = judge(photo(judgement={"state": "不符用途"}))
    accepted = judge(photo(["missed_focus"], judgement={"state": "通过"}))
    assert ruled_out["usable"] == "不符用途" and usability_role(ruled_out) == "red"
    assert accepted["usable"] == "可直接使用" and usability_role(accepted) == "green"
    assert usability_order(accepted) < usability_order(ruled_out)


def test_technical_axes_rest_on_measurements():
    clean = judge(photo())
    assert all(70 <= values(clean)[key] <= 95 for key in MEASURED)
    assert values(clean)["E"] is None and values(clean)["F"] is None, "no program score for expression"
    assert values(judge(photo(["missed_focus"])))["A"] == 35
    assert values(judge(photo(detail=30.0)))["A"] < values(judge(photo(detail=45.0)))["A"] < values(clean)["A"]
    assert values(judge(photo(pixels=30)))["A"] is None
    noisy, dark = photo(), photo(luma=45)
    noisy["subject"]["review"]["noise"] = 12.0
    calm = photo()
    calm["subject"]["review"]["noise"] = 0.8
    assert values(judge(noisy))["B"] < values(judge(calm))["B"] and values(judge(dark))["B"] < values(clean)["B"]
    assert values(judge(photo(["cut"])))["C"] == 30 and values(judge(photo(["cut_slight"])))["C"] == 72
    assert values(judge(photo(area=0.002)))["D"] == 35
    assert values(judge(photo(box=(0.0, 0.3, 0.4, 0.7))))["D"] < values(clean)["D"]
    simple, busy = (photo(appearance={"background": b, "light": 0.5, "colourful": 40}) for b in (1.0, 8.0))
    assert values(judge(simple))["D"] > values(judge(busy))["D"]


def test_colour_is_not_judged_on_monochrome_photos():
    def names(colourful):
        axes = judge(photo(appearance={"colourful": colourful}))["axes"]
        return [part["name"] for part in axes[1]["parts"]]

    assert "色彩" in names(40) and "色彩" not in names(1.5)


def test_technical_score_weights_measured_axes_and_reports_gaps():
    first = judge(photo())
    weights = dict(zip("ABCD", GENRES["航空摄影"]))
    expected = sum(values(first)[k] * w for k, w in weights.items()) / sum(weights.values())
    assert first["technical"] == round(expected) and first["overall"] is None and not first["missing"]
    partial = judge(photo(["blocked"], primary="人物"))
    assert partial["missing"] == ["C"] and technical_label(partial).startswith("≈")
    flawed = judge(photo(["missed_focus"], judgement={"B": 4, "C": 4, "D": 4}))
    assert flawed["technical"] == 59 and flawed["limited"] == "焦点与动态" and flawed["tier"] == "有明显缺陷"


def test_entries_of_the_first_standard_still_count():
    # Its worked example (漫展人像): 甲 68.75, 乙 85, now the overall score of all six axes.
    first = judge(photo(judgement=dict(zip("ABCDEF", (4, 3, 3, 3, 2, 2), strict=True))), "漫展人像")
    second = judge(photo(judgement=dict(zip("ABCDEF", (3, 3, 3, 3, 4, 4), strict=True))), "漫展人像")
    assert first["overall"] == pytest.approx(68.8) and second["overall"] == pytest.approx(85)
    assert second["technical"] == 75, "timing and expression do not raise the technical score"
    assert judge(photo(judgement={"genre": "正式合照"}), "航空摄影")["genre"] == "正式合照"


def test_photos_waiting_for_analysis_have_no_score_yet():
    waiting = photo(deferred=True)
    waiting["subject"] = {}
    result = judge(waiting)
    assert result["usability"] is None and result["technical"] is None and "稍后" in result["state_reason"]
    assert judge({"id": "x", "primary": "x.jpg", "error": "x"})["usability"] is None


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


def test_sorting_by_either_score():
    library = Library()
    good = photo(id="good")
    soft = photo(id="soft", detail=36.0)
    broken = photo(["missed_focus"], id="broken")
    out = photo(id="out", judgement={"state": "不符用途"})
    library.set_records([out, broken, soft, good])
    for key in ("usable", "score"):
        assert [r["id"] for r in library._sorted(library.records, key)] == ["good", "soft", "broken", "out"]


def test_scores_are_kept_until_something_they_read_changes():
    library = Library()
    library.set_records([photo()])
    record = library.records[0]
    first = library.scores(record)
    assert library.scores(record) is first
    record["judgement"] = {"state": "不符用途"}
    changed = library.scores(record)
    assert changed["usable"] == "不符用途"
    record["dismissed"] = ["cut"]
    assert library.scores(record) is not changed
    library.judging_genre = "漫展人像"
    assert library.scores(record)["genre"] == "漫展人像"


def test_alternatives_name_the_most_usable_photo_first():
    library = Library()
    library.set_records([photo(["closed"], id="a"), photo(["noise"], id="b"), photo(id="c")])
    library.set_groups([["a", "b", "c"]])
    assert [r["id"] for r in library.peers_without("a", {"closed"})] == ["c", "b"]


def test_usability_is_always_shown_and_the_switch_adds_the_technical_score(application, four):  # noqa: F811
    window, identities = four
    inspector = window.inspector
    window.gallery.select([identities[0]], identities[0])
    drain(application, window)
    assert window.gallery.judge is not None and not window.gallery.show_technical
    assert inspector.usability_value.text().endswith("/ 100") and inspector.usability_row.isVisibleTo(inspector)
    assert not inspector.judging_card.isVisibleTo(inspector) and "可用度" in inspector.basis.text()
    window.gallery.grab()
    window.judging_button.setChecked(True)
    drain(application, window)
    assert window.gallery.show_technical and window.store.get_setting("judging") is True
    assert inspector.judging_card.isVisibleTo(inspector)
    assert inspector.axis_details["B"].text() and "不计入" in inspector.overall_text.text()

    def choose(box, value):
        box.setCurrentIndex(box.findData(value))

    record = window.by_id[identities[0]]
    choose(inspector.axis_boxes["F"], 3)
    choose(inspector.state_box, "通过")
    assert record["judgement"] == {"F": 3, "state": "通过"}
    stored = {r["id"]: r["judgement"] for r in window.store.records(window.root)}
    assert stored[identities[0]] == {"F": 3, "state": "通过"}
    inspector.judging_reset.click()
    assert record["judgement"] == {"state": "通过"}, "the delivery state belongs to the other score"
    choose(inspector.genre_box, "漫展人像")
    assert window.store.get_setting("judging_genre") == "漫展人像" and "漫展人像" in inspector.score_note.text()
    window.gallery.grab()  # paints tiles with both scores
    window.compare_selected()
    drain(application, window)
    assert "可用" in window.panels[0].score.text()
    window.show_library()
    window.judging_button.setChecked(False)
    assert not window.gallery.show_technical and not inspector.judging_card.isVisibleTo(inspector)
    assert inspector.usability_row.isVisibleTo(inspector)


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
