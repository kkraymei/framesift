"""Composition types: how a photo is arranged, never how good the arrangement is.

Reads the scan's analysis image (shrunk to 480 px on its longest side, the scale of the thumbnails) and the subject
detections (boxes normalised to 0..1). Each type found carries a short Chinese account of
the evidence and the guide lines it was read from, so the compare view can draw them and
the photographer can check the reading. The limits below are geometric descriptions
("within 7% of a thirds point"), not quality thresholds; nothing here scores a photo.
"""

from __future__ import annotations

import math
from itertools import combinations

import cv2
import numpy as np

VERSION = "composition-2"

TYPES = {
    "thirds": "三分法",
    "center": "中心构图",
    "symmetry": "左右对称",
    "reflection": "上下对称",
    "diagonal": "对角线",
    "triangle": "三角形",
    "frame": "框架",
    "curve": "曲线",
    "horizontal": "水平线",
    "vertical": "垂直线",
    "leading": "汇聚线",
    "pattern": "重复排列",
    "space": "留白",
    "fill": "填满画面",
}
EXPLAIN = {
    "thirds": "主体或视线落在三等分线或其交点附近",
    "center": "主体位于画面正中",
    "symmetry": "以竖直中轴为界，左右两侧的线条结构互为镜像",
    "reflection": "以一条水平轴为界，上下结构互为镜像，常见于水面倒影",
    "diagonal": "主要线条或主体排列斜贯画面",
    "triangle": "三条主要边线围成三角形，三个顶点分布在画面内",
    "frame": "前景或场景边线从四周围出开口，把视线框在内部",
    "curve": "一条连续弯曲的长线条或轮廓引导视线",
    "horizontal": "一条贯穿画面的水平线（地平线、海平线、建筑边线等）",
    "vertical": "数条贯穿画面的竖直线（树干、立柱、建筑等）",
    "leading": "多条线条向同一点汇聚，形成透视纵深",
    "pattern": "多个同类主体大小相近、重复出现",
    "space": "主体很小，画面大部分为平坦背景",
    "fill": "主体占据画面的大部分",
}

WORK = 480  # longest side of the working image: the thumbnail scale the limits were calibrated at
SUBJECT_SCORE = 0.45  # detection confidence for the main subject (as in subject recognition)
MEMBER_SCORE = 0.4  # confidence for further subjects of the same kind
THIRD_POINT = 0.07  # subject within this share of the frame of a thirds intersection
THIRD_LINE = 0.035  # ... or of a thirds line
CENTER = (0.07, 0.09)  # horizontal and vertical offset still counted as centred
FILL_AREA = 0.5  # subject box share of the frame
SPACE_AREA = 0.12
PLAIN_SHARE = 0.6  # share of background cells without texture for negative space
PLAIN_GRADIENT = 1.6  # mean gradient (grey levels per pixel) below which a cell is plain
MIRROR = 0.62  # correlation of mirrored edge structure for symmetry
REFLECTION_DETAIL = 0.65  # correlation of mirrored light/dark detail for a reflection
REFLECTION_SPREAD = 0.15  # a reflection may sit below plain sky: a lower reach suffices
MIRROR_STRUCTURE = 0.02  # share of each side with edges above the noise: plain halves are trivially "mirrored"
MIRROR_SPREAD = 0.4  # share of each side's columns (rows) the structure must reach: not one small blob
EDGE_MARGIN = 0.02  # lines this close to the frame border are borders, not content
MEETING_SEPARATION = 8.0  # rays from one vanishing point must differ by at least this many degrees
TRIANGLE_SHARE = 0.035  # triangle area as a share of the frame
TRIANGLE_LINE = 0.15  # each triangle side's edge support as a share of the long side
TRIANGLE_REACH = 0.16  # max gap between a detected side's extent and a triangle vertex
FRAME_LINE = 0.25  # each framing edge's support as a share of the span it crosses
FRAME_SHARE = (0.25, 0.92)  # framed opening as a share of the whole picture
CURVE_LENGTH = 0.42  # a curved edge's length as a share of the long side
CURVE_CHORD = 0.25  # end-to-end chord as a share of the long side
CURVE_SPAN = 0.42  # bounding-box diagonal as a share of the frame diagonal
CURVE_BEND = (0.055, 0.46)  # max deviation from the chord / chord: neither straight nor a full loop
CURVE_EDGE = 0.10  # a leading curve reaches a frame border (within this share of either axis)
CURVE_TURN = 320.0  # max accumulated absolute tangent turn, degrees: rejects jagged object outlines
CURVE_STEP = 55.0  # max tangent change between adjacent arc-length samples, degrees


