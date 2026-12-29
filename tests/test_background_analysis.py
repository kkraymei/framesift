"""Two-stage scans: browsing and grouping first, subjects and composition while culling."""

import threading
import time

import pytest
from test_ui import application, drain, make_scene  # noqa: F401  (shared fixture and helpers)

from framesift import accel, composition, scanner, scanprocess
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
    monkeypatch.setattr(scanner, "background_workers", lambda: 2)  # fewer than the photos, on any machine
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
    wait(application, window.background_button.isVisible)  # appears with the first progress report
    assert "后台分析" in window.background_button.text()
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


def test_a_child_process_completes_the_same_way(photos, tmp_path, monkeypatch):
    whole, _, _ = scanner.scan(photos, tmp_path / "one")
    scanner.scan(photos, tmp_path / "two", defer=True)
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")
    monkeypatch.setattr(scanner, "complete_root", None)  # a fallback to this process would fail
    late, steps = [], []
    result = scanprocess.complete(photos, tmp_path / "two", "balanced", threading.Event(),
                                  lambda *step: steps.append(step), late.extend)
    assert result == ([], 0) and steps[-1] == (6, 6) and len(late) == 6
    store = Store(tmp_path / "two")
    records = {r["id"]: r for r in store.records(photos)}
    store.close()
    assert comparable(records.values()) == comparable(whole)
    assert all(records[i][key] == value for i, fields in late for key, value in fields.items())


def test_the_window_uses_a_child_for_both_stages(application, photos, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")
    monkeypatch.setattr(scanner, "scan", None)
    monkeypatch.setattr(scanner, "complete_root", None)
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    assert not window.errors and len(window.records) == 6
    assert all(r["subject"]["version"] == VERSION and not r["deferred"] for r in window.records)
    window.close()


@pytest.mark.parametrize("chosen", [True, False])
def test_the_child_follows_the_acceleration_setting(monkeypatch, chosen):
    monkeypatch.setattr(accel, "_enabled", chosen)
    monkeypatch.setenv("FRAMESIFT_SCAN_PROCESS", "1")
    seen = []
    monkeypatch.setattr(scanprocess, "_supervise", lambda options, *_: seen.append(options) or ([], [], 0))
    scanprocess.complete(None, None, "balanced", threading.Event(), None, None)
    scanprocess.run(None, None, "balanced", True, threading.Event(), None, None)
    assert [options["accelerate"] for options in seen] == [chosen, chosen]
