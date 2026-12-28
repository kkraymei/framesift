"""Optional real-camera regression test. CI runs it when FRAMESHIFT_TEST_RAW is set."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from frameshift.decoder import decode_raw


def test_real_sony_raw_preview_full_and_source_integrity():
    default = Path(__file__).resolve().parents[1] / "artifacts" / "Sony-a7III.ARW"
    path = Path(os.environ.get("FRAMESHIFT_TEST_RAW", str(default)))
    if not path.is_file():
        pytest.skip("No real RAW fixture supplied; set FRAMESHIFT_TEST_RAW")
    before = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    preview = decode_raw(path, full=False, limit=1600)
    full = decode_raw(path, full=True, limit=1600)
    assert preview.source == "RAW 内嵌预览"
    assert full.source == "RAW 完整解码"
    assert max(preview.image.size) <= 1600 and max(full.image.size) <= 1600
    assert 0 <= full.sensor["raw_highlight_ratio"] <= 1
    assert full.sensor["raw_channel_clipping"]
    assert "SONY" in full.metadata.get("品牌", "").upper()
    assert full.metadata.get("相机")
    after = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    assert before == after