def analyse(image, subject: dict | None) -> dict:
    """Composition types of a PIL image; ``subject`` is the recognizer's result (may be empty)."""
    rgb = np.asarray(image.convert("RGB"))
    height, width = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    scale = WORK / max(height, width)
    if scale < 1:
        gray = cv2.resize(gray, (max(1, round(width * scale)), max(1, round(height * scale))),
                          interpolation=cv2.INTER_AREA)
    h, w = gray.shape
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1.2)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=1 / 8)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=1 / 8)
    gradient = cv2.magnitude(gx, gy)
    main, members = _subjects(subject)
    textured = min(h, w) >= 24  # smaller pictures carry no usable lines or texture
    found: dict[str, str] = {}
    guides: dict = {"grid": "", "point": None, "lines": [], "points": []}
    measures: dict = {}
    placement = ""

    group = None
    if main is not None:
        boxes = [m["box"] for m in members] if len(members) > 1 else [main["box"]]
        union = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                 max(b[3] for b in boxes)]
        share = _area(main["box"]) if len(members) < 2 else min(1.0, sum(_area(b) for b in boxes))
        measures["area"] = round(share, 4)
        point, group = _anchor(main, members)
        guides["point"] = [round(point[0], 4), round(point[1], 4)]
        who = f"{len(members)} 个{main['label']}" if group else "主体"
        placement = f"{who}位于{_region(*point)}"
        if share >= FILL_AREA or _area(union) >= 0.8:
            found["fill"] = f"{who}约占画面 {share:.0%}"
        else:
            _placement(found, guides, point, who, subject, main)
        if share <= SPACE_AREA and textured:
            plain = _plain_share(gradient, boxes)
            measures["plain"] = round(plain, 3)
            if plain >= PLAIN_SHARE:
                found["space"] = f"{who}约占画面 {share:.1%}，其余约 {plain:.0%} 为平坦背景"
        if group:
            _arrangement(found, guides, members, main, w, h)
    elif textured:
        plain = _plain_share(gradient, [])
        measures["plain"] = round(plain, 3)
        if plain >= 0.8:
            found["space"] = f"未识别到主体；约 {plain:.0%} 的画面为平坦背景"

    if textured:
        _line_types(found, guides, _lines(smooth, w, h), smooth, w, h, main)
        _mirrors(found, guides, measures, smooth, main, members)
    types = [{"key": key, "name": TYPES[key], "detail": found[key]} for key in TYPES if key in found]
    return {
        "version": VERSION,
        "aspect": _aspect(width, height),
        "placement": placement,
        "types": types,
        "guides": guides,
        "measures": measures,
    }


def safe_analyse(image, subject: dict | None) -> dict:
    """``analyse``, with a failure noted on the photo instead of raised (it never stops a scan)."""
    try:
        return analyse(image, subject)
    except Exception as exc:
        return {"version": VERSION, "types": [], "error": f"{type(exc).__name__}: {exc}"}


def keys(record: dict) -> set[str]:
    return {item["key"] for item in (record.get("composition") or {}).get("types", [])}


def summary(record: dict) -> str:
    return "、".join(item["name"] for item in (record.get("composition") or {}).get("types", []))


