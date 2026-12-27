"""Two-stage scans: browsing and grouping first, subjects and composition while culling."""

import threading
import time

import pytest
from test_ui import application, drain, make_scene  # noqa: F401  (shared fixture and helpers)

from framesift import composition, scanner
from framesift.app import MainWindow
from framesift.storage import Store
from framesift.subjects import VERSION


@pytest.fixture
def photos(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    for name in "abcdef":
        make_scene(folder / f"{name}.jpg")
    return folder


@pytest.fixture
def recognizer(monkeypatch):
    """Classifies at once unless ``gate`` is cleared."""
    state = type("State", (), {"gate": threading.Event(), "calls": 0})()
    state.gate.set()

    class Recognizer:
        def classify(self, image, full=None, af_point=None):
            assert state.gate.wait(20)
            state.calls += 1
            return {"primary": "飞机", "action": "", "labels": ["飞机"], "detections": [], "confidence": 0.9,
                    "version": VERSION, "note": ""}

    monkeypatch.setattr(scanner, "SubjectRecognizer", Recognizer)
    return state


def wait(application, condition):  # noqa: F811
    end = time.monotonic() + 20
    while not condition():
        application.processEvents()
        time.sleep(0.005)
        assert time.monotonic() < end


def comparable(records):
    skip = {"thumbnail"}
    return sorted(({k: v for k, v in r.items() if k not in skip} for r in records), key=lambda r: r["id"])


def test_two_stages_store_the_same_as_one(photos, tmp_path, recognizer):
    whole, _, _ = scanner.scan(photos, tmp_path / "one")
    first, errors, _ = scanner.scan(photos, tmp_path / "two", defer=True)
    assert not errors and all(r["deferred"] and not r["subject"] and not r["composition"] for r in first)
    assert all(r["analysis"] and r["thumbnail"] and r["pixel_digest"] for r in first)
    assert [r.get("embedding") for r in first] == [r.get("embedding") for r in whole], "grouping is final at once"
    assert scanner.complete(tmp_path / "two", first) == ([], 0)
    store = Store(tmp_path / "two")
    assert comparable(store.records(photos)) == comparable(whole)
    store.close()
    again, _, _ = scanner.scan(photos, tmp_path / "two", defer=True)
    calls = recognizer.calls
    assert not any(r["deferred"] for r in again)
    scanner.complete(tmp_path / "two", again)
    assert recognizer.calls == calls, "nothing is analysed twice"


def test_outdated_subjects_are_left_to_the_background(photos, tmp_path, recognizer):
    records, _, _ = scanner.scan(photos, tmp_path / "data")
    store = Store(tmp_path / "data")
    store.save_fields(records[0]["id"], {"subject": {**records[0]["subject"], "version": "old"}})
    store.close()
    calls = recognizer.calls
    records, _, _ = scanner.scan(photos, tmp_path / "data", defer=True)
    assert recognizer.calls == calls and [r["deferred"] for r in records] == [True] + [False] * 5
    scanner.complete(tmp_path / "data", records)
    assert recognizer.calls == calls + 1


def test_unreachable_photos_stay_marked(photos, tmp_path, recognizer):
    records, _, _ = scanner.scan(photos, tmp_path / "data", defer=True)
    photos.rename(tmp_path / "unplugged")
    assert scanner.complete(tmp_path / "data", records) == ([], 6)
    (tmp_path / "unplugged").rename(photos)
    assert scanner.complete(tmp_path / "data", records) == ([], 0)


def test_culling_works_while_subjects_are_analysed(application, photos, tmp_path, recognizer):  # noqa: F811
    recognizer.gate.clear()
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    wait(application, lambda: window.groups and not window.busy)
    groups = [list(group) for group in window.groups]
    first = window.records[0]
    window.gallery.select([first["id"]])
    window.mark_selected("keep")
    window.rate_selected(5)
    window.note.setFocus()
    window.note.setPlainText("手")
    window._flush_note()
    assert window.background is not None and not first["subject"]
    assert window.background_button.isVisible() and "后台分析" in window.background_button.text()
    recognizer.gate.set()
    drain(application, window)
    assert all(r["subject"]["primary"] == "飞机" and not r["deferred"] for r in window.records)
    assert all(r["composition"]["version"] == composition.VERSION for r in window.records)
    assert window.groups == groups and not window.background_button.isVisible()
    window.store.close()
    store = Store(tmp_path / "data")
    saved = next(r for r in store.records(photos) if r["id"] == first["id"])
    assert (saved["mark"], saved["rating"], saved["note"], saved["subject"]["primary"]) == ("keep", 5, "手", "飞机")
    window.store = store
    window.close()


def test_pause_resume_and_reopening_continue_the_analysis(application, photos, tmp_path, recognizer):  # noqa: F811
    recognizer.gate.clear()
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    wait(application, lambda: window.groups and not window.busy and window.background_button.isVisible())
    window.background_button.click()
    recognizer.gate.set()
    drain(application, window)
    assert window.background is None and "继续" in window.background_button.text()
    left = sum(bool(r["deferred"]) for r in window.records)
    assert left and f"{left} " in window.background_button.text()
    window.close()

    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    drain(application, window)
    assert not any(r["deferred"] for r in window.records) and recognizer.calls == 6
    window.close()


def test_closing_does_not_wait_for_the_whole_library(application, photos, tmp_path, recognizer):  # noqa: F811
    recognizer.gate.clear()
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    wait(application, lambda: window.groups and not window.busy)
    window.close()
    recognizer.gate.set()
    wait(application, lambda: not window.jobs)
    assert recognizer.calls < 6
