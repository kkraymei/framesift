"""Picking in the window: rounds, undo, resuming, selections, overview, exports and rescans."""

from __future__ import annotations

import json

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import drain

from frameshift import app as app_module
from frameshift.app import MainWindow
from frameshift.export_dialog import ExportDialog
from frameshift.models import Asset
from frameshift.rating_export import export_rated_copies
from frameshift.storage import Store


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def library(application, tmp_path):
    """Photos 0–7 form a group, 8–10 another one, 11 and 12 belong to none."""
    photos = tmp_path / "photos"
    photos.mkdir()
    store = Store(tmp_path / "data")
    store.register_root(photos)
    ids = []
    for index in range(13):
        path = photos / f"{index:02d}.jpg"
        Image.new("RGB", (120, 80), (index * 15, 70, 80)).save(path)
        record = Asset((path,), path).as_dict()
        record.update(thumbnail=str(path), source="JPG", error=None, metadata={}, analysis={
            "phash": f"{(1 << index) - 1:016x}", "dhash": "0" * 16, "histogram": [1] * 48, "mean_luma": 128,
            "width": 120, "height": 80, "sharpness": 10 + index, "focus_measurable": True,
        })
        store.save(photos, f"old-{index}", record)
        ids.append(record["id"])
    store.set_setting("last_root", str(photos))
    store.set_setting(f"groups:{photos.resolve()}", [ids[:8], ids[8:11]])
    window = MainWindow(store)
    window.resize(1400, 900)
    window.show()
    application.processEvents()
    try:
        yield window, ids
    finally:
        drain(application, window)
        window.close()


def enter(application, window):
    QTest.keyClick(window.compare, Qt.Key.Key_Return)
    drain(application, window)


def marks(window, ids):
    return [window.by_id[i].get("mark", "") for i in ids]


def activate(window, identity):
    window.activate_panel(next(p for p in window.panels if p.record["id"] == identity))


def test_whole_library_can_be_picked_with_one_key(library, application):
    window, ids = library
    assert window.compare_button.text() == "开始选片" and window.compare_button.isEnabled()
    assert window.inspector.picking_button.isVisible(), "one click leads from the scan to the first group"
    window.inspector.picking_button.click()
    drain(application, window)
    page = window.compare
    assert page.ids() == ids[:4] and "未标记 8" in page.progress_text.text()
    assert page.keep_button.text() == "本轮只留这张" and "另 3 张" in page.effect_text.text()
    activate(window, ids[1])
    enter(application, window)
    assert marks(window, ids[:8]) == ["ignore", "keep", "ignore", "ignore", "", "", "", ""]
    assert page.ids() == ids[:4], "a decision alone does not move on"
    assert "还有 4 张未标记" in window.statusMessage() and "下一组" not in window.statusMessage()
    assert "剩 4 张" in page.advance_button.text()
    enter(application, window)
    assert page.ids() == [ids[1], *ids[4:7]] and page.active_panel.record["id"] == ids[1]
    assert page.panels[0].role.text() == "当前 · 上轮保留"
    activate(window, ids[5])  # a better one replaces the photo kept so far
    enter(application, window)
    assert marks(window, ids[:8]) == ["ignore", "ignore", "ignore", "ignore", "ignore", "keep", "ignore", ""]
    enter(application, window)
    assert page.ids() == [ids[5], ids[7]]
    enter(application, window)
    assert marks(window, ids[:8]).count("keep") == 1 and marks(window, ids[:8]).count("ignore") == 7
    assert page.advance_button.text() == "下一组"
    enter(application, window)
    assert page.ids() == ids[8:11]
    enter(application, window)
    assert page.advance_button.text() == "返回选片结果"
    enter(application, window)
    assert not window.comparing and "挑选完" in window.statusMessage()
    assert window.inspector.detail_name.text() == "相似组已全部挑选"
    assert not window.inspector.picking_button.isVisible()
    assert marks(window, ids[11:]) == ["", ""]


