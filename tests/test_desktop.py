"""macOS conventions: shortcut wording, menu bar, trackpad input, folder opening and path guards."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeySequence,
    QNativeGestureEvent,
    QPointingDevice,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog

from frameshift.app import MainWindow
from frameshift.desktop import FolderOpener, keys
from frameshift.discovery import discover
from frameshift.rating_export import export_rated_copies
from frameshift.storage import Store, inside
from frameshift.viewer import PhotoView

macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS behaviour")


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(application, tmp_path):
    created = MainWindow(Store(tmp_path / "data"))
    created.show()
    application.processEvents()
    yield created
    created.close()
    created.deleteLater()
    application.processEvents()


@pytest.fixture
def view(application):
    created = PhotoView()
    created.resize(640, 480)
    created.show()
    picture = QImage(2400, 1600, QImage.Format.Format_RGB888)
    picture.fill(QColor("#659070"))
    created.set_image(picture)
    application.processEvents()
    yield created
    created.close()
    created.deleteLater()


def wheel(view, angle, pixels=(0, 0), phase=Qt.ScrollPhase.NoScrollPhase, modifiers=Qt.KeyboardModifier.NoModifier):
    point = QPointF(view.viewport().rect().center())
    view.wheelEvent(QWheelEvent(point, view.viewport().mapToGlobal(point), QPoint(*pixels), QPoint(*angle),
                                Qt.MouseButton.NoButton, modifiers, phase, False))


def gesture(view, kind, value=0.0):
    point = QPointF(view.viewport().rect().center())
    event = QNativeGestureEvent(kind, QPointingDevice.primaryPointingDevice(), 2, point, point, point, value, QPointF())
    QApplication.sendEvent(view.viewport(), event)


def test_shortcut_wording():
    assert keys("边栏（Ctrl+Alt+S）", True) == "边栏（⌥⌘S）"
    assert keys("Ctrl＋1–5 · Alt+←／→ · 帮助（F1）", True) == "⌘1–5 · ⌥←／→ · 帮助（⌘?）"
    assert keys("按住 Ctrl 或 Shift", True) == "按住 ⌘ 或 Shift"
    assert keys("边栏（Ctrl+Alt+S）", False) == "边栏（Ctrl+Alt+S）"


def test_plain_wheel_zooms_one_step_per_notch(view):
    view.actual_size()
    before = view.transform().m11()
    wheel(view, (0, 120))
    assert view.transform().m11() == pytest.approx(before * 1.2)
    wheel(view, (120, 0))  # sideways only: used to zoom out
    assert view.transform().m11() == pytest.approx(before * 1.2)


def test_trackpad_scroll_pans_without_zooming(view):
    view.actual_size()
    before, x, y = view.transform().m11(), view.horizontalScrollBar().value(), view.verticalScrollBar().value()
    for _ in range(10):
        wheel(view, (-6, -10), (-3, -5), Qt.ScrollPhase.ScrollUpdate)
    assert view.transform().m11() == before
    assert view.horizontalScrollBar().value() == x + 30
    assert view.verticalScrollBar().value() == y + 50


def test_trackpad_scroll_with_command_zooms_in_proportion(view):
    view.actual_size()
    before = view.transform().m11()
    for _ in range(12):
        wheel(view, (0, 10), (0, 5), Qt.ScrollPhase.ScrollUpdate, Qt.KeyboardModifier.ControlModifier)
    assert view.transform().m11() == pytest.approx(before * 1.2)


def test_pinch_zooms_and_double_tap_toggles_fit(view):
    view.actual_size()
    before = view.transform().m11()
    gesture(view, Qt.NativeGestureType.ZoomNativeGesture, 0.1)
    assert view.transform().m11() == pytest.approx(before * 1.1)
    gesture(view, Qt.NativeGestureType.SmartZoomNativeGesture)
    assert view.fit_mode
    gesture(view, Qt.NativeGestureType.SmartZoomNativeGesture)
    assert not view.fit_mode and view.zoom_percent() == pytest.approx(100)


class FileOpen(QEvent):
    def __init__(self, path):
        super().__init__(QEvent.Type.FileOpen)
        self._path = str(path)

    def file(self):
        return self._path


def test_folder_opened_before_the_window_exists_is_kept(application, tmp_path):
    opener, received = FolderOpener(application), []
    try:
        photo = tmp_path / "a.jpg"
        photo.write_bytes(b"")
        assert not opener.eventFilter(application, FileOpen(photo))
        assert opener.eventFilter(application, FileOpen(tmp_path))
        opener.connect_handler(received.append)
        application.processEvents()
        assert received == [tmp_path]
        assert opener.eventFilter(application, FileOpen(tmp_path))
        application.processEvents()
        assert received == [tmp_path, tmp_path]
    finally:
        application.removeEventFilter(opener)


@macos_only
def test_menu_bar_has_no_ambiguous_shortcuts(window):
    menus = {a.text(): a.menu() for a in window.menuBar().actions()}
    assert list(menus) == ["文件", "编辑", "照片", "显示", "窗口", "帮助"]
    shortcuts = [a.shortcut().toString() for m in menus.values() for a in m.actions() if not a.shortcut().isEmpty()]
    shortcuts += [s.key().toString() for s in window.findChildren(QShortcut)]
    assert len(shortcuts) == len(set(shortcuts))
    for sequence in ("Ctrl+O", "Ctrl+R", "Ctrl+Z", "Ctrl+W", "Ctrl+5", "Ctrl+?"):
        assert QKeySequence(sequence).toString() in shortcuts


@macos_only
def test_menu_shortcut_survives_a_menu_opened_while_unavailable(application, window):
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "照片")
    rate = next(a for a in menu.actions() if a.text() == "★★★")
    menu.aboutToShow.emit()
    assert not rate.isEnabled()  # nothing is selected
    menu.aboutToHide.emit()
    assert rate.isEnabled()


@macos_only
def test_menu_leaves_the_library_alone_while_a_dialog_is_open(application, window, monkeypatch):
    calls = []
    monkeypatch.setattr(window, "rate_selected", calls.append)
    actions = {a.text(): a for m in window.menuBar().actions() for a in m.menu().actions()}
    dialog = QDialog(window)
    dialog.open()
    application.processEvents()
    actions["★★★"].trigger()
    assert calls == []
    actions["关闭窗口"].trigger()
    assert not dialog.isVisible() and window.isVisible()
    application.processEvents()
    actions["★★★"].trigger()
    assert calls == [3]


@macos_only
def test_shortcut_reaches_the_window(application, window):
    window.activateWindow()
    QTest.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    application.processEvents()
    assert window.focusWidget() is window.search or window.search.isAncestorOf(window.focusWidget())


@macos_only
def test_first_focus_is_not_the_search_field(application, window, tmp_path):
    assert QApplication.focusWidget() is not window.search
    photos = tmp_path / "photos"
    photos.mkdir()
    window.set_root(photos)
    window.show_library()
    application.processEvents()
    assert QApplication.focusWidget() is window.gallery


@pytest.fixture
def respelled(tmp_path):
    """A photo folder and another spelling of it that the file system treats as the same."""
    folder = tmp_path / "Photos"
    folder.mkdir()
    other = tmp_path / "pHOTOS"
    if not other.is_dir():
        pytest.skip("case-sensitive volume")
    return folder, other


@macos_only
def test_read_only_guard_ignores_folder_spelling(respelled, tmp_path):
    folder, other = respelled
    assert inside(other / "new" / "list.csv", folder)
    assert inside(other, folder)
    assert not inside(tmp_path / "elsewhere" / "list.csv", folder)
    store = Store(tmp_path / "data")
    store.register_root(folder)
    with pytest.raises(ValueError):
        store.assert_export_safe(other / "list.csv")
    store.close()
    with pytest.raises(ValueError, match="overlap"):
        export_rated_copies([], folder, other / "copies")
    assert list(folder.iterdir()) == []


@macos_only
def test_library_packages_are_skipped_unless_chosen(tmp_path):
    package = tmp_path / "照片图库.photoslibrary"
    (package / "originals").mkdir(parents=True)
    for path in (tmp_path / "keep.jpg", package / "originals" / "managed.jpg"):
        Image.new("RGB", (64, 48), "white").save(path)
    assert [a.primary.name for a in discover(tmp_path)] == ["keep.jpg"]
    assert [Path(a.primary).name for a in discover(package)] == ["managed.jpg"]


def test_settings_window_is_modeless_and_follows_the_scan_options(application, window):
    from frameshift.settings import SettingsDialog

    window.show_settings()
    window.show_settings()
    dialogs = window.findChildren(SettingsDialog)
    assert len(dialogs) == 1 and not dialogs[0].isModal()
    dialog = dialogs[0]
    precise = next(a for a in window.mode_group.actions() if a.data() == "precise")
    precise.trigger()
    assert dialog.mode.currentData() is precise
    window.recursive.setChecked(False)
    assert not dialog.findChildren(QCheckBox)[0].isChecked()
    dialog.close()
    application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.recursive.setChecked(True)  # nothing may still refer to the closed window
    next(a for a in window.mode_group.actions() if a.data() == "balanced").trigger()
    assert window.findChild(SettingsDialog) is None


def test_glass_setting_never_leaves_a_see_through_window(application, window, monkeypatch):
    from frameshift import app as app_module
    from frameshift import theme

    assert not theme.theme.glass  # the test platform has no system blur
    monkeypatch.setattr(app_module, "glass_supported", lambda: True)
    monkeypatch.setattr(window.glass, "show", lambda enabled: False)  # the blur could not be created
    window.set_glass(True)
    assert not theme.theme.glass
    monkeypatch.setattr(window.glass, "show", lambda enabled: True)
    window.set_glass(True)
    assert theme.theme.glass and "rgba(" in application.styleSheet()
    window.set_glass(False)
    assert not theme.theme.glass and "rgba(" not in application.styleSheet()
    assert window.store.get_setting("glass") is False


UNREADABLE_THUMBNAILS = """
import sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication
from frameshift.desktop import install_translation
from frameshift.thumbcache import ThumbnailCache

application = QApplication([])
install_translation(application, "zh")
cache = ThumbnailCache()
for path in Path(sys.argv[1]).iterdir():
    cache.get(str(path), 96)
while not cache.idle():
    application.processEvents()
    time.sleep(0.001)
"""


def test_unreadable_images_do_not_block_the_thumbnail_threads(tmp_path):
    # Qt translates the error text inside the thread. While that needed Python, two threads
    # could wait for each other, and the whole program with them.
    for index in range(300):
        (tmp_path / f"{index}.jpg").write_bytes(b"x" * (index % 7 + 1))
    environment = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
                       QT_QPA_PLATFORM="offscreen")
    subprocess.run([sys.executable, "-c", UNREADABLE_THUMBNAILS, str(tmp_path)], env=environment, check=True, timeout=30)