# ----- subjects ----------------------------------------------------------------------------
def _area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _centre(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _subjects(subject):
    detections = [d for d in (subject or {}).get("detections") or [] if d.get("box")]
    main = next((d for d in detections if d.get("score", 0) >= SUBJECT_SCORE), None)
    if main is None:
        return None, []
    members = [d for d in detections[:40] if d["label"] == main["label"] and d.get("score", 0) >= MEMBER_SCORE]
    return main, members


def _anchor(main, members) -> tuple[tuple[float, float], bool]:
    """Where the eye lands: the main subject's centre, or the area-weighted centre of a group
    of similar-sized subjects (a formation, a flock). Second value: read as a group."""
    if len(members) >= 3:
        areas = np.array([_area(m["box"]) for m in members])
        if _area(main["box"]) < 3 * float(np.median(areas)):
            centres = np.array([_centre(m["box"]) for m in members])
            x, y = (centres * areas[:, None]).sum(0) / max(float(areas.sum()), 1e-9)
            return (float(x), float(y)), True
    return _centre(main["box"]), False


def _region(x: float, y: float) -> str:
    column = "左" if x < 1 / 3 else "右" if x > 2 / 3 else "中"
    row = "上" if y < 1 / 3 else "下" if y > 2 / 3 else "中"
    if column == row == "中":
        return "画面中央"
    if column == "中":
        return f"画面{row}方"
    if row == "中":
        return f"画面{column}侧"
    return f"画面{column}{row}"


def _fraction(value: float, low: str, high: str) -> str:
    if abs(value - 0.5) <= 0.04:
        return "正中"
    if abs(value - 1 / 3) <= 0.05:
        return f"{low}三分处"
    if abs(value - 2 / 3) <= 0.05:
        return f"{high}三分处"
    return f"偏{low}" if value < 0.5 else f"偏{high}"


def _placement(found, guides, point, who, subject, main):
    x, y = point
    if abs(x - 0.5) <= CENTER[0] and abs(y - 0.5) <= CENTER[1]:
        found["center"] = f"{who}中心偏离画面中心不到 {max(abs(x - 0.5), abs(y - 0.5)):.0%}"
        guides["grid"] = "center"
        return
    thirds = []
    corner = min(
        ((abs(x - cx), abs(y - cy), cx, cy) for cx in (1 / 3, 2 / 3) for cy in (1 / 3, 2 / 3)),
        key=lambda item: max(item[0], item[1]),
    )
    if max(corner[0], corner[1]) <= THIRD_POINT:
        side = ("左" if corner[2] < 0.5 else "右") + ("上" if corner[3] < 0.5 else "下")
        thirds.append(f"{who}位于{side}三分点附近")
    else:
        for value, low, high, axis in ((x, "左", "右", "竖"), (y, "上", "下", "横")):
            for third, name in ((1 / 3, low), (2 / 3, high)):
                if abs(value - third) <= THIRD_LINE:
                    thirds.append(f"{who}位于{name}三分线上")
    eyes = _eyes(subject, main)
    if eyes is not None:
        for third, name in ((1 / 3, "上"), (2 / 3, "下")):
            if abs(eyes[1] - third) <= THIRD_LINE:
                thirds.append(f"眼睛位于{name}三分线")
    if thirds:
        found["thirds"] = "，".join(dict.fromkeys(thirds))
        guides["grid"] = "thirds"


def _eyes(subject, main):
    points = (subject or {}).get("keypoints")
    if main["label"] != "人物" or not points or len(points) < 3:
        return None
    seen = [(p[0], p[1]) for p in points[1:3] if p[2] >= 0.5]
    if not seen:
        return None
    return tuple(np.mean(seen, axis=0))


def _arrangement(found, guides, members, main, w, h):
    count = len(members)
    areas = [_area(m["box"]) for m in members]
    least = 5 if main["label"] == "人物" else 3
    if count >= least and max(areas) <= 6 * max(min(areas), 1e-9):
        found["pattern"] = f"{count} 个{main['label']}大小相近，重复出现"
    centres = np.array([_centre(m["box"]) for m in members]) * [w, h]
    mean = centres.mean(0)
    values, vectors = np.linalg.eigh(np.cov((centres - mean).T))
    direction = vectors[:, 1]
    projection = (centres - mean) @ direction
    extent = float(projection.max() - projection.min())
    if extent < 0.3 * min(w, h) or math.sqrt(max(values[0], 0)) > 0.12 * extent:
        return
    angle = math.degrees(math.atan2(direction[1], direction[0])) % 180
    tilt = min(angle, 180 - angle)
    ends = [mean + direction * projection.min(), mean + direction * projection.max()]
    segment = [round(float(v), 4) for end in ends for v in (end[0] / w, end[1] / h)]
    if 20 <= tilt <= 70:
        way = "左下→右上" if angle > 90 else "左上→右下"
        found.setdefault("diagonal", f"{count} 个{main['label']}沿{way}斜线排列（约 {tilt:.0f}°）")
        guides["lines"].append(["diagonal", *segment])
    elif "pattern" in found:
        found["pattern"] += "，排成" + ("一行" if tilt < 20 else "一列")
        guides["lines"].append(["pattern", *segment])


# ----- lines ---------------------------------------------------------------------------------
class _Line:
    """Collinear Hough segments merged into one line (origin, unit direction, extent along it)."""

    def __init__(self, x1, y1, x2, y2):
        self.origin = np.array([x1, y1], dtype=np.float64)
        vector = np.array([x2 - x1, y2 - y1], dtype=np.float64)
        length = float(np.hypot(*vector))
        self.direction = vector / max(length, 1e-9)
        self.start, self.end = 0.0, length
        self.support = length

    @property
    def angle(self) -> float:
        """Direction in degrees, 0..180, image coordinates (y down): 0 is horizontal."""
        return math.degrees(math.atan2(self.direction[1], self.direction[0])) % 180

    @property
    def tilt(self) -> float:
        return min(self.angle, 180 - self.angle)

    @property
    def strength(self) -> float:
        return min(self.support, self.end - self.start)

    def distance(self, point) -> float:
        offset = np.asarray(point, dtype=np.float64) - self.origin
        return abs(offset[0] * self.direction[1] - offset[1] * self.direction[0])

    def along(self, point) -> float:
        return float((np.asarray(point, dtype=np.float64) - self.origin) @ self.direction)

    def absorb(self, x1, y1, x2, y2, tolerance) -> bool:
        vector = np.array([x2 - x1, y2 - y1], dtype=np.float64)
        length = float(np.hypot(*vector))
        turn = abs(math.degrees(math.atan2(vector[1], vector[0])) % 180 - self.angle)
        if min(turn, 180 - turn) > 3 or max(self.distance((x1, y1)), self.distance((x2, y2))) > tolerance:
            return False
        a, b = self.along((x1, y1)), self.along((x2, y2))
        self.start, self.end = min(self.start, a, b), max(self.end, a, b)
        self.support += length
        return True

    def ends(self, w, h) -> list[float]:
        first, last = self.origin + self.direction * self.start, self.origin + self.direction * self.end
        return [round(float(v), 4) for v in (first[0] / w, first[1] / h, last[0] / w, last[1] / h)]

    def middle(self):
        return self.origin + self.direction * (self.start + self.end) / 2


def _lines(smooth, w, h) -> list[_Line]:
    longest = max(w, h)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=1 / 8)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=1 / 8)
    magnitude = cv2.magnitude(gx, gy)
    high = max(6.0, float(np.percentile(magnitude, 92)))
    # Canny's own L2 Sobel magnitude is 8x the scaled one above: hysteresis at p92 and half.
    edges = cv2.Canny(np.clip(smooth, 0, 255).astype(np.uint8), high * 4, high * 8, L2gradient=True)
    found = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=max(20, round(0.07 * longest)),
                            minLineLength=round(0.12 * longest), maxLineGap=max(3, round(0.015 * longest)))
    if found is None:
        return []
    segments = sorted(found[:, 0, :].tolist(), key=lambda s: -math.hypot(s[2] - s[0], s[3] - s[1]))[:300]
    lines: list[_Line] = []
    tolerance = 0.012 * longest

    def border(a, b, size):
        margin = EDGE_MARGIN * size
        return (a <= margin and b <= margin) or (a >= size - 1 - margin and b >= size - 1 - margin)

    for x1, y1, x2, y2 in segments:
        if border(x1, x2, w) or border(y1, y2, h):
            continue  # a frame border or letterbox edge, not content
        if not any(line.absorb(x1, y1, x2, y2, tolerance) for line in lines):
            lines.append(_Line(x1, y1, x2, y2))
    return sorted(lines, key=lambda line: -line.strength)


