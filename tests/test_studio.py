import json
import threading
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from frameshift.app import MainWindow
from frameshift.library import clean_preview, flagged
from frameshift.review import detail, ear, enrich, heat, likeness, technical, track
from frameshift.scanner import scan
from frameshift.storage import Store
from frameshift.studio import Sheet, Studio, align, candidates, crop_sheet


def test_track_shift_and_ambiguity():
    img = np.zeros((200, 260, 3), np.uint8)
    img[20:80, 26:78] = np.random.default_rng(4).integers(0, 255, (60, 52, 3), dtype="uint8")
    shifted = np.roll(img, (20, 100), axis=(0, 1))
    box = [0.1, 0.1, 0.3, 0.4]
    np.testing.assert_allclose(track(img, shifted, box), [126 / 260, 0.2, 178 / 260, 0.5])
    assert track(img, shifted + img, box) is None
    assert track(img, img, [0.6, 0.6, 0.8, 0.8]) is None
    assert heat(img).shape == img.shape
    assert align(img, shifted)[0].shape == img.shape
    assert detail(img[20:80, 26:78]) > detail(cv2.GaussianBlur(img[20:80, 26:78], (11, 11), 2.0))


def test_aircraft_and_rank():
    rgb = np.zeros((240, 400, 3), np.uint8)
    cv2.ellipse(rgb, (200, 120), (166, 25), 10, 0, 360, (170, 200, 250), -1)
    s = {
        "primary": "飞机",
        "labels": ["飞机"],
        "detections": [{"box": [0.05, 0.1, 0.95, 0.9], "label": "飞机", "score": 0.94}],
        "confidence": 0.94,
    }
    enrich(Image.fromarray(rgb), s)
    assert 5 < s["review"]["angle"] < 15
    assert len(s["review"]["targets"]) == 2
    a = dict(
        id="a",
        primary="one.jpg",
        subject=s,
        analysis=dict(sharpness=80, blur=False, overexposed=False, underexposed=False, focus_measurable=True),
    )
    b = dict(a, id="b", analysis=dict(a["analysis"], sharpness=20, blur=True))
    assert likeness(a, b, "plane") < 0.01
    assert technical(a) > technical(b)
    for mode in ("best", "plane"):
        assert list(candidates([b, a], [["b", "a"]], None, mode, 1, 0.24, [50, 30, 20]))[0][0] == a
    s["review"]["flags"] = ["closed"]
    assert flagged(a) == ["closed"] and not clean_preview(a)
    assert ear(np.array([[0, 0], [2, 0], [3, 0], [4, 0], [3, 0], [2, 0]])) == 0
    json.dumps(s)


def test_real_models_sheet_tags_and_rating(tmp_path):
    app = QApplication.instance() or QApplication([])
    photos = tmp_path / "photos"
    photos.mkdir()
    for name in ("subject-person.jpg", "subject-dog.jpg"):
        f = Path("artifacts") / name
        if not f.is_file():
            import pytest

            pytest.skip("Demo fixtures missing")
        (photos / name).write_bytes(f.read_bytes())
    root = tmp_path / "database"
    rows, errors, _ = scan(photos, root)
    assert not errors
    dog, person = sorted(rows, key=lambda r: r["primary"])
    assert dog["subject"]["review"]["targets"]
    assert person["subject"]["review"]["faces"]
    window = MainWindow(Store(root))
    window.set_root(photos)
    window.library.set_records(rows)
    window.refresh()
    window.show()
    studio = Studio(window)
    studio.show()
    app.processEvents()
    try:
        studio.mode.setCurrentIndex(3)
        assert studio.table.rowCount() == 1
        studio.table.selectRow(0)
        studio.stars.setCurrentIndex(4)
        studio.rate()
        window.store.set_setting("tags:" + person["id"], "已查")
        assert person["rating"] == 4
        for mode in ("focus", "faces", "align", "track"):
            data = crop_sheet([person, dog], mode, [0.1, 0.1, 0.65, 0.65], threading.Event())
            assert data[0][3] is not None, data[0][1]
            sheet = Sheet(window.compare, data, mode)
            sheet.show()
            for n in range(5):
                sheet.kind.setCurrentIndex(n)
                app.processEvents()
                assert not sheet.canvas.pixmap().isNull()
            sheet.close()
        window.gallery.select([dog["id"], person["id"]])
        window.merge_selected()
        window.start_scan()
        import time

        deadline = time.monotonic() + 20
        while window.jobs or window.busy:
            app.processEvents()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert len(window.groups) == 1
        saved = window.by_id[person["id"]]
        assert saved["tags"] == "已查" and saved["rating"] == 4
    finally:
        studio.close()
        window.close()
        app.processEvents()
