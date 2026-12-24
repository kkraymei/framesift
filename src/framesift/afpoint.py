"""Camera AF point and focus distance read from the file header, which detected subject
the point falls on, and the depth of field that distance gives.

Only Sony bodies record the point (MakerNote tag 0x2027 FocusLocation: sensor width,
height, x, y) and, on tested bodies, a focus-frame size (0x2037: width, height, flags).
They mark where and over what area the camera focused, and say nothing about whether
focus was achieved: check that at 1:1 with focus peaking.

The focus distance comes from Sony's enciphered MakerNote block 0x9402, byte 0x2D
(ExifTool's FocusPosition2). Its value is proportional to the lens magnification:
m = K × (255 − code), so the distance is f × (1 + 1/m). ExifTool's own conversion
(2^(code/16 − 5)) reads distant subjects 2–5× too far on the ILCE-7RM5. K was fitted on
personal photos against eye spacing (people, 1.25–10 m, about ±25%) and checked against
aircraft size at air shows (100 m – 1.6 km); only verified bodies are read.

A single-frame "missed focus" verdict was tried against ~360 personal photos and dropped:
peaking density and edge acutance both follow content (smooth skin, haze, glare, distant
water) far more than focus, so nearly every flag was false."""

from __future__ import annotations

import math
import struct
from pathlib import Path

VERSION = "af-3"

_SONY_HEADERS = (b"SONY DSC \0\0\0", b"SONY CAM \0\0\0", b"SONY MOBILE\0")
_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


class _Tiff:
    """Just enough TIFF/EXIF walking to reach one MakerNote tag, reading by seek."""

    def __init__(self, stream, base: int):
        self.stream, self.base = stream, base
        order = self._read(base, 2)
        if order not in (b"II", b"MM"):
            raise ValueError("not TIFF")
        self.order = "<" if order == b"II" else ">"
        if self._unpack("H", base + 2) != 42:
            raise ValueError("not TIFF")

    def _read(self, offset: int, size: int) -> bytes:
        self.stream.seek(offset)
        data = self.stream.read(size)
        if len(data) != size:
            raise ValueError("truncated")
        return data

    def _unpack(self, kind: str, offset: int):
        return struct.unpack(self.order + kind, self._read(offset, struct.calcsize(kind)))[0]

    def entries(self, offset: int) -> dict[int, tuple[int, int, int]]:
        """tag → (type, count, absolute offset of the value) for the IFD at ``offset``."""
        count = self._unpack("H", offset)
        if not 0 < count < 1000:
            raise ValueError("implausible IFD")
        found = {}
        for index in range(count):
            at = offset + 2 + 12 * index
            tag, kind, number = struct.unpack(self.order + "HHI", self._read(at, 8))
            size = _TYPE_SIZES.get(kind, 1) * number
            value = at + 8 if size <= 4 else self.base + self._unpack("I", at + 8)
            found[tag] = (kind, number, value)
        return found

    def first_ifd(self) -> int:
        return self.base + self._unpack("I", self.base + 4)

    def pointer(self, entry) -> int:
        return self.base + self._unpack("I", entry[2])

    def shorts(self, entry) -> tuple[int, ...]:
        kind, number, offset = entry
        if kind != 3:
            raise ValueError("not SHORT")
        return struct.unpack(f"{self.order}{number}H", self._read(offset, 2 * number))

    def raw(self, entry) -> bytes:
        kind, number, offset = entry
        return self._read(offset, _TYPE_SIZES.get(kind, 1) * number)

    def text(self, entry) -> str:
        return self.raw(entry).split(b"\0", 1)[0].decode("ascii", "replace").strip()

    def number(self, entry) -> float | None:
        """First value of a SHORT, LONG or RATIONAL entry."""
        kind, _, offset = entry
        if kind == 3:
            return float(self._unpack("H", offset))
        if kind == 4:
            return float(self._unpack("I", offset))
        if kind == 5:
            top, bottom = struct.unpack(self.order + "II", self._read(offset, 8))
            return top / bottom if bottom else None
        raise ValueError("not a number")


