"""Read-only decoding of standard images and camera RAW files into display RGB."""

from __future__ import annotations

import io
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps, JpegImagePlugin

from .metadata import ev_label, read_metadata
from .models import RAW_EXTENSIONS, Asset

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass

try:
    import rawpy
except ImportError:
    rawpy = None

# Local photo files are trusted input; allow large panoramas (default 178 MP raises) but still
# refuse absurd dimensions that would exhaust memory.
Image.MAX_IMAGE_PIXELS = 600_000_000



def _full_slots() -> int:
    """Full-resolution developments allowed at once; each needs about 1 GB at 60 MP."""
    try:
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):  # not available on Windows
        return 1
    return 2 if memory >= 15 * 1024**3 else 1


# Limit concurrent RAW development to avoid unbounded RAM use on 60+ MP files. Half-size
# development takes about a quarter of the memory, so more of it may run in parallel.
_RAW_FULL = threading.BoundedSemaphore(_full_slots())
_RAW_HALF = threading.BoundedSemaphore(2 * _full_slots())
_SRGB = ImageCms.createProfile("sRGB")
_EXIF_NAMES = {
    271: "品牌",
    272: "相机",
    36867: "拍摄时间",
    33434: "曝光时间",
    33437: "光圈",
    34855: "ISO",
    37386: "焦距",
    42036: "镜头",
    37380: "曝光补偿",
}
_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


@dataclass
class Decoded:
    image: Image.Image
    source: str
    metadata: dict = field(default_factory=dict)
    sensor: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _metadata(image: Image.Image) -> dict:
    try:
        exif = image.getexif()
        values = dict(exif)
        try:
            values.update(exif.get_ifd(34665))
        except (KeyError, TypeError, ValueError, SyntaxError):
            pass
        found = {label: str(values[tag]) for tag, label in _EXIF_NAMES.items() if tag in values}
        if "曝光补偿" in found:
            found["曝光补偿"] = ev_label(found["曝光补偿"]) or found["曝光补偿"]
        return found
    except Exception:
        return {}


def _to_8bit(image: Image.Image) -> Image.Image:
    """High bit-depth integer/float modes would clip to white with a plain RGB conversion."""
    if image.mode in ("I;16", "I;16B", "I;16L", "I;16N", "I", "F"):
        values = np.asarray(image, dtype=np.float32)
        if image.mode.startswith("I;16"):
            peak = 65535.0
        else:
            finite = values[np.isfinite(values)]
            peak = float(finite.max()) if finite.size else 1.0
            # Floating-point images are conventionally 0–1; integers use 8- or 16-bit ranges.
            ranges = ((1.0, 1.0),) if image.mode == "F" else ()
            ranges += ((255.0, 255.0), (65535.0, 65535.0))
            peak = next((scale for limit, scale in ranges if peak <= limit), peak)
        scaled = np.clip(np.nan_to_num(values) * (255.0 / max(peak, 1e-6)), 0, 255)
        return Image.fromarray((scaled + 0.5).astype(np.uint8), "L")
    return image


def _rgb(image: Image.Image, warnings: list[str]) -> Image.Image:
    return _finish(_to_8bit(ImageOps.exif_transpose(image)), image.info.get("icc_profile"), warnings)


def _finish(oriented: Image.Image, icc: bytes | None, warnings: list[str]) -> Image.Image:
    """Per-pixel colour steps after orientation; a crop commutes with every one of them."""
    if icc:
        try:
            return ImageCms.profileToProfile(
                oriented, ImageCms.ImageCmsProfile(io.BytesIO(icc)), _SRGB, outputMode="RGB"
            )
        except (ValueError, TypeError, OSError, ImageCms.PyCMSError):
            warnings.append("色彩配置无法转换，当前使用 RGB 近似显示。")
    if oriented.mode in ("RGBA", "LA", "PA") or "transparency" in oriented.info:
        rgba = oriented.convert("RGBA")
        base = Image.new("RGBA", rgba.size, (32, 35, 41, 255))
        return Image.alpha_composite(base, rgba).convert("RGB")
    return oriented.convert("RGB")


def _draft(image: Image.Image, limit: int) -> None:
    """Let libjpeg decode at 1/2, 1/4 or 1/8 scale while still covering ``limit``.

    The request is aspect-fitted: asking for a square box would force the short side to
    the limit and usually select a scale twice as large as necessary. Multi-picture JPEGs
    (MPO, as written by Sony and other cameras) are JPEG files too and take the same path.
    """
    if not isinstance(image, JpegImagePlugin.JpegImageFile):
        return
    width, height = image.size
    scale = limit / max(width, height)
    if scale < 1:
        image.draft("RGB", (max(1, int(width * scale)), max(1, int(height * scale))))


def _fit(image: Image.Image, limit: int | None) -> Image.Image:
    if limit and max(image.size) > limit:
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS, reducing_gap=3.0)
    return image