def test_undo_goes_back_round_by_round(library, application):
    window, ids = library
    window.start_culling()
    drain(application, window)
    activate(window, ids[2])
    enter(application, window)
    enter(application, window)
    activate(window, ids[4])
    enter(application, window)
    enter(application, window)
    assert window.compare.ids() == [ids[4], ids[7]]
    window.compare.undo_button.click()
    drain(application, window)
    assert window.compare.ids() == [ids[2], ids[4], ids[5], ids[6]]
    assert window.active_panel.record["id"] == ids[4]
    assert marks(window, ids[:8]) == ["ignore", "ignore", "keep", "ignore", "", "", "", ""]
    # The photo kept in the first round can still be replaced.
    enter(application, window)
    assert window.by_id[ids[2]]["mark"] == "ignore"
    window.undo()
    window.undo()
    drain(application, window)
    assert window.compare.ids() == ids[:4] and window.active_panel.record["id"] == ids[2]
    assert not any(marks(window, ids))
    assert not window.compare.undo_button.isEnabled()
    saved = {r["id"]: r["mark"] for r in window.store.records(window.root)}
    assert not any(saved.values())


def test_marks_set_by_hand_are_kept_unless_asked(library, application):
    window, ids = library
    window.gallery.select([ids[1]])
    window.mark_selected("keep")
    window.gallery.select([])
    window.sidebar.select("similar")
    window.compare_section(window.gallery.sections[0])
    drain(application, window)
    window.compare.toggle_member(window.compare.ids()[-1])
    window.compare.toggle_member(ids[1])
    drain(application, window)
    activate(window, ids[0])
    assert "1 张已有你的标记" in window.compare.effect_text.text()
    window.compare.keep_button.click()
    assert marks(window, ids[:2]) == ["keep", "keep"]
    assert window.compare.protected_button.isVisible()
    window.compare.protected_button.click()
    assert marks(window, ids[:2]) == ["keep", "ignore"]
    assert not window.compare.protected_button.isVisible()
    window.undo()
    assert marks(window, ids[:2]) == ["keep", "keep"]
    # Keeping another one by hand leaves the first choice alone in later decisions too.
    other = next(i for i in window.compare.ids() if window.by_id[i]["mark"] == "ignore")
    activate(window, other)
    window.compare.also_button.click()
    assert window.by_id[other]["mark"] == window.by_id[ids[0]]["mark"] == "keep"


def test_hidden_photos_are_never_marked(library, application):
    window, ids = library
    window.sidebar.select("similar")
    for identity in ids[:5]:
        window.by_id[identity]["rating"] = 3
    window.rating_filter.setCurrentIndex(3)
    window.start_culling()
    drain(application, window)
    assert "3 张被筛选隐藏" in window.compare.effect_text.text()
    for _ in range(4):
        enter(application, window)
    assert not window.comparing
    assert marks(window, ids[:5]).count("ignore") == 4 and marks(window, ids[5:8]) == ["", "", ""]
    assert "还有 2 组未完成" in window.statusMessage()


def test_selection_decides_what_the_toolbar_compares(library, application):
    window, ids = library
    window.sidebar.select("similar")
    button = window.compare_button
    for chosen, text in (([], "开始选片"), (ids[:1], "查看此张"), (ids[:3], "对比所选 3 张"), (ids[:5], "分批对比所选 5 张")):
        window.gallery.select(chosen)
        assert button.text() == text and button.isEnabled()
    window.gallery.select(ids[4:8])
    button.click()
    drain(application, window)
    assert window.compare.ids() == ids[4:8]
    enter(application, window)
    enter(application, window)
    assert window.compare.ids() == [ids[4], *ids[:3]], "the rest of the group is not forgotten"
    window.show_library()
    chosen = [ids[1], ids[2], ids[8], ids[9], ids[11]]
    window.sidebar.select("all")
    window.gallery.select(chosen)
    button.click()
    drain(application, window)
    page = window.compare
    assert page.ids() == chosen[:4] and page.context_ids == chosen and "所选 5 张" in page.progress_text.text()
    for identity in chosen:
        window.mark_selected("review", [window.by_id[identity]])
    assert page.advance_button.text() == "返回照片库"
    enter(application, window)
    assert not window.comparing and window.gallery.selected_ids() == chosen


