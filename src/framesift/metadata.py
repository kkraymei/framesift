"""Read EXIF headers only. No makernote parsing, image decoding, or writing."""

from __future__ import annotations

import logging
import re
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import exifread

logging.getLogger("exifread").setLevel(logging.ERROR)

NAMES = {
    "Image Make": "品牌",
    "Image Model": "相机",
    "EXIF DateTimeOriginal": "拍摄时间",
    "EXIF ExposureTime": "曝光时间",
    "EXIF FNumber": "光圈",
    "EXIF ISOSpeedRatings": "ISO",
    "EXIF FocalLength": "焦距",
    "EXIF LensModel": "镜头",
    "EXIF ExposureBiasValue": "曝光补偿",
}


@lru_cache(maxsize=512)
def _cached(path: str, size: int, modified: int) -> tuple[tuple[str, object], ...]:
    with open(path, "rb") as stream:
        tags = exifread.process_file(stream, details=False, extract_thumbnail=False)
    values: dict[str, object] = {name: str(tags[tag]) for tag, name in NAMES.items() if tag in tags}
    if "曝光补偿" in values:
        values["曝光补偿"] = ev_label(values["曝光补偿"]) or values["曝光补偿"]
    if "Image Orientation" in tags:
        values["_orientation"] = int(tags["Image Orientation"].values[0])
    return tuple(values.items())


def read_metadata(path: Path) -> dict:
    """Return display fields; the result is a fresh dict the caller may modify.

    Results are memoised by (path, size, mtime) because pairing and RAW decoding
    both read the same headers during one scan.
    """
    try:
        stat = path.stat()
        return dict(_cached(str(path), stat.st_size, stat.st_mtime_ns))
    except (OSError, ValueError, TypeError, IndexError, KeyError, OverflowError, AttributeError):
        return {}


def pairing_conflicts(jpeg: Path, raw: Path) -> bool:
    """Reject obvious mismatches; missing tags are not treated as proof of identity."""
    a, b = read_metadata(jpeg), read_metadata(raw)
    return any(
        a.get(key) and b.get(key) and str(a[key]).strip() != str(b[key]).strip() for key in ("相机", "拍摄时间")
    )


def ev_label(value) -> str | None:
    """Exposure compensation as "+0.7 EV" / "0 EV" from an EXIF rational ("-2/3", "0.666…")."""
    try:
        number = float(Fraction(str(value).strip()))
    except (ValueError, ZeroDivisionError):
        return None
    return "0 EV" if abs(number) < 0.05 else f"{number:+.1f} EV"


def lens_reach(meta: dict) -> float | None:
    """Longest focal length of the lens (with a teleconverter) from its EXIF name, if readable."""
    lens = str(meta.get("镜头", ""))
    found = re.search(r"(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?\s*mm", lens, re.IGNORECASE)
    if not found:
        return None
    reach = float(found.group(2) or found.group(1))
    tele = re.search(r"\+\s*(\d(?:\.\d+)?)\s*x|(\d(?:\.\d+)?)\s*x\s*(?:tele|extender)", lens, re.IGNORECASE)
    if tele:
        reach *= float(tele.group(1) or tele.group(2))
    return reach
