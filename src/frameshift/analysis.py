"""Offline, scale-limited image measurements, not a focus or scene classifier.

Sharpness is 100 times a local RMS curvature/gradient ratio after mild Gaussian
denoising (higher means narrower edges). It is not a probability or a universal
quality score. Low-texture/noise-limited images deliberately receive no blur
verdict. Exposure and hashes use an EXIF-oriented RGB copy at at most 1280 pixels
on its longest side; width/height describe the oriented original. Focus uses
that same scale by default, or bounded, unscaled patches when native_detail is
enabled. Native means the supplied image's pixels, not necessarily RAW sensor
resolution. RGB histogram bins are concatenated R/G/B, 16 bins each, with the
entire vector summing to 1. Luma counts describe the analysis-sized image.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
from PIL import Image, ImageOps

_MAX_DIMENSION = 1280
_NATIVE_PATCH_SIZE = 384
_NATIVE_GRID_SIZE = 4
_NOISE_SCALE = 0.67449 * math.sqrt(20)


def _hex_bits(bits: np.ndarray) -> str:
    packed = np.packbits(bits.ravel().astype(np.uint8))
    return packed.tobytes().hex().rjust(16, "0")[-16:]


def _hashes(gray: Image.Image) -> tuple[str, str]:
    small = np.asarray(gray.resize((32, 32), Image.Resampling.LANCZOS, reducing_gap=2.0), dtype=np.float32)
    coefficients = cv2.dct(small)[:8, :8].copy()
    ac = coefficients.ravel()[1:]
    # Ignore DC (brightness) and suppress numerical DCT residue on flat images.
    bits = coefficients > max(float(np.median(ac)), 1e-4)
    bits[0, 0] = False
    horizontal = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS, reducing_gap=2.0))
    return _hex_bits(bits), _hex_bits(horizontal[:, 1:] > horizontal[:, :-1])


def _edge_evidence(luma: np.ndarray) -> tuple[float, int, int, float]:
    """Return edge acutance, usable patch count, total patches, noise estimate."""
    if min(luma.shape) < 8:
        return 0.0, 0, 0, 0.0
    raw = luma.astype(np.float32)
    # MAD of a four-neighbour Laplacian estimates high-frequency noise; edges
    # affect the median less than they affect variance-of-Laplacian scores.
    raw_lap = cv2.Laplacian(raw, cv2.CV_32F, ksize=1)
    noise = float(np.median(np.abs(raw_lap[1:-1, 1:-1]))) / _NOISE_SCALE
    smooth = cv2.GaussianBlur(raw, (0, 0), 0.8)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=1 / 8)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=1 / 8)
    gradient = cv2.magnitude(gx, gy)
    curvature = cv2.Laplacian(smooth, cv2.CV_32F, ksize=1)
    rows, columns = max(1, min(4, raw.shape[0] // 16)), max(1, min(4, raw.shape[1] // 16))
    row_bounds = [(ys[0], ys[-1] + 1) for ys in np.array_split(np.arange(1, raw.shape[0] - 1), rows)]
    column_bounds = [(xs[0], xs[-1] + 1) for xs in np.array_split(np.arange(1, raw.shape[1] - 1), columns)]
    edge_floor = max(2.0, noise * 1.5)
    scores: list[float] = []
    for top, bottom in row_bounds:
        for left, right in column_bounds:
            patch = smooth[top:bottom, left:right]
            low, high = np.percentile(patch, (5, 95))
            if high - low < 12:
                continue
            edge = gradient[top:bottom, left:right]
            p70, p90 = np.percentile(edge, (70, 90))
            if p90 < edge_floor:
                continue
            mask = edge >= max(1.0, noise, float(p70))
            if int(np.count_nonzero(mask)) < 8:
                continue
            selected = edge[mask]
            g2 = float(np.dot(selected, selected)) / selected.size
            bend = curvature[top:bottom, left:right][mask]
            c2 = float(np.dot(bend, bend)) / bend.size
            scores.append(100 * math.sqrt(c2 / max(g2, 1e-9)))
    # Favour the better detailed patches, while requiring evidence in more than
    # a single isolated patch for a whole-image blur flag.
    score = float(np.percentile(scores, 90)) if scores else 0.0
    return score, len(scores), rows * columns, noise


def _native_edge_evidence(image: Image.Image) -> tuple[float, int, int, float]:
    """Sample a bounded grid without full-resolution NumPy/OpenCV buffers.

    Use up to four nonoverlapping cells along each axis and measure an unscaled
    crop at each cell's centre. Small inputs are covered completely; large
    inputs have unsampled gaps. Each crop retains the local texture/noise gates
    in _edge_evidence; patch scores favour the better detailed sampled areas.
    """
    columns = min(_NATIVE_GRID_SIZE, math.ceil(image.width / _NATIVE_PATCH_SIZE))
    rows = min(_NATIVE_GRID_SIZE, math.ceil(image.height / _NATIVE_PATCH_SIZE))
    scores: list[float] = []
    noises: list[float] = []
    usable = total = 0
    for row in range(rows):
        top, bottom = row * image.height // rows, (row + 1) * image.height // rows
        height = min(_NATIVE_PATCH_SIZE, bottom - top)
        y = top + (bottom - top - height) // 2
        for column in range(columns):
            left = column * image.width // columns
            right = (column + 1) * image.width // columns
            width = min(_NATIVE_PATCH_SIZE, right - left)
            x = left + (right - left - width) // 2
            # Crop before conversion: even the grayscale/float intermediates
            # are at most 384x384, irrespective of the original resolution.
            patch = image.crop((x, y, x + width, y + height)).convert("L")
            score, count, patches, noise = _edge_evidence(np.asarray(patch))
            usable += count
            total += patches
            if patches:
                noises.append(noise)
            if count:
                scores.append(score)
    score = float(np.percentile(scores, 90)) if scores else 0.0
    noise = float(np.median(noises)) if noises else 0.0
    return score, usable, total, noise


def _oriented(image: Image.Image) -> Image.Image:
    """Return an EXIF-oriented view; never modify, and avoid copying, the caller's image."""
    try:
        orientation = image.getexif().get(274, 1)
    except Exception:
        orientation = 1
    return image if orientation in (None, 1) else ImageOps.exif_transpose(image)


