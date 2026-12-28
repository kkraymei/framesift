"""Manual focus/subject annotation storage and its offline desktop workflow."""

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from frameshift.annotation import FOCUS_STATES, AnnotationBook, outside, photo_id
from frameshift.models import Asset

ROOT = Path(__file__).resolve().parents[1]


def load_annotator():
    spec = importlib.util.spec_from_file_location("frameshift_annotate_focus", ROOT / "scripts" / "annotate_focus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_annotation_file_is_resumable_atomic_and_contains_only_paths_and_labels(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    original = photos / "人物 01.jpg"
    original.write_bytes(b"not modified by annotation")
    before = (original.read_bytes(), original.stat().st_mtime_ns)
    output = tmp_path / "labels" / "focus-set.json"
    book = AnnotationBook(output, [photos])
    asset = Asset((original,), original)
    identity = book.add_asset(asset)
    assert identity == photo_id(original) and len(book.items) == 1
    book.update(identity, box=[0.123456, 0.2, 0.8, 0.875], focus="soft", notes="背景清楚；主体因抖动模糊", reviewed=True)
    assert book.counts() == {"total": 1, "reviewed": 1, "sharp": 0, "soft": 1}
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["version"] == 1
    item = document["items"][identity]
    assert item == {
        "path": str(original.resolve()), "raw": None, "box": [0.12346, 0.2, 0.8, 0.875], "box_state": "box",
        "focus": "soft", "notes": "背景清楚；主体因抖动模糊", "reviewed": True,
    }
    assert set(document) == {"version", "items"}
    assert not list((tmp_path / "labels").glob("*.tmp")), "atomic temporary file is renamed or removed"
    assert (original.read_bytes(), original.stat().st_mtime_ns) == before

    resumed = AnnotationBook(output, [photos])
    assert resumed.items[identity] == item
    resumed.add_asset(asset)
    assert resumed.items[identity]["focus"] == "soft", "re-registering a photo never erases a label"
    resumed.update(identity, box="none", focus="uncertain", reviewed=True)
    assert resumed.items[identity]["box"] is None and resumed.items[identity]["box_state"] == "none"
    assert resumed.counts()["sharp"] == 0 and resumed.counts()["soft"] == 0
    assert FOCUS_STATES["sharp"] == "合焦" and FOCUS_STATES["uncertain"] == "不确定"


def test_output_must_stay_outside_every_photo_directory(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    assert outside(tmp_path / "labels.json", [first, second])
    assert not outside(first / "labels.json", [first, second])
    assert not outside(first, [first])
    for target in (first / "labels.json", first / "sub" / "labels.json", first):
        with pytest.raises(ValueError, match="outside"):
            AnnotationBook(target, [first, second])


def test_invalid_labels_are_rejected_without_overwriting_the_last_good_state(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    path = photos / "a.jpg"
    path.write_bytes(b"x")
    output = tmp_path / "set.json"
    book = AnnotationBook(output, [photos])
    identity = book.add_asset(Asset((path,), path))
    book.update(identity, box=[0.1, 0.1, 0.4, 0.5], focus="sharp", reviewed=True)
    saved = output.read_bytes()
    for fields in (
        {"box": [0.5, 0.1, 0.4, 0.5]}, {"box": [0, 0, 1.1, 1]}, {"box": [0, 0, float("nan"), 1]},
        {"box": [0, 0, 1]}, {"box": "everything"}, {"focus": "defocused"}, {"rating": 5},
    ):
        with pytest.raises(ValueError):
            book.update(identity, **fields)
        assert output.read_bytes() == saved and book.items[identity]["box"] == [0.1, 0.1, 0.4, 0.5]
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(ValueError, match="outside its declared sources"):
        book.add_asset(Asset((other / "x.jpg",), other / "x.jpg"))
    with pytest.raises(KeyError, match="missing"):
        book.update("missing", focus="sharp")


def test_annotator_requires_box_or_explicit_no_subject_then_advances_and_saves(tmp_path):
    application = QApplication.instance() or QApplication([])
    photos = tmp_path / "photos"
    photos.mkdir()
    for index, colour in enumerate(("#708090", "#a07050")):
        Image.new("RGB", (180, 120), colour).save(photos / f"{index}.png")
    module = load_annotator()
    selected = module.candidates([photos], True, 2)
    assert [Path(asset.primary).name for asset in selected] == ["0.png", "1.png"]
    output = tmp_path / "labels" / "set.json"
    book = AnnotationBook(output, [photos])
    assets = {book.add_asset(asset): asset for asset in selected}
    window = module.Annotator(book, assets)
    window.show()
    application.processEvents()
    try:
        first, second = window.ids
        window._box_drawn([0.2, 0.25, 0.7, 0.8])
        assert window.identity() == first and not book.items[first]["reviewed"]
        assert "请按 1/2/3" in window.status.text()
        window.mark("sharp")
        assert book.items[first]["reviewed"] and book.items[first]["box_state"] == "box"
        assert window.identity() == second
        window.mark("soft")
        assert window.identity() == second and not book.items[second]["reviewed"]
        assert "还需拖框" in window.status.text()
        window.no_subject()
        assert book.items[second]["reviewed"] and book.items[second]["box_state"] == "none"
        assert book.items[second]["focus"] == "soft" and window.identity() == second
        assert book.counts() == {"total": 2, "reviewed": 2, "sharp": 1, "soft": 1}
        saved = json.loads(output.read_text(encoding="utf-8"))
        assert saved["items"][first]["box"] == [0.2, 0.25, 0.7, 0.8]
        assert not any("image" in key.lower() for key in saved["items"][first])
    finally:
        window.close()

    # A cleaned photo directory cannot change a label's identity or discard its content.
    backup = tmp_path / "elsewhere"
    backup.mkdir()
    moved = photos / "0.png"
    restored = backup / "moved.png"
    moved.rename(restored)
    assert photo_id(restored) != first
    assert json.loads(output.read_text(encoding="utf-8"))["items"][first]["focus"] == "sharp"
