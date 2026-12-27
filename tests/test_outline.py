"""Toggleable subject outlines in the photo view."""

import numpy as np
from PySide6.QtGui import QImage
from test_ui import application, drain, four  # noqa: F401  (shared fixtures)

from framesift.viewer import (
    OUTLINE_COLOURS,
    OUTLINE_CUT,
    Outline,
    PhotoView,
    draw_outlines,
    outline_subjects,
)

OUTLINE_MAIN = OUTLINE_COLOURS["飞机"]
OUTLINE_OTHER = OUTLINE_COLOURS["其他"]


def sky_with_plane(width=600, height=400):
    rgb = np.full((height, width, 3), 150, np.uint8)
    rgb[190:210, 200:400] = 40  # wings
    rgb[150:250, 290:310] = 40  # fuselage
    return rgb


def detection(box, score=0.9, label="飞机"):
    return {"label": label, "score": score, "box": box}


def test_outline_colours_follow_category_and_mark_main_and_cut_subjects():
    subject = {"detections": [
        detection([0.3, 0.3, 0.7, 0.7]),
        detection([0.05, 0.05, 0.2, 0.2], 0.8, "人物"),
        detection([0.8, 0.4, 1.0, 0.6], 0.7, "卡车"),
        detection([0.5, 0.05, 0.6, 0.15], 0.2),  # too uncertain to outline
        detection([0.4, 0.8, 0.5, 0.9], 0.6, "狗"),
        detection([0.1, 0.6, 0.2, 0.7], 0.6, "雨伞"),
    ]}
    found = outline_subjects(subject)
    assert [item.colour for item in found] == [
        OUTLINE_COLOURS["飞机"], OUTLINE_COLOURS["人物"], OUTLINE_COLOURS["汽车"],
        OUTLINE_COLOURS["动物"],
    ], "the umbrella is a prop here"
    alone = outline_subjects({"detections": [detection([0.1, 0.1, 0.5, 0.5], 0.8, "雨伞")]})
    assert [item.colour for item in alone] == [OUTLINE_COLOURS["其他"]]
    assert [item.main for item in found] == [True, False, False, False]
    assert [item.sides for item in found] == [(), (), ("right",), ()]
    assert len(set(OUTLINE_COLOURS.values()) | {OUTLINE_CUT}) == len(OUTLINE_COLOURS) + 1
    closeup = outline_subjects({"detections": [detection([0.0, 0.0, 1.0, 0.95])]})[0]
    assert closeup.main and closeup.sides == ()
    assert outline_subjects(None) == [] and outline_subjects({}) == []


def test_uncertain_first_detection_is_not_outlined_and_confident_others_remain():
    weak = detection([0.2, 0.2, 0.8, 0.8], score=0.39, label="船")
    assert outline_subjects({"detections": [weak]}) == [], "a low-confidence main guess is not traced"
    later = detection([0.3, 0.3, 0.7, 0.7], score=0.8, label="飞机")
    found = outline_subjects({"detections": [weak, later]})
    assert [item.box for item in found] == [later["box"]]
    assert found[0].main is False, "only the first detection can be the main subject"
    boundary = detection([0.2, 0.2, 0.8, 0.8], score=0.4, label="船")
    assert [item.main for item in outline_subjects({"detections": [boundary]})] == [True]


def test_cut_subject_gets_a_red_bar_on_the_cut_edge():
    rgb = np.random.default_rng(3).integers(0, 255, (400, 600, 3), dtype=np.uint8)
    overlay = np.zeros((400, 600, 4), np.uint8)
    draw_outlines(overlay, rgb, [Outline([0.5, 0.25, 1.0, 0.75], OUTLINE_MAIN, True, ("right",))])
    drawn = overlay[:, :, 3] > 0
    top_edge = drawn[100, 320:580]
    assert top_edge.any() and not top_edge.all(), "the cut subject's box is dashed too"
    red = (overlay[:, :, 0] == OUTLINE_CUT[0]) & (overlay[:, :, 1] == OUTLINE_CUT[1])
    assert red[150:250, 596:600].all(), "a red bar marks the right frame edge"
    assert not red[:, :580].any()
    whole = np.zeros((400, 600, 4), np.uint8)
    draw_outlines(whole, rgb, [Outline([0.5, 0.25, 0.9, 0.75], OUTLINE_MAIN, True)])
    assert not ((whole[:, :, 0] == OUTLINE_CUT[0]) & (whole[:, :, 1] == OUTLINE_CUT[1])).any()


