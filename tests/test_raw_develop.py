"""RAW development on a small synthetic Bayer DNG written by the test itself."""

import struct

import numpy as np
import pytest

from framesift import decoder
from framesift.models import Asset

pytest.importorskip("rawpy")
W, H = 1200, 800


def write_dng(path, orientation=1):
    rgb = np.empty((H, W, 3), np.float32)
    rgb[:] = (0.25, 0.5, 0.3)  # neutral grey through the AsShotNeutral below
    rgb[:, W // 2 :] *= 0.4
    mosaic = np.empty((H, W), np.float32)
    mosaic[0::2, 0::2], mosaic[1::2, 1::2] = rgb[0::2, 0::2, 0], rgb[1::2, 1::2, 2]
    mosaic[0::2, 1::2], mosaic[1::2, 0::2] = rgb[0::2, 1::2, 1], rgb[1::2, 0::2, 1]
    data = (mosaic * 15000 + 512).astype("<u2").tobytes()

    def rationals(*values):
        return b"".join(struct.pack("<ii", round(v * 10000), 10000) for v in values)

    def short(*values):
        return struct.pack(f"<{len(values)}H", *values)

    def long(value):
        return struct.pack("<I", value)

    tags = [
        (254, 4, 1, long(0)), (256, 4, 1, long(W)), (257, 4, 1, long(H)), (258, 3, 1, short(16)),
        (259, 3, 1, short(1)), (262, 3, 1, short(32803)), (271, 2, 5, b"Test\0"), (272, 2, 5, b"Test\0"),
        (273, 4, 1, None), (274, 3, 1, short(orientation)), (277, 3, 1, short(1)), (278, 4, 1, long(H)),
        (279, 4, 1, long(len(data))), (33421, 3, 2, short(2, 2)), (33422, 1, 4, bytes([0, 1, 1, 2])),
        (50706, 1, 4, bytes([1, 4, 0, 0])), (50708, 2, 5, b"Test\0"), (50714, 3, 1, short(512)),
        (50717, 4, 1, long(16383)), (50721, 10, 9, rationals(0.9, -0.3, -0.1, -0.4, 1.2, 0.2, -0.05, 0.2, 0.6)),
        (50728, 5, 3, rationals(0.5, 1, 0.6)), (50778, 3, 1, short(21)),
    ]
    start = 8 + 2 + 12 * len(tags) + 4
    strip = start + sum(len(v) + len(v) % 2 for *_, v in tags if v is not None and len(v) > 4)
    entries = extra = b""
    for tag, kind, count, value in tags:
        value = long(strip) if value is None else value
        if len(value) <= 4:
            entries += struct.pack("<HHI", tag, kind, count) + value.ljust(4, b"\0")
        else:
            entries += struct.pack("<HHII", tag, kind, count, start + len(extra))
            extra += value + b"\0" * (len(value) % 2)
    path.write_bytes(b"II*\0" + long(8) + short(len(tags)) + entries + bytes(4) + extra + data)
    return path


@pytest.mark.parametrize(("orientation", "size"), [(1, (W, H)), (6, (H, W))])
def test_previews_develop_at_half_size_with_the_same_framing_and_tones(tmp_path, orientation, size):
    path = write_dng(tmp_path / "a.dng", orientation)
    before = path.read_bytes()
    full = decoder.decode_raw(path, full=True)
    quick = decoder.decode_raw(path, full=True, limit=600)
    assert full.source == "RAW 完整解码" and quick.source == "RAW 快速显影"
    assert full.image.size == size and max(quick.image.size) == 600
    assert quick.metadata["原始像素"] == full.metadata["原始像素"] == f"{size[0]} × {size[1]}"
    assert quick.sensor["raw_highlight_ratio"] == full.sensor["raw_highlight_ratio"] == 0
    a, b = (np.asarray(d.image.resize((60, 60)), dtype=float) for d in (full, quick))
    assert np.abs(a - b)[5:-5, 5:-5].mean() < 2
    assert path.read_bytes() == before


def test_requests_above_half_the_sensor_use_the_full_development(tmp_path):
    found = decoder.decode_raw(write_dng(tmp_path / "a.dng"), full=True, limit=601)
    assert found.source == "RAW 完整解码" and max(found.image.size) == 601


def test_only_raw_photos_of_precise_scans_are_measured_again(tmp_path):
    raw = write_dng(tmp_path / "a.dng")
    single, paired = Asset((raw,), raw), Asset((raw,), raw, raw)
    assert single.fingerprint("precise") != paired.fingerprint("precise")
    assert single.fingerprint("balanced") == paired.fingerprint("balanced")
