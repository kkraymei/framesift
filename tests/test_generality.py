"""Format coverage and parallel-scan guarantees."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from frameshift import scanner
from frameshift.decoder import _draft, decode_standard
from frameshift.discovery import discover
from frameshift.models import IMAGE_EXTENSIONS, RAW_EXTENSIONS


def test_sixteen_bit_images_are_scaled_instead_of_clipping_to_white(tmp_path):
    ramp = (np.linspace(0, 65535, 256, dtype=np.float64)[None, :].repeat(64, axis=0)).astype(np.uint16)
    path = tmp_path / "deep.png"
    Image.fromarray(ramp).save(path)
    with Image.open(path) as image:
        assert image.mode.startswith("I")
    rgb = np.asarray(decode_standard(path).image)
    assert rgb.shape == (64, 256, 3)
    assert rgb[0, 0, 0] <= 2 and rgb[0, -1, 0] >= 253
    assert 100 <= rgb[0, 128, 0] <= 155, "mid-grey must stay mid-grey"


def test_float_tiff_is_normalised(tmp_path):
    values = np.linspace(0.0, 1.0, 64, dtype=np.float32)[None, :].repeat(8, axis=0)
    path = tmp_path / "float.tif"
    Image.fromarray(values, "F").save(path)
    rgb = np.asarray(decode_standard(path).image)
    assert rgb[0, 0, 0] == 0 and rgb[0, -1, 0] == 255


@pytest.mark.parametrize("suffix", [".x3f", ".mrw", ".raw", ".fff", ".mef", ".dcr", ".gpr"])
def test_additional_raw_formats_are_discovered_and_paired(tmp_path, suffix):
    assert suffix in RAW_EXTENSIONS and suffix in IMAGE_EXTENSIONS
    Image.new("RGB", (40, 30)).save(tmp_path / "shot.jpg")
    (tmp_path / f"shot{suffix.upper()}").write_bytes(b"raw")
    assets = discover(tmp_path)
    assert len(assets) == 1 and assets[0].kind == "RAW＋JPEG"


def test_jpeg_draft_decodes_small_but_never_below_the_limit(tmp_path):
    path = tmp_path / "wide.jpg"
    image = Image.new("RGB", (6000, 4000), "#456")
    ImageDraw.Draw(image).rectangle((100, 100, 900, 700), fill="#e8c")
    exif = image.getexif()
    exif[274] = 6  # rotated 90° clockwise
    image.save(path, exif=exif, quality=90)
    decoded = decode_standard(path, limit=1280)
    assert max(decoded.image.size) == 1280
    assert decoded.image.height > decoded.image.width, "EXIF orientation is applied"
    assert decoded.metadata["原始像素"] == "4000 × 6000"



def test_multi_picture_jpeg_also_uses_the_scaled_decode(tmp_path):
    path = tmp_path / "camera.jpg"
    image = Image.new("RGB", (6000, 4000), "#456")
    ImageDraw.Draw(image).rectangle((100, 100, 900, 700), fill="#e8c")
    image.save(path, "MPO", save_all=True, append_images=[image.resize((600, 400))], quality=90)
    with Image.open(path) as opened:
        assert opened.format == "MPO"
    with Image.open(path) as opened:
        _draft(opened, 1280)
        opened.load()
        assert opened.size == (1500, 1000), "libjpeg decodes at 1/4 scale, not full size"
    decoded = decode_standard(path, limit=1280)
    assert decoded.image.size == (1280, 853)
    assert decoded.metadata["原始像素"] == "6000 × 4000"

def test_parallel_scan_matches_sequential_scan_in_order_and_content(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(10):
        image = Image.new("RGB", (480, 320), (index * 20, 90, 140 - index * 9))
        ImageDraw.Draw(image).ellipse((index * 30, 40, index * 30 + 120, 200), fill=(250, 220, 30))
        image.save(photos / f"{index:02d}.jpg")
    sequential, _, _ = scanner.scan(photos, tmp_path / "one", workers=1)
    parallel, _, _ = scanner.scan(photos, tmp_path / "many", workers=6)
    assert [r["primary"] for r in parallel] == [r["primary"] for r in sequential]
    for a, b in zip(sequential, parallel):
        assert a["pixel_digest"] == b["pixel_digest"]
        assert a["analysis"]["phash"] == b["analysis"]["phash"]
        assert a["analysis"]["sharpness"] == b["analysis"]["sharpness"]


def test_cancelled_parallel_scan_writes_no_orphan_thumbnails(tmp_path):
    import threading

    photos = tmp_path / "photos"
    photos.mkdir()
    for index in range(12):
        Image.new("RGB", (400, 300), (index * 15, 60, 90)).save(photos / f"{index}.jpg")
    cancel = threading.Event()
    records, _, stopped = scanner.scan(photos, tmp_path / "data", cancel=cancel, ready=lambda _: cancel.set(),
                                       workers=6)
    assert stopped and len(records) == 1
    assert len(list((tmp_path / "data" / "thumbnails").iterdir())) == 1
