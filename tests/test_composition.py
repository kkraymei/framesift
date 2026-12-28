import warnings
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image
from test_ui import application, drain, four  # noqa: F401  (shared fixtures)

from frameshift import composition, scanner
from frameshift.composition import analyse, keys, summary
from frameshift.library import Filters, Library

W, H = 1200, 800


def sky(seed=1):
    return np.full((H, W, 3), 150.0) + np.random.default_rng(seed).normal(0, 2, (H, W, 3))


def picture(values) -> Image.Image:
    return Image.fromarray(np.clip(values, 0, 255).astype(np.uint8))


def plane(box, label="飞机", score=0.9):
    return {"label": label, "score": score, "box": [box[0] / W, box[1] / H, box[2] / W, box[3] / H]}


def types(result) -> dict:
    return {item["key"]: item["detail"] for item in result["types"]}


def test_subject_placement_thirds_centre_and_fill():
    scene = sky()
    cv2.rectangle(scene, (770, 240), (830, 290), (40, 40, 40), -1)
    found = analyse(picture(scene), {"detections": [plane((770, 240, 830, 290))]})
    assert types(found)["thirds"] == "主体位于右上三分点附近"
    assert "space" in types(found) and found["placement"] == "主体位于画面右上"
    assert found["guides"]["grid"] == "thirds" and found["guides"]["point"] == pytest.approx([0.6667, 0.3313], abs=1e-3)
    assert found["aspect"] == "横幅 3:2"

    scene = sky()
    cv2.rectangle(scene, (560, 370), (640, 430), (40, 40, 40), -1)
    centred = analyse(picture(scene), {"detections": [plane((560, 370, 640, 430))]})
    assert "center" in types(centred) and "thirds" not in types(centred)

    scene = sky()
    cv2.rectangle(scene, (100, 60), (1100, 760), (60, 60, 60), -1)
    filled = types(analyse(picture(scene), {"detections": [plane((100, 60, 1100, 760))]}))
    assert filled["fill"] == "主体约占画面 73%" and "center" not in filled and "space" not in filled


def test_low_confidence_detections_are_no_subject():
    scene = sky()
    found = analyse(picture(scene), {"detections": [plane((770, 240, 830, 290), score=0.3)]})
    assert found["placement"] == "" and found["guides"]["point"] is None


def test_lines_horizon_diagonal_verticals_and_convergence():
    scene = sky()
    scene[int(H * 2 / 3):] = 60
    horizon = types(analyse(picture(scene), None))
    assert horizon["horizontal"] == "一条贯穿画面的水平线位于下三分线附近"

    scene = sky()
    cv2.line(scene, (0, H), (W, 0), (30, 30, 30), 12)
    assert types(analyse(picture(scene), None))["diagonal"].startswith("主要线条沿左下→右上方向斜贯画面")

    scene = sky()
    for x in (200, 450, 750, 1000):
        cv2.rectangle(scene, (x, 50), (x + 30, H - 50), (40, 40, 40), -1)
    assert "vertical" in types(analyse(picture(scene), None))

    scene = sky()
    for end in [(0, 800), (300, 800), (900, 800), (1200, 800), (0, 500), (1200, 500)]:
        cv2.line(scene, (600, 320), end, (30, 30, 30), 5)
    found = analyse(picture(scene), None)
    assert types(found)["leading"].endswith("条线条汇聚于画面中央")
    (_, x, y), = found["guides"]["points"]
    assert (x, y) == pytest.approx((0.5, 0.4), abs=0.02)


def test_a_line_along_the_frame_border_is_not_content():
    scene = sky()
    scene[:20] = 30  # a dark band along the top edge
    assert "horizontal" not in types(analyse(picture(scene), None))


def test_nearly_parallel_edges_do_not_become_false_converging_rays():
    # Like an illuminated triangular fixture: two contours of one thick upper edge are
    # almost parallel; an oblique lower edge meets their extensions at the right.  Before
    # direction clustering this produced a false "leading lines" reading.
    scene = sky()
    cv2.line(scene, (150, 40), (1100, 280), (30, 30, 30), 12)
    cv2.line(scene, (150, 85), (1100, 325), (30, 30, 30), 12)
    cv2.line(scene, (300, 560), (1120, 260), (30, 30, 30), 12)
    found = analyse(picture(scene), None)
    assert "leading" not in types(found)
    assert not any(point[0] == "leading" for point in found["guides"]["points"])


def test_three_supported_lines_enclosing_a_triangle_are_described_with_vertices():
    scene = sky()
    corners = np.array([[600, 90], [1050, 650], [170, 640]], np.int32)
    cv2.polylines(scene, [corners], True, (30, 30, 30), 12)
    found = analyse(picture(scene), None)
    assert "triangle" in types(found) and "约占画面" in types(found)["triangle"]
    assert "三角形" in summary({"composition": found})
    assert [line[0] for line in found["guides"]["lines"]].count("triangle") == 3
    points = [point for point in found["guides"]["points"] if point[0] == "triangle"]
    assert len(points) == 3 and all(-0.03 <= x <= 1.03 and -0.03 <= y <= 1.03 for _, x, y in points)
    assert found["measures"] and found["version"] == composition.VERSION


