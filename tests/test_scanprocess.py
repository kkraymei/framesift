"""The scan in its own process, and what keeps the window responsive while it runs."""

import os
import sqlite3
import threading

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication
from test_ui import drain, make_scene

from framesift import scanner, scanprocess
from framesift.app import MainWindow
from framesift.discovery import discover
from framesift.library import Library
from framesift.models import path_id
from framesift.storage import Store


@pytest.fixture
def child(monkeypatch):
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")

    def no_fallback(*_args, **_kwargs):
        raise AssertionError("the scan ran in this process")

    monkeypatch.setattr(scanner, "scan", no_fallback)


def pictures(folder, count):
    folder.mkdir()
    for number in range(count):
        Image.new("RGB", (400, 300), (number * 15 % 250, 60, 90)).save(folder / f"{number:02}.jpg")
    return folder


def run(photos, data, cancel=None, ready=lambda _: None, progress=lambda *_: None):
    return scanprocess.run(photos, data, "fast", True, cancel or threading.Event(), progress, ready, 1.0, False)


def test_a_child_process_gives_the_same_results(tmp_path, monkeypatch):
    photos = pictures(tmp_path / "照片", 6)
    (photos / "broken.jpg").write_bytes(b"no picture")
    expected, errors, _ = scanner.scan(photos, tmp_path / "here", "fast", recognize=False)
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")
    monkeypatch.setattr(scanner, "scan", None)
    arrived, steps = [], []
    records, child_errors, stopped = run(photos, tmp_path / "there", ready=arrived.extend, progress=lambda *s: steps.append(s))
    for record in expected + records:
        record.pop("thumbnail")
    assert records == expected and child_errors == errors and len(errors) == 1 and not stopped
    assert [id(r) for r in arrived] == [id(r) for r in records], "the window keeps what it was shown"
    assert steps[-1][:2] == (7, 7)


def test_stopping_the_child_keeps_finished_photos(tmp_path, child):
    photos, cancel = pictures(tmp_path / "photos", 60), threading.Event()
    records, _, stopped = run(photos, tmp_path / "data", cancel, ready=lambda _: cancel.set())
    assert stopped and 0 < len(records) < 60
    store = Store(tmp_path / "data")
    assert len(store.records(photos)) == len(records)
    store.close()


def _die(channel, _cancel, _options):
    channel.send(("started", None))
    os._exit(3)


def _never_start(_channel, _cancel, _options):
    os._exit(1)


def test_a_crash_is_reported_and_a_child_that_cannot_start_is_replaced(tmp_path, monkeypatch):
    photos = pictures(tmp_path / "photos", 2)
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")
    monkeypatch.setattr(scanprocess, "_work", _die)
    with pytest.raises(RuntimeError, match="意外中断"):
        run(photos, tmp_path / "data")
    monkeypatch.setattr(scanprocess, "_work", _never_start)
    assert len(run(photos, tmp_path / "data")[0]) == 2


def test_the_window_scans_in_a_child(tmp_path, child):
    application = QApplication.instance() or QApplication([])
    photos = tmp_path / "photos"
    photos.mkdir()
    for number in range(4):
        make_scene(photos / f"{number}.jpg")
    window = MainWindow(Store(tmp_path / "data"))
    window.auto_subject.setChecked(False)
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    assert len(window.records) == 4 and not window.errors
    window.close()


def test_marks_can_be_saved_while_photos_are_analysed(tmp_path):
    photos, data = pictures(tmp_path / "photos", 6), tmp_path / "data"
    for _ in ("analysed", "unchanged"):
        saved = []

        def ready(record, saved=saved):
            other = Store(data)
            other.db.execute("PRAGMA busy_timeout=0")
            other.annotate(record["id"], "keep", "", [])  # raises if the scan holds the database
            other.close()
            saved.append(record["id"])

        records, errors, _ = scanner.scan(photos, data, "fast", ready=ready, recognize=False)
        assert len(saved) == len(records) == 6 and not errors
    store = Store(data)
    assert {r["mark"] for r in store.records(photos)} == {"keep"}
    store.close()


def test_the_database_lock_this_guards_against(tmp_path):
    first, second = Store(tmp_path), Store(tmp_path)
    second.db.execute("PRAGMA busy_timeout=0")
    with first.batch():
        first.set_setting("a", 1)
        with pytest.raises(sqlite3.OperationalError):
            second.set_setting("b", 1)
    second.set_setting("b", 1)
    first.close()
    second.close()


def test_a_sample_stands_for_the_whole_library(tmp_path):
    photos = pictures(tmp_path / "photos", 9)
    scanner.scan(photos, tmp_path / "data", "fast", recognize=False)
    store = Store(tmp_path / "data")
    total, records = store.sample(photos, 4)
    known = {r["id"]: r for r in store.records(photos)}
    assert total == 9 and len(records) == 4 and all(known[r["id"]] == r for r in records)
    assert store.sample(tmp_path, 4) == (0, [])
    store.close()


def test_photo_ids_do_not_depend_on_how_they_are_found(tmp_path):
    folder = tmp_path / "照片" / "Ünï"
    folder.mkdir(parents=True)
    (folder / "A b.JPG").write_bytes(b"x")
    (tmp_path / "top.arw").write_bytes(b"x")
    assets = discover(tmp_path)
    assert len(assets) == 2 and all(asset.id == path_id(asset.primary) for asset in assets)


def test_counting_arrivals_equals_counting_everything():
    def photo(number, primary="人物", action="站立", **values):
        return {"id": str(number), "primary": f"{number}.jpg", "analysis": {"blur": number % 2 == 0},
                "subject": {"primary": primary, "action": action}, **values}

    library = Library()
    for number, record in enumerate((
        photo(0), photo(1, mark="keep"), photo(2, "动物", ""), photo(3, action=""), photo(4, error="x"), photo(1, "汽车", ""),
    )):
        library.add_record(record)
        appended = library.counts(appended=True)
        full = Library()
        full.set_records(library.records)
        assert appended == full.counts(), number
        assert library.person_actions(appended) == full.person_actions()
    library.records[0]["mark"] = "ignore"
    assert library.counts()["ignore"] == 1 and library.counts(appended=True)["ignore"] == 1
