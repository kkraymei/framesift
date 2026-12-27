"""Bystanders must not raise problems on a photo of somebody else."""

import numpy as np
import pytest
from PIL import Image

from framesift import review


def person(box, score=0.9):
    return {"label": "人物", "score": score, "box": box}


def face(box, state="未见闭眼", score=60):
    return {"box": box, "state": state, "eyes": [], "score": score}


def flags(monkeypatch, detections, faces):
    monkeypatch.setattr(review, "faces", lambda rgb, full=None: faces)
    subject = {"primary": "人物", "labels": ["人物"], "confidence": 0.9, "detections": detections}
    noise = np.random.default_rng(0).integers(90, 160, (400, 600, 3), dtype=np.uint8)
    review.enrich(Image.fromarray(noise), subject)
    return set(subject["review"]["flags"])


MAIN = person([0.3, 0.1, 0.6, 0.9])
OWN = face([0.4, 0.12, 0.5, 0.27])


@pytest.mark.parametrize(("height", "expected"), [(0.2, False), (0.7, True)])
def test_only_comparable_people_count_as_cut_or_missing(monkeypatch, height, expected):
    other = person([0.95, 0.2, 1.0, 0.2 + height])
    found = flags(monkeypatch, [MAIN, other], [OWN])
    assert ("member_cut" in found) is expected and ("missing" in found) is expected


@pytest.mark.parametrize(("size", "expected"), [(0.04, False), (0.12, True)])
def test_only_comparable_faces_are_judged(monkeypatch, size, expected):
    other = face([0.8, 0.2, 0.8 + size, 0.2 + size], "疑似闭眼", 10)
    found = flags(monkeypatch, [MAIN], [OWN, other])
    assert ("closed" in found) is expected and ("soft_face" in found) is expected
