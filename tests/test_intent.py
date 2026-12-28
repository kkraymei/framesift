"""Burst-level intent: repeated findings read as choices, one-off frames as slips."""

from __future__ import annotations

import json

import pytest

from frameshift import afpoint, afsharp
from frameshift.advice import advise
from frameshift.intent import describe, group_intent
from frameshift.library import Filters, Library, clean_preview, flagged
from frameshift.metadata import ev_label, lens_reach
from frameshift.storage import Store

LENS = "FE 70-200mm F2.8 GM OSS II + 2X Teleconverter"


def frame(n, flags=(), detail=50.0, pixels=200, sides=(), area=0.05, meta=None, primary="飞机", problems=()):
    main = {"sides": list(sides), "contact": 0.3} | ({"problems": list(problems)} if problems else {})
    return {
        "id": f"id{n}", "primary": f"E:/DSC{n:04d}.ARW", "raw": f"E:/DSC{n:04d}.ARW", "kind": "RAW",
        "analysis": {"width": 1616, "height": 1080, "sharpness": 40, "focus_measurable": True,
                     "blur": False, "overexposed": False, "underexposed": False,
                     "highlight_ratio": 0, "shadow_ratio": 0},
        "metadata": {"原始像素": "9504 × 6336", "曝光时间": "1/2000", "焦距": "400", "ISO": "100",
                     "镜头": LENS, "拍摄时间": f"2024:11:14 11:03:{10 + n:02d}"} | (meta or {}),
        "subject": {"primary": primary, "review": {
            "flags": list(flags), "area": area, "detail": detail, "subject_pixels": pixels,
            "completeness": {"main": main}, "exposure": {"subject": 30, "background": 150},
        }},
    }


def burst(frames):
    context = group_intent(frames)
    for f in frames:
        f["_group"] = context.get(f["id"])
    return frames


LABELS = {"人物": "人物", "飞机": "飞机", "汽车": "汽车", "动物": "鸟"}


def af_frame(n, sharpness, *, primary="飞机", focal="400", iso="100", area=0.05, side=570,
             point=(0.5, 0.5), measurable=True, directional=None):
    result = frame(n, primary=primary, area=area, meta={"焦距": focal, "ISO": iso})
    result["subject"].update(
        confidence=0.9, main_source="af",
        detections=[{"label": LABELS[primary], "score": 0.9, "box": [0.35, 0.35, 0.65, 0.65]}],
    )
    result["af"] = {"version": afpoint.VERSION, "point": list(point)}
    result["af_patch"] = {
        "version": afsharp.VERSION, "measurable": measurable, "sharpness": sharpness,
        "usable": 4 if measurable else 0, "total": 16, "noise": 1.0, "side": side,
        "width": 9504, "height": 6336,
    }
    if directional is not None:
        result["subject"]["review"]["directional"] = [directional, 30]
    return result


def keys(record):
    return {i["key"]: i for i in advise(record)}


def test_af_point_half_a_stop_softer_than_similar_peers_is_only_a_hint():
    frames = burst([af_frame(0, 30.0)] + [af_frame(n, score) for n, score in ((1, 55.0), (2, 58.0), (3, 60.0))])
    hint = frames[0]["_group"]["af_soft"]
    assert hint["ratio"] == pytest.approx(30 / 58, abs=0.001)
    assert hint["low_stops"] == pytest.approx(0.951, abs=0.002) and hint["compared"] == 3
    assert "对焦点处比同组其他照片软" in describe(frames[0]["_group"])
    assert "52%" in describe(frames[0]["_group"]) and "0.95 档" in describe(frames[0]["_group"])

    item = keys(frames[0])["af_soft"]
    assert item["level"] == "提示" and item["fix"] == ""
    assert "对焦点处比同组其他照片软" in item["title"] and "52%" in item["title"]
    assert "同组像素尺度下的 DSC0003.ARW" in item["suggestion"]
    assert "1:1 放大到对焦点" in item["suggestion"] and "整组都软" in item["suggestion"]
    # A hint does not become a quality problem, filter flag, recommendation veto, or score.
    assert "af_soft" not in flagged(frames[0]) and clean_preview(frames[0])
    assert all("af_soft" not in f["_group"] for f in frames[1:])
    assert "af_soft" not in keys(frames[1])