def _tiff_base(stream) -> int:
    """Offset of the TIFF header: 0 for TIFF-based RAW, the Exif APP1 payload for JPEG."""
    head = stream.read(4)
    if head[:2] in (b"II", b"MM"):
        return 0
    if head[:2] != b"\xff\xd8":
        raise ValueError("unsupported container")
    offset = 2
    while True:
        stream.seek(offset)
        marker = stream.read(4)
        if len(marker) < 4 or marker[0] != 0xFF or marker[1] in (0xDA, 0xD9):
            raise ValueError("no Exif segment")
        length = struct.unpack(">H", marker[2:])[0]
        if marker[1] == 0xE1 and stream.read(6) == b"Exif\0\0":
            return offset + 10
        offset += 2 + length


# Sony substitution cipher for 0x9050, 0x94xx and 0x2010: plain b is stored as b³ mod 249.
_DECIPHER = list(range(256))
for _plain in range(249):
    _DECIPHER[pow(_plain, 3, 249)] = _plain
del _plain

FOCUS_MODELS = frozenset({"ILCE-7RM5"})  # bodies whose focus code and K were checked
FOCUS_CODE_AT = 0x2D  # byte of the deciphered 0x9402 block
K = 2.5e-4  # magnification per focus code step below 255
# Lowest code the fit was checked at (≈ 39× the focal length). The code still orders
# distances below it, but one byte of linear magnification cannot reach close-up focus
# (at code 0 it stops near 16× the focal length), so nearer shots get a bound only.
CALIBRATED_LOW = 150
COC_FULL_FRAME = 0.03  # mm, the usual full-frame circle of confusion
MAX_FRAME_SHARE = 0.25  # larger 0x2037 values include uninitialised / non-frame data


def _sony_note(tiff: _Tiff, stream, exif: dict) -> dict | None:
    note = exif.get(0x927C)
    if note is None:
        return None
    start = note[2]
    stream.seek(start)
    head = stream.read(12)
    return tiff.entries(start + 12 if any(head.startswith(h) for h in _SONY_HEADERS) else start)


def _point(tiff: _Tiff, note: dict) -> tuple[float, float] | None:
    entry = note.get(0x2027)
    if entry is None:
        return None
    width, height, x, y = tiff.shorts(entry)[:4]
    if width <= 0 or height <= 0 or not (0 < x <= width and 0 < y <= height):
        return None
    return x / width, y / height


def _frame_size(tiff: _Tiff, note: dict) -> tuple[float, float] | None:
    """Normalised (width, height) of the recorded AF frame, in sensor orientation.

    On ILCE-7RM5 files 0x2037 is an UNDEFINED value of six bytes: two little/big-endian
    SHORT-like dimensions followed by flags.  Retain only a frame that fits inside the
    sensor at a plausible size.  One real file contains 4914 x 3441 in a 6240 x 4160
    frame with zero flags, far larger than any drawn AF area; that falls back to the
    marker's default size rather than covering most of the picture.
    """
    frame, location = note.get(0x2037), note.get(0x2027)
    if frame is None or location is None:
        return None
    raw = tiff.raw(frame)
    if len(raw) < 4:
        return None
    sensor_width, sensor_height = tiff.shorts(location)[:2]
    width, height = struct.unpack(tiff.order + "HH", raw[:4])
    if sensor_width <= 0 or sensor_height <= 0 or width <= 0 or height <= 0:
        return None
    if width > sensor_width * MAX_FRAME_SHARE or height > sensor_height * MAX_FRAME_SHARE:
        return None
    return width / sensor_width, height / sensor_height


def _focus(tiff: _Tiff, ifd0: dict, exif: dict, note: dict) -> dict | None:
    """The raw focus code with the lens settings needed to turn it into distances."""
    model = tiff.text(ifd0[0x0110]) if 0x0110 in ifd0 else ""
    block = note.get(0x9402)
    if model not in FOCUS_MODELS or block is None or block[1] <= FOCUS_CODE_AT:
        return None
    code = _DECIPHER[tiff.raw(block)[FOCUS_CODE_AT]]
    focal = tiff.number(exif[0x920A]) if 0x920A in exif else None
    if not code or not focal or focal <= 0:
        return None
    found = {"code": code, "focal": round(focal, 2)}
    aperture = tiff.number(exif[0x829D]) if 0x829D in exif else None
    if aperture and aperture > 0:
        found["fnumber"] = round(aperture, 2)
    equivalent = tiff.number(exif[0xA405]) if 0xA405 in exif else None
    if equivalent and equivalent > focal * 1.05:  # APS-C crop mode on a full-frame body
        found["crop"] = round(equivalent / focal, 3)
    return found


