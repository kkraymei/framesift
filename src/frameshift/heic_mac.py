"""HEIC through macOS's own encoder: the one, and the quality step, Finder's Convert Image uses.

Importing fails without PyObjC, and heic.py then uses x265.
"""

from __future__ import annotations

import os
from pathlib import Path

# Import every name here, once: PyObjC loads functions lazily, and several threads doing
# that for the first time at the same moment fail.
import objc
from Foundation import NSURL
from Quartz import (
    CGImageDestinationAddImageFromSource,
    CGImageDestinationCreateWithURL,
    CGImageDestinationFinalize,
    CGImageSourceCreateWithURL,
    kCGImageDestinationImageMaxPixelSize,
    kCGImageDestinationLossyCompressionQuality,
)

QUALITY = 0.8  # 0.78 to 0.85 give identical output; Finder uses this step too


def encode(source: Path, target: Path, max_size: int | None = None) -> bool:
    """Convert the first frame, scaled down to ``max_size``. The system carries metadata, colour
    profile and transparency over. False if it cannot handle the file; it gives no reason."""
    with objc.autorelease_pool():
        reader = CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(os.path.abspath(source)), None)
        writer = CGImageDestinationCreateWithURL(
            NSURL.fileURLWithPath_(os.path.abspath(target)), "public.heic", 1, None
        )
        if reader is None or writer is None:
            return False
        options = {kCGImageDestinationLossyCompressionQuality: QUALITY}
        if max_size:
            options[kCGImageDestinationImageMaxPixelSize] = max_size
        CGImageDestinationAddImageFromSource(writer, reader, 0, options)
        return bool(CGImageDestinationFinalize(writer))