def decode_standard(path: Path, limit: int | None = None) -> Decoded:
    warnings: list[str] = []
    with Image.open(path) as image:
        metadata = _metadata(image)
        original_size = image.size
        if image.getexif().get(274) in (5, 6, 7, 8):
            original_size = original_size[::-1]
        if limit:
            _draft(image, limit)
        converted = _fit(_rgb(image, warnings), limit)
        metadata["原始像素"] = f"{original_size[0]} × {original_size[1]}"
        return Decoded(converted, path.suffix[1:].upper(), metadata, warnings=warnings)


def _sensor_stats(raw) -> dict:
    mosaic = raw.raw_image_visible
    # Subsample in complete 2x2 cells, preserving Bayer channel phases.
    step = max(1, int((mosaic.size / 4_000_000) ** 0.5)) * 2
    values = np.concatenate([mosaic[y::step, x::step].ravel() for y in range(2) for x in range(2)])
    black = np.asarray(raw.black_level_per_channel, dtype=float)
    supplied = raw.camera_white_level_per_channel
    white = np.array(
        [
            float(v) if v and v > 0 else float(raw.white_level)
            for v in (supplied if supplied is not None else [raw.white_level] * 4)
        ]
    )
    try:
        colors = raw.raw_colors_visible
        if mosaic.ndim != 2 or colors is None:
            return {"sensor_note": "此 RAW 的传感器布局暂不支持饱和采样。"}
        channel = np.concatenate([colors[y::step, x::step].ravel() for y in range(2) for x in range(2)])
        floor, ceiling = black[channel], white[channel]
    except (AttributeError, IndexError, TypeError):
        return {"sensor_note": "无法取得 RAW 通道电平，未进行饱和采样。"}
    if np.any(ceiling <= floor):
        return {"sensor_note": "RAW 黑白电平无效，无法计算传感器截断。"}
    clipped = values >= ceiling - (ceiling - floor) * 0.002
    per_channel = {str(int(c)): float(clipped[channel == c].mean()) for c in np.unique(channel)}
    return {
        "raw_highlight_ratio": float(clipped.mean()),
        "raw_channel_clipping": per_channel,
        "sensor_note": "RAW 饱和比例按各通道黑白电平采样估计；不能据此判断拍摄意图。",
    }


def _embedded_preview(raw, raw_metadata: dict, limit: int | None) -> Decoded:
    try:
        thumb = raw.extract_thumb()
    except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
        raise RuntimeError("该 RAW 没有可读的内嵌预览。请使用平衡或精细模式解码。") from None
    warnings: list[str] = []
    has_orientation = False
    if thumb.format == rawpy.ThumbFormat.JPEG:
        with Image.open(io.BytesIO(thumb.data)) as embedded:
            metadata = _metadata(embedded)
            has_orientation = embedded.getexif().get(274) is not None
            if limit:
                _draft(embedded, limit)
            image = _rgb(embedded, warnings)
    else:
        image = Image.fromarray(thumb.data).convert("RGB")
        metadata = {}
    # Embedded previews without their own orientation tag follow the RAW container's tag.
    method = _TRANSPOSE.get(raw_metadata.get("_orientation")) if not has_orientation else None
    if method is not None:
        image = image.transpose(method)
    metadata.update({k: v for k, v in raw_metadata.items() if not k.startswith("_")})
    try:
        sensor = (int(raw.sizes.width), int(raw.sizes.height))
    except (AttributeError, TypeError, ValueError):
        sensor = None
    if sensor and min(sensor) > 0:
        # Report the RAW's own pixel size in the preview's orientation.
        if (sensor[0] >= sensor[1]) != (image.width >= image.height):
            sensor = sensor[::-1]
        metadata["原始像素"] = f"{sensor[0]} × {sensor[1]}"
    image = _fit(image, limit)
    metadata["预览像素"] = f"{image.width} × {image.height}"
    return Decoded(image, "RAW 内嵌预览", metadata, warnings=warnings)


def decode_raw(path: Path, full: bool = False, limit: int | None = None) -> Decoded:
    if rawpy is None:
        raise RuntimeError("未安装 RAW 解码支持。请安装 rawpy，或使用配对 JPEG。")
    raw_metadata = read_metadata(path)
    if not full:
        # Embedded previews are small; they need no global lock and can decode in parallel.
        with rawpy.imread(str(path)) as raw:
            return _embedded_preview(raw, raw_metadata, limit)
    with rawpy.imread(str(path)) as raw:  # reads headers only; pixels are unpacked on first use
        size = int(raw.sizes.width), int(raw.sizes.height)
        # Each 2x2 sensor cell already holds all colours: when half the resolution covers the
        # request, combining cells replaces interpolation and is several times faster.
        half = bool(limit) and max(size) // 2 >= limit
        with _RAW_HALF if half else _RAW_FULL:
            return _develop(raw, raw_metadata, size, half, limit)