def _line_types(found, guides, lines, smooth, w, h, main):
    diagonal_length = math.hypot(w, h)
    # Spanning most of the width and dividing the frame: an edge hugging the top or bottom
    # border (a ceiling, a table edge) only borders the picture.
    flat = [
        line for line in lines
        if line.tilt <= 4 and line.strength >= 0.7 * w and 0.1 <= line.middle()[1] / h <= 0.9
    ]
    if flat:
        line = flat[0]
        y = float(line.middle()[1] / h)
        tilt = line.angle if line.angle < 90 else line.angle - 180
        text = f"一条贯穿画面的水平线位于{_level(y)}"
        if abs(tilt) >= 0.8:
            text += f"，{'右' if tilt > 0 else '左'}侧低约 {abs(tilt):.1f}°"
        found["horizontal"] = text
        guides["lines"].append(["horizontal", *line.ends(w, h)])
    upright = [line for line in lines if line.tilt >= 84 and line.strength >= 0.45 * h]
    if len(upright) >= 2 or (upright and upright[0].strength >= 0.8 * h):
        found["vertical"] = f"{len(upright)} 条贯穿画面的竖直线"
        guides["lines"].extend(["vertical", *line.ends(w, h)] for line in upright[:6])
    slanted = [line for line in lines if 20 <= line.tilt <= 70 and line.strength >= 0.2 * diagonal_length]
    total = sum(line.strength for line in slanted)
    if total >= 0.5 * diagonal_length:
        rising = sum(line.strength for line in slanted if line.angle > 90)
        if max(rising, total - rising) >= 0.65 * total:
            way = "左下→右上" if rising >= total - rising else "左上→右下"
            tilt = np.average([line.tilt for line in slanted], weights=[line.strength for line in slanted])
            found.setdefault("diagonal", f"主要线条沿{way}方向斜贯画面（约 {tilt:.0f}°）")
        else:
            found.setdefault("diagonal", "两组斜线交叉贯穿画面")
        guides["lines"].extend(["diagonal", *line.ends(w, h)] for line in slanted[:6])
    _triangles(found, guides, lines, w, h)
    _convergence(found, guides, lines, w, h, main)
    _frame_geometry(found, guides, lines, w, h, main)
    _curves(found, guides, smooth, w, h)


def _level(y: float) -> str:
    if abs(y - 1 / 3) <= 0.06:
        return "上三分线附近"
    if abs(y - 2 / 3) <= 0.06:
        return "下三分线附近"
    if abs(y - 0.5) <= 0.05:
        return "画面正中"
    return "画面上部" if y < 0.5 else "画面下部"


