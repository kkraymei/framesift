"""Interface languages: catalog coverage, text assembled by the analysis, and switching."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QMenu, QTableWidget, QWidget
from test_ui import drain, make_scene

import framesift
from framesift import i18n
from framesift.app import MainWindow, reopen
from framesift.english import CATALOG
from framesift.settings import HelpDialog, SettingsDialog
from framesift.storage import Store
from framesift.studio import Studio

CHINESE = re.compile(r"[\u3400-\u9fff]")
FIELD = re.compile(r"\{(\d+)[^}]*\}")
SOURCES = sorted(Path(framesift.__file__).parent.glob("*.py"))


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def english():
    i18n.use("en")
    yield
    i18n.use("zh")


def test_every_fixed_interface_text_has_an_english_entry():
    missing = []
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and CHINESE.search(first.value) and first.value not in CATALOG:
                    missing.append(f"{path.name}:{node.lineno} {first.value}")
    assert not missing, "\n".join(missing)


def test_catalog_entries_use_the_same_values_and_no_chinese():
    for source, target in CATALOG.items():
        assert not CHINESE.search(target), source
        assert set(FIELD.findall(source)) == set(FIELD.findall(target)), source


@pytest.mark.parametrize(("source", "expected"), [
    ("人物", "Person"),
    ("站立 · 相似组 03", "Standing · Group 03"),
    ("连拍 3 秒 · 主体：飞机 · 400mm 已到镜头最长端", "Burst of 3 s · Subject: aircraft · 400 mm is the longest end of the lens"),
    ("主体位于左三分线上，主体位于上三分线上", "Subject on the left third line, subject on the upper third line"),
    ("4 个人物位于画面下方", "4 × person at the bottom of the frame"),
    ("4 个人物位于画面中央", "4 × person at the center of the frame"),
    ("人物脚部出框", "Person: feet outside the frame"),
    ("画面左上 · 落在主要主体（飞机）上", "Upper left of the frame · On the main subject (aircraft)"),
    ("约 2.1 米 · 景深约 2.0–2.1 米（共 12 厘米，估算）", "About 2.1 m · Depth of field about 2.0–2.1 m (12 cm in total, estimate)"),
    ("疑似主体运动模糊、机身抖动", "Possible subject motion blur, camera shake"),
    ("检测不确定（主体在预览中仅约 30 像素，无法从预览判断是否清晰），先人工查证",
     "Detection is unsure (the subject is only about 30 pixels in the preview, too small to judge sharpness). "
     "Check it yourself first"),
    ("RuntimeError: 未安装 RAW 解码支持。请安装 rawpy，或使用配对 JPEG。",
     "RuntimeError: RAW decoding is not installed. Install rawpy, or use the paired JPEG."),
    ("用“原始像素”复核。同组有 1 张没有此问题，可改用 人物、飞机.jpg。",
     "Check with Original Pixels. 1 photo in this group doesn’t have this problem. Try 人物、飞机.jpg."),
    ("拖影方向比 0.60", "Streak ratio 0.60"),
    ("达成 0.60.jpg", "达成 0.60.jpg"),
    ("完全未知的文字", "完全未知的文字"),
    ("plain text", "plain text"),
])
def test_finished_text_is_translated(english, source, expected):
    assert i18n.say(source) == expected


def test_plural_and_source_language(english):
    assert i18n.tr("{0} 张照片", 1) == "1 photo"
    assert i18n.tr("{0} 张照片", 2) == "2 photos"
    i18n.use("zh")
    assert i18n.tr("{0} 张照片", 1) == "1 张照片"
    assert i18n.say("人物") == "人物"


def test_language_choice_order(monkeypatch):
    monkeypatch.setattr(i18n, "system_language", lambda: "en")
    monkeypatch.setenv("FRAMESIFT_LANGUAGE", "zh")
    assert i18n.resolve(None, None) == "zh"
    assert i18n.resolve("en", "zh") == "en"
    assert i18n.resolve(None, "system") == "en"  # chosen in Settings, so it beats the variable
    monkeypatch.delenv("FRAMESIFT_LANGUAGE")
    assert i18n.resolve(None, None) == "en"


@pytest.fixture
def library(application, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_scene(photos / "a.jpg")
    make_scene(photos / "b.jpg", blur=3)
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    yield window
    if not window.replaced:
        window.close()


def texts(widget: QWidget):
    """Everything a widget and its children show, tooltips and menus included."""
    for child in (widget, *widget.findChildren(QWidget)):
        yield child.toolTip()
        yield child.accessibleName()
        if isinstance(child, QComboBox):
            yield from (child.itemText(i) for i in range(child.count()))
        elif isinstance(child, QTableWidget):
            yield from (child.horizontalHeaderItem(i).text() for i in range(child.columnCount()))
            yield from (cell.text() for r in range(child.rowCount()) for c in range(child.columnCount())
                        if (cell := child.item(r, c)))
        elif isinstance(child, QLineEdit):
            yield child.placeholderText()
        elif isinstance(child, QLabel) or hasattr(child, "text") and callable(child.text):
            yield child.text()
        if isinstance(child, QMenu):
            yield child.title()
            yield from (text for a in child.actions() for text in (a.text(), a.toolTip()))
    yield widget.windowTitle()


def test_english_interface_shows_no_chinese(library, application, english):
    window = reopen(library)
    window.judging_button.setChecked(True)
    try:
        def check(widget, where):
            left = {t for t in texts(widget) if CHINESE.search(t)} - {"简体中文"}
            assert not left, (where, left)

        ids = window.gallery.order()
        for view in window.sidebar.items:
            window.sidebar.select(view)
        assert not [t for item in window.sidebar.items.values() if CHINESE.search(t := item.text(0))]
        window.sidebar.select("all")
        for identity in ids:
            window.gallery.select([identity])
            check(window, "library")
        window.gallery.select(ids)
        check(window, "several photos")
        window.compare_selected()
        drain(application, window)
        check(window, "compare")
        window.mark_selected("keep")
        window.rate_selected(3)
        window.undo()
        check(window, "after undo")
        window.show_library()
        for dialog in (SettingsDialog(window), HelpDialog(window), Studio(window)):
            check(dialog, type(dialog).__name__)
            dialog.close()
    finally:
        window.judging_button.setChecked(False)
        window.close()


def test_switching_language_keeps_view_and_selection(library, application):
    window = library
    changed = []
    window.languageChanged.connect(lambda: changed.append(True))
    window.sidebar.select("flagged")
    window.sidebar.select("all")
    chosen = window.gallery.order()[1:]
    window.gallery.select(chosen)
    window.choose_language("zh")  # already Chinese: remembered, nothing to rebuild
    assert not changed
    window.choose_language("en")
    assert changed and window.store.get_setting("language") == "en"
    i18n.use("en")
    try:
        renewed = reopen(window)
        assert window.replaced and not window.isVisible()
        assert renewed.gallery.selected_ids() == chosen
        assert renewed.heading.text() == "All Photos"
        assert [r["id"] for r in renewed.records] == [r["id"] for r in window.records]
        renewed.close()
    finally:
        i18n.use("zh")


def test_english_search_finds_composition_and_saved_data_stays_chinese(library, english):
    record = library.records[0]
    assert record["subject"]["primary"] in ("人物", "飞机", "汽车", "动物", "其他", "待确认")
    record["composition"] = {"types": [{"key": "thirds", "name": "三分法", "detail": ""}]}
    for query in ("rule of thirds", "三分法"):
        library.search.setText(query)
        assert record["id"] in library.gallery.order()
    library.search.clear()


def test_text_from_qt_follows_the_language(application, english):
    from PySide6.QtCore import QCoreApplication

    from framesift.desktop import install_translation

    def shown():
        return [QCoreApplication.translate(*text) for text in (
            ("MAC_APPLICATION_MENU", "Preferences…"), ("MAC_APPLICATION_MENU", "Quit %1"), ("QPlatformTheme", "Cancel"),
        )]

    try:
        install_translation(application, "en")
        assert shown() == ["Settings…", "Quit %1", "Cancel"]
        i18n.use("zh")
        install_translation(application, "zh")
        assert shown() == ["设置…", "退出 %1", "取消"]
        install_translation(application, "zh")
        assert len([t for t in shown() if t == "设置…"]) == 1
    finally:
        install_translation(application, "en")