def _develop(raw, raw_metadata: dict, size: tuple[int, int], half: bool, limit: int | None) -> Decoded:
    try:
        sensor = _sensor_stats(raw)
    except Exception as exc:
        sensor = {"sensor_note": f"此 RAW 无法进行饱和采样（{type(exc).__name__}）；显影仍可继续。"}
    rgb = raw.postprocess(
        use_camera_wb=True,
        use_auto_wb=False,
        no_auto_bright=True,
        output_color=rawpy.ColorSpace.sRGB,
        output_bps=8,
        demosaic_algorithm=rawpy.DemosaicAlgorithm.AHD,
        median_filter_passes=0,
        half_size=half,
    )
    image = Image.fromarray(rgb)
    metadata = {k: v for k, v in raw_metadata.items() if not k.startswith("_")}
    if not half:
        size = image.size
    elif (size[0] >= size[1]) != (image.width >= image.height):
        size = size[::-1]
    metadata["原始像素"] = f"{size[0]} × {size[1]}"
    return Decoded(
        _fit(image, limit),
        "RAW 快速显影" if half else "RAW 完整解码",
        metadata,
        sensor,
        ["中性显影：拍摄白平衡、关闭自动提亮；不复刻索尼 IEDT 风格。"],
    )


def decode_asset(
    asset: Asset, mode: str = "balanced", full: bool = False, limit: int | None = None
) -> Decoded:
    if (mode == "precise" or full) and asset.raw:
        return decode_raw(asset.raw, full=True, limit=limit)
    if asset.primary.suffix.lower() not in RAW_EXTENSIONS:
        return decode_standard(asset.primary, limit)
    try:
        return decode_raw(asset.primary, full=False, limit=limit)
    except RuntimeError:
        if mode == "fast":
            raise
        return decode_raw(asset.primary, full=True, limit=limit)


def _stored_box(box: tuple[int, int, int, int], orientation: int, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Map a box in the upright frame to the stored (pre-EXIF-orientation) pixel grid."""
    left, top, right, bottom = box
    width, height = size  # stored size
    return {
        2: (width - right, top, width - left, bottom),
        3: (width - right, height - bottom, width - left, height - top),
        4: (left, height - bottom, right, height - top),
        5: (top, left, bottom, right),
        6: (top, height - right, bottom, height - left),
        7: (width - bottom, height - right, width - top, height - left),
        8: (width - bottom, left, width - top, right),
    }.get(orientation, box)


class Region:
    """Upright view of a decoded standard image that converts only the requested crops.

    ``crop`` returns exactly the pixels ``decode_standard(path).image.crop(box)`` would, but
    orientation, bit depth and colour management run on the crop rather than the whole frame.
    """

    def __init__(self, image: Image.Image):
        self._image = image
        self._orientation = image.getexif().get(274, 1)
        self._method = _TRANSPOSE.get(self._orientation)
        width, height = image.size
        self.size = (height, width) if self._orientation in (5, 6, 7, 8) else (width, height)

    @property
    def width(self) -> int:
        return self.size[0]

    @property
    def height(self) -> int:
        return self.size[1]

    def crop(self, box) -> Image.Image:
        stored = _stored_box(tuple(int(value) for value in box), self._orientation, self._image.size)
        patch = self._image.crop(stored)
        if self._method is not None:
            patch = patch.transpose(self._method)
        return _finish(_to_8bit(patch), self._image.info.get("icc_profile"), [])


@contextmanager
def open_region(asset: Asset, mode: str = "balanced") -> Iterator[Region | None]:
    """Yield a :class:`Region` matching ``decode_asset(asset, mode)``, or None where the
    full decode is not a plain standard-image decode (RAW development, or integer/float
    modes whose 8-bit scale depends on the whole frame)."""
    if (mode == "precise" and asset.raw) or asset.primary.suffix.lower() in RAW_EXTENSIONS:
        yield None
        return
    with Image.open(asset.primary) as image:
        if image.mode in ("I", "F"):
            yield None
            return
        image.load()
        yield Region(image)


class Original:
    """Memoised loader for the unscaled picture in the analysis image's framing.

    Calling it decodes the whole frame once. ``loaded`` tells a caller that only needs a
    small neighbourhood whether reusing that frame is free, or a :func:`open_region` read
    (which skips whole-frame orientation and colour conversion) is cheaper.
    """

    def __init__(self, asset: Asset, mode: str = "balanced", decode=None):
        self.asset = asset
        self.mode = mode
        self._decode = decode or decode_asset
        self._image: Image.Image | None = None

    @property
    def loaded(self) -> bool:
        return self._image is not None

    def __call__(self) -> Image.Image:
        if self._image is None:
            self._image = self._decode(self.asset, mode=self.mode).image
        return self._image

    def region(self):
        return open_region(self.asset, self.mode)


def capabilities() -> str:
    return "RAW 解码可用" if rawpy else "RAW 解码未安装（配对 JPEG 仍可使用）"