def test_a_four_sided_opening_around_the_subject_is_a_frame_not_just_verticals():
    scene = sky()
    cv2.rectangle(scene, (120, 70), (1080, 730), (45, 45, 45), 26)
    cv2.rectangle(scene, (360, 260), (760, 470), (80, 80, 90), -1)
    found = analyse(picture(scene), {"detections": [plane((480, 320, 720, 450))]})
    assert "frame" in types(found) and "框内约占画面" in types(found)["frame"]
    assert types(found)["frame"].endswith("主体在框内")
    assert [line[0] for line in found["guides"]["lines"]].count("frame") == 4
    assert [point[0] for point in found["guides"]["points"]].count("frame") == 4
    # Parallel poles and one horizon do not enclose an opening.
    grid = sky()
    grid[600:] = 60
    for x in (200, 450, 750, 1000):
        cv2.rectangle(grid, (x, 50), (x + 30, H - 50), (40, 40, 40), -1)
    assert "frame" not in types(analyse(picture(grid), None))


def test_a_long_smooth_s_curve_is_guided_while_straight_shapes_and_circles_are_not():
    scene = sky()
    x = 100 + np.linspace(0, 1000, 61)
    y = 400 + 230 * np.sin(np.linspace(0, 2 * np.pi, 61))
    curve = np.column_stack([x, y]).astype(np.int32)
    drawn = scene.copy()
    cv2.polylines(drawn, [curve], False, (30, 30, 30), 10)
    found = analyse(picture(drawn), None)
    assert "curve" in types(found) and "连续弯曲" in types(found)["curve"]
    guide = [line for line in found["guides"]["lines"] if line[0] == "curve"]
    assert len(guide) == 17 and all(len(line) == 5 for line in guide)
    for name, draw in (
        ("straight", lambda image: cv2.line(image, (100, 700), (1100, 100), (30, 30, 30), 10)),
        ("circle", lambda image: cv2.circle(image, (600, 400), 280, (30, 30, 30), 10)),
        ("rectangle", lambda image: cv2.rectangle(image, (120, 70), (1080, 730), (45, 45, 45), 26)),
    ):
        candidate = scene.copy()
        draw(candidate)
        assert "curve" not in types(analyse(picture(candidate), None)), name


def test_new_composition_types_have_definitions_filter_entries_and_guide_colours():
    from frameshift.viewer import GUIDE_COLOURS

    for key in ("triangle", "frame", "curve"):
        assert key in composition.TYPES and composition.EXPLAIN[key] and key in GUIDE_COLOURS
    assert len(set(GUIDE_COLOURS.values())) >= 8


def test_symmetry_needs_the_frame_mirrored_not_just_the_subject():
    scene = sky()
    cv2.fillPoly(scene, [np.array([[600, 100], [300, 350], [900, 350]])], (60, 60, 60))
    cv2.rectangle(scene, (380, 350), (820, 720), (90, 90, 90), -1)
    cv2.rectangle(scene, (450, 450), (550, 550), (200, 200, 200), -1)
    cv2.rectangle(scene, (650, 450), (750, 550), (200, 200, 200), -1)
    found = analyse(picture(scene), None)
    assert "symmetry" in types(found)
    assert ["symmetry", 0.5, 0.0, 0.5, 1.0] in found["guides"]["lines"]
    shifted = scene.copy()
    cv2.rectangle(shifted, (650, 450), (750, 550), (90, 90, 90), -1)
    cv2.rectangle(shifted, (120, 80), (260, 300), (40, 40, 40), -1)
    assert "symmetry" not in types(analyse(picture(shifted), None))
    # A symmetric fuselage alone in plain sky is a symmetric subject, not a symmetric frame.
    lone = sky()
    cv2.rectangle(lone, (500, 380), (700, 420), (40, 40, 40), -1)
    cv2.rectangle(lone, (580, 330), (620, 470), (40, 40, 40), -1)
    found = types(analyse(picture(lone), {"detections": [plane((500, 330, 700, 470))]}))
    assert "symmetry" not in found and "reflection" not in found


