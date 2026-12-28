"""Subject completeness, subject exposure, blur causes and categorised advice."""

from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from frameshift import advice, review
from frameshift.advice import advise, crop_plan, dynamic_flags
from frameshift.library import Filters, Library, clean_preview, flagged

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def sky(width=640, height=427, shade=150):
    rng = np.random.default_rng(1)
    base = np.full((height, width, 3), shade, np.float32) + rng.normal(0, 1.5, (height, width, 3))
    return np.clip(base, 0, 255).astype(np.uint8)


def plane(rgb, box, shade=40):
    """A dark aircraft-like cross filling the normalized box (wings across, fuselage along)."""
    h, w = rgb.shape[:2]
    left, top, right, bottom = (np.array(box) * [w, h, w, h]).astype(int)
    cy, cx = (top + bottom) // 2, (left + right) // 2
    rgb[cy - max(2, (bottom - top) // 10) : cy + max(2, (bottom - top) // 10), left:right] = shade
    rgb[top:bottom, cx - max(3, (right - left) // 12) : cx + max(3, (right - left) // 12)] = shade
    return rgb


def subject(box, label="飞机", others=(), primary="飞机", keypoints=None):
    detections = [{"label": label, "score": 0.9, "box": list(box)}]
    detections += [{"label": label, "score": 0.8, "box": list(b)} for b in others]
    result = {"primary": primary, "labels": [label], "detections": detections, "confidence": 0.9}
    if keypoints is not None:
        result["keypoints"] = keypoints
    return result


def test_touching_and_contact_measure_how_much_outline_is_on_the_border():
    assert review.touching([0.0, 0.2, 0.5, 1.0]) == ["left", "bottom"]
    assert review.touching([0.1, 0.1, 0.9, 0.9]) == []
    mask = np.zeros((40, 100), bool)
    mask[18:22, :] = True  # thin wing reaching the left border
    mask[5:35, 60:70] = True
    assert review.contact(mask, ["left"]) == pytest.approx(4 / 30, abs=0.01)


def test_wingtip_out_of_frame_is_slight_and_a_chopped_fuselage_is_a_cut():
    rgb = plane(sky(), [-0.10, 0.3, 0.35, 0.7])  # wings past the left edge
    report, flags = review.completeness(rgb, subject([0.0, 0.3, 0.35, 0.7]))
    assert flags == ["cut_slight"] and report["main"]["contact"] < review.SLIGHT_CONTACT
    rgb = sky()
    rgb[:, :] = 150
    rgb[100:330, 0:220] = 40  # solid body running into the left edge
    report, flags = review.completeness(rgb, subject([0.0, 0.234, 0.344, 0.773]))
    assert flags == ["cut"] and report["main"]["contact"] > 0.5 and report["main"]["sides"] == ["left"]


def test_closeup_and_busy_background_and_formation_members():
    report, flags = review.completeness(sky(), subject([0.0, 0.0, 1.0, 0.95]))
    assert report["main"]["closeup"] and flags == []
    busy = np.random.default_rng(3).integers(0, 255, (427, 640, 3), dtype=np.uint8)
    report, flags = review.completeness(busy, subject([0.0, 0.3, 0.4, 0.7]))
    assert flags == ["cut"] and report["main"]["contact"] is None
    rgb = plane(plane(sky(), [0.4, 0.4, 0.6, 0.6]), [0.9, 0.1, 1.05, 0.2])
    report, flags = review.completeness(rgb, subject([0.4, 0.4, 0.6, 0.6], others=[[0.9, 0.1, 1.0, 0.2]]))
    assert flags == ["member_cut"] and report["members"][0]["sides"] == ["right"]


def keypoints(**overrides):
    points = [[0.5, 0.1 + 0.05 * i, 0.9] for i in range(17)]
    for index, value in overrides.items():
        points[int(index[1:])] = value
    return points


def body(lowest, **overrides):
    """A standing person: face 0.10, shoulders 0.22, elbows 0.36, wrists 0.48, hips 0.52,
    knees 0.72, ankles 0.92; parts below ``lowest`` are invisible (score 0.1)."""
    rows = {0: 0.10, 1: 0.09, 2: 0.09, 3: 0.10, 4: 0.10, 5: 0.22, 6: 0.22, 7: 0.36, 8: 0.36,
            9: 0.48, 10: 0.48, 11: 0.52, 12: 0.52, 13: 0.72, 14: 0.72, 15: 0.92, 16: 0.92}
    xs = {i: (0.45 if i % 2 else 0.55) for i in range(17)}
    points = [[xs[i], rows[i], 0.9 if rows[i] <= lowest else 0.1] for i in range(17)]
    for index, value in overrides.items():
        points[int(index[1:])] = value
    return points


def scaled(points, bottom):
    """The same person cropped so the frame's bottom edge sits at ``bottom`` (old coordinates)."""
    return [[x, y / bottom, score if y <= bottom else 0.1] for x, y, score in points]


@pytest.mark.parametrize(("bottom", "framing", "cuts", "joints"), [
    (0.97, "全身", [], []),
    (0.935, "全身", [], ["在脚踝处裁切"]),
    (0.84, "全身", ["脚部出框（全身没拍全）"], []),
    (0.75, "七分身", [], ["在膝盖处裁切"]),
    (0.63, "七分身", [], []),
    (0.54, "七分身", [], ["在胯部裁切"]),
    (0.45, "半身", [], []),
    (0.30, "近景", [], []),
])
def test_person_framing_tells_deliberate_shot_types_from_incomplete_ones(bottom, framing, cuts, joints):
    found = review.person_framing(scaled(body(1.0), bottom), ["bottom"])
    assert found == {"framing": framing, "cuts": cuts, "joints": joints}


def test_person_framing_top_and_side_cuts():
    close = [[0.5, 0.4, 0.9] if i < 5 else [0.5, 1.0, 0.1] for i in range(17)]
    assert review.person_framing(close, ["bottom"])["framing"] == "特写"
    gone = body(1.0, **{f"k{i}": [0.5, 0.0, 0.1] for i in range(5)})
    assert review.person_framing(gone, ["top"])["cuts"] == ["头部出框"]
    pinned = body(1.0, k0=[0.5, 0.005, 0.84], k1=[0.5, 0.0, 0.1], k2=[0.5, 0.0, 0.1])
    assert review.person_framing(pinned, ["top"])["cuts"] == ["头部出框"]
    assert review.person_framing(body(1.0), ["top"])["cuts"] == []  # hair touching the top is fine
    half = body(1.0, k5=[0.08, 0.22, 0.9], k6=[0.0, 0.0, 0.1], k11=[0.1, 0.52, 0.9], k12=[0.0, 0.0, 0.1])
    assert review.person_framing(half, ["left"])["cuts"] == ["身体左侧出框"]
    wrist = body(1.0, k9=[0.01, 0.5, 0.9])
    assert review.person_framing(wrist, ["left"]) == {"framing": "全身", "cuts": [], "joints": ["手部出框"]}
    assert review.person_framing(None, ["left"]) is None
    feet_near = scaled(body(1.0), 0.935)
    assert review.person_framing(feet_near, ["bottom"], strict=[])["joints"] == []


def test_completeness_accepts_a_waist_up_portrait_but_flags_cut_feet():
    rgb = sky()
    portrait = subject([0.3, 0.1, 0.7, 0.985], label="人物", primary="人物", keypoints=scaled(body(1.0), 0.45))
    report, flags = review.completeness(rgb, portrait)
    assert flags == [] and report["main"]["framing"] == "半身" and report["main"]["sides"] == ["bottom"]
    feet = subject([0.3, 0.1, 0.7, 1.0], label="人物", primary="人物", keypoints=scaled(body(1.0), 0.84))
    report, flags = review.completeness(rgb, feet)
    assert flags == ["cut"] and report["main"]["problems"] == ["脚部出框（全身没拍全）"]
    unknown = subject([0.3, 0.1, 0.7, 1.0], label="人物", primary="人物")
    report, flags = review.completeness(rgb, unknown)
    assert flags == ["cut"] and report["main"]["framing_unknown"]


def test_advice_names_the_shot_type_or_why_it_cannot():
    portrait = record(area=0.3, review_extra={"completeness": {"main": {
        "sides": ["bottom"], "framing": "半身", "problems": []}}})
    item = next(i for i in advise(portrait) if i["category"] == "完整性")
    assert item["key"] == "framing" and "半身" in item["title"] and item["fix"] == advice.NOTHING
    feet = record(["cut"], area=0.3, review_extra={"completeness": {"main": {
        "sides": ["bottom"], "framing": "全身", "problems": ["脚部出框（全身没拍全）"]}}})
    item = next(i for i in advise(feet) if i["key"] == "cut")
    assert item["title"] == "人物脚部出框（全身没拍全）" and item["fix"] == advice.HARD
    unknown = record(["cut"], area=0.3, review_extra={"completeness": {"main": {
        "sides": ["bottom"], "framing_unknown": True, "contact": None}}})
    assert "缺少姿态关键点" in next(i for i in advise(unknown) if i["key"] == "cut")["title"]


def test_directional_sharpness_tells_a_streak_from_a_straight_sharp_edge():
    scene = cv2.cvtColor(textured(1, (320, 240)), cv2.COLOR_RGB2GRAY)
    assert review.directional(scene)[0] > 0.5
    assert review.directional(cv2.GaussianBlur(scene, (0, 0), 4))[0] > 0.5
    ratio, angle = review.directional(streak(scene))
    assert ratio < review.MOTION_RATIO and angle == 0
    bar = np.full((200, 300), 150, np.uint8)
    bar[90:110, 20:280] = 40
    assert review.directional(bar)[0] > review.MOTION_RATIO
    assert review.directional(np.full((50, 50), 128, np.uint8)) is None


def test_enrich_flags_a_silhouette_but_not_a_normally_exposed_grey_jet():
    rgb = plane(sky(shade=170), [0.3, 0.3, 0.7, 0.7], shade=15)
    result = subject([0.3, 0.3, 0.7, 0.7])
    review.enrich(Image.fromarray(rgb), result)
    assert "subject_dark" in result["review"]["flags"]
    assert result["review"]["exposure"]["outline"]
    rgb = plane(sky(shade=170), [0.3, 0.3, 0.7, 0.7], shade=95)
    result = subject([0.3, 0.3, 0.7, 0.7])
    review.enrich(Image.fromarray(rgb), result)
    assert "subject_dark" not in result["review"]["flags"]


def textured(seed, size):
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 255, (size[1] // 8, size[0] // 8, 3), dtype=np.uint8)
    return cv2.resize(noise, size, interpolation=cv2.INTER_NEAREST)


def streak(image, length=25):
    kernel = np.zeros((length, length), np.float32)
    kernel[length // 2, :] = 1 / length
    return cv2.filter2D(image, -1, kernel)


def test_blur_cause_separates_subject_motion_camera_shake_and_missed_focus():
    box = [0.35, 0.35, 0.65, 0.65]
    scene = textured(1, (640, 427))
    h, w = scene.shape[:2]
    y0, y1, x0, x1 = int(0.35 * h), int(0.65 * h), int(0.35 * w), int(0.65 * w)

    moving = scene.copy()
    moving[y0:y1, x0:x1] = streak(scene)[y0:y1, x0:x1]
    shaken = streak(scene)
    defocused = scene.copy()
    defocused[y0:y1, x0:x1] = cv2.GaussianBlur(scene, (0, 0), 4)[y0:y1, x0:x1]
    found = {}
    for name, image in (("moving", moving), ("shaken", shaken), ("defocused", defocused)):
        result = subject(box, primary="其他", label="其他")
        result["labels"] = ["其他"]
        _enrich_without_faces(image, result)
        found[name] = set(result["review"]["flags"])
    assert "motion_blur" in found["moving"]
    assert "shake" in found["shaken"]
    assert "missed_focus" in found["defocused"]
    # The same soft subject on open sky has no focus reference.
    flat = plane(sky(), [0.35, 0.35, 0.65, 0.65])
    flat[y0:y1, x0:x1] = cv2.GaussianBlur(scene, (0, 0), 4)[y0:y1, x0:x1]
    result = subject(box, primary="其他", label="其他")
    result["labels"] = ["其他"]
    _enrich_without_faces(flat, result)
    assert "missed_focus" not in result["review"]["flags"]


def _enrich_without_faces(image, result):
    original = review.faces
    review.faces = lambda rgb, full=None: []
    try:
        review.enrich(Image.fromarray(image), result)
    finally:
        review.faces = original


def test_small_subjects_get_no_sharpness_verdict():
    rgb = plane(sky(), [0.48, 0.48, 0.52, 0.52])
    result = subject([0.48, 0.48, 0.52, 0.52])
    review.enrich(Image.fromarray(rgb), result)
    flags = set(result["review"]["flags"])
    assert not flags & {"motion_blur", "shake", "missed_focus", "soft_subject", "soft_target"}
    assert result["review"]["subject_pixels"] < 48


def record(flags=(), area=0.05, size="9504 × 6336", meta=None, review_extra=None, **analysis):
    item = {
        "id": "a", "primary": "E:/DSC0001.ARW", "raw": "E:/DSC0001.ARW",
        "analysis": {"width": 1616, "height": 1080, "sharpness": 40, "focus_measurable": True,
                     "blur": False, "overexposed": False, "underexposed": False,
                     "highlight_ratio": 0, "shadow_ratio": 0} | analysis,
        "metadata": {"原始像素": size, "曝光时间": "1/2000", "焦距": "400", "ISO": "100"} | (meta or {}),
        "subject": {"primary": "飞机", "review": {"flags": list(flags), "area": area} | (review_extra or {})},
    }
    return item


def test_crop_plan_uses_the_original_pixel_count():
    share, left = crop_plan(record(area=0.01))
    assert share == 0.01 and left == pytest.approx(60.2 * 0.09, rel=0.02)
    assert dynamic_flags(record(area=0.01)) == []
    assert dynamic_flags(record(area=0.004)) == ["small"]
    assert "small" in flagged(record(area=0.004))
    assert crop_plan(record(area=0.2)) is None
    closeup = record(area=0.01, review_extra={"completeness": {"main": {"closeup": True}}})
    assert crop_plan(closeup) is None
    titles = [i["title"] for i in advise(record(area=0.01)) if i["category"] == "构图"]
    assert titles and "可裁切" in titles[0]


def test_advice_explains_cuts_with_amount_side_and_a_better_frame():
    item = record(["cut"], review_extra={"completeness": {"main": {"sides": ["top"], "contact": 0.33}}})
    better = [{"primary": "E:/DSC0002.ARW"}]
    found = advise(item, peers=lambda keys: better if "cut" in keys else [])
    cut = next(i for i in found if i["key"] == "cut")
    assert cut["category"] == "完整性" and "顶部" in cut["title"] and "33%" in cut["title"]
    assert "DSC0002.ARW" in cut["suggestion"] and cut["fix"] == advice.HARD


def test_shutter_speed_is_checked_against_focal_length_and_resolution():
    slow = record(meta={"曝光时间": "1/320"}, area=0.2)
    item = next(i for i in advise(slow) if i["key"] == "slow_shutter")
    assert "1/320 秒" in item["title"] and "1/800 秒" in item["title"] and "1.3 档" in item["title"]
    assert item["level"] == "提示"
    for fine in ("1/2000", "1/500"):  # 1/500 is within a stop of 1/800: no hint
        assert not [i for i in advise(record(meta={"曝光时间": fine}, area=0.2)) if i["key"] == "slow_shutter"]
    low_res = record(meta={"曝光时间": "1/250"}, size="6000 × 4000", area=0.2)
    assert not [i for i in advise(low_res) if i["key"] == "slow_shutter"]
    shaken = record(["shake", "soft_subject"], meta={"曝光时间": "1/320"}, area=0.2)
    keys = [i["key"] for i in advise(shaken)]
    assert "shake" in keys and "slow_shutter" not in keys and "soft_subject" not in keys


def test_exposure_advice_separates_subject_and_background():
    sky_only = record(area=0.2, overexposed=True, review_extra={"exposure": {"subject": 80, "high": 0.0}})
    item = next(i for i in advise(sky_only) if i["key"] == "overexposed")
    assert "背景" in item["title"] and item["fix"] == advice.NOTHING
    dark = record(["subject_dark"], area=0.2, review_extra={"exposure": {"subject": 30, "background": 150}})
    item = next(i for i in advise(dark) if i["key"] == "subject_dark")
    assert "档" in item["title"] and "RAW" in item["fix"] and "+" in item["suggestion"]
    dim = record(area=0.2, review_extra={"exposure": {"subject": 52, "background": 145}})
    item = next(i for i in advise(dim) if i["key"] == "subject_dim")
    assert item["level"] == "提示" and item["fix"] == advice.FIXABLE


def test_categories_come_in_order_and_errors_give_no_advice():
    item = record(["closed", "cut", "noise"], meta={"ISO": "12800"}, area=0.2,
                  review_extra={"completeness": {"main": {"sides": ["left"], "contact": None}}})
    categories = [i["category"] for i in advise(item)]
    assert categories == sorted(categories, key=advice.CATEGORIES.index)
    assert "ISO 12800" in next(i["title"] for i in advise(item) if i["key"] == "noise")
    assert advise({"id": "x", "error": "broken", "analysis": {}}) == []


def test_library_filters_by_category_and_finds_better_frames_in_the_group():
    cut = record(["cut"], area=0.2) | {"id": "cut", "primary": "E:/A.ARW"}
    clean = record([], area=0.2) | {"id": "clean", "primary": "E:/B.ARW"}
    slight = record(["cut_slight"], area=0.2) | {"id": "slight", "primary": "E:/C.ARW"}
    library = Library()
    library.set_records([cut, clean, slight])
    library.set_groups([["clean", "cut", "slight"]])
    assert library.passes(cut, Filters(tag="cat:完整性"))
    assert not library.passes(clean, Filters(tag="cat:完整性"))
    assert {r["id"] for r in library.peers_without("cut", {"cut"})} == {"clean", "slight"}
    assert [r["id"] for r in library.peers_without("cut", {"cut", "cut_slight"})] == ["clean"]
    assert clean_preview(slight) == clean_preview(clean)


@pytest.mark.skipif(not (ARTIFACTS / "Sony-a7III.ARW").is_file(), reason="RAW sample not present")
def test_raw_preview_reports_the_sensor_pixel_size():
    from frameshift.decoder import decode_asset
    from frameshift.models import Asset

    path = ARTIFACTS / "Sony-a7III.ARW"
    decoded = decode_asset(Asset((path,), path, path), mode="balanced", limit=1280)
    width, height = (int(v) for v in decoded.metadata["原始像素"].split(" × "))
    assert width * height > 20e6 and (width >= height) == (decoded.image.width >= decoded.image.height)


def test_inspector_text_lists_categories_with_fix_and_suggestion():
    from frameshift.inspector import advice_text

    item = record(["cut", "noise"], meta={"ISO": "12800"}, area=0.2,
                  review_extra={"completeness": {"main": {"sides": ["left"], "contact": 0.4}}})
    text = advice_text(advise(item))
    lines = text.splitlines()
    assert lines[0] == "完整性" and lines[1].startswith("• 主体左侧被画面裁切")
    assert "后期难以补救" in lines[2] and "清晰度" in lines
    assert advice_text([]) == ""


def test_refresh_adds_the_raw_pixel_size_to_old_caches(monkeypatch):
    from types import SimpleNamespace

    from frameshift import scanner

    decoded = SimpleNamespace(image=Image.new("RGB", (64, 48)), metadata={"原始像素": "9504 × 6336"})
    monkeypatch.setattr(scanner, "decode_asset", lambda asset, **kwargs: decoded)
    recognizer = SimpleNamespace(classify=lambda image, full=None: {"primary": "飞机"})
    asset = SimpleNamespace()
    updates = scanner._refresh(asset, recognizer, None, {"相机": "ILCE-7RM5"})
    assert updates["metadata"] == {"相机": "ILCE-7RM5", "原始像素": "9504 × 6336"}
    assert "metadata" not in scanner._refresh(asset, recognizer, None, {"原始像素": "1 × 1"})
