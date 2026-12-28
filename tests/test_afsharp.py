"""Native-scale AF patch measurements and their cache refresh."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageDraw, ImageFilter
from test_afpoint import sony_tiff

from frameshift import afsharp, decoder, scanner
from frameshift.storage import Store


def scene(size=(2000, 1500)):
    image = Image.new("RGB", size, (100, 110, 120))
    draw = ImageDraw.Draw(image)
    for y in range(0, size[1], 37):
        for x in range(0, size[0], 53):
            value = (x * 13 + y * 7) % 180 + 40
            draw.rectangle((x, y, x + 25, y + 17), fill=(value, 255 - value, (value * 3) % 255))
    return image


def test_measure_reports_numeric_patch_evidence_and_separates_blur():
    sharp = afsharp.measure(scene(), (0.5, 0.5))
    blurred = afsharp.measure(scene().filter(ImageFilter.GaussianBlur(2.5)), (0.5, 0.5))
    assert sharp["version"] == afsharp.VERSION and sharp["measurable"]
    assert sharp["side"] == 120 and (sharp["width"], sharp["height"]) == (2000, 1500)
    assert sharp["usable"] > 0 and sharp["total"] == 16
    assert {"sharpness", "usable", "total", "noise", "side", "width", "height"} <= set(sharp)
    assert sharp["sharpness"] > blurred["sharpness"] * 1.8
    assert json.loads(json.dumps(sharp, allow_nan=False)) == sharp, "numbers only, never an image"


def test_only_the_neighbourhood_under_the_point_is_measured():
    image = Image.new("RGB", (2000, 1500), (90, 100, 110))
    image.paste(scene((600, 1500)), (0, 0))
    textured = afsharp.measure(image, (0.15, 0.5))
    smooth = afsharp.measure(image, (0.8, 0.5))
    assert textured["measurable"] and textured["sharpness"] > 0
    assert not smooth["measurable"] and smooth["usable"] == 0
    # A point near a corner uses a complete, inward-shifted square.
    edge = afsharp.measure(image, (0.0, 0.0))
    assert edge["measurable"] and edge["side"] == 120


def test_invalid_points_and_decode_failures_are_contained():
    image = scene((400, 300))
    for point in ((float("nan"), 0.5), (-0.1, 0.5), (0.5, 1.1), (0.5,), None):
        found = afsharp.measure(image, point)
        assert found["version"] == afsharp.VERSION and found["measurable"] is False and found["error"]

    def broken():
        raise OSError("decoder unavailable")

    found = afsharp.from_loader(broken, (0.5, 0.5))
    assert not found["measurable"] and "OSError: decoder unavailable" in found["error"]
    assert afsharp.current({"af_patch": found}) and not afsharp.current({"af_patch": {"version": "old"}})


def test_scan_measures_native_pixels_and_refreshes_an_old_patch_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(scanner.embedding, "available", lambda: False)
    photos = tmp_path / "photos"
    photos.mkdir()
    path = photos / "native.jpg"
    scene((1200, 900)).save(path, quality=98, exif=b"Exif\0\0" + sony_tiff(frame=(208, 211)))
    original = path.read_bytes()
    records, errors, stopped = scanner.scan(photos, tmp_path / "data", workers=1, recognize=False)
    assert not errors and not stopped and len(records) == 1
    patch = records[0]["af_patch"]
    assert patch["measurable"] and patch["sharpness"] > 0
    assert patch["side"] == 72 and (patch["width"], patch["height"]) == (1200, 900)
    assert patch["usable"] > 0 and patch["total"] == 16

    store = Store(tmp_path / "data", source_root=photos)
    store.save_fields(records[0]["id"], {"af_patch": {"version": "af-patch-0"}})
    store.close()
    refreshed, errors, stopped = scanner.scan(photos, tmp_path / "data", workers=1, recognize=False)
    assert not errors and not stopped and refreshed[0]["af_patch"]["version"] == afsharp.VERSION
    assert refreshed[0]["af_patch"]["sharpness"] == patch["sharpness"]
    assert path.read_bytes() == original and Path(path).stat().st_size == len(original)


def _asset(path):
    return SimpleNamespace(primary=path, raw=None)


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize("kind", ["jpeg-icc", "png-rgba", "png-palette", "png-16bit"])
def test_region_crops_match_the_full_decode_exactly(tmp_path, orientation, kind):
    base = scene((301, 187))
    exif = Image.Exif()
    exif[274] = orientation
    if kind == "jpeg-icc":
        path = tmp_path / "photo.jpg"
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        base.save(path, quality=95, exif=exif.tobytes(), icc_profile=icc)
    elif kind == "png-rgba":
        path = tmp_path / "photo.png"
        rgba = base.convert("RGBA")
        rgba.putalpha(Image.linear_gradient("L").resize(base.size))
        rgba.save(path, exif=exif.tobytes())
    elif kind == "png-palette":
        path = tmp_path / "photo.png"
        base.quantize(64).save(path, exif=exif.tobytes(), transparency=3)
    else:
        path = tmp_path / "photo.png"
        Image.fromarray(np.asarray(base.convert("L"), dtype=np.uint16) * 257).save(path, exif=exif.tobytes())
    full = decoder.decode_standard(path).image
    with decoder.open_region(_asset(path)) as region:
        assert region.size == full.size
        for box in ((0, 0, 17, 9), (13, 29, 71, 50), (full.width - 23, full.height - 11, full.width, full.height)):
            assert region.crop(box).tobytes() == full.crop(box).tobytes(), box


def test_patch_from_a_region_equals_the_full_decode_and_skips_it(tmp_path):
    path = tmp_path / "rotated.jpg"
    exif = Image.Exif()
    exif[274] = 6
    scene((1200, 900)).save(path, quality=98, exif=exif.tobytes())
    asset = _asset(path)
    expected = afsharp.measure(decoder.decode_standard(path).image, (0.3, 0.7))
    calls = []

    def decode(*args, **kwargs):
        calls.append(args)
        return decoder.decode_asset(*args, **kwargs)

    original = decoder.Original(asset, decode=decode)
    assert afsharp.from_original(original, (0.3, 0.7)) == expected
    assert expected["measurable"] and calls == [] and not original.loaded


def test_patch_reuses_a_frame_already_decoded_and_falls_back_without_a_region(tmp_path, monkeypatch):
    image = scene((400, 300))
    decoded = SimpleNamespace(image=image)
    original = decoder.Original(SimpleNamespace(), decode=lambda *_, **__: decoded)
    original()

    def no_region(*_):
        raise AssertionError("a loaded frame must be reused")

    monkeypatch.setattr(decoder, "open_region", no_region)
    assert afsharp.from_original(original, (0.5, 0.5)) == afsharp.measure(image, (0.5, 0.5))

    # RAW-only or unreadable regions fall back to the (memoised) full decode.
    monkeypatch.undo()
    fallback = decoder.Original(SimpleNamespace(primary=Path("x.ARW"), raw=None), decode=lambda *_, **__: decoded)
    assert afsharp.from_original(fallback, (0.5, 0.5)) == afsharp.measure(image, (0.5, 0.5))
    assert fallback.loaded


def test_refresh_of_a_stale_patch_alone_skips_the_preview(tmp_path, monkeypatch):
    path = tmp_path / "native.jpg"
    scene((1200, 900)).save(path, quality=98)
    monkeypatch.setattr(scanner, "decode_asset", lambda *_, **__: pytest.fail("no decode expected"))
    updates = scanner._refresh(_asset(path), None, None, {}, {}, False, {"point": [0.5, 0.5]}, True)
    assert set(updates) == {"af_patch"}
    assert updates["af_patch"] == afsharp.measure(decoder.decode_standard(path).image, (0.5, 0.5))