def test_picking_continues_after_a_restart(library, application):
    window, ids = library
    window.sidebar.select("similar")
    window.compare_section(window.gallery.sections[1])
    drain(application, window)
    window.show_library()
    window.start_culling()  # back to the group opened last
    drain(application, window)
    assert window.compare.ids() == ids[8:11]
    window.compare.skip_button.click()
    drain(application, window)
    activate(window, ids[3])
    enter(application, window)
    again = MainWindow(Store(window.store.directory))
    try:
        assert again.compare_button.text() == "继续选片"
        again.compare_button.click()
        drain(application, again)
        assert again.compare.ids() == [ids[3], *ids[4:7]]
        activate(again, ids[4])
        again.compare.keep_button.click()
        assert again.by_id[ids[3]]["mark"] == "ignore", "still the photo kept so far, not one marked by hand"
    finally:
        drain(application, again)
        again.close()


def test_progress_is_shown_and_can_be_filtered(library, application):
    window, ids = library
    window.sidebar.select("similar")
    gallery = window.gallery

    def state(n):
        return gallery._state_text(gallery._progress(gallery.sections[n]))[0], gallery._action_text(gallery.sections[n])

    assert state(0) == ("尚未挑选", "逐批对比 8 张") and state(1) == ("尚未挑选", "对比 3 张")
    window.mark_selected("ignore", [window.by_id[i] for i in ids[:4]])
    assert state(0) == ("已处理 4/8 张", "继续对比 · 剩 4 张")
    window.mark_selected("keep", [window.by_id[ids[8]]])
    window.mark_selected("ignore", [window.by_id[i] for i in ids[9:11]])
    assert state(1) == ("保留 1 张，忽略 2 张", "重新对比")
    assert "未完成 1 组" in window.subheading.text()
    window.progress_filter.setCurrentIndex(window.progress_filter.findData("open"))
    assert gallery.order() == ids[:8]
    window.progress_filter.setCurrentIndex(window.progress_filter.findData("done"))
    assert gallery.order() == ids[8:11]
    window.mark_selected("review", [window.by_id[ids[9]]])
    window.progress_filter.setCurrentIndex(window.progress_filter.findData("review"))
    assert gallery.order() == ids[8:11] and state(0)[0] == "1 张待检查"
    window.clear_filters()
    assert len(gallery.order()) == 11


def test_measurements_stay_folded_until_asked_for(library, application):
    window, ids = library
    window.gallery.select([ids[7]])
    inspector = window.inspector
    assert not inspector.overview_card.isVisible()
    assert not inspector.expert_body.isVisible()
    assert "第 1／8" in inspector.basis.text()
    inspector.expert_toggle.click()
    assert inspector.expert_body.isVisible() and window.store.get_setting("expert_shown") is True
    window.gallery.select([ids[12]])
    assert not inspector.basis_card.isVisible(), "a single photo has nothing to be compared with"
    window.gallery.select([])
    assert inspector.overview_card.isVisible()
    inspector.overview_links["all"].click()
    assert window.view == "all"


def test_tool_keys_and_enter_in_the_compare_view(library, application):
    window, ids = library
    window.start_culling()
    drain(application, window)
    page = window.compare
    for key, tool in ((Qt.Key.Key_P, page.focus_button), (Qt.Key.Key_G, page.guide_button), (Qt.Key.Key_S, page.sync)):
        before = tool.isChecked()
        QTest.keyClick(page, key)
        assert tool.isChecked() != before
    window.note.setFocus()
    QTest.keyClick(window.note, Qt.Key.Key_Return)
    assert not any(marks(window, ids)), "Return in a note is just a new line"