def test_af_hint_needs_at_least_three_frames_and_half_a_stop():
    pair = burst([af_frame(0, 10.0), af_frame(1, 100.0)])
    assert all("af_soft" not in f["_group"] for f in pair)
    close = burst([af_frame(0, 72.0), af_frame(1, 100.0), af_frame(2, 100.0)])
    assert all("af_soft" not in f["_group"] for f in close), "0.47 stop is below the hint threshold"
    uniform = burst([af_frame(n, score) for n, score in ((0, 40.0), (1, 41.0), (2, 42.0))])
    assert all("af_soft" not in f["_group"] for f in uniform), "an all-soft burst cannot reveal itself"
    measured = burst([af_frame(0, 20.0), af_frame(1, 100.0), af_frame(2, 100.0, measurable=False)])
    assert all("af_soft" not in f["_group"] for f in measured), "only two usable patches"


@pytest.mark.parametrize("difference", [
    {"primary": "动物"}, {"focal": "500"}, {"iso": "400"}, {"area": 0.10}, {"side": 374},
])
def test_af_hint_excludes_frames_with_different_subject_optics_iso_size_or_scale(difference):
    frames = burst([af_frame(0, 20.0), af_frame(1, 100.0), af_frame(2, 101.0, **difference),
                    af_frame(3, 102.0, **difference)])
    assert all("af_soft" not in f["_group"] and "af_soft" not in keys(f) for f in frames)


def test_af_point_must_be_on_the_confident_main_subject():
    off = burst([af_frame(0, 20.0, point=(0.9, 0.9)), af_frame(1, 100.0), af_frame(2, 101.0)])
    assert all("af_soft" not in f["_group"] for f in off)
    uncertain = af_frame(0, 20.0)
    uncertain["subject"]["confidence"] = 0.44
    frames = burst([uncertain, af_frame(1, 100.0), af_frame(2, 101.0)])
    assert all("af_soft" not in f["_group"] for f in frames)


def test_directional_blur_is_named_as_an_alternative_cause():
    frames = burst([af_frame(0, 20.0, directional=0.15), af_frame(1, 100.0), af_frame(2, 101.0)])
    assert frames[0]["_group"]["af_soft"]["directional"]
    item = keys(frames[0])["af_soft"]
    assert "方向性模糊" in item["suggestion"] and "主体运动" in item["suggestion"]


def test_exif_helpers():
    assert lens_reach({"镜头": LENS}) == 400
    assert lens_reach({"镜头": "EF100-400mm f/4.5-5.6L IS II USM +1.4x III"}) == pytest.approx(560)
    assert lens_reach({"镜头": "FE 50mm F1.2 GM"}) == 50
    assert lens_reach({}) is None
    assert (ev_label("-2/3"), ev_label("0.6666667"), ev_label("0"), ev_label("x")) == ("-0.7 EV", "+0.7 EV", "0 EV", None)


def test_the_same_cut_through_a_burst_is_framing_but_a_one_off_is_a_slip():
    framed = burst([frame(n, ["cut"], sides=["left"]) for n in range(4)] + [frame(9)])
    assert "cut" not in flagged(framed[0])
    item = keys(framed[0])["framed"]
    assert item["level"] == "提示" and "4/5" in item["title"]
    assert "整组同样贴边" in describe(framed[0]["_group"])

    slip = burst([frame(0, ["cut"], sides=["left"])] + [frame(n) for n in range(1, 6)])
    assert "cut" in flagged(slip[0])
    assert "同组 6 张中只有 1 张出框" in keys(slip[0])["cut"]["suggestion"]

    heads = burst([frame(n, ["cut"], sides=["top"], primary="人物", problems=["头部出框"]) for n in range(4)])
    assert "cut" in flagged(heads[0])  # a repeated head cut is still a cut


