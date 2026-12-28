"""Camera AF point: reading Sony FocusLocation, rotation, subject relation and the overlay."""

import math
import struct

import numpy as np
import pytest
from PIL import Image
from test_ui import application, drain, four  # noqa: F401  (shared fixtures)

from frameshift import afpoint
from frameshift.models import Asset
from frameshift.scanner import scan
from frameshift.storage import Store
from frameshift.viewer import AF_OFF_SUBJECT, AF_ON_MAIN, AF_ON_OTHER, AF_UNKNOWN, af_marker, draw_af


def _encipher(plain: bytes) -> bytes:
    return bytes(pow(b, 3, 249) if b < 249 else b for b in plain)


def sony_tiff(location=(9504, 6336, 2376, 1584), orientation=1, header=b"SONY DSC \0\0\0", order="<",
              model=None, focus_code=None, focal=None, fnumber=None, equivalent=None, frame=None) -> bytes:
    """Minimal TIFF: IFD0 (orientation, model, Exif pointer) → Exif IFD (lens settings,
    MakerNote) → Sony IFD (0x2027 FocusLocation, enciphered 0x9402 with the focus code)."""
    o = order

    def block(entries, at):
        """An IFD at ``at`` followed by the values that do not fit in their entries."""
        data_at = at + 2 + 12 * len(entries) + 4
        head, data = struct.pack(o + "H", len(entries)), b""
        for tag, kind, count, value in entries:
            if isinstance(value, int):  # an offset already placed elsewhere
                field = struct.pack(o + "I", value)
            elif len(value) <= 4:
                field = value.ljust(4, b"\0")
            else:
                field = struct.pack(o + "I", data_at + len(data))
                data += value + b"\0" * (len(value) % 2)
            head += struct.pack(o + "HHI", tag, kind, count) + field
        return head + struct.pack(o + "I", 0) + data

    def rational(value):
        return struct.pack(o + "II", round(value * 100), 100)

    ifd0_entries = [(0x0112, 3, 1, struct.pack(o + "H", orientation))]
    if model is not None:
        text = model.encode() + b"\0"
        ifd0_entries.append((0x0110, 2, len(text), text))
    exif_entries = []
    if fnumber is not None:
        exif_entries.append((0x829D, 5, 1, rational(fnumber)))
    if focal is not None:
        exif_entries.append((0x920A, 5, 1, rational(focal)))
    if equivalent is not None:
        exif_entries.append((0xA405, 3, 1, struct.pack(o + "H", equivalent)))
    note_entries = []
    if location is not None:
        note_entries.append((0x2027, 3, 4, struct.pack(o + "4H", *location)))
    if frame is not None:
        note_entries.append((0x2037, 7, 6, struct.pack(o + "HH", *frame) + b"\x01\x01"))
    if focus_code is not None:
        plain = bytearray(range(7, 7 + 0x40))
        plain[0x2D] = focus_code
        note_entries.append((0x9402, 7, len(plain), _encipher(bytes(plain))))

    ifd0_at = 8
    ifd0 = block(ifd0_entries + [(0x8769, 4, 1, 0)], ifd0_at)  # sized first, pointer set below
    exif_at = ifd0_at + len(ifd0)
    ifd0 = block(ifd0_entries + [(0x8769, 4, 1, exif_at)], ifd0_at)
    exif = block(exif_entries + [(0x927C, 7, 1, 0)], exif_at)
    note_at = exif_at + len(exif)
    note = header + block(note_entries, note_at + len(header))
    exif = block(exif_entries + [(0x927C, 7, len(note), note_at)], exif_at)
    return (b"II" if o == "<" else b"MM") + struct.pack(o + "HI", 42, ifd0_at) + ifd0 + exif + note


def sony_jpeg(path, size=(600, 400), **kwargs):
    Image.new("RGB", size, (90, 100, 110)).save(path, exif=b"Exif\0\0" + sony_tiff(**kwargs))
    return path


def test_reads_focus_location_from_jpeg_and_tiff_containers(tmp_path):
    jpeg = sony_jpeg(tmp_path / "a.jpg", location=(9504, 6336, 2376, 4752))
    assert afpoint.read_point(jpeg) == pytest.approx((0.25, 0.75))
    raw = tmp_path / "b.arw"
    raw.write_bytes(sony_tiff(location=(6000, 4000, 4500, 1000), order=">", header=b""))
    assert afpoint.read_point(raw) == pytest.approx((0.75, 0.25))