def _convergence(found, guides, lines, w, h, main):
    """Three or more receding lines that meet (or would meet) at one point: a vanishing point."""
    longest = max(w, h)
    receding = [line for line in lines if 10 <= line.tilt <= 80 and line.strength >= 0.25 * longest][:15]
    if len(receding) < 3:
        return
    best = None
    for i, first in enumerate(receding):
        for second in receding[i + 1:]:
            cross = first.direction[0] * second.direction[1] - first.direction[1] * second.direction[0]
            if abs(cross) < math.sin(math.radians(8)):
                continue
            offset = second.origin - first.origin
            t = (offset[0] * second.direction[1] - offset[1] * second.direction[0]) / cross
            point = first.origin + first.direction * t
            if not (-0.15 * w <= point[0] <= 1.15 * w and -0.15 * h <= point[1] <= 1.15 * h):
                continue
            meeting = _distinct_rays(line for line in receding if _meets(line, point, 0.03 * longest))
            # Two contours of one thick bright edge are nearly parallel, not separate rays.
            # Long lines across the frame, not the short edges of one object (a plinth, a box).
            if len(meeting) < 3 or sum(line.strength for line in meeting) < longest:
                continue
            angles = sorted(line.angle for line in meeting)
            spread = max(angles[-1] - angles[0], 0)
            if spread < 25:
                continue
            score = (len(meeting), sum(line.strength for line in meeting))
            if best is None or score > best[0]:
                best = (score, point, meeting)
    if best is None:
        return
    _, point, meeting = best
    x, y = float(point[0] / w), float(point[1] / h)
    where = _region(min(max(x, 0), 1), min(max(y, 0), 1))
    if not (0 <= x <= 1 and 0 <= y <= 1):
        where = where.replace("画面", "画面外") if where != "画面中央" else "画面外"
    text = f"{len(meeting)} 条线条汇聚于{where}"
    if main is not None:
        left, top, right, bottom = main["box"]
        if left - 0.08 <= x <= right + 0.08 and top - 0.08 <= y <= bottom + 0.08:
            text += "，汇聚点靠近主体"
    found["leading"] = text
    guides["lines"].extend(["leading", *line.ends(w, h)] for line in meeting[:6])
    guides["points"].append(["leading", round(x, 4), round(y, 4)])


def _meets(line: _Line, point, tolerance) -> bool:
    """The line passes the point and the point lies beyond (or at) one of its ends,
    not in its middle: lines radiate from a vanishing point, they do not cross it."""
    if line.distance(point) > tolerance:
        return False
    t = line.along(point)
    inner = 0.15 * (line.end - line.start)
    return not (line.start + inner < t < line.end - inner)


def _distinct_rays(candidates) -> list[_Line]:
    """Keep one direction per narrow angle cluster, preferring the strongest edge."""
    kept: list[_Line] = []
    for line in sorted(candidates, key=lambda item: -item.strength):
        if all(
            min(abs(line.angle - other.angle), 180 - abs(line.angle - other.angle)) >= MEETING_SEPARATION
            for other in kept
        ):
            kept.append(line)
    return kept


def _intersection(first: _Line, second: _Line, minimum: float = 8.0):
    """Intersection of two infinite line directions, or None when nearly parallel."""
    cross = first.direction[0] * second.direction[1] - first.direction[1] * second.direction[0]
    if abs(cross) < math.sin(math.radians(minimum)):
        return None
    offset = second.origin - first.origin
    along = (offset[0] * second.direction[1] - offset[1] * second.direction[0]) / cross
    return first.origin + first.direction * along


def _segment_gap(line: _Line, point) -> float:
    """How far ``point`` lies beyond the detected extent of ``line`` (zero inside it)."""
    along = line.along(point)
    return max(line.start - along, 0.0, along - line.end)


def _polygon_area(points) -> float:
    pairs = list(zip(points, [*points[1:], points[0]], strict=True))
    return abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in pairs)) / 2


def _triangles(found, guides, lines, w, h):
    """Three well-supported, differently directed edge lines enclosing a sizeable triangle."""
    longest = max(w, h)
    rays = _distinct_rays(line for line in lines if line.strength >= TRIANGLE_LINE * longest)[:10]
    best = None
    for first, second, third in combinations(rays, 3):
        p, q = _intersection(first, second), _intersection(first, third)
        r = _intersection(second, third)
        if p is None or q is None or r is None:
            continue
        points = (p, q, r)
        if any(not (-0.03 * w <= point[0] <= 1.03 * w and -0.03 * h <= point[1] <= 1.03 * h) for point in points):
            continue
        share = _polygon_area(points) / (w * h)
        if share < TRIANGLE_SHARE:
            continue
        gaps = (
            max(_segment_gap(first, p), _segment_gap(first, q)),
            max(_segment_gap(second, p), _segment_gap(second, r)),
            max(_segment_gap(third, q), _segment_gap(third, r)),
        )
        support = first.strength + second.strength + third.strength
        if max(gaps) > TRIANGLE_REACH * longest or support < 0.8 * longest:
            continue
        score = share
        if best is None or score > best[0]:
            best = (score, share, (first, second, third), points)
    if best is None:
        return
    _, share, sides, points = best
    found["triangle"] = f"三条主边线围成三角形，约占画面 {share:.0%}"
    guides["lines"].extend(["triangle", *line.ends(w, h)] for line in sides)
    guides["points"].extend(
        ["triangle", round(float(point[0] / w), 4), round(float(point[1] / h), 4)] for point in points
    )


