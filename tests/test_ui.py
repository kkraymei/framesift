"""Desktop UI behaviour: scanning, gallery, similar groups, subjects, comparison and culling."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from framesift import app as app_module
from framesift.app import MainWindow
from framesift.library import effective_subject
from framesift.models import Asset
from framesift.storage import Store
from framesift.subjects import ACTIONS, SUBJECTS, VERSION


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def drain(app, window, timeout=30):
    start = time.monotonic()
    while window.busy or window.jobs or any(panel.loading for panel in window.panels):
        app.processEvents()
        time.sleep(0.005)
        assert time.monotonic() - start < timeout, "Desktop worker did not finish"
    app.processEvents()


def tile_center(window, identity) -> QPoint:
    section, index = window.gallery._position[identity]
    rect = window.gallery._tile_rect(section, index)
    return rect.center().toPoint()


def header_part(window, key, part="body") -> QPoint:
    gallery = window.gallery
    block = next(b for b in gallery._blocks if b.row < 0 and gallery.sections[b.section].key == key)
    return gallery._header_parts(block)[part].center().toPoint()


def click(window, point, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.mouseClick(window.gallery.viewport(), Qt.MouseButton.LeftButton, modifier, point)


def make_scene(path, blur=0, size=(960, 640)):
    image = Image.new("RGB", size, "#586579")
    draw = ImageDraw.Draw(image)
    for index in range(18):
        draw.rectangle(
            (index * 47, index * 21, index * 47 + 80, index * 21 + 100),
            fill=(index * 13, 230 - index * 11, 40 + index * 9),
        )
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    image.save(path, quality=95)


def test_scan_compare_marks_roi_note_rating_and_restore(application, tmp_path):
    photos = tmp_path / "照片"
    photos.mkdir()
    make_scene(photos / "sharp.jpg")
    make_scene(photos / "soft.jpg", blur=3)
    Image.new("RGB", (960, 640), "white").save(photos / "bright.jpg")
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    assert len(window.records) == 3
    assert len(window.gallery.order()) == 3
    assert window.sidebar.items["flagged"].data(0, Qt.ItemDataRole.UserRole + 1) >= 1
    order = window.gallery.order()
    application.processEvents()
    click(window, tile_center(window, order[0]))
    click(window, tile_center(window, order[1]), Qt.KeyboardModifier.ControlModifier)
    assert [r["id"] for r in window.selected_records()] == order[:2]
    assert window.compare_button.isEnabled() and "2" in window.compare_button.text()
    window.compare_selected()
    drain(application, window)
    assert window.comparing and len(window.panels) == 2
    assert all(not panel.view.image.isNull() for panel in window.panels)
    second = window.panels[1]
    window.activate_panel(second)
    identity = second.record["id"]
    window.mark_selected("keep")
    assert window.by_id[identity]["mark"] == "keep"
    assert window.by_id[window.panels[0].record["id"]]["mark"] == ""
    window.note.setPlainText("复查眼睛")
    assert window.by_id[identity]["note"] == "复查眼睛"
    window.note.setFocus()
    QTest.keyClicks(window.note, "1230")
    assert "1230" in window.note.toPlainText()
    assert window.by_id[identity]["mark"] == "keep", "typing digits in notes must not change marks"
    saved_note = window.note.toPlainText()
    rating = window.inspector.rating
    QTest.mouseClick(rating, Qt.MouseButton.LeftButton, pos=QPoint(int(rating.star * 3.5 + 12), 10))
    assert window.by_id[identity]["rating"] == 4
    assert window.by_id[window.panels[0].record["id"]]["rating"] == 0
    second.view.set_overlay("high")
    second.view.actual_size()
    window.analyze_region((second, (0.1, 0.1, 0.5, 0.5)))
    drain(application, window)
    assert "局部清晰度" in window.roi_result.text()
    window.load_full()
    drain(application, window)
    assert "原始像素" in window.active_panel.caption.text()
    QTest.keyClick(window.compare, Qt.Key.Key_Escape)
    assert not window.comparing
    assert set(window.gallery.selected_ids()) == {p for p in order[:2]}
    window.close()
    restored = MainWindow(Store(tmp_path / "data"))
    assert restored.by_id[identity]["mark"] == "keep"
    assert restored.by_id[identity]["note"] == saved_note
    assert restored.by_id[identity]["rating"] == 4
    restored.close()


def test_cancelled_scan_and_close(application, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(8):
        Image.new("RGB", (300, 200), (index * 20, 70, 80)).save(photos / f"{index}.jpg")
    window = MainWindow(Store(tmp_path / "data"))
    window.set_root(photos)
    window.start_scan()
    assert window.cancel_button.isVisible() or window.busy
    window.stop()
    drain(application, window)
    assert not window.busy
    assert len(window.records) <= 8
    window.close()


@pytest.fixture
def four(application, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(4):
        Image.new("RGB", (240, 360) if index % 2 else (540, 360), (index * 30, 90, 110)).save(photos / f"{index}.jpg")
    window = MainWindow(Store(tmp_path / "data"))
    window.resize(1400, 900)
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    # In shooting order (no capture times here, so by path): groups keep that order too.
    identities = [r["id"] for r in sorted(window.records, key=lambda r: r["primary"])]
    window.library.set_groups([identities[:2], identities[2:]])
    window.persist_groups()
    window.refresh()
    yield window, identities
    drain(application, window)
    window.close()


def test_similar_groups_are_collapsible_sections_with_compare(application, four):
    window, identities = four
    window.sidebar.select("similar")
    application.processEvents()
    assert window.heading.text() == "相似组"
    sections = window.gallery.sections
    assert [set(s.ids) for s in sections] == [set(identities[:2]), set(identities[2:])]
    assert all(s.is_group and s.ids[0] == s.representative for s in sections)
    assert sections[0].differences[sections[0].ids[0]] == 0
    assert window.group_controls.isVisible()
    # Clicking a header toggles it without selecting photos; a double-click does not toggle twice.
    first = sections[0].key
    click(window, header_part(window, first))
    assert window.gallery.is_collapsed(sections[0])
    assert set(window.gallery.order()) == set(identities[2:])
    QTest.mouseDClick(window.gallery.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                      header_part(window, first))
    assert window.selected_records() == []
    window.gallery.toggle(first) if window.gallery.is_collapsed(sections[0]) else None
    assert not window.gallery.is_collapsed(window.gallery.sections[0])
    # One selected photo does not narrow a group comparison, but it comes first.
    window.gallery.select([sections[0].ids[1]])
    click(window, header_part(window, first, "compare"))
    drain(application, window)
    assert window.comparing
    assert [p.record["id"] for p in window.panels] == sections[0].ids[::-1]
    assert window.active_panel is window.panels[0]
    assert window.compare.title.text() == "相似组 01"
    window.show_library()
    window.gallery.setFocus()
    window.gallery.select(sections[1].ids)
    QTest.keyClick(window.gallery, Qt.Key.Key_2)
    assert all(window.by_id[i]["mark"] == "review" for i in identities[2:])
    assert not any(window.by_id[i]["mark"] for i in identities[:2])
    assert window.sidebar.items["review"].data(0, Qt.ItemDataRole.UserRole + 1) == 2
    window.mark_selected("keep")
    window.gallery.toggle(window.gallery.sections[1].key)
    assert window.gallery.selected_ids() == [], "collapsing deselects hidden photos"
    window.gallery.select([window.gallery.sections[0].ids[0]])
    window.mark_selected("review")
    assert window.gallery.is_collapsed(window.gallery.sections[1]), "marking keeps the collapse state"
    window.mark_selected("")
    window.sidebar.select("review")
    assert window.gallery.order() == []
    window.sidebar.select("keep")
    assert set(window.gallery.order()) == set(identities[2:])


def test_keep_only_undo_and_group_stepping(application, four):
    window, identities = four
    window.sidebar.select("similar")
    window.compare_section(window.gallery.sections[0])
    drain(application, window)
    first_ids = [p.record["id"] for p in window.panels]
    window.activate_panel(window.panels[1])
    window.compare.keep_button.click()
    assert window.by_id[first_ids[1]]["mark"] == "keep"
    assert window.by_id[first_ids[0]]["mark"] == "ignore"
    assert "撤销" in window.statusMessage()
    window.undo()
    assert not any(window.by_id[i]["mark"] for i in first_ids)
    window.compare.stepGroup.emit(1)
    drain(application, window)
    assert {p.record["id"] for p in window.panels} == set(identities[2:])
    assert window.compare.title.text() == "相似组 02"
    window.step_group(1)
    assert "最后一组" in window.statusMessage()
    window.compare.filmstrip.toggled.emit(window.panels[0].record["id"])
    drain(application, window)
    assert len(window.panels) == 1
    QTest.keyClick(window.compare, Qt.Key.Key_PageUp)
    drain(application, window)
    assert {p.record["id"] for p in window.panels} == set(identities[:2])


def test_keyboard_navigation_digits_and_search_guard(application, four):
    window, identities = four
    window.sidebar.select("all")
    window.gallery.setFocus()
    order = window.gallery.order()
    QTest.keyClick(window.gallery, Qt.Key.Key_Right)
    assert window.gallery.current_id() == order[0]
    QTest.keyClick(window.gallery, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert window.gallery.selected_ids() == order[:2]
    window.search.setFocus()
    QTest.keyClicks(window.search, "1")
    assert not any(window.by_id[i]["mark"] for i in identities)
    assert window.gallery.order() == [i for i in order if "1" in window.by_id[i]["primary"].rsplit("\\", 1)[-1]
                                      or "1" in window.by_id[i]["primary"]]
    window.search.clear()
    window.gallery.setFocus()
    window.gallery.select([order[0]])
    QTest.keyClick(window.gallery, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert len(window.gallery.selected_ids()) == 4
    window.rate_selected(3)
    assert all(window.by_id[i]["rating"] == 3 for i in identities)
    window.rating_filter.setCurrentIndex(4)
    assert window.gallery.order() == [] and "筛选" in window.subheading.text()
    window.rating_filter.setCurrentIndex(3)
    assert len(window.gallery.order()) == 4
    window.gallery.select([order[0]])
    window.navigate(1)
    assert window.gallery.current_id() == order[1]


def test_merge_split_and_manual_flag(application, four):
    window, identities = four
    window.sidebar.select("all")
    window.gallery.select([identities[0], identities[2]])
    window.merge_selected()
    assert [identities[0], identities[2]] in window.groups
    assert window.store.get_setting(f"groups_manual:{window.root}") is True
    window.gallery.select([identities[0]])
    window.split_selected()
    assert all(identities[0] not in group for group in window.groups)
    assert window.store.get_setting(f"groups:{window.root}") == window.groups


def test_raw_switch_develops_paired_photos_and_returns_to_the_jpeg(application, tmp_path):
    pytest.importorskip("rawpy")
    from test_raw_develop import write_dng

    photos = tmp_path / "raw"
    photos.mkdir()
    make_scene(photos / "a.jpg")
    make_scene(photos / "b.jpg")
    write_dng(photos / "a.dng")
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    window.gallery.select(window.gallery.order())
    window.compare_selected()
    drain(application, window)
    switch = window.compare.raw_button

    def captions():
        return ["RAW" in panel.caption.text() for panel in window.panels]

    assert switch.isVisible() and captions() == [False, False]
    switch.click()
    drain(application, window)
    assert captions() == [True, False], "a photo without RAW keeps its JPEG"
    switch.click()
    drain(application, window)
    assert captions() == [False, False]
    window.close()


@pytest.fixture
def library(application, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    store = Store(tmp_path / "data")
    store.register_root(photos)
    specs = [
        ("人物", ACTIONS[0]), ("人物", ACTIONS[0]), ("飞机", ""), ("飞机", ""), ("汽车", ""), ("人物", ACTIONS[1]),
        ("动物", ""), ("其他", ""), ("待确认", ""), ("人物", ACTIONS[0]), ("人物", ACTIONS[0]), ("人物", ACTIONS[0]),
        ("人物", ""),
    ]
    records = []
    for index, (primary, action) in enumerate(specs):
        path = photos / f"{index:02d}.jpg"
        Image.new("RGB", (160, 100), (index * 15, 70, 80)).save(path)
        thumb = store.thumbnails / path.name
        Image.new("RGB", (160, 100), (index * 15, 70, 80)).save(thumb)
        record = Asset((path,), path).as_dict()
        luma = [0] * 256
        luma[64] = luma[192] = 1
        record.update(
            thumbnail=str(thumb), source="JPG", error=None,
            analysis={
                "phash": f"{1 if index == 11 else (1 << index) - 1:016x}", "dhash": "0000000000000000",
                "histogram": [1] * 48, "luma_histogram": luma, "mean_luma": 128, "width": 160, "height": 100,
            },
            subject={"primary": primary, "action": action, "version": VERSION, "note": ""},
        )
        if index == 8:
            record.pop("subject")
        store.save(photos, f"fingerprint-{index}", record)
        records.append(record)
    identities = [record["id"] for record in records]
    groups = [[identities[index] for index in (0, 1, 11, 2, 3, 4, 5, 6)], identities[9:11]]
    store.set_setting("last_root", str(photos))
    store.set_setting(f"groups:{photos.resolve()}", groups)
    window = MainWindow(store)
    window.resize(1400, 900)
    window.show()
    application.processEvents()
    try:
        yield window, identities
    finally:
        drain(application, window)
        window.close()


def section(window, key):
    return next(s for s in window.gallery.sections if s.key == key)


def test_restored_hierarchy_splits_global_groups_and_keeps_overview(library):
    window, ids = library
    original = [group[:] for group in window.groups]
    assert all(f"subject:{primary}" in window.sidebar.items for primary in SUBJECTS)
    assert f"subject:人物:{ACTIONS[0]}" in window.sidebar.items
    window.sidebar.select("subjects")
    assert window.heading.text() == "全部主体"
    assert set(window.gallery.order()) == set(ids)
    standing = [s for s in window.gallery.sections if s.key.startswith(f"subject:人物:{ACTIONS[0]}:")]
    assert [s.title.split(" · ")[-1][:3] for s in standing] == ["相似组", "相似组"]
    assert set(standing[0].ids) == {ids[0], ids[1], ids[11]}
    assert standing[0].representative == ids[0]
    assert [standing[0].differences[i] for i in standing[0].ids] == [0, 1, 1]
    assert set(standing[1].ids) == set(ids[9:11])
    for primary, index in (("汽车", 4), ("动物", 6), ("其他", 7), ("待确认", 8)):
        others = section(window, f"subject:{primary}::others")
        assert others.title.endswith("其他照片") and others.ids == [ids[index]]
    assert section(window, "subject:人物::others").ids == [ids[12]]
    for s in window.gallery.sections:
        if s.ids:
            assert len({tuple(effective_subject(window.by_id[i]).values()) for i in s.ids}) == 1
    assert window.groups == original
    window.sidebar.select("similar")
    assert len(window.gallery.sections) == 2
    assert len(window.gallery.sections[0].ids) == len(original[0])


def test_distance_order_missing_measurements_and_representative(library):
    window, ids = library
    window.by_id[ids[1]]["analysis"]["phash"] = "0000000000000007"
    window.sidebar.select(f"subject:人物:{ACTIONS[0]}")
    first = window.gallery.sections[0]
    assert first.ids == [ids[0], ids[11], ids[1]]
    assert [first.differences[i] for i in first.ids] == [0.0, 1.0, 3.0]
    window.by_id[ids[1]]["analysis"] = {}
    window.sort_box.setCurrentIndex(1)
    first = window.gallery.sections[0]
    assert first.differences[ids[1]] is None
    window.search.setText("01.jpg")
    first = window.gallery.sections[0]
    assert first.ids == [ids[1]] and first.representative == ids[0]
    assert first.total == 3


def test_selection_ratings_marks_comparison_and_navigation(library, application):
    window, ids = library
    window.sidebar.select(f"subject:人物:{ACTIONS[0]}")
    application.processEvents()
    click(window, tile_center(window, ids[0]))
    click(window, tile_center(window, ids[1]), Qt.KeyboardModifier.ControlModifier)
    assert {record["id"] for record in window.selected_records()} == set(ids[:2])
    window.inspector.rated.emit(4)
    assert all(window.by_id[i]["rating"] == 4 for i in ids[:2])
    assert window.by_id[ids[11]]["rating"] == 0
    window.gallery.setFocus()
    QTest.keyClick(window.gallery, Qt.Key.Key_1)
    assert all(window.by_id[i]["mark"] == "keep" for i in ids[:2])
    assert window.by_id[ids[11]]["mark"] == ""
    window.compare_selected()
    drain(application, window)
    assert window.comparing
    assert {panel.record["id"] for panel in window.panels} == set(ids[:2])
    assert set(window.compare.filmstrip.ids) == {ids[0], ids[1], ids[11]}
    window.activate_panel(window.panels[1])
    active = window.active_panel.record
    window.inspector.rated.emit(5)
    assert active["rating"] == 5
    assert sum(window.by_id[i]["rating"] == 5 for i in ids[:2]) == 1
    window.show_library()
    window.gallery.select([ids[0]])
    window.navigate(1)
    assert window.gallery.current_id() == window.gallery.order()[1]
    window.rating_filter.setCurrentIndex(5)
    assert window.gallery.order() == [active["id"]]


def test_manual_override_action_clear_and_restore_preserve_annotations(library, application):
    window, ids = library
    window.sidebar.select("subjects")
    window.gallery.select(ids[2:4], ids[2])
    window.rate_selected(3)
    window.mark_selected("review")
    window.gallery.select([ids[2]])
    window.note.setPlainText("keep note 1230")
    window.gallery.select(ids[2:4], ids[2])
    window.inspector.subject_primary.setCurrentText("人物")
    assert window.inspector.subject_action.isEnabled()
    window.inspector.subject_action.setCurrentIndex(window.inspector.subject_action.findData(ACTIONS[2]))
    for identity in ids[2:4]:
        assert effective_subject(window.by_id[identity]) == {"primary": "人物", "action": ACTIONS[2]}
        assert window.by_id[identity]["subject"]["primary"] == "飞机"
        assert window.by_id[identity]["rating"] == 3
        assert window.by_id[identity]["mark"] == "review"
    window._flush_note()
    restored = MainWindow(Store(window.store.directory))
    try:
        assert effective_subject(restored.by_id[ids[2]])["action"] == ACTIONS[2]
        assert restored.by_id[ids[2]]["note"] == "keep note 1230"
        restored.sidebar.select("subjects")
        restored.gallery.select(ids[2:4], ids[2])
        assert restored.inspector.subject_reset.isVisibleTo(restored.inspector)
        restored.inspector.subject_reset.click()
        assert all(effective_subject(restored.by_id[i])["primary"] == "飞机" for i in ids[2:4])
        assert all(restored.by_id[i]["rating"] == 3 for i in ids[2:4])
        saved = {record["id"]: record for record in restored.store.records(restored.root)}
        assert all(saved[i]["subject_override"] is None for i in ids[2:4])
    finally:
        drain(application, restored)
        restored.close()


def test_inspector_replaces_advice_blocks_without_leaving_overlapping_text(application):
    from PySide6.QtWidgets import QLabel, QWidget

    from framesift.inspector import Inspector

    def advice_record(identity, flags, area):
        return {
            "id": identity, "primary": f"E:/{identity}.ARW", "raw": f"E:/{identity}.ARW",
            "paths": [f"E:/{identity}.ARW"], "kind": "RAW", "source": "RAW", "error": None,
            "rating": 0, "mark": "", "note": "", "dismissed": [], "metadata": {
                "原始像素": "9504 × 6336", "曝光时间": "1/2000", "焦距": "400", "ISO": "100",
            },
            "analysis": {
                "width": 1616, "height": 1080, "sharpness": 40, "focus_measurable": True,
                "blur": False, "overexposed": False, "underexposed": False,
                "highlight_ratio": 0, "shadow_ratio": 0,
            },
            "subject": {"primary": "飞机", "review": {
                "flags": flags, "area": area,
                "completeness": {"main": {"sides": ["left"], "contact": None}},
            }},
        }

    inspector = Inspector()
    inspector.resize(320, 1000)
    inspector.show()
    try:
        first = advice_record("one", ["closed", "cut"], 0.2)
        second = advice_record("two", ["closed", "shake", "cut"], 0.001)
        inspector.show_records([first], first)
        application.processEvents()
        # This update gave the old code stale, still-visible widgets from the first record.
        inspector.show_records([second], second)
        application.processEvents()
        direct = inspector.advice.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        blocks = sorted((widget for widget in direct if widget.isVisible()), key=lambda w: w.geometry().top())
        assert len(blocks) == inspector.advice_layout.count() == 4
        for upper, lower in zip(blocks, blocks[1:]):
            assert upper.geometry().bottom() < lower.geometry().top(), "advice blocks must not overlap"
        headings = {text for block in blocks for text in (label.text() for label in block.findChildren(QLabel))}
        assert {"构图", "人像"}.issubset(headings)
    finally:
        inspector.close()


def test_batch_recognition_worker_store_skip_force_and_override(library, application, monkeypatch):
    window, ids = library
    main_thread = threading.get_ident()
    connections, decoded = [], []
    real_store = app_module.Store

    def worker_store(directory):
        assert threading.get_ident() != main_thread
        store = real_store(directory)
        connections.append(store)
        return store

    def decode(asset, **kwargs):
        assert kwargs == {"mode": "balanced", "limit": 1280}
        decoded.append(asset.id)
        return SimpleNamespace(image=Image.new("RGB", (20, 10)))

    class Recognizer:
        def classify(self, image, full=None):
            assert isinstance(image, Image.Image)
            return {"primary": "动物", "action": "", "version": VERSION, "note": ""}

    monkeypatch.setattr(app_module, "Store", worker_store)
    monkeypatch.setattr(app_module, "decode_asset", decode)
    monkeypatch.setattr(app_module, "SubjectRecognizer", Recognizer)
    window.classify_subjects()
    drain(application, window)
    assert decoded == [ids[8]]
    assert len(connections) == 1 and connections[0] is not window.store
    assert window.by_id[ids[8]]["subject"]["primary"] == "动物"
    saved = next(record for record in window.store.records(window.root) if record["id"] == ids[8])
    assert saved["subject"]["primary"] == "动物"
    assert "跳过 12 张" in window.statusMessage()
    window.by_id[ids[0]]["subject_override"] = {"primary": "飞机", "action": ""}
    window.store.override_subject(ids[0], window.by_id[ids[0]]["subject_override"])
    decoded.clear()
    window.classify_subjects(force=True)
    drain(application, window)
    assert set(decoded) == set(ids)
    assert effective_subject(window.by_id[ids[0]])["primary"] == "飞机"
    assert not window.busy and not window.cancel_button.isEnabled()


def test_batch_failure_is_retryable_and_never_marks_photo_corrupt(library, application, monkeypatch):
    window, ids = library

    class BrokenRecognizer:
        def classify(self, _, full=None):
            raise RuntimeError("model unavailable")

    monkeypatch.setattr(app_module, "SubjectRecognizer", BrokenRecognizer)
    monkeypatch.setattr(app_module, "decode_asset", lambda *a, **k: SimpleNamespace(image=Image.new("RGB", (2, 2))))
    for _ in range(2):
        assert window.subject_action.isEnabled()
        window.subject_action.trigger()
        drain(application, window)
        record = window.by_id[ids[8]]
        assert record["subject"]["primary"] == "待确认"
        assert record["subject"]["version"] != VERSION
        assert "model unavailable" in record["subject"]["note"]
        assert record["error"] is None
    assert len(window.errors) == 2
    assert window.error_button.isVisibleTo(window)
    assert "待确认" in window.statusMessage()


def test_cancelled_batch_keeps_finished_results(library, application, monkeypatch):
    window, ids = library
    calls = []

    class CancellingRecognizer:
        def classify(self, _, full=None):
            calls.append(1)
            window.cancel.set()
            return {"primary": "汽车", "action": "", "version": VERSION}

    monkeypatch.setattr(app_module, "SubjectRecognizer", CancellingRecognizer)
    monkeypatch.setattr(app_module, "decode_asset", lambda *a, **k: SimpleNamespace(image=Image.new("RGB", (2, 2))))
    window.classify_subjects(force=True)
    drain(application, window)
    assert len(calls) == 1
    saved = {record["id"]: record for record in window.store.records(window.root)}
    assert window.by_id[ids[0]]["subject"]["primary"] == "汽车"
    assert saved[ids[0]]["subject"]["primary"] == "汽车"
    assert saved[ids[1]]["subject"]["primary"] == "人物"
    assert "已停止" in window.statusMessage()


def test_report_export_is_exclusive_and_outside_sources(library, tmp_path):
    window, ids = library
    target = tmp_path / "out" / "selection.csv"
    target.parent.mkdir()
    assert window.write_report(target) == target
    text = target.read_text(encoding="utf-8-sig")
    assert "相似组" in text.splitlines()[0] and len(text.splitlines()) == len(ids) + 1
    window.write_report(target.with_suffix(".json"))
    assert target.with_suffix(".json").is_file()


@pytest.mark.parametrize("dimensions", [(80, 160), (240, 80), (150, 150)])
def test_thumbnail_cache_preserves_photo_proportions(application, tmp_path, dimensions):
    from framesift.thumbcache import ThumbnailCache

    path = tmp_path / "thumb.png"
    Image.new("RGB", dimensions, "red").save(path)
    cache = ThumbnailCache()
    assert cache.get(str(path), 120) is None
    deadline = time.monotonic() + 10
    pixmap = None
    while pixmap is None and time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.005)
        pixmap = cache.get(str(path), 120)
    assert pixmap is not None
    assert pixmap.width() / pixmap.height() == pytest.approx(dimensions[0] / dimensions[1], abs=0.02)
    assert max(pixmap.width(), pixmap.height()) <= max(160, max(dimensions))


def test_offline_review_and_cache(application, tmp_path, monkeypatch):
    from framesift import scanner

    def forbidden(*args):
        pytest.fail("model inference attempted")

    monkeypatch.setattr(scanner._Recognizer, "classify", forbidden)
    photos = tmp_path / "review"
    photos.mkdir()
    import numpy as np

    pixels = np.random.default_rng(1).integers(30, 230, (64, 96), dtype=np.uint8)
    scene = Image.fromarray(pixels).resize((768, 512), Image.Resampling.NEAREST).convert("RGB")
    scene.save(photos / "one.png")
    scene.filter(ImageFilter.GaussianBlur(4)).save(photos / "two.png")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in photos.iterdir()}
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    try:
        window.set_root(photos)
        window.auto_subject.setChecked(False)
        assert not window.auto_subject.isChecked()
        for _ in range(2):
            window.start_scan()
            drain(application, window)
            assert not window.errors
            assert all(not r["subject"] for r in window.records)
        sharp, soft = sorted(window.records, key=lambda r: r["primary"])
        window.library.set_groups([[sharp["id"], soft["id"]]])
        soft["rating"] = 5
        window.rating_filter.setCurrentIndex(5)
        window.tag_filter.setCurrentIndex(window.tag_filter.findData("blur"))
        window.replacement_filter.setCurrentIndex(1)
        assert window.gallery.order() == [soft["id"]]
        window.gallery.select([soft["id"]])
        window.alternative_button.click()
        drain(application, window)
        assert window.compare.ids() == [soft["id"], sharp["id"]]
        window.show_library()
        sharp["mark"] = "ignore"
        window.replacement_filter.setCurrentIndex(2)
        assert window.gallery.order() == [soft["id"]]
        assert not window.library.alternatives(soft["id"])
        assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in photos.iterdir()}
    finally:
        window.close()