def test_missing_or_damaged_data_gives_no_point(tmp_path):
    plain = tmp_path / "plain.jpg"
    Image.new("RGB", (60, 40)).save(plain)
    assert afpoint.read_point(plain) is None
    assert afpoint.read_point(sony_jpeg(tmp_path / "zero.jpg", location=(9504, 6336, 0, 0))) is None
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(sony_jpeg(tmp_path / "ok.jpg").read_bytes()[:120])
    assert afpoint.read_point(broken) is None
    assert afpoint.read_point(tmp_path / "absent.jpg") is None


@pytest.mark.parametrize(("orientation", "expected"), [(1, (0.2, 0.3)), (3, (0.8, 0.7)), (6, (0.7, 0.2)),
                                                       (8, (0.3, 0.8))])
def test_point_follows_the_displayed_rotation(orientation, expected):
    assert afpoint.orient((0.2, 0.3), orientation) == pytest.approx(expected)


def test_analyse_uses_the_file_orientation(tmp_path):
    path = sony_jpeg(tmp_path / "portrait.jpg", location=(9504, 6336, 1901, 1901), orientation=8)
    record = afpoint.analyse(Asset((path,), path))
    assert record["version"] == afpoint.VERSION and record["point"] == pytest.approx([0.3, 0.8])
    plain = tmp_path / "plain.jpg"
    Image.new("RGB", (60, 40)).save(plain)
    assert afpoint.analyse(Asset((plain,), plain)) == {"version": afpoint.VERSION}


def test_reads_the_recorded_focus_frame_and_rejects_implausible_sizes(tmp_path):
    sized = sony_jpeg(tmp_path / "sized.jpg", frame=(208, 211))
    found = afpoint.read_header(sized)
    assert found["frame"] == pytest.approx((208 / 9504, 211 / 6336))
    record = afpoint.analyse(Asset((sized,), sized))
    assert record["frame"] == pytest.approx([208 / 9504, 211 / 6336], abs=1e-4)
    assert record["version"] == afpoint.VERSION

    # Real files also contain this near-full-sensor value while the frame is not drawn.
    # It is not a usable focus-frame extent and must not cover most of the overlay.
    huge = afpoint.read_header(sony_jpeg(tmp_path / "huge.jpg", frame=(4914, 3441)))
    assert "frame" not in huge and "point" in huge
    for index, bad in enumerate(((0, 211), (208, 0), (3000, 200), (200, 1800))):
        none = afpoint.read_header(sony_jpeg(tmp_path / f"bad{index}.jpg", frame=bad))
        assert "frame" not in none


@pytest.mark.parametrize(("orientation", "expected"), [
    (1, (208 / 9504, 211 / 6336)),
    (3, (208 / 9504, 211 / 6336)),
    (6, (211 / 6336, 208 / 9504)),
    (8, (211 / 6336, 208 / 9504)),
])
def test_focus_frame_follows_the_displayed_rotation(tmp_path, orientation, expected):
    path = sony_jpeg(tmp_path / "rotated.jpg", location=(9504, 6336, 2376, 1584), frame=(208, 211),
                     orientation=orientation)
    assert afpoint.analyse(Asset((path,), path))["frame"] == pytest.approx(expected, abs=1e-4)


def test_marker_draws_the_recorded_frame_size_and_falls_back_without_one():
    sized = {"af": {"point": [0.5, 0.5], "frame": [0.03, 0.04]}}
    marker = af_marker(sized)
    assert marker[:2] == ([0.5, 0.5], AF_UNKNOWN) and marker[2] == pytest.approx((0.03, 0.04))
    actual = np.zeros((400, 600, 4), np.uint8)
    draw_af(actual, marker)
    fallback = np.zeros((400, 600, 4), np.uint8)
    draw_af(fallback, ([0.5, 0.5], AF_UNKNOWN))
    actual_x = np.flatnonzero((actual[:, :, 3] > 0).any(axis=0))
    fallback_x = np.flatnonzero((fallback[:, :, 3] > 0).any(axis=0))
    assert actual_x[-1] - actual_x[0] < fallback_x[-1] - fallback_x[0]
    assert actual_x[-1] - actual_x[0] <= 24 and actual[200, 300, 3] > 0
    invalid = {"af": {"point": [0.5, 0.5], "frame": [0, 0.04]}}
    assert af_marker(invalid)[2] is None


def detections(*items):
    return {"detections": [{"label": label, "score": score, "box": box} for label, score, box in items]}


