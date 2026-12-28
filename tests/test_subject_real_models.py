"""Optional real-model checks; demo images aren't included in distributions."""

from pathlib import Path

import pytest
from PIL import Image

from frameshift.subjects import SubjectRecognizer


def test_bundled_models_detect_vehicle_person_and_animal():
    root = Path(__file__).resolve().parents[1] / "artifacts"
    fixtures = [
        (root / "subject-bus.jpg", "汽车"),
        (root / "subject-person.jpg", "人物"),
        (root / "subject-dog.jpg", "动物"),
    ]
    if not all(path.is_file() for path, _ in fixtures):
        pytest.skip("Public demo fixtures not available")
    recognizer = SubjectRecognizer()
    for path, expected in fixtures:
        before = path.read_bytes()
        with Image.open(path) as image:
            result = recognizer.classify(image)
        assert result["primary"] == expected
        assert result["confidence"] > 0.45
        assert path.read_bytes() == before
        if expected == "人物":
            assert result["keypoints"]


def test_small_faces_get_eye_state_from_the_original():
    import numpy as np

    from frameshift.review import faces

    path = Path(__file__).resolve().parents[1] / "artifacts" / "subject-person.jpg"
    if not path.is_file():
        pytest.skip("Public demo fixtures not available")
    with Image.open(path) as image:
        original = image.convert("RGB")
    original = original.resize((original.width * 4, original.height * 4), Image.Resampling.LANCZOS)
    preview = np.asarray(original.resize((300, round(300 * original.height / original.width))))
    assert all(face["state"] == "眼部待确认" for face in faces(preview))
    measured = [face for face in faces(preview, full=lambda: original) if face.get("native")]
    assert measured and all(face["state"] != "眼部待确认" for face in measured)
    assert any("ear" in face for face in measured)
