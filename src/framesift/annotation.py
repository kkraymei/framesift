"""Small, dependency-free store for manual subject-box and focus annotations.

Only photo paths and human labels are saved, in one JSON file outside every source
tree.  Images are never copied, modified or embedded in the annotation file.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
FOCUS_STATES = {"": "未标注", "sharp": "合焦", "soft": "对焦不实或抖动", "uncertain": "不确定"}
BOX_STATES = {"": "未判断", "none": "没有需要框出的主体"}


def photo_id(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:24]


def outside(path: Path, roots: list[Path]) -> bool:
    """Whether ``path`` lies outside every source file/directory (after resolving links)."""
    target = path.resolve()
    for root in roots:
        resolved = root.resolve()
        if target == resolved or resolved in target.parents:
            return False
    return True


def _box(value) -> list[float] | None:
    if value is None or value == "none":
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("box must be null, 'none', or four normalised coordinates")
    try:
        left, top, right, bottom = (float(number) for number in value)
    except (TypeError, ValueError) as exc:
        raise ValueError("box coordinates must be numbers") from exc
    if not all(math.isfinite(number) for number in (left, top, right, bottom)):
        raise ValueError("box coordinates must be finite")
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("box must satisfy 0 <= left < right <= 1 and 0 <= top < bottom <= 1")
    return [round(left, 5), round(top, 5), round(right, 5), round(bottom, 5)]


class AnnotationBook:
    """One resumable JSON annotation file; every change is saved atomically."""

    def __init__(self, output: Path, sources: list[Path]):
        self.output = Path(output)
        self.sources = [Path(source) for source in sources]
        if not outside(self.output, self.sources):
            raise ValueError("annotation output must be outside every photo directory")
        self.items: dict[str, dict] = {}
        if self.output.exists():
            self._load()

    def _load(self):
        try:
            document = json.loads(self.output.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read annotation file: {exc}") from exc
        if not isinstance(document, dict) or document.get("version") != SCHEMA_VERSION:
            raise ValueError("unsupported annotation file version")
        entries = document.get("items")
        if not isinstance(entries, dict):
            raise ValueError("annotation file has no items mapping")
        for identity, item in entries.items():
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise ValueError("invalid annotation entry")
            clean = {
                "path": item["path"],
                "raw": item.get("raw"),
                "box": _box(item.get("box")),
                "box_state": item.get("box_state", "") if item.get("box_state") in {*BOX_STATES, "box"} else "",
                "focus": item.get("focus", "") if item.get("focus") in FOCUS_STATES else "",
                "notes": str(item.get("notes") or ""),
                "reviewed": bool(item.get("reviewed", False)),
            }
            if clean["raw"] is not None and not isinstance(clean["raw"], str):
                raise ValueError("invalid raw path")
            self.items[str(identity)] = clean

    def add_asset(self, asset) -> str:
        """Register one discovered photo without changing an existing annotation."""
        path = Path(asset.primary).resolve()
        if outside(path, self.sources):
            raise ValueError("photo path is outside its declared sources")
        identity = photo_id(path)
        if identity not in self.items:
            self.items[identity] = {
                "path": str(path), "raw": str(Path(asset.raw).resolve()) if asset.raw else None,
                "box": None, "box_state": "", "focus": "", "notes": "", "reviewed": False,
            }
        return identity

    def update(self, identity: str, **fields):
        if identity not in self.items:
            raise KeyError(identity)
        allowed = {"box", "box_state", "focus", "notes", "reviewed"}
        if set(fields) - allowed:
            raise ValueError(f"unknown annotation fields: {sorted(set(fields) - allowed)}")
        item = dict(self.items[identity])
        if "box" in fields:
            raw = fields["box"]
            item["box"] = _box(raw)
            if raw == "none":
                item["box_state"] = "none"
            elif raw is not None:
                item["box_state"] = "box"
        if "box_state" in fields:
            if fields["box_state"] not in BOX_STATES and fields["box_state"] not in {"box", ""}:
                raise ValueError("invalid box_state")
            item["box_state"] = fields["box_state"]
        if "focus" in fields:
            if fields["focus"] not in FOCUS_STATES:
                raise ValueError("focus must be empty, sharp, soft or uncertain")
            item["focus"] = fields["focus"]
        if "notes" in fields:
            item["notes"] = str(fields["notes"] or "")
        if "reviewed" in fields:
            item["reviewed"] = bool(fields["reviewed"])
        self.items[identity] = item
        self.save()

    def document(self) -> dict:
        return {"version": SCHEMA_VERSION, "items": self.items}

    def save(self):
        self.output.parent.mkdir(parents=True, exist_ok=True)
        if not outside(self.output, self.sources):
            raise ValueError("annotation output must be outside every photo directory")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.output.parent, prefix=self.output.name + ".", suffix=".tmp", delete=False
            ) as stream:
                temporary = Path(stream.name)
                json.dump(self.document(), stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.output)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def counts(self) -> dict[str, int]:
        return {
            "total": len(self.items),
            "reviewed": sum(item["reviewed"] for item in self.items.values()),
            "sharp": sum(item["focus"] == "sharp" for item in self.items.values()),
            "soft": sum(item["focus"] == "soft" for item in self.items.values()),
        }