def test_relation_and_summary_name_the_subject_under_the_point():
    subject = detections(("人物", 0.9, [0.4, 0.2, 0.6, 0.9]), ("飞机", 0.8, [0.05, 0.05, 0.2, 0.2]),
                         ("狗", 0.2, [0.7, 0.7, 0.9, 0.9]))
    on = {"af": {"point": [0.5, 0.5]}, "subject": subject}
    assert afpoint.relation(on["af"], subject) == ("main", "人物")
    assert afpoint.summary(on) == "画面中央 · 落在主要主体（人物）上"
    assert afpoint.relation({"point": [0.1, 0.1]}, subject) == ("other", "飞机")
    assert afpoint.relation({"point": [0.65, 0.5]}, subject) == ("near", "人物")
    # The uncertain dog is ignored: a point on it is clear of every subject worth naming.
    assert afpoint.relation({"point": [0.85, 0.85]}, subject) == ("off", "")
    assert afpoint.summary({"af": {"point": [0.85, 0.85]}, "subject": subject}) == "画面右下 · 不在识别到的主体上"
    assert afpoint.relation({"point": [0.5, 0.5]}, {}) is None
    assert afpoint.summary({"af": {"point": [0.1, 0.5]}}) == "画面左侧"
    assert afpoint.summary({"af": {"version": afpoint.VERSION}}) == ""


def test_marker_colour_and_drawing():
    subject = detections(("人物", 0.9, [0.4, 0.2, 0.6, 0.9]), ("飞机", 0.8, [0.05, 0.05, 0.2, 0.2]))
    colour = lambda point, s=subject: af_marker({"af": {"point": point}, "subject": s})[1]  # noqa: E731
    assert colour([0.5, 0.5]) == AF_ON_MAIN and colour([0.1, 0.1]) == AF_ON_OTHER
    assert colour([0.9, 0.9]) == AF_OFF_SUBJECT and colour([0.5, 0.5], {}) == AF_UNKNOWN
    assert af_marker({"af": {"version": afpoint.VERSION}}) is None
    overlay = np.zeros((400, 600, 4), np.uint8)
    draw_af(overlay, ([0.5, 0.5], AF_ON_MAIN))
    drawn = overlay[:, :, 3] > 0
    assert drawn[200, 300] and drawn[200, 300 - 18] and not drawn[200, 300 - 10]
    assert not drawn[:150].any() and not drawn[:, :250].any()


