"""AF-aware subject selection through fresh scans, cache refresh and the desktop UI."""

import pytest
from test_afpoint import sony_jpeg
from test_ui import application, drain  # noqa: F401  (shared fixture and event-loop helper)

from frameshift import afpoint, afsharp, scanner
from frameshift import app as app_module
from frameshift.app import MainWindow
from frameshift.library import effective_subject
from frameshift.storage import Store
from frameshift.subjects import VERSION


def fake_subject(*, af_point=None):
    selected = af_point is not None
    return {
        "primary": "飞机", "action": "", "labels": ["飞机"], "detections": [], "confidence": 0.9,
        "main_source": "af" if selected else "size", "version": VERSION, "note": "测试识别",
    }


def test_fresh_scan_and_stale_cache_refresh_pass_the_camera_point(monkeypatch, tmp_path):
    calls = []

    class Recognizer:
        def __init__(self):
            pass

        def classify(self, image, full=None, af_point=None):
            calls.append(af_point)
            return fake_subject(af_point=af_point)

    monkeypatch.setattr(scanner, "SubjectRecognizer", Recognizer)
    photos = tmp_path / "photos"
    photos.mkdir()
    sony_jpeg(photos / "focused.jpg", location=(9504, 6336, 2376, 1584))  # (0.25, 0.25)

    records, errors, stopped = scanner.scan(photos, tmp_path / "data", workers=1, recognize=True)
    assert not errors and not stopped and len(records) == 1
    assert calls == [pytest.approx([0.25, 0.25])]
    assert records[0]["af"]["point"] == pytest.approx([0.25, 0.25])
    assert records[0]["subject"]["main_source"] == "af"

    # Simulate a library recognised before AF fusion.  Its AF field is also old, so the
    # enqueue path must restore the point before scheduling subject refresh.
    store = Store(tmp_path / "data", source_root=photos)
    store.save_fields(records[0]["id"], {
        "subject": {**records[0]["subject"], "version": "yolo11s-review-6"},
        "af": {"version": "af-1"},
    })
    store.close()
    refreshed, errors, stopped = scanner.scan(photos, tmp_path / "data", workers=1, recognize=True)
    assert not errors and not stopped and len(refreshed) == 1
    assert calls == [pytest.approx([0.25, 0.25])] * 2
    assert refreshed[0]["subject"]["version"] == VERSION
    assert refreshed[0]["subject"]["main_source"] == "af"
    assert refreshed[0]["af"]["version"] == afpoint.VERSION
    assert refreshed[0]["af"]["point"] == pytest.approx([0.25, 0.25])


def test_ui_rerecognition_uses_af_and_inspector_reports_its_source(application, monkeypatch, tmp_path):  # noqa: F811
    photos = tmp_path / "photos"
    photos.mkdir()
    sony_jpeg(photos / "focused.jpg", location=(9504, 6336, 2376, 1584))
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    try:
        window.set_root(photos)
        window.auto_subject.setChecked(False)
        window.start_scan()
        drain(application, window)
        assert len(window.records) == 1 and window.records[0]["subject"] == {}
        identity = window.records[0]["id"]

        calls = []

        class Recognizer:
            def classify(self, image, full=None, af_point=None):
                calls.append(af_point)
                return fake_subject(af_point=af_point)

        monkeypatch.setattr(app_module, "SubjectRecognizer", Recognizer)
        # A library from before native AF-patch measurement: re-recognition brings it up to date.
        window.by_id[identity]["af_patch"] = {"version": "af-patch-0"}
        window.store.save_fields(identity, {"af_patch": {"version": "af-patch-0"}})
        window.classify_subjects()
        drain(application, window)
        assert calls == [pytest.approx([0.25, 0.25])]
        assert window.by_id[identity]["subject"]["main_source"] == "af"
        saved = next(record for record in window.store.records(window.root) if record["id"] == identity)
        assert saved["subject"]["version"] == VERSION and saved["subject"]["main_source"] == "af"
        assert saved["af_patch"]["version"] == afsharp.VERSION
        assert saved["af_patch"]["side"] == 36 and saved["af_patch"]["measurable"] is False

        window.gallery.select([identity])
        application.processEvents()
        assert "自动识别 · 按相机对焦点选定" in window.inspector.subject_note.text()
        # A manual category still wins over the automatic AF choice and is labelled as manual.
        window.inspector.subject_primary.setCurrentText("人物")
        assert effective_subject(window.by_id[identity])["primary"] == "人物"
        assert window.by_id[identity]["subject"]["primary"] == "飞机"
        note = window.inspector.subject_note.text()
        assert note.startswith("人工修正") and "按相机对焦点选定" not in note
    finally:
        drain(application, window)
        window.close()


def test_cache_refresh_decodes_in_the_scan_mode(monkeypatch, tmp_path):
    class Recognizer:
        def classify(self, image, full=None, af_point=None):
            full()  # small-face review needs the original: it must use the scan's mode too
            return fake_subject(af_point=af_point)

    monkeypatch.setattr(scanner, "SubjectRecognizer", Recognizer)
    monkeypatch.setattr(scanner.embedding, "available", lambda: False)
    photos = tmp_path / "photos"
    photos.mkdir()
    sony_jpeg(photos / "focused.jpg", location=(9504, 6336, 2376, 1584))
    records, errors, _ = scanner.scan(photos, tmp_path / "data", mode="fast", workers=1)
    assert not errors

    store = Store(tmp_path / "data", source_root=photos)
    store.save_fields(records[0]["id"], {
        "subject": {**records[0]["subject"], "version": "old"}, "af_patch": {"version": "af-patch-0"},
    })
    store.close()
    modes = []
    decode = scanner.decode_asset

    def spy(asset, mode="balanced", **kwargs):
        modes.append(mode)
        return decode(asset, mode=mode, **kwargs)

    monkeypatch.setattr(scanner, "decode_asset", spy)
    refreshed, errors, _ = scanner.scan(photos, tmp_path / "data", mode="fast", workers=1)
    assert not errors and refreshed[0]["subject"]["version"] == VERSION
    assert refreshed[0]["af_patch"]["version"] == afsharp.VERSION
    assert len(modes) == 2 and set(modes) == {"fast"}, modes