def stroke_width(overlay, colour, row):
    """Widest run of ``colour`` across the horizontal edge near ``row`` (taken through a dash)."""
    h, w = overlay.shape[:2]
    near = (np.abs(overlay[:, :, :3].astype(int) - colour[:3]).sum(axis=2) < 90) & (overlay[:, :, 3] > 0)
    return int(near[row - 10:row + 10, w // 3:2 * w // 3].sum(axis=0).max())


def test_outlines_are_thin_dashes_scaled_to_the_photo():
    rgb = np.random.default_rng(5).integers(0, 255, (1200, 1800, 3), dtype=np.uint8)
    widths = {}
    for main in (False, True):
        overlay = np.zeros((1200, 1800, 4), np.uint8)
        draw_outlines(overlay, rgb, [Outline([0.25, 0.25, 0.75, 0.75], OUTLINE_MAIN, main)])
        widths[main] = stroke_width(overlay, OUTLINE_MAIN, 300)
        edge = overlay[300, 500:1300, 3] > 0
        runs = np.diff(np.flatnonzero(np.diff(np.r_[0, edge.astype(int), 0])))[::2]
        assert 0.3 < edge.mean() < 0.9, "dashes and gaps alternate"
        assert len(runs) >= 30 and np.median(runs) <= 1800 / 120 + 6, "dash length follows the photo size"
    assert 2 <= widths[False] < widths[True] <= 6, "thin lines, the dominant subject's a little heavier"


def test_main_subject_stroke_is_heavier():
    rgb = np.random.default_rng(4).integers(0, 255, (400, 600, 3), dtype=np.uint8)
    widths = []
    for main in (False, True):
        overlay = np.zeros((400, 600, 4), np.uint8)
        draw_outlines(overlay, rgb, [Outline([0.25, 0.25, 0.75, 0.75], OUTLINE_OTHER, main)])
        widths.append(stroke_width(overlay, OUTLINE_OTHER, 100))
    assert widths[1] > widths[0]


def test_plain_background_gets_a_silhouette_outside_the_subject():
    rgb = sky_with_plane()
    overlay = np.zeros((*rgb.shape[:2], 4), np.uint8)
    draw_outlines(overlay, rgb, [([0.333, 0.375, 0.667, 0.625], OUTLINE_MAIN)])
    drawn = overlay[:, :, 3] > 0
    assert drawn.any()
    assert not drawn[200, 300] and not drawn[195:205, 220:380].any(), "the subject itself stays visible"
    assert drawn[185:189, 220:280].any(), "the stroke hugs the wing, not the whole box"
    assert not drawn[155:180, 210:280].any(), "empty box corners are not outlined"
    assert not drawn[:100].any() and not drawn[300:].any()


def test_cluttered_background_falls_back_to_the_box():
    rgb = np.random.default_rng(2).integers(0, 255, (400, 600, 3), dtype=np.uint8)
    overlay = np.zeros((400, 600, 4), np.uint8)
    draw_outlines(overlay, rgb, [([0.25, 0.25, 0.75, 0.75], OUTLINE_OTHER)])
    drawn = overlay[:, :, 3] > 0
    for row in (drawn[100, 150:450], drawn[299, 150:450], drawn[100:300, 150], drawn[100:300, 449]):
        assert 0.3 < row.mean() < 0.9, "the box is traced in dashes"
    assert not drawn[150:250, 200:400].any()


def test_photo_view_overlay_only_when_outlines_are_requested(application):  # noqa: F811
    view = PhotoView()
    rgb = sky_with_plane()
    image = QImage(rgb.tobytes(), rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QImage.Format.Format_RGB888).copy()
    view.set_image(image)
    view.set_overlay("none")
    assert view.overlay.pixmap().isNull()
    view.set_overlay("none", outlines=[([0.333, 0.375, 0.667, 0.625], OUTLINE_MAIN)])
    assert not view.overlay.pixmap().isNull()
    view.set_overlay("none", outlines=[])
    assert view.overlay.pixmap().isNull()


def test_compare_toggle_draws_and_clears_outlines(application, four):  # noqa: F811
    window, identities = four
    window.gallery.select(identities[:2])
    window.compare_selected()
    drain(application, window)
    assert window.comparing
    for panel in window.panels:
        panel.record["subject"] = {"detections": [detection([0.2, 0.2, 0.8, 0.8])]}
    assert not window.compare.outline_button.isChecked()
    window.compare.outline_button.setChecked(True)
    assert all(not panel.view.overlay.pixmap().isNull() for panel in window.panels)
    window.compare.outline_button.setChecked(False)
    assert all(panel.view.overlay.pixmap().isNull() for panel in window.panels)
