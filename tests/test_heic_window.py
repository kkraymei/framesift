"""The converter window: collecting, options, results, undo and closing."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pillow_heif")

from PIL import Image
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from test_heic import BLUE, GREEN, RED, color_of, outputs, snapshot, solid
from test_i18n import CHINESE, texts
from test_ui import drain

from frameshift import heic_window, i18n
from frameshift.app import MainWindow, reopen
from frameshift.heic_window import file_size
from frameshift.storage import Store


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main(application, tmp_path):
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    yield window
    if not window.replaced:
        window.close()
        drain(application, window)


@pytest.fixture
def photos(tmp_path):
    folder = tmp_path / "photos"
    solid(folder / "a.bmp", RED)
    solid(folder / "a.png", GREEN)
    solid(folder / "sub" / "b.png", BLUE)
    return folder


@pytest.fixture
def converter(application, main, photos):
    main.open_converter([photos])
    drain(application, main)
    return main.converter


def names(window):
    return [photo.text() for photo in window.photos()]


def states(window):
    return {photo.text(): photo.state for photo in window.photos()}


def test_converts_next_to_the_originals(application, main, converter, photos):
    before = snapshot(photos)
    assert names(converter) == ["a.bmp", "a.png", "b.png"]
    QTest.keyClick(converter.list, Qt.Key.Key_Return)
    assert converter.converting and not converter.files_button.isEnabled()
    drain(application, main)
    assert converter.phase == "finished" and converter.result_title.text() == "已转换 3 张照片"
    assert outputs(photos) == {"a.HEIC": RED, "a (2).HEIC": GREEN}
    assert outputs(photos / "sub") == {"b.HEIC": BLUE}
    assert "存为 a (2).HEIC" in converter.photos()[1].detail
    after = snapshot(photos)
    assert {name: after[name] for name in before} == before
    QTest.keyClick(converter.done_button, Qt.Key.Key_Return)
    assert converter.phase == "ready" and not names(converter)

    main.open_converter([photos])  # the same window, and the files now exist
    drain(application, main)
    converter.convert()
    drain(application, main)
    assert set(states(converter).values()) == {"skipped"} and converter.result_title.text() == "已转换 0 张照片"
    assert snapshot(photos) == after


def test_folder_size_and_replacing(application, main, converter, photos, tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(out))
    converter.output_box.setCurrentIndex(converter.output_box.count() - 1)
    converter._output_chosen(0)
    assert converter.output == out and main.store.get_setting("heic_output") == str(out)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")  # cancelled: nothing changes
    converter.output_box.setCurrentIndex(converter.output_box.count() - 1)
    converter._output_chosen(0)
    assert converter.output == out and converter.output_box.currentData() == str(out)
    Image.new("RGB", (900, 600), RED).save(photos / "a.bmp")
    solid(tmp_path / "old.png", BLUE).rename(out / "a大.HEIC")
    converter.size_box.setCurrentIndex(1)
    converter.replace.setChecked(True)
    converter.convert()
    drain(application, main)
    assert outputs(out) == {"a大.HEIC": RED, "a大 (2).HEIC": GREEN, "b大.HEIC": BLUE}

    converter.close()
    main.open_converter()
    renewed = main.converter
    assert renewed is not converter and renewed.output == out  # the folder is remembered
    assert renewed.size_box.currentData() == "actual" and not renewed.replace.isChecked()  # these are not
    renewed.output_box.setCurrentIndex(0)
    renewed._output_chosen(0)
    assert renewed.output is None and main.store.get_setting("heic_output") is None


def test_failed_photos_stay_for_another_try(application, main, converter, photos):
    broken = photos / "c.jpg"
    broken.write_text("not an image")
    converter.add([broken, photos / "a.png"])
    drain(application, main)
    assert names(converter) == ["a.bmp", "a.png", "b.png", "c.jpg"]  # known photos are not added twice
    converter.convert()
    drain(application, main)
    assert "1 张未能转换" in converter.result_detail.text()
    converter.clear_finished()
    assert names(converter) == ["c.jpg"] and converter.photos()[0].detail == "无法识别这张图片"
    solid(photos / "good.png", RED).replace(broken)
    converter.convert()
    drain(application, main)
    assert color_of(photos / "c.HEIC") == RED


def test_removing_and_undoing(application, main, converter):
    converter.photos()[1].setSelected(True)
    assert converter.convert_button.text() == "全部转换"
    QTest.keyClick(converter.list, Qt.Key.Key_Delete)
    assert names(converter) == ["a.bmp", "b.png"] and not converter.undo_button.isHidden()
    converter.clear()
    assert not names(converter) and not converter.convert_button.isEnabled()
    converter.undo()
    converter.undo()
    assert names(converter) == ["a.bmp", "a.png", "b.png"] and converter.undo_button.isHidden()


def test_dropping_and_unsupported_files(application, main, photos, tmp_path):
    main.open_converter()
    (tmp_path / "note.txt").write_text("")
    data = QMimeData()
    for path, message in ((tmp_path / "note.txt", "没有找到支持的照片"), (photos, "")):
        data.setUrls([QUrl.fromLocalFile(str(path))])
        main.converter.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                                            Qt.KeyboardModifier.NoModifier))
        drain(application, main)
        assert main.converter.message.text() == message
    assert len(names(main.converter)) == 3


def test_stopping_keeps_the_rest(application, main, converter, photos, monkeypatch):
    monkeypatch.setattr(heic_window, "convert_photos",
                        lambda *a, **k: heic_window_convert(*a, **{**k, "jobs": 1}))
    converter.convert()
    converter.reject()  # Escape
    assert converter.cancel.is_set() and converter.isVisible()
    drain(application, main)
    assert converter.phase == "finished" and converter.result_title.text().startswith("已取消")
    left = [name for name, state in states(converter).items() if state == "waiting"]
    converter.clear_finished()
    assert names(converter) == left and left


heic_window_convert = heic_window.convert_photos


def test_closing_while_converting_asks_first(application, main, converter, photos, monkeypatch):
    answers = [False, True]
    monkeypatch.setattr(heic_window, "confirm", lambda *_, **__: answers.pop(0))
    converter.convert()
    assert main.converting
    assert not main.close() and main.isVisible() and converter.isVisible() and not converter.cancel.is_set()
    main.choose_language("en")  # would rebuild the window in the middle of the work
    assert main.store.get_setting("language") is None
    assert converter.close() and main.converter is None and converter.cancel.is_set()
    drain(application, main)
    assert not [path for path in photos.rglob("*.tmp")]
    assert main.isVisible() and not answers


def test_language(application, main, converter):
    i18n.use("en")
    try:
        renewed = reopen(main)
        drain(application, renewed)
        assert names(renewed.converter) == ["a.bmp", "a.png", "b.png"]  # the list survives the switch
        renewed.converter.photos()[0].setSelected(True)
        assert not {text for text in texts(renewed.converter) if CHINESE.search(text)}
        renewed.converter.convert()
        drain(application, renewed)
        assert renewed.converter.result_title.text() == "Converted 3 photos"
        assert not {text for text in texts(renewed.converter) if CHINESE.search(text)}
        renewed.close()
    finally:
        i18n.use("zh")


def test_file_sizes():
    assert [file_size(n) for n in (0, 999, 1_234, 1_250_000, 45_600_000, 999_600_000, 2_500_000_000)] == [
        "0 KB", "1 KB", "1 KB", "1.2 MB", "46 MB", "1.0 GB", "2.5 GB"]


def test_command_line_of_the_app(photos, tmp_path):
    environment = dict(os.environ, PYTHONPATH=str(Path(heic_window.__file__).parents[1]), PYTHONIOENCODING="utf-8",
                       QT_QPA_PLATFORM="offscreen", FRAMESHIFT_LANGUAGE="en")

    def start(*arguments):
        return subprocess.run([sys.executable, "-m", "frameshift", *map(str, arguments)], env=environment,
                              capture_output=True, text=True, encoding="utf-8", timeout=90)

    result = start("--heic", photos, "-o", tmp_path / "out")
    assert result.returncode == 0 and "Done: 2 converted" in result.stdout, result.stderr
    # Photos dropped on the icon open the converter, and are not converted before being asked to.
    result = start("--smoke-test", "--data-dir", tmp_path / "other", photos / "a.bmp", photos / "a.png")
    assert result.returncode == 0, result.stderr
    assert not outputs(photos)