def _working_copy(original: Image.Image) -> Image.Image:
    """A new RGB image of at most 1280 px; the source object is never resized in place."""
    work = original if original.mode == "RGB" else original.convert("RGB")
    if max(work.size) > _MAX_DIMENSION:
        scale = _MAX_DIMENSION / max(work.size)
        size = (max(1, round(work.width * scale)), max(1, round(work.height * scale)))
        work = work.resize(size, Image.Resampling.LANCZOS, reducing_gap=3.0)
    return work


def analyze(image: Image.Image, sensitivity: float = 1.0, *, native_detail: bool = False) -> dict:
    """Measure an image without mutating it or writing any files.

    Positive finite sensitivity raises blur/exposure flag sensitivity, bounded
    to 0.25..4. Exposure flags mean substantial near-clipping, not a judgement
    about the intended exposure. ``confidence`` explains the evidence in Chinese.
    With native_detail=True, focus uses at most 4x4 original-resolution crops
    of at most 384x384 pixels, processed sequentially. Exposure, histograms and
    hashes always use the same 1280-pixel preview. Unsampled regions are not
    assessed; this is still heuristic evidence rather than a focus guarantee.
    Scores measured at different pixel scales should not be compared directly.
    """
    sensitivity = float(sensitivity)
    if not math.isfinite(sensitivity) or sensitivity <= 0:
        raise ValueError("sensitivity must be positive and finite")
    sensitivity = min(4.0, max(0.25, sensitivity))
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a PIL.Image.Image")
    original = _oriented(image)
    width, height = original.size
    if width < 1 or height < 1:
        raise ValueError("image dimensions must be positive")
    native_evidence = _native_edge_evidence(original) if native_detail else None
    work = _working_copy(original)
    rgb = np.asarray(work)
    # Explicit integer Rec.601 luma, also used by Pillow's L conversion.
    gray = work.convert("L")
    luma = np.asarray(gray)
    counts = np.bincount(luma.ravel(), minlength=256)
    pixels = luma.size
    highlight_ratio = float(counts[250:].sum() / pixels)
    shadow_ratio = float(counts[:6].sum() / pixels)
    mean_luma = float(counts @ np.arange(256) / pixels)
    sharpness, usable, total, noise = native_evidence if native_evidence is not None else _edge_evidence(luma)
    if native_detail:
        focus_scale = "原尺寸像素局部采样（最多4×4块，每块≤384×384，不缩放；未采样区域未评估）"
    else:
        focus_scale = f"缩放预览尺度（{work.width}×{work.height}，最长边≤1280；小图保持原尺寸）"
    enough_evidence = usable >= min(2, total) and total > 0
    blur_limit = 32.0 * math.sqrt(sensitivity)
    blur = bool(enough_evidence and sharpness < blur_limit)
    exposure_limit = max(0.04, min(0.60, 0.20 / sensitivity))
    overexposed = bool(highlight_ratio >= exposure_limit)
    underexposed = bool(shadow_ratio >= exposure_limit)
    if not enough_evidence:
        evidence = "纹理不足、噪声占优或图像过小，无法可靠判断清晰度；不据此标记模糊"
    elif blur:
        evidence = "局部边缘较宽，存在模糊迹象"
    else:
        evidence = "局部存在较窄边缘，未见明显模糊迹象"
    confidence = (
        f"{evidence}。清晰度依据：{focus_scale}。有效纹理块 {usable}/{total}；边缘清晰度 {sharpness:.1f}"
        f"（判定阈值 {blur_limit:.1f}，越高表示边缘越窄）；噪声估计 {noise:.1f}/255。"
        f"高光近剪切 {highlight_ratio:.1%}（亮度≥250），暗部近剪切 {shadow_ratio:.1%}"
        f"（亮度≤5），平均亮度 {mean_luma:.1f}/255。"
        f"曝光、直方图与哈希来自最长边≤1280的全图预览（{work.width}×{work.height}）。"
        "不同像素尺度的清晰度分数不宜直接比较。以上仅为启发式证据，不能确认实际对焦，"
        "也不推断场景或拍摄意图。"
    )
    # 16 equal bins over 0..255 are exactly the top four bits of each 8-bit sample.
    binned = (rgb.reshape(-1, 3) >> 4).astype(np.intp) + np.array([0, 16, 32], dtype=np.intp)
    histogram = np.bincount(binned.ravel(), minlength=48).astype(np.float64)
    histogram /= histogram.sum()
    phash, dhash = _hashes(gray)
    return {
        "width": int(width),
        "height": int(height),
        "sharpness": float(sharpness),
        "focus_measurable": enough_evidence,
        "blur": blur,
        "overexposed": overexposed,
        "underexposed": underexposed,
        "highlight_ratio": highlight_ratio,
        "shadow_ratio": shadow_ratio,
        "mean_luma": mean_luma,
        "confidence": confidence,
        "phash": phash,
        "dhash": dhash,
        "histogram": histogram.tolist(),
        "luma_histogram": counts.tolist(),
    }
