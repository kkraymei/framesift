"""Make x265 distribute quality the way Apple's HEIC encoder does, for systems without it.

At Finder's quality step Apple uses base QP 15, chroma +2, the default scaling lists, and then
adjusts by the luma texture of each 32x32 area: about 9 where smooth, about 19 where busy.
CURVE was measured block by block from Apple's bitstreams. x265's adaptive quantisation
(aq-mode 1) is log-linear in texture and so has another shape; the closest slope and offset are
fitted for each photo, and a trial encode then corrects the remaining difference in size.
"""

from __future__ import annotations

import io
import math

from PIL import Image

from .heic_samples import MEAN, SAMPLES, SCALES

# (log2 texture of the area, QP Apple uses)
CURVE = [(5, 9.3), (6, 10.2), (7, 11.3), (8, 12.4), (9, 14.4), (10, 16.1),
         (11, 17.1), (12, 17.3), (13, 17.8), (14, 18.3), (15, 18.6), (16, 18.9)]
QP_MIN, QP_MAX = 9, 20

# x265 aq-mode 1: QP = crf + strength * 1.0397 * (log2(AC energy of a 16x16 block) - 14.427)
AQ_SCALE, AQ_ORIGIN = 1.0397, 14.427

HIGH = [i * i >> 8 for i in range(256)]
LOW = [i * i & 255 for i in range(256)]
# Only raise quality (negative values): corrections that lower it are unreliable on new photos.
CORRECTION_MIN, CORRECTION_MAX = -2.5, 0
SMALL_CORRECTION = -0.7  # a trial encode of a small image is inaccurate; keep a fixed margin

MAX_BLOCKS = 40_000  # enough to represent a photo; very large ones use only their middle rows


def _target(strength: float) -> float:
    if strength <= CURVE[0][0]:
        return CURVE[0][1]
    for (x0, y0), (x1, y1) in zip(CURVE, CURVE[1:]):
        if strength <= x1:
            return y0 + (y1 - y0) * (strength - x0) / (x1 - x0)
    return CURVE[-1][1]


def _moments(band: Image.Image, block: int):
    """Mean and mean square of every ``block`` x ``block`` cell."""
    def mean(image):
        return memoryview(image.convert("F").reduce(block).tobytes()).cast("f")
    # Squares exceed 8 bits, so they are summed as a high and a low part.
    squares = [256 * high + low for high, low in zip(mean(band.point(HIGH)), mean(band.point(LOW)))]
    return list(mean(band)), squares


def _fit(blocks):
    """Least-squares line, pulled towards the usual slope where uniform texture gives no spread."""
    n = len(blocks)
    mean_x = sum(x for x, _ in blocks) / n
    mean_y = sum(y for _, y in blocks) / n
    var = sum((x - mean_x) ** 2 for x, _ in blocks) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in blocks) / n
    slope = (cov + 0.5 * 1.0) / (var + 0.5)
    return slope, mean_y - slope * mean_x


def _sample(img: Image.Image) -> Image.Image:
    """Nine evenly spread 512-pixel areas of a large photo, so a trial encode takes constant time."""
    if img.width * img.height <= 9 * 512 * 512 or min(img.size) < 512:
        return img
    sheet = Image.new("RGB", (1536, 1536))
    for i in range(9):
        left = (img.width - 512) * (i % 3) // 2
        top = (img.height - 512) * (i // 3) // 2
        sheet.paste(img.crop((left, top, left + 512, top + 512)), (i % 3 * 512, i // 3 * 512))
    return sheet


def _features(img: Image.Image, params: dict, texture: float):
    """Encode once and return the three features that look up the correction."""
    sample = _sample(img)
    buffer = io.BytesIO()
    sample.save(buffer, format="HEIF", chroma=420, enc_params=dict(params),
                tile_size=512 if max(sample.size) >= 1024 else 0)
    bits = buffer.tell() * 8 / (sample.width * sample.height)
    return math.log2(bits), texture, float(params["x265:aq-strength"])


def _correction(features) -> float:
    """The closer to a sample, the closer to its correction."""
    total = MEAN
    for *center, weight in SAMPLES:
        distance = sum(((a - b) / scale) ** 2
                       for a, b, scale in zip(features, center, SCALES))
        total += weight * math.exp(-distance / 2)
    return max(CORRECTION_MIN, min(CORRECTION_MAX, total))


def encoder_params(img: Image.Image, correct: bool = True) -> dict:
    """x265 parameters for pillow-heif."""
    if img.mode == "I;16":  # 16-bit grey: analyse the high byte
        img = Image.frombytes("L", img.size, img.tobytes()[1::2])
    img = img.convert("RGB")
    width, height = img.width // 32 * 32, img.height // 32 * 32
    slope, start = 1.0, 2.0
    texture = []
    if width and height:
        rows = max(32, min(height, MAX_BLOCKS * 256 // width // 32 * 32))
        top = (height - rows) // 64 * 32
        luma, cb, cr = img.crop((0, top, width, top + rows)).convert("YCbCr").split()
        columns = width // 16
        mean, square = _moments(luma, 16)
        chroma = [_moments(band, 16) for band in (cb, cr)]
        blocks = []
        for y in range(0, rows // 16, 2):
            for x in range(0, columns, 2):
                four = [y * columns + x, y * columns + x + 1,
                        (y + 1) * columns + x, (y + 1) * columns + x + 1]
                area_mean = sum(mean[i] for i in four) / 4
                variance = max(0, sum(square[i] for i in four) / 4 - area_mean ** 2)
                texture.append(math.log2(64 * variance + 1))
                target = _target(texture[-1])
                for i in four:
                    energy = 256 * max(0, square[i] - mean[i] ** 2)
                    energy += sum(64 * max(0, s[i] - m[i] ** 2) for m, s in chroma)
                    blocks.append((math.log2(energy + 1), target))
        slope, start = _fit(blocks)
    slope = max(0.0, min(3.0, slope))
    crf = start + slope * AQ_ORIGIN
    params = {
        "x265:crf": f"{max(1, crf):.2f}",
        "x265:aq-mode": "1",
        "x265:aq-strength": f"{slope / AQ_SCALE:.2f}",
        "x265:qg-size": "16",
        "x265:qpmin": str(QP_MIN),
        "x265:qpmax": str(QP_MAX),
        # Make crf the QP itself, whatever the complexity of the image or the frame type.
        "x265:qcomp": "1.0",
        "x265:ipratio": "1.0",
        "x265:cbqpoffs": "2",
        "x265:crqpoffs": "2",
        "x265:scaling-list": "default",
    }
    if correct:
        if img.width * img.height >= 512 * 512 and texture:
            crf += _correction(_features(img, params, sum(texture) / len(texture)))
        else:
            crf += SMALL_CORRECTION
        params["x265:crf"] = f"{max(1, crf):.2f}"
    return params