def _frame_geometry(found, guides, lines, w, h, main):
    """Four long edges forming a centred rectangular/perspective opening around the scene."""
    longest = max(w, h)
    flat = [line for line in lines if line.tilt <= 12 and line.strength >= FRAME_LINE * w][:6]
    upright = [line for line in lines if line.tilt >= 78 and line.strength >= FRAME_LINE * h][:6]
    best = None
    for first, second in combinations(flat, 2):
        top, bottom = sorted((first, second), key=lambda line: line.middle()[1])
        if bottom.middle()[1] - top.middle()[1] < 0.25 * h:
            continue
        for left, right in combinations(upright, 2):
            left, right = sorted((left, right), key=lambda line: line.middle()[0])
            if right.middle()[0] - left.middle()[0] < 0.25 * w:
                continue
            corners = (
                _intersection(top, left, 5), _intersection(top, right, 5),
                _intersection(bottom, right, 5), _intersection(bottom, left, 5),
            )
            if any(corner is None for corner in corners):
                continue
            if any(not (-0.03 * w <= x <= 1.03 * w and -0.03 * h <= y <= 1.03 * h) for x, y in corners):
                continue
            share = _polygon_area(corners) / (w * h)
            if not FRAME_SHARE[0] <= share <= FRAME_SHARE[1]:
                continue
            centre = np.mean(np.asarray(corners), axis=0)
            if abs(centre[0] / w - 0.5) > 0.14 or abs(centre[1] / h - 0.5) > 0.14:
                continue
            gaps = (
                max(_segment_gap(top, corners[0]), _segment_gap(top, corners[1])),
                max(_segment_gap(right, corners[1]), _segment_gap(right, corners[2])),
                max(_segment_gap(bottom, corners[2]), _segment_gap(bottom, corners[3])),
                max(_segment_gap(left, corners[3]), _segment_gap(left, corners[0])),
            )
            if max(gaps) > TRIANGLE_REACH * longest:
                continue
            score = (sum(line.strength for line in (top, right, bottom, left)), share)
            if best is None or score > best[0]:
                best = (score, share, (top, right, bottom, left), corners)
    if best is None:
        return
    _, share, sides, corners = best
    text = f"四条边线围出框架，框内约占画面 {share:.0%}"
    if main is not None:
        cx, cy = _centre(main["box"])
        if cv2.pointPolygonTest(np.float32(corners), (cx * w, cy * h), False) >= 0:
            text += "，主体在框内"
    found["frame"] = text
    guides["lines"].extend(["frame", *line.ends(w, h)] for line in sides)
    guides["points"].extend(
        ["frame", round(float(x / w), 4), round(float(y / h), 4)] for x, y in corners
    )


def _sample_arc(points: np.ndarray, count: int = 18) -> np.ndarray:
    """Resample an ordered polyline at equal arc-length steps for a compact guide."""
    along = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
    if along[-1] <= 0:
        return points[:1]
    wanted = np.linspace(0.0, along[-1], count)
    return np.column_stack([np.interp(wanted, along, points[:, 0]), np.interp(wanted, along, points[:, 1])])