def read_header(path: Path) -> dict:
    """What the Sony MakerNote says about focus: ``point`` (x, y), ``frame`` (width,
    height) in 0..1 of the sensor frame before rotation, and ``focus`` (see ``_focus``),
    each only when present and plausible."""
    found: dict = {}
    try:
        with open(path, "rb") as stream:
            tiff = _Tiff(stream, _tiff_base(stream))
            ifd0 = tiff.entries(tiff.first_ifd())
            if 0x8769 not in ifd0:
                return found
            exif = tiff.entries(tiff.pointer(ifd0[0x8769]))
            note = _sony_note(tiff, stream, exif)
            if note is None:
                return found
            point = _point(tiff, note)
            if point is not None:
                found["point"] = point
            try:
                frame = _frame_size(tiff, note)
            except (ValueError, struct.error):
                frame = None
            if frame is not None:
                found["frame"] = frame
            try:
                focus = _focus(tiff, ifd0, exif, note)
            except (ValueError, struct.error):
                focus = None
            if focus is not None:
                found["focus"] = focus
    except (OSError, ValueError, struct.error):
        return {}
    return found


def read_point(path: Path) -> tuple[float, float] | None:
    """Sony FocusLocation as (x, y) in 0..1 of the sensor frame (before any rotation)."""
    return read_header(path).get("point")


def orient(point: tuple[float, float], orientation: int | None) -> tuple[float, float]:
    """Map a sensor-frame point into the displayed (EXIF-rotated) frame."""
    x, y = point
    return {
        3: (1 - x, 1 - y),
        6: (1 - y, x),  # displayed rotated 90° clockwise
        8: (y, 1 - x),  # displayed rotated 90° anticlockwise
    }.get(orientation or 1, (x, y))


def orient_frame(frame: tuple[float, float], orientation: int | None) -> tuple[float, float]:
    """Map an AF frame's normalised (width, height) into the displayed orientation."""
    width, height = frame
    return (height, width) if orientation in (6, 8) else (width, height)


def analyse(asset) -> dict:
    """The AF record for an asset: ``{"version", "point": [x, y], "frame": [w, h],
    "focus": {...}}`` in the displayed frame; absent fields are left out."""
    from .metadata import read_metadata

    for path in (asset.raw, asset.primary):
        if path is None:
            continue
        found = read_header(path)
        if not found:
            continue
        record = {"version": VERSION}
        orientation = read_metadata(path).get("_orientation")
        if "point" in found:
            x, y = orient(found["point"], orientation)
            record["point"] = [round(x, 4), round(y, 4)]
        if "frame" in found:
            width, height = orient_frame(found["frame"], orientation)
            record["frame"] = [round(width, 4), round(height, 4)]
        if "focus" in found:
            record["focus"] = found["focus"]
        return record
    return {"version": VERSION}


def safe_analyse(asset) -> dict:
    try:
        return analyse(asset)
    except Exception as exc:  # never let the AF point break a scan
        return {"version": VERSION, "error": f"{type(exc).__name__}: {exc}"}


def current(record: dict) -> bool:
    return (record.get("af") or {}).get("version") == VERSION


NEAR = 0.06  # a point this close to a subject box (share of the frame) counts as beside it


def relation(af: dict, subject: dict | None, margin: float = 0.02) -> tuple[str, str] | None:
    """How the AF point relates to the detected subjects, as (kind, subject category):
    "main" / "other" when it falls on one, "near" when it sits just beside one (moving
    subjects often run ahead of the recorded point), "off" when it misses them all.
    None when there is no point or nothing was detected to compare with."""
    from .subjects import category

    point = (af or {}).get("point")
    detections = [
        (index, d) for index, d in enumerate((subject or {}).get("detections") or [])
        if d.get("box") and (index == 0 or d.get("score", 0) >= 0.4)
    ]
    if not point or not detections:
        return None
    x, y = point
    nearest = None
    for index, detection in detections:
        left, top, right, bottom = detection["box"]
        kind = category(detection.get("label", ""))
        if left - margin <= x <= right + margin and top - margin <= y <= bottom + margin:
            return ("main" if index == 0 else "other"), kind
        gap = max(left - x, 0, x - right) ** 2 + max(top - y, 0, y - bottom) ** 2
        if nearest is None or gap < nearest[0]:
            nearest = gap, kind
    if nearest[0] ** 0.5 <= NEAR:
        return "near", nearest[1]
    return "off", ""


