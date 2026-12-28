"""End-to-end check of the packaged program, including real Sony RAW/JPEG pairing."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import rawpy

root = Path(__file__).resolve().parents[1]
_name = "frameshift.exe" if sys.platform == "win32" else "frameshift"
_default = root / "dist" / "frameshift" / _name
if sys.platform == "darwin":
    _default = root / "dist" / "FrameShift.app" / "Contents" / "MacOS" / _name
executable = Path(os.environ.get("FRAMESHIFT_TEST_EXECUTABLE", str(_default)))
sample = root / "artifacts" / "Sony-a7III.ARW"
fixture = root / "artifacts" / "便携版 test photos"
fixture.mkdir(exist_ok=True)
for name in ("Sony-a7III.ARW", "Standalone.ARW"):
    shutil.copy2(sample, fixture / name)
with rawpy.imread(str(sample)) as raw:
    thumb = raw.extract_thumb()
    assert thumb.format == rawpy.ThumbFormat.JPEG
    (fixture / "Sony-a7III.JPG").write_bytes(thumb.data)


def inventory():
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in fixture.iterdir()
        if p.is_file()
    }


before = inventory()
report = {}
for mode in ("balanced", "precise"):
    data = root / f".frozen-data-{mode}"
    screenshot = root / "artifacts" / f"frozen-{mode}.png"
    if screenshot.exists():
        screenshot.unlink()  # This script owns these generated screenshots only.
    kwargs = {}
    if sys.platform == "win32":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startup
    completed = subprocess.run(
        [
            str(executable),
            str(fixture),
            "--mode",
            mode,
            "--data-dir",
            str(data),
            "--smoke-test",
            "--screenshot",
            str(screenshot),
        ],
        cwd=root / "artifacts",
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=90,
        check=True,
        **kwargs,
    )
    assert completed.returncode == 0 and screenshot.is_file()
    with sqlite3.connect(data / "library.sqlite3") as db:
        records = [json.loads(row[0]) for row in db.execute("SELECT record FROM assets")]
    assert len(records) == 2
    assert all(not record.get("error") for record in records)
    sources = sorted(record["source"] for record in records)
    assert sources == (["JPG", "RAW 内嵌预览"] if mode == "balanced" else ["RAW 完整解码"] * 2)
    assert inventory() == before
    report[mode] = {
        "exit_code": completed.returncode,
        "assets": len(records),
        "sources": sources,
        "source_hash_and_mtime_unchanged": True,
    }
report["platform"] = sys.platform
(root / "artifacts" / "frozen-verification.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(report, ensure_ascii=False, indent=2))