def _curves(found, guides, smooth, w, h):
    """One dominant long contour whose smooth arc bends consistently away from its chord.

    Canny chains include both sides of a thick stroke as a narrow closed contour.  Such a
    loop is split at its two farthest points and each half is tested as a possible arc.
    Straight lines, closed circles, rectangles and fragmentary texture fail the chord,
    bend or span gates.  The guide is a polyline of 18 points sampled along the arc.
    """
    longest, frame_diagonal = max(w, h), math.hypot(w, h)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=1 / 8)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=1 / 8)
    high = max(4.0, float(np.percentile(cv2.magnitude(gx, gy), 90)))
    edges = cv2.Canny(np.clip(smooth, 0, 255).astype(np.uint8), high * 3, high * 6, True)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    best = None
    for contour in contours:
        points = contour[:, 0, :].astype(np.float64)
        if len(points) < 20:
            continue
        closed = float(np.linalg.norm(points[0] - points[-1])) <= 2.5
        arcs = [points]
        if closed:
            far = int(np.argmax(np.linalg.norm(points - points[0], axis=1)))
            if far <= 2:
                continue
            arcs = [points[: far + 1], np.vstack([points[far:], points[:1]])]
        for arc in arcs:
            length = float(np.linalg.norm(np.diff(arc, axis=0), axis=1).sum())
            if len(arc) < 12 or length < CURVE_LENGTH * longest:
                continue
            # A short symmetric moving average removes single-pixel Canny stair steps but
            # keeps the endpoints and overall bend.
            padded = np.pad(arc, ((2, 2), (0, 0)), mode="edge")
            smooth_arc = np.column_stack([
                np.convolve(padded[:, axis], np.ones(5) / 5, mode="valid") for axis in (0, 1)
            ])
            chord_vector = smooth_arc[-1] - smooth_arc[0]
            chord = float(np.linalg.norm(chord_vector))
            spatial = float(np.linalg.norm(np.ptp(smooth_arc, axis=0)))
            if chord < CURVE_CHORD * longest or spatial < CURVE_SPAN * frame_diagonal:
                continue
            normal = np.array([-chord_vector[1], chord_vector[0]]) / chord
            bend = float(np.max(np.abs((smooth_arc - smooth_arc[0]) @ normal))) / chord
            if not CURVE_BEND[0] <= bend <= CURVE_BEND[1]:
                continue
            edge_gap = min(
                min(value[0] / w, 1 - value[0] / w, value[1] / h, 1 - value[1] / h)
                for value in (smooth_arc[0], smooth_arc[-1])
            )
            if edge_gap > CURVE_EDGE:
                continue
            sampled = _sample_arc(smooth_arc, 24)
            directions = np.diff(sampled, axis=0)
            headings = np.unwrap(np.arctan2(directions[:, 1], directions[:, 0]))
            changes = np.degrees(np.diff(headings))
            if float(np.abs(changes).sum()) > CURVE_TURN or float(np.abs(changes).max(initial=0)) > CURVE_STEP:
                continue
            # Longer spatial reach first; for the two sides of one thick stroke prefer the
            # simpler/shorter arc so the guide follows one visible edge.
            score = (spatial, -length)
            if best is None or score > best[0]:
                best = (score, bend, smooth_arc)
    if best is None:
        return
    _, bend, arc = best
    found["curve"] = f"一条连续弯曲的长线条横跨画面，最大弯曲幅度约为弦长的 {bend:.0%}"
    sample = _sample_arc(arc)
    normalized = [(float(x / w), float(y / h)) for x, y in sample]
    guides["lines"].extend(
        ["curve", round(first[0], 4), round(first[1], 4), round(second[0], 4), round(second[1], 4)]
        for first, second in zip(normalized, normalized[1:], strict=False)
    )


# ----- texture -------------------------------------------------------------------------------
def _plain_share(gradient, boxes, grid=12) -> float:
    """Share of background cells (outside every subject box) whose texture is flat."""
    h, w = gradient.shape
    rows = max(2, round(grid * h / max(h, w)))
    columns = max(2, round(grid * w / max(h, w)))
    plain = total = 0
    for row in range(rows):
        for column in range(columns):
            y0, y1 = row * h // rows, (row + 1) * h // rows
            x0, x1 = column * w // columns, (column + 1) * w // columns
            cell = (x0 / w, y0 / h, x1 / w, y1 / h)
            covered = sum(
                max(0.0, min(cell[2], b[2]) - max(cell[0], b[0])) * max(0.0, min(cell[3], b[3]) - max(cell[1], b[1]))
                for b in boxes
            )
            if covered > 0.1 * _area(cell):
                continue
            total += 1
            plain += float(gradient[y0:y1, x0:x1].mean()) < PLAIN_GRADIENT
    return plain / total if total else 0.0