def position(point) -> str:
    """Where a normalised point sits, in thirds: "中央", "左上", "右侧偏下"…"""
    x, y = point
    column = "左" if x < 1 / 3 else "右" if x > 2 / 3 else ""
    row = "上" if y < 1 / 3 else "下" if y > 2 / 3 else ""
    if not column and not row:
        return "画面中央"
    if column and row:
        return f"画面{column}{row}"
    return f"画面{column}侧" if column else f"画面中部偏{row}"


def summary(record: dict) -> str:
    """One line for the inspector, e.g. "画面中央 · 落在主要主体（人物）上"; "" without a point."""
    af = record.get("af") or {}
    if not af.get("point"):
        return ""
    place = position(af["point"])
    found = relation(af, record.get("subject"))
    if found is None:
        return place
    kind, name = found
    text = {
        "main": f"落在主要主体（{name}）上",
        "other": f"落在其他主体（{name}）上",
        "near": f"紧挨{name}，但未落在主体上",
        "off": "不在识别到的主体上",
    }[kind]
    return f"{place} · {text}"


def distance(focus: dict | None) -> float | None:
    """Estimated subject distance in metres (``math.inf`` at the infinity stop), or None."""
    if not focus or not focus.get("code") or not focus.get("focal"):
        return None
    steps = 255 - focus["code"]
    if steps <= 0:
        return math.inf
    return focus["focal"] * (1 + 1 / (K * steps)) / 1000


def depth_of_field(focus: dict | None) -> tuple[float, float, float] | None:
    """(near, far, hyperfocal) in metres by the thin-lens formulas, far = inf past the
    hyperfocal distance. Needs the aperture; the circle of confusion follows the crop."""
    subject = distance(focus)
    if subject is None or not focus.get("fnumber") or focus["code"] < CALIBRATED_LOW:
        return None
    f = focus["focal"] / 1000
    coc = COC_FULL_FRAME / focus.get("crop", 1) / 1000
    hyperfocal = f * f / (focus["fnumber"] * coc) + f
    if math.isinf(subject):
        return hyperfocal - f, math.inf, hyperfocal  # the limit of ``near`` as subject → ∞
    near = subject * (hyperfocal - f) / (hyperfocal + subject - 2 * f)
    far = subject * (hyperfocal - f) / (hyperfocal - subject) if subject < hyperfocal else math.inf
    return near, far, hyperfocal


def metres(value: float) -> str:
    """A distance as people say it: "35 厘米", "4.2 米", "35 米", "530 米", "1.6 公里"."""
    if math.isinf(value):
        return "无穷远"
    if value < 1:
        return f"{max(1, round(value * 100))} 厘米"
    if value < 10:
        return f"{value:.1f} 米"
    if value < 100:
        return f"{round(value)} 米"
    if value < 1000:
        return f"{round(value, -1):.0f} 米"
    return f"{value / 1000:.1f} 公里"


def focus_summary(record: dict) -> str:
    """One inspector line about focus distance and depth of field, or "" without data, e.g.
    "约 4.2 米 · 景深约 3.9–4.6 米（共 70 厘米，估算）"."""
    focus = (record.get("af") or {}).get("focus")
    subject = distance(focus)
    if subject is None:
        return ""
    if focus["code"] < CALIBRATED_LOW:
        bound = distance({**focus, "code": CALIBRATED_LOW})
        return f"近于 {metres(bound)}（超出标定范围，不估算景深）"
    head = "无穷远" if math.isinf(subject) else f"约 {metres(subject)}"
    field = depth_of_field(focus)
    if field is None:
        return f"{head}（估算）"
    near, far, _ = field
    if math.isinf(far):
        return f"{head} · 景深约 {metres(near)}至无穷远（估算）"
    span = far - near
    depth = "不足 1 厘米" if span < 0.01 else metres(span)
    start, end = metres(near), metres(far)
    if start.split()[1] == end.split()[1]:
        start = start.split()[0]  # "3.9–4.6 米" rather than "3.9 米–4.6 米"
    return f"{head} · 景深约 {start}–{end}（共 {depth}，估算）"