def test_a_reflection_repeats_the_scene_darker_and_softer():
    rng = np.random.default_rng(4)
    above = sky()[: H // 2]
    for _ in range(40):  # a shore line of buildings and trees
        x, y = int(rng.integers(0, W - 60)), int(rng.integers(H // 6, H // 2 - 20))
        width, tone = int(rng.integers(20, 90)), float(rng.integers(20, 120))
        cv2.rectangle(above, (x, y), (x + width, H // 2), (tone, tone, tone), -1)
    below = cv2.GaussianBlur(above[::-1] * 0.7, (0, 0), 1.0)
    found = analyse(picture(np.vstack([above, below])), None)
    assert "reflection" in types(found)
    assert found["measures"]["reflection"] >= composition.REFLECTION_DETAIL
    # Sawtooth bands (slowly brightening, then a sharp drop) line up edge for edge when
    # flipped, but their light and dark run the other way: not a reflection.
    ramp = (np.arange(H) % 400) * 0.4 + 60
    bands = np.repeat(ramp[:, None, None], W, axis=1).repeat(3, axis=2)
    assert "reflection" not in types(analyse(picture(bands), None))


def test_a_formation_is_a_repeated_pattern_along_a_diagonal():
    scene, boxes = sky(), []
    for index in range(5):
        x, y = 250 + index * 170, 600 - index * 100
        cv2.rectangle(scene, (x, y), (x + 60, y + 40), (40, 40, 40), -1)
        boxes.append(plane((x, y, x + 60, y + 40)))
    found = analyse(picture(scene), {"detections": boxes})
    assert found["placement"] == "5 个飞机位于画面中央"
    assert types(found)["pattern"] == "5 个飞机大小相近，重复出现"
    assert types(found)["diagonal"].startswith("5 个飞机沿左下→右上斜线排列")


def test_plain_texture_has_no_lines_and_tiny_images_are_safe():
    rough = cv2.GaussianBlur(np.random.default_rng(2).normal(128, 40, (H, W, 3)), (0, 0), 1.5)
    found = types(analyse(picture(rough), None))
    assert not {"horizontal", "vertical", "diagonal", "leading", "symmetry", "reflection"} & set(found)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        tiny = analyse(Image.new("RGB", (12, 8), (90, 90, 90)), {"detections": [plane((0, 0, 600, 400))]})
    assert tiny["version"] == composition.VERSION and tiny["placement"]


@pytest.mark.parametrize("size, text", [
    ((6000, 4000), "横幅 3:2"), ((4000, 6000), "竖幅 2:3"), ((1000, 1000), "方形 1:1"),
    ((1920, 1080), "横幅 16:9"), ((3000, 1000), "横幅 3.00:1"),
])
def test_aspect_names(size, text):
    assert composition._aspect(*size) == text


def test_safe_analyse_notes_a_failure_instead_of_raising():
    failed = composition.safe_analyse(None, None)
    assert failed["version"] == composition.VERSION and failed["types"] == [] and failed["error"]


def test_refresh_brings_old_caches_up_to_date(monkeypatch):
    image = picture(sky())
    monkeypatch.setattr(scanner, "decode_asset", lambda asset, **kwargs: SimpleNamespace(image=image, metadata={}))
    updates = scanner._refresh(SimpleNamespace(), None, None, {}, {"detections": [plane((770, 240, 830, 290))]}, True)
    assert updates["composition"]["version"] == composition.VERSION
    assert "thirds" in keys(updates)
    assert "composition" not in scanner._refresh(SimpleNamespace(), None, None, {}, {}, False)


def test_filter_and_search_by_composition_type():
    records = [
        {"id": "a", "primary": "a.jpg", "composition": {"types": [{"key": "diagonal", "name": "对角线"}]}},
        {"id": "b", "primary": "b.jpg", "composition": {"types": [{"key": "thirds", "name": "三分法"}]}},
        {"id": "c", "primary": "c.jpg"},
    ]
    library = Library()
    assert [r["id"] for r in records if library.passes(r, Filters(composition="diagonal"))] == ["a"]
    assert [r["id"] for r in records if library.passes(r, Filters(query="三分"))] == ["b"]
    assert summary(records[2]) == "" and keys(records[2]) == set()


def test_inspector_card_filter_and_compare_guides(application, four):  # noqa: F811
    window, identities = four
    assert all(r["composition"]["version"] == composition.VERSION for r in window.records)
    scene = sky()
    cv2.line(scene, (0, H), (W, 0), (30, 30, 30), 12)
    window.by_id[identities[0]]["composition"] = analyse(picture(scene), None)
    window.gallery.select([identities[0]], identities[0])
    drain(application, window)
    inspector = window.inspector
    assert inspector.composition_card.isVisibleTo(inspector)
    assert inspector.composition_frame.text() == "横幅 3:2"
    assert inspector.composition_layout.count() == len(window.by_id[identities[0]]["composition"]["types"])
    window.composition_filter.setCurrentIndex(window.composition_filter.findData("diagonal"))
    assert [i for s in window.gallery.sections for i in s.ids] == [identities[0]]
    window.composition_filter.setCurrentIndex(0)
    window.compare_section(window.gallery.sections[0])
    drain(application, window)
    panel = next(p for p in window.panels if p.record["id"] == identities[0])
    assert panel.view.overlay.pixmap().isNull()
    window.compare.guide_button.setChecked(True)
    assert not panel.view.overlay.pixmap().isNull()
    window.compare.guide_button.setChecked(False)
