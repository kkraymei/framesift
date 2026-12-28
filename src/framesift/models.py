"""Shared constants and the immutable photo asset description."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

RAW_EXTENSIONS = frozenset(
    {
        ".arw", ".sr2", ".srf",  # Sony
        ".cr2", ".cr3", ".crw",  # Canon
        ".nef", ".nrw",  # Nikon
        ".raf",  # Fujifilm
        ".rw2", ".raw",  # Panasonic / Leica
        ".orf",  # OM System / Olympus
        ".pef",  # Pentax
        ".dng",  # Adobe / Leica / phones
        ".rwl",  # Leica
        ".3fr", ".fff",  # Hasselblad
        ".iiq",  # Phase One
        ".erf",  # Epson
        ".mos",  # Leaf
        ".kdc", ".dcr",  # Kodak
        ".srw",  # Samsung
        ".x3f",  # Sigma
        ".mrw",  # Minolta
        ".mef",  # Mamiya
        ".gpr",  # GoPro
    }
)
JPEG_EXTENSIONS = frozenset({".jpg", ".jpeg", ".jpe", ".jfif"})
IMAGE_EXTENSIONS = (
    RAW_EXTENSIONS
    | JPEG_EXTENSIONS
    | {".png", ".tif", ".tiff", ".webp", ".bmp", ".heic", ".heif", ".hif", ".avif"}
)
# Bump whenever measurements, thumbnails or digests change; cached rows are then re-analysed.
# 5: multi-picture (MPO) JPEGs now use libjpeg's scaled decode like plain JPEGs.
ANALYSIS_VERSION = 5
MARKS = {"": "未标记", "keep": "保留候选", "review": "待检查", "ignore": "忽略"}


def path_id(path: Path, folder: Path | None = None) -> str:
    """``folder`` is the file's folder if already resolved: only links make resolving the file itself
    lead elsewhere, and those are never listed."""
    resolved = path.resolve() if folder is None else folder / path.name
    return hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Asset:
    paths: tuple[Path, ...]
    primary: Path
    raw: Path | None = None

    @cached_property  # resolving a path asks the disk
    def id(self) -> str:
        return path_id(self.primary)

    @property
    def kind(self) -> str:
        if self.raw and self.primary.suffix.lower() in JPEG_EXTENSIONS:
            return "RAW＋JPEG"
        return "RAW" if self.primary.suffix.lower() in RAW_EXTENSIONS else self.primary.suffix[1:].upper()

    def fingerprint(self, mode: str, sensitivity: float = 1.0) -> str:
        values = []
        for path in self.paths:
            stat = path.stat()
            values.append((str(path), stat.st_size, stat.st_mtime_ns))
        # Precise scans now measure half-size RAW development. Only their RAW photos change, so
        # they carry their own marker and every other cached analysis stays valid.
        version = f"{ANALYSIS_VERSION}-half" if mode == "precise" and self.raw else ANALYSIS_VERSION
        return hashlib.sha256(json.dumps([version, mode, sensitivity, values]).encode()).hexdigest()

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "paths": [str(p) for p in self.paths],
            "primary": str(self.primary),
            "raw": str(self.raw) if self.raw else None,
            "kind": self.kind,
        }


def from_record(record: dict) -> Asset:
    return Asset(
        tuple(Path(p) for p in record["paths"]),
        Path(record["primary"]),
        Path(record["raw"]) if record.get("raw") else None,
    )