def test_export_matches_its_preview(library, tmp_path):
    window, ids = library
    dialog = ExportDialog(window, rated=False)
    assert [dialog.photos.itemText(i) for i in range(dialog.photos.count())] == ["当前显示的 13 张", "全部 13 张"]
    assert len(dialog.records()) == 13
    window.mark_selected("keep", [window.by_id[ids[5]]])
    window.gallery.select([ids[0]])
    assert [r["id"] for r in ExportDialog(window, rated=False).records()] == [ids[5]], "kept photos by default"
    window.gallery.select(ids[:2])
    window.rate_selected(4)
    dialog = ExportDialog(window, rated=False)
    assert "2 张" in dialog.preview.text()
    target = tmp_path / "list.json"
    window.write_report(target, "", dialog.records())
    assert len(json.loads(target.read_text(encoding="utf-8"))) == 2
    window.by_id[ids[1]]["error"] = "unreadable"
    dialog = ExportDialog(window, rated=True)
    assert "将复制 1 张照片，共 1 个文件" in dialog.preview.text() and "1 张无法读取" in dialog.preview.text()
    records = [r for r in dialog.records() if not r.get("error")]
    assert export_rated_copies(records, window.root, tmp_path / "copies")["files"] == 1
    window.by_id[ids[1]]["error"] = None


def test_long_rescan_is_announced_and_can_wait(library, application, monkeypatch):
    window, ids = library
    window.mark_selected("keep", [window.by_id[ids[0]]])
    asked = []
    monkeypatch.setattr(app_module, "RESCAN_NOTICE", 5)
    monkeypatch.setattr(app_module, "confirm", lambda parent, title, text, *a, **k: asked.append((title, text)))
    window.store.set_setting("scan_pace:balanced", 60.0)
    window.scan_button.click()
    assert not window.busy and len(window.records) == 13
    assert "13 张" in asked[0][0] and "标记" in asked[0][1] and "13 分钟" in asked[0][1]
    window.open_folder(window.root)
    assert len(asked) == 2 and len(window.records) == 13 and window.by_id[ids[0]]["mark"] == "keep"
    assert len(window.groups) == 2
    monkeypatch.setattr(app_module, "RESCAN_NOTICE", 50)
    window.auto_subject.setChecked(False)
    assert window.start_scan()
    drain(application, window)
    monkeypatch.setattr(app_module, "RESCAN_NOTICE", 5)
    assert window.start_scan(), "nothing to analyse anew: no question"
    drain(application, window)
    assert len(asked) == 2 and window.by_id[ids[0]]["mark"] == "keep"


@pytest.mark.parametrize("width", [1000, 1180, 1500])
def test_nothing_overlaps_in_narrow_windows(library, application, width):
    window, ids = library
    window.resize(width, 760)
    window.sidebar.select("similar")
    application.processEvents()

    def apart(widgets):
        shown = [w for w in widgets if w.isVisible()]
        spots = [(w, w.rect().translated(w.mapTo(window, w.rect().topLeft()))) for w in shown]
        for index, (widget, spot) in enumerate(spots):
            assert spot.width() >= widget.minimumSizeHint().width(), widget
            for other, place in spots[index + 1:]:
                assert not spot.intersects(place), (widget, other)

    apart([window.heading, window.group_controls, window.sort_box, window.filter_toggle, window.studio_button])
    window.start_culling()
    drain(application, window)
    page = window.compare
    apart([page.back_button, page.title, page.prev_group, page.next_group, page.zoom, *page.named_tools, page.full_button])
    apart([page.progress_text, page.undo_button, page.skip_button, page.also_button, page.advance_button, page.keep_button])
    enter(application, window)
    assert "本轮已决定" in page.effect_text.text() and "本轮只留这张" in page.keep_button.toolTip()
    activate(window, ids[2])  # a change of mind in the same round
    enter(application, window)
    assert marks(window, ids[:5]) == ["ignore", "ignore", "keep", "ignore", ""]