def test_scan_records_the_point_and_fills_old_caches(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    sony_jpeg(photos / "a.jpg", location=(9504, 6336, 4752, 3168))
    records, errors, _ = scan(photos, tmp_path / "data", recognize=False)
    assert not errors and records[0]["af"]["point"] == pytest.approx([0.5, 0.5])
    store = Store(tmp_path / "data", source_root=photos)
    store.save_fields(records[0]["id"], {"af": {"version": "old"}})
    store.close()
    records, _, _ = scan(photos, tmp_path / "data", recognize=False)
    assert records[0]["af"]["version"] == afpoint.VERSION and records[0]["af"]["point"] == pytest.approx([0.5, 0.5])


def test_compare_af_overlay_and_zoom_to_point(application, four):  # noqa: F811
    window, identities = four
    window.compare_section(window.gallery.sections[0])
    drain(application, window)
    compare = window.compare
    for panel in window.panels:
        panel.record["af"] = {"version": afpoint.VERSION, "point": [0.25, 0.75]}
    assert all(panel.view.overlay.pixmap().isNull() for panel in window.panels)
    compare.af_button.setChecked(True)
    assert all(not panel.view.overlay.pixmap().isNull() for panel in window.panels)
    compare.af_button.setChecked(False)
    compare.zoom_to_af()
    assert compare.af_button.isChecked() and compare.focus_button.isChecked()
    for panel in window.panels:
        view = panel.view
        assert abs(view.zoom_percent() - 100) < 0.5
        centre = view.mapToScene(view.viewport().rect().center())
        # Centred on the point, unless the view cannot scroll that far in a small image.
        width, height = view.image.width(), view.image.height()
        assert centre.x() <= width * 0.5 + 1 and centre.y() >= height * 0.5 - 1


def test_reads_the_focus_code_and_lens_settings_of_verified_bodies(tmp_path):
    settings = dict(model="ILCE-7RM5", focal=70, fnumber=2.8, equivalent=70)
    jpeg = sony_jpeg(tmp_path / "a.jpg", focus_code=174, **settings)
    assert afpoint.read_header(jpeg)["focus"] == {"code": 174, "focal": 70.0, "fnumber": 2.8}
    raw = tmp_path / "b.arw"
    raw.write_bytes(sony_tiff(order=">", header=b"", location=None, focus_code=254, model="ILCE-7RM5",
                              focal=400, fnumber=5.6, equivalent=600))
    found = afpoint.read_header(raw)
    assert "point" not in found and found["focus"] == {"code": 254, "focal": 400.0, "fnumber": 5.6, "crop": 1.5}
    # Unverified bodies, a zero code or a missing focal length give no distance.
    assert "focus" not in afpoint.read_header(sony_jpeg(tmp_path / "c.jpg", focus_code=174,
                                                        **{**settings, "model": "ILCE-7M4"}))
    assert "focus" not in afpoint.read_header(sony_jpeg(tmp_path / "d.jpg", focus_code=0, **settings))
    assert "focus" not in afpoint.read_header(sony_jpeg(tmp_path / "e.jpg", focus_code=174, model="ILCE-7RM5"))
    record = afpoint.analyse(Asset((jpeg,), jpeg))
    assert record["point"] == pytest.approx([0.25, 0.25]) and record["focus"]["code"] == 174


def test_distance_follows_magnification():
    # m = K × (255 − code); distance = f × (1 + 1/m).
    assert afpoint.distance({"code": 174, "focal": 70}) == pytest.approx(0.07 * (1 + 1 / (afpoint.K * 81)))
    assert afpoint.distance({"code": 174, "focal": 70}) == pytest.approx(3.53, abs=0.01)
    assert afpoint.distance({"code": 254, "focal": 400}) == pytest.approx(1600.4)
    assert afpoint.distance({"code": 255, "focal": 24}) == math.inf
    assert afpoint.distance({"code": 0, "focal": 24}) is None and afpoint.distance(None) is None


def test_depth_of_field_by_thin_lens_formulas():
    near, far, hyperfocal = afpoint.depth_of_field({"code": 174, "focal": 70, "fnumber": 5})
    assert hyperfocal == pytest.approx(0.07 ** 2 / (5 * 0.00003) + 0.07)
    assert near == pytest.approx(3.19, abs=0.01) and far == pytest.approx(3.94, abs=0.01)
    # A wider aperture is shallower; APS-C crop shrinks the circle of confusion.
    wide = afpoint.depth_of_field({"code": 174, "focal": 70, "fnumber": 1.4})
    assert wide[1] - wide[0] < far - near
    crop = afpoint.depth_of_field({"code": 174, "focal": 70, "fnumber": 5, "crop": 1.5})
    assert crop[1] - crop[0] < far - near
    # Past the hyperfocal distance the field runs to infinity.
    assert afpoint.depth_of_field({"code": 254, "focal": 400, "fnumber": 5.6})[1] == math.inf
    assert afpoint.depth_of_field({"code": 255, "focal": 24, "fnumber": 4})[0] == pytest.approx(4.8, abs=0.01)
    assert afpoint.depth_of_field({"code": 174, "focal": 70}) is None


def test_focus_summary_text():
    line = lambda **focus: afpoint.focus_summary({"af": {"focus": focus}})  # noqa: E731
    assert line(code=174, focal=70, fnumber=5) == "约 3.5 米 · 景深约 3.2–3.9 米（共 75 厘米，估算）"
    assert line(code=227, focal=70, fnumber=2.8) == "约 10 米 · 景深约 8.6–12 米（共 3.6 米，估算）"
    assert line(code=254, focal=400, fnumber=5.6) == "约 1.6 公里 · 景深约 600 米至无穷远（估算）"
    assert line(code=255, focal=24, fnumber=4) == "无穷远 · 景深约 4.8 米至无穷远（估算）"
    assert line(code=174, focal=70) == "约 3.5 米（估算）"
    assert line(code=156, focal=50, fnumber=1.2) == "约 2.1 米 · 景深约 2.0–2.1 米（共 12 厘米，估算）"
    # Below the calibrated codes only an upper bound is given.
    assert line(code=138, focal=50, fnumber=1.2) == "近于 2.0 米（超出标定范围，不估算景深）"
    assert afpoint.depth_of_field({"code": 138, "focal": 50, "fnumber": 1.2}) is None
    assert afpoint.focus_summary({"af": {"version": afpoint.VERSION}}) == ""
    assert [afpoint.metres(v) for v in (0.354, 4.24, 35.4, 534, 1600)] == ["35 厘米", "4.2 米", "35 米", "530 米", "1.6 公里"]