def _mirrors(found, guides, measures, smooth, main, members):
    """Left-right symmetry and top-bottom reflection of the frame's edges.

    Shading (a glow, a vignette, a sky gradient) is removed first and only edges above the
    noise floor count, so flat sky or a wall never mirrors itself. Left-right symmetry reads
    only edges that change across x (a horizon spanning the frame is its own mirror image),
    top-bottom only those that change across y (likewise a full-height post). A small
    subject is masked out: its own shape (a fuselage, a formation) being symmetric says
    nothing about how the frame is arranged around it. A reflection must also repeat the
    light and dark detail itself, which a real reflection does even when darker; edges that
    merely line up (stripes, a dark room) do not."""
    h, w = smooth.shape
    detail = smooth - cv2.GaussianBlur(smooth, (0, 0), 6)
    dx = cv2.Sobel(detail, cv2.CV_32F, 1, 0, ksize=3, scale=1 / 8)
    dy = cv2.Sobel(detail, cv2.CV_32F, 0, 1, ksize=3, scale=1 / 8)
    floor = max(0.8, 3 * float(np.median(cv2.magnitude(dx, dy))))
    hidden = np.zeros((h, w), dtype=bool)
    if main is not None and measures.get("area", 1) < 0.4:
        for box in [m["box"] for m in members] or [main["box"]]:
            left, top, right, bottom = np.clip(np.array(box) + [-0.02, -0.02, 0.02, 0.02], 0, 1) * [w, h, w, h]
            hidden[int(top):int(np.ceil(bottom)), int(left):int(np.ceil(right))] = True
    shading = _small(np.where(hidden, 0, detail).astype(np.float32), 0)
    for key, axis, part in (("symmetry", 1, dx), ("reflection", 0, dy)):
        structure = np.maximum(np.abs(part) - floor, 0)
        structure[hidden] = 0
        # A reflection is located by its light and dark detail (kept even when the water is
        # darker and softer); its edges only have to be there on both sides.
        value, position = _mirror(_small(structure, axis), axis, None if axis else shading)
        measures[key] = round(value, 3)
        if value < (MIRROR if axis else REFLECTION_DETAIL):
            continue
        if axis:
            found[key] = f"以画面{_fraction(position, '左', '右')}竖直轴为界左右镜像（相关 {value:.2f}）"
            guides["lines"].append([key, position, 0.0, position, 1.0])
        else:
            found[key] = f"以画面{_fraction(position, '上', '下')}水平轴为界上下镜像（相关 {value:.2f}）"
            guides["lines"].append([key, 0.0, position, 1.0, position])


def _small(values, axis: int):
    """Quarter-size, lightly blurred copy with the mirrored direction along the columns."""
    small = cv2.GaussianBlur(cv2.resize(values, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA), (0, 0), 1.0)
    return small if axis else small.T


def _sides(small, share: float, axis: int):
    """The two sides of a mirror line at ``share`` of the width, the second one flipped. A band
    around the line is left out: an edge lying along the axis is its own mirror image."""
    size = small.shape[1]
    centre = round(share * size)
    reach = min(centre, size - centre)
    gap = max(1, round(0.03 * size))
    if reach < (0.3 if axis else 0.22) * size or reach <= gap + 2:
        return None, None
    return small[:, centre - reach:centre - gap], small[:, centre + gap:centre + reach][:, ::-1]


def _correlation(first, second) -> float:
    if first is None:
        return 0.0
    a, b = first.ravel() - first.mean(), second.ravel() - second.mean()
    return float(a @ b / max(math.sqrt(float(a @ a) * float(b @ b)), 1e-9))


def _mirror(small, axis: int, shading=None) -> tuple[float, float]:
    """Best mirror correlation about a line (1: vertical axis near the middle; 0: horizontal
    axis anywhere in the middle band) and that line's position. Edge structure must reach
    both sides; the value correlates that structure, or ``shading`` when given."""
    best = (0.0, 0.5)
    spread = MIRROR_SPREAD if axis else REFLECTION_SPREAD
    for share in np.arange(0.42, 0.581, 0.02) if axis else np.arange(0.3, 0.701, 0.02):
        first, second = _sides(small, float(share), axis)
        if first is None:
            continue
        if min((first > 0.05).mean(), (second > 0.05).mean()) < MIRROR_STRUCTURE:
            continue
        if min(_reach(first), _reach(second)) < spread:
            continue
        # Water is darker and softer than what it reflects: a weaker side is expected there.
        bound = 3 if axis else 8
        if not (1 / bound <= first.sum() / max(float(second.sum()), 1e-9) <= bound):
            continue
        value = _correlation(first, second) if shading is None else _correlation(*_sides(shading, float(share), axis))
        if value > best[0]:
            best = (value, round(float(share), 2))
    return best


def _reach(side) -> float:
    """Share of the columns of one side (rows, once transposed) that hold structure."""
    profile = side.sum(axis=0)
    return float((profile > 0.05 * max(float(profile.max()), 1e-9)).mean())


# ----- frame ---------------------------------------------------------------------------------
_RATIOS = {"1:1": 1.0, "5:4": 1.25, "4:3": 4 / 3, "3:2": 1.5, "16:9": 16 / 9, "2:1": 2.0, "65:24": 65 / 24}


def _aspect(width: int, height: int) -> str:
    ratio = max(width, height) / max(1, min(width, height))
    shape = "方形" if ratio < 1.04 else "横幅" if width > height else "竖幅"
    name = min(_RATIOS, key=lambda key: abs(_RATIOS[key] - ratio))
    if abs(_RATIOS[name] - ratio) / ratio > 0.03:
        name = f"{ratio:.2f}:1"
    if shape == "竖幅" and ":" in name:
        long, short = name.split(":")
        name = f"{short}:{long}"
    return f"{shape} {name}"
