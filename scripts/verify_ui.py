"""Render the main UI states to PNG files for visual review.

Usage: python scripts/verify_ui.py PHOTO_DIR DATA_DIR OUTPUT_DIR [--dark]
DATA_DIR and OUTPUT_DIR must be outside PHOTO_DIR. Photos are only read.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from frameshift import theme  # noqa: E402
from frameshift.app import MainWindow  # noqa: E402
from frameshift.storage import Store  # noqa: E402


def settle(app, window, seconds=0.4, timeout=180):
    start = time.monotonic()
    while window.busy or window.jobs or not window.cache.idle() or any(p.loading for p in window.panels):
        app.processEvents()
        time.sleep(0.01)
        if time.monotonic() - start > timeout:
            raise TimeoutError("UI did not settle")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main():
    photos, data, output = (Path(a) for a in sys.argv[1:4])
    dark = "--dark" in sys.argv
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    theme.install(app)
    theme.theme.force(dark)
    window = MainWindow(Store(data))
    window.resize(1500, 920)
    window.show()
    window.set_root(photos)
    window.start_scan()
    settle(app, window)
    suffix = "-dark" if dark else ""

    def shot(name):
        settle(app, window)
        path = output / f"{name}{suffix}.png"
        window.grab().save(str(path))
        print(path)

    order = window.gallery.order()
    window.gallery.select(order[:3], order[1])
    shot("01-all")
    window.sidebar.select("similar")
    settle(app, window)
    if window.gallery.sections:
        first = window.gallery.sections[0]
        window.gallery.select(first.ids[:1])
    shot("02-similar")
    window.sidebar.select("subjects")
    shot("03-subjects")
    window.sidebar.select("similar")
    settle(app, window)
    if window.gallery.sections:
        window.compare_section(window.gallery.sections[0])
        shot("04-compare")
        window.compare.focus_button.setChecked(True)
        window.mark_selected("keep")
        window.rate_selected(4)
        shot("05-compare-peaking")
        window.show_library()
    window.sidebar.select("all")
    window.gallery.select([])
    shot("06-empty-selection")
    window.close()


if __name__ == "__main__":
    main()