def test_a_frame_much_softer_than_its_burst_is_flagged_with_the_sharpest_peer():
    frames = burst([frame(0, detail=30.0)] + [frame(n, detail=48.0 + n) for n in range(1, 5)])
    assert "group_soft" in flagged(frames[0]) and not clean_preview(frames[0])
    item = keys(frames[0])["group_soft"]
    assert "59%" in item["title"] and "无法挽救" not in item["title"]
    assert "DSC0004.ARW" in item["suggestion"] and item["fix"] == "后期难以补救"
    assert frames[4]["_group"]["sharpest"] and "最清晰" in describe(frames[4]["_group"])
    assert not any("group_soft" in flagged(f) for f in frames[1:])

    severe = burst([frame(0, detail=20.0)] + [frame(n, detail=50.0) for n in range(1, 4)])
    assert "基本无法挽救" in keys(severe[0])["group_soft"]["title"]
    # Already explained by a per-frame finding, different subject size, or too few peers: no extra flag.
    shaken = burst([frame(0, ["shake"], detail=20.0)] + [frame(n, detail=50.0) for n in range(1, 4)])
    assert "group_soft" not in flagged(shaken[0])
    zoomed = burst([frame(0, detail=20.0, pixels=60)] + [frame(n, detail=50.0) for n in range(1, 4)])
    assert "group_soft" not in flagged(zoomed[0])
    pair = burst([frame(0, detail=20.0), frame(1, detail=50.0)])
    assert "group_soft" not in flagged(pair[0])


def test_backlight_through_the_burst_is_the_condition_not_the_frame():
    dark = burst([frame(n, ["subject_dark"]) for n in range(4)])
    item = keys(dark[0])["subject_dark"]
    assert item["level"] == "提示" and "整组逆光（4/4 张）" in item["title"]
    assert "subject_dark" in flagged(dark[0])  # still findable with the exposure filter
    single = burst([frame(0, ["subject_dark"])] + [frame(n) for n in range(1, 4)])
    assert keys(single[0])["subject_dark"]["level"] == "问题"


def test_exposure_bracket_waives_exposure_findings():
    frames = burst([
        frame(0, meta={"曝光补偿": "-1.0 EV"}), frame(1, ["subject_dark"], meta={"曝光补偿": "-2.0 EV"}),
        frame(2, meta={"曝光补偿": "0 EV"}), frame(3, meta={"曝光补偿": "+1.0 EV"}),
    ])
    assert "subject_dark" not in flagged(frames[1])
    item = keys(frames[1])["bracket"]
    assert "-2 EV" in item["title"] and item["level"] == "提示"
    assert "包围曝光 -2～+1 EV" in describe(frames[0]["_group"])


def test_small_subject_advice_knows_the_lens_reach():
    tiny = 0.002
    at_reach = keys(frame(0, area=tiny))["small"]["suggestion"]
    assert "已用到镜头最长端 400mm" in at_reach
    short = keys(frame(0, area=tiny, meta={"焦距": "200"}))["small"]["suggestion"]
    assert "还能拉到 400mm（当前 200mm）" in short and "4.0 倍" in short
    frames = burst([frame(n, area=tiny) for n in range(3)])
    assert "整组 3/3 张都如此" in keys(frames[0])["small"]["title"]
    assert "400mm 已到镜头最长端" in describe(frames[0]["_group"])


def test_summary_mentions_zoom_and_an_odd_subject():
    frames = burst([frame(0, meta={"焦距": "200"}), frame(1), frame(2), frame(3, primary="动物")])
    text = describe(frames[3]["_group"])
    assert "连拍中变焦 200→400mm" in text and "主体：飞机" in text and "本张识别为动物，与同组不同" in text
    assert describe(None) == ""


def test_library_keeps_context_on_group_members_only(tmp_path):
    frames = [frame(0, detail=30.0)] + [frame(n, detail=50.0) for n in range(1, 5)] + [frame(7)]
    library = Library()
    library.set_records(frames)
    library.set_groups([[f"id{n}" for n in range(5)]])
    assert "group_soft" in flagged(library.by_id["id0"]) and "_group" not in library.by_id["id7"]
    section = library._similar_sections(Filters())[0]
    assert section.note.startswith("连拍 4 秒")
    library.split(["id1", "id2", "id3", "id4"])
    assert "_group" not in library.by_id["id0"] and "group_soft" not in flagged(library.by_id["id0"])

    library.set_groups([[f"id{n}" for n in range(5)]])
    replacement = frame(0, detail=50.0)
    library.add_record(replacement)
    assert "group_soft" not in flagged(replacement) and replacement["_group"]["size"] == 5

    store = Store(tmp_path / "data")
    try:
        store.save(tmp_path / "photos", "fp", library.by_id["id1"])
        row = store.db.execute("SELECT record FROM assets WHERE id='id1'").fetchone()[0]
        assert "_group" not in json.loads(row)
    finally:
        store.close()

