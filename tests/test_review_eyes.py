"""Small-face eye analysis on the original image, with a fake detector and mesh."""

import shutil
import threading

import numpy as np
import pytest
from PIL import Image

from framesift import review


class FakeDetector:
    def __init__(self, boxes):
        self.boxes = boxes

    def setInputSize(self, size):
        pass

    def detect(self, _):
        return None, np.array(self.boxes, dtype=np.float32)


@pytest.fixture
def scene(monkeypatch):
    """A 200 px preview with one 20 px face; the mesh answers per call with the queued eyes."""
    calls = []
    answers = []

    def marks(rgb, cx, cy, side):
        calls.append((rgb.shape, side))
        return answers.pop(0)

    monkeypatch.setattr(review._local, "detector", FakeDetector([[90, 90, 20, 20]]), raising=False)
    monkeypatch.setattr(review, "_eye_marks", marks)
    return np.full((200, 200, 3), 128, np.uint8), calls, answers


def eye(length, ratio, x=96.0, y=96.0):
    return (length, x, y, ratio)


def test_small_face_without_original_stays_unchecked(scene):
    rgb, calls, _ = scene
    (face,) = review.faces(rgb)
    assert face["state"] == "眼部待确认" and face["eyes"] == [] and not calls


def test_small_face_eyes_measured_on_original(scene):
    rgb, calls, answers = scene
    answers.append([eye(40, 0.25, 80), eye(36, 0.26, 112)])
    loads = []

    def original():
        loads.append(1)
        return Image.new("RGB", (800, 800))

    (face,) = review.faces(rgb, full=original)
    assert face["state"] == "未见闭眼" and face["native"] and face["ear"] == [0.25, 0.26]
    assert len(face["eyes"]) == 2 and loads == [1]
    # The face neighbourhood is resampled so the face spans the mesh input.
    assert calls[0][1] == 192
    for item in face["eyes"]:
        left, top, right, bottom = item["box"]
        assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1


def test_turned_face_is_not_given_an_openness_verdict(scene):
    rgb, _, answers = scene
    answers.append([eye(40, 0.25), eye(12, 0.8)])
    (face,) = review.faces(rgb, full=lambda: Image.new("RGB", (800, 800)))
    assert face["state"] == "遮挡或角度待查" and "ear" not in face


def test_original_with_other_framing_or_failing_decode_is_ignored(scene):
    rgb, calls, _ = scene
    (face,) = review.faces(rgb, full=lambda: Image.new("RGB", (800, 600)))
    assert face["state"] == "眼部待确认" and not calls

    def broken():
        raise OSError("unreadable")

    (face,) = review.faces(rgb, full=broken)
    assert face["state"] == "眼部待确认" and not calls


def test_original_loaded_once_for_several_faces(scene, monkeypatch):
    rgb, _, answers = scene
    monkeypatch.setattr(review._local, "detector", FakeDetector([[20, 20, 20, 20], [120, 120, 20, 20]]))
    answers.extend([[eye(40, 0.1), eye(38, 0.12)], None])
    loads = []
    found = review.faces(rgb, full=lambda: loads.append(1) or Image.new("RGB", (800, 800)))
    assert [f["state"] for f in found] == ["疑似闭眼", "遮挡或角度待查"] and loads == [1]


def test_face_model_loads_from_a_folder_with_a_chinese_name(tmp_path, monkeypatch):
    if not (review.MODELS / "yunet.onnx").is_file():
        pytest.skip("models are not bundled")
    folder = tmp_path / "软件"
    folder.mkdir()
    shutil.copy(review.MODELS / "yunet.onnx", folder)
    monkeypatch.setattr(review, "MODELS", folder)
    monkeypatch.setattr(review, "_local", threading.local())
    assert review.faces(np.full((64, 64, 3), 128, np.uint8)) == []
    assert review._local.detector is not None
