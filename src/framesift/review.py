"""Local review evidence. Boxes are normalized left, top, right, bottom."""

from __future__ import annotations

import math
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

MODELS = Path(__file__).parent / "resources" / "models"
_local = threading.local()


@lru_cache
def session(name):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.enable_cpu_mem_arena = False  # see embedding.py
    return ort.InferenceSession(str(MODELS / name), options, providers=["CPUExecutionProvider"])


def pixels(rgb, box):
    h, w = rgb.shape[:2]
    left, t, r, b = np.rint(np.clip(box, 0, 1) * [w, h, w, h]).astype(int)
    return rgb[t : max(t + 1, b), left : max(left + 1, r)]


def around(x, y, radius, w, h):
    return np.clip([(x - radius) / w, (y - radius) / h, (x + radius) / w, (y + radius) / h], 0, 1).tolist()


def detail(rgb):
    """Contrast-normalised edge energy, measured only when there is texture."""
    if min(rgb.shape[:2]) < 12:
        return None
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    if gray.std() < 5:
        return None
    smoothed = cv2.GaussianBlur(gray, (3, 3), 0.7)
    gradient = cv2.magnitude(cv2.Sobel(smoothed, -1, 1, 0), cv2.Sobel(smoothed, -1, 0, 1))
    mask = gradient > max(14, np.percentile(gradient, 75))
    if mask.sum() < 25:
        return None
    lap = np.abs(cv2.Laplacian(smoothed, -1, ksize=3))
    return round(float(np.clip(130 * lap[mask].mean() / gradient[mask].mean(), 0, 100)), 1)


def heat(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    edges = np.abs(cv2.Laplacian(cv2.GaussianBlur(gray, (3, 3), 0.8), -1))
    field = cv2.GaussianBlur(edges, (0, 0), max(2, min(gray.shape) / 55))
    level = np.clip(field * (220 / max(1, np.percentile(field, 98))), 0, 255).astype("uint8")
    return cv2.applyColorMap(level, cv2.COLORMAP_TURBO)[:, :, ::-1]


# ----- completeness, subject exposure and blur cause ---------------------------------------
_EDGE = 0.004  # a box side this close to the frame border counts as touching it
SIDES = ("left", "top", "right", "bottom")
SLIGHT_CONTACT = 0.15  # outline share on the border below which a cut is "slight" (wingtip)
CLOSEUP_AREA = 0.8
DARK_SUBJECT = 40  # subject luma below which detail is mostly lost (silhouette)
_VISIBLE = 0.5


PEER_SIZE = 0.45  # smaller people, vehicles or faces than this share of the main one are background


def is_peer(box, main) -> bool:
    """Whether a box is comparable in size to the main subject's, rather than a bystander's.

    The longer relative side decides, so a companion half out of the frame still counts."""
    width, height = max(1e-6, main[2] - main[0]), max(1e-6, main[3] - main[1])
    return max((box[2] - box[0]) / width, (box[3] - box[1]) / height) >= PEER_SIZE


def foreground_faces(found, subject) -> list[dict]:
    """Faces worth judging: those not much smaller than the main person's (or the largest) face."""

    def size(face):
        return face["box"][3] - face["box"][1]

    if not found:
        return []
    reference = found
    if subject.get("primary") == "人物" and subject.get("detections"):
        left, top, right, bottom = subject["detections"][0]["box"]
        own = [
            face for face in found
            if left <= (face["box"][0] + face["box"][2]) / 2 <= right
            and top <= (face["box"][1] + face["box"][3]) / 2 <= bottom
        ]
        reference = own or found
    largest = max(map(size, reference))
    return [face for face in found if size(face) >= PEER_SIZE * largest]


def touching(box, margin: float = _EDGE) -> list[str]:
    left, top, right, bottom = box
    return [side for side, gap in zip(SIDES, (left, top, 1 - right, 1 - bottom)) if gap <= margin]


def _bounds(shape, box):
    h, w = shape[:2]
    left, top, right, bottom = np.rint(np.clip(box, 0, 1) * [w, h, w, h]).astype(int)
    return left, top, max(left + 1, right), max(top + 1, bottom)


def segment(lab, box):
    """Subject pixels inside ``box`` against a plain surrounding background (sky, wall, night).

    The background colour comes from a band just outside the box. Returns None when the
    band is missing or too varied (ground clutter, crowds): there is no trustworthy outline."""
    h, w = lab.shape[:2]
    left, top, right, bottom = _bounds(lab.shape, box)
    if min(right - left, bottom - top) < 6:
        return None
    pad = max(4, int(0.08 * max(right - left, bottom - top)))
    ring = np.zeros((h, w), bool)
    ring[max(0, top - pad) : min(h, bottom + pad), max(0, left - pad) : min(w, right + pad)] = True
    ring[top:bottom, left:right] = False
    samples = lab[ring]
    if len(samples) < 150:
        return None
    background = np.median(samples, axis=0)
    spread = float(np.median(np.linalg.norm(samples - background, axis=1)))
    if spread > 9:
        return None
    region = lab[top:bottom, left:right]
    mask = np.linalg.norm(region - background, axis=2) > max(14.0, 4 * spread)
    mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)).astype(bool)
    if mask.sum() < 20:
        return None
    return mask, background


def contact(mask, sides) -> float:
    """Largest share of the subject's extent that lies on a touched frame border."""
    rows, cols = np.flatnonzero(mask.any(1)), np.flatnonzero(mask.any(0))
    height, width = rows[-1] - rows[0] + 1, cols[-1] - cols[0] + 1
    lines = {"left": (mask[:, 0], height), "right": (mask[:, -1], height),
             "top": (mask[0, :], width), "bottom": (mask[-1, :], width)}
    return round(max(float(lines[s][0].sum()) / lines[s][1] for s in sides), 3)


FRAMINGS = ("全身", "七分身", "半身", "近景", "特写")  # deliberate shot types


_PERSON_EDGE = 0.03  # person boxes cut through the body often stop a little short of the edge


def person_framing(points, sides, strict=None) -> dict | None:
    """Shot type of one person and what the frame cuts, from COCO keypoints [x, y, score].

    The lowest visible body part says where the bottom edge crosses the body: between
    joints is a deliberate shot type (waist-up, mid-thigh); right at a joint, or below the
    knees with the feet gone, is not. Returns ``{"framing", "cuts", "joints"}``: ``cuts``
    are missing body parts (flag ``cut``), ``joints`` awkward crop lines and hands out of
    frame (flag ``limb_cut``). None without keypoints. ``sides`` may use the looser person
    margin; ``strict`` (default ``sides``) are sides the box really touches, required before
    calling feet cut at the ankle, since ankles sit above the soles."""
    strict = sides if strict is None else strict
    if points is None or len(points) != 17:
        return None
    p = np.asarray(points, dtype=float)
    seen = (p[:, 2] >= _VISIBLE) & (p[:, 0] >= 0) & (p[:, 0] <= 1) & (p[:, 1] >= 0) & (p[:, 1] <= 1)

    def level(indices):
        rows = p[list(indices), 1][seen[list(indices)]]
        return float(rows.mean()) if rows.size else None

    def near_bottom(indices, upper, share, fallback):
        """A joint counts as on the crop line within ``share`` of the limb above it."""
        rows = p[list(indices), 1][seen[list(indices)]]
        if rows.size == 0:
            return False
        joint, above = float(rows.max()), level(upper)
        limit = share * (joint - above) if above is not None and joint > above else fallback
        return 1 - joint <= max(limit, 0.01)

    face, shoulders, elbows, hips = seen[0:3].any(), seen[5:7].any(), seen[7:9].any(), seen[11:13].any()
    knees, ankles = seen[13:15].any(), seen[15:17].any()
    cut = "bottom" in sides
    framing, cuts, joints = None, [], []
    if ankles:
        framing = "全身"
        if "bottom" in strict and near_bottom((15, 16), (13, 14), 0.2, 0.03):
            joints.append("在脚踝处裁切")
    elif knees:
        if cut and near_bottom((13, 14), (11, 12), 0.25, 0.04):
            framing = "七分身"
            joints.append("在膝盖处裁切")
        elif cut:
            framing = "全身"
            cuts.append("脚部出框（全身没拍全）")
    elif hips:
        framing = "七分身" if cut else None
        if cut and near_bottom((11, 12), (5, 6), 0.15, 0.04):
            joints.append("在胯部裁切")
    elif shoulders:
        framing = "半身" if elbows else "近景"
    elif face:
        framing = "特写"
    # A face point pinned to the top edge is the model guessing at a head that is out of frame.
    head_gone = not face or bool((p[0:3, 1][seen[0:3]] <= 0.03).all())
    if "top" in sides and head_gone and shoulders:
        cuts.append("头部出框")
    for side, edge in (("left", 0.0), ("right", 1.0)):
        if side not in sides:
            continue
        torso = [i for i in (5, 6, 11, 12) if seen[i]]
        # One shoulder (or hip) gone with the other close to this edge: the body itself is cut.
        if any(abs(p[i, 0] - edge) <= 0.02 for i in torso) or (
            seen[5:7].sum() == 1 and abs(p[5 + int(seen[6]), 0] - edge) <= 0.15
        ):
            cuts.append(f"身体{'左' if side == 'left' else '右'}侧出框")
            continue
        wrists = seen[9:11] & (np.abs(p[9:11, 0] - edge) <= 0.02)
        elbows_out = seen[7:9] & ~seen[9:11] & (np.abs(p[7:9, 0] - edge) <= 0.03)
        if wrists.any():
            joints.append("手部出框")
        elif elbows_out.any():
            joints.append("在肘部裁切")
    return {"framing": framing, "cuts": cuts, "joints": joints}


def completeness(rgb, subject) -> tuple[dict, list[str]]:
    """Which subjects the frame cuts, on which side and roughly how much."""
    detections = subject.get("detections") or []
    if not detections:
        return {}, []
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    main = detections[0]
    sides = touching(main["box"])
    left, top, right, bottom = main["box"]
    area = (right - left) * (bottom - top)
    closeup = area >= CLOSEUP_AREA or len(sides) >= 3
    report = {"main": {"label": main["label"], "sides": sides, "closeup": closeup, "contact": None}}
    flags = []
    person = None
    if main["label"] == "人物":
        person = person_framing(subject.get("keypoints"), touching(main["box"], _PERSON_EDGE), sides)
    if person is not None:
        # People are judged by shot type: a waist-up portrait touches the bottom edge on purpose.
        report["main"].update(
            framing=person["framing"], problems=person["cuts"], sides=touching(main["box"], _PERSON_EDGE)
        )
        if person["joints"]:
            report["limbs"] = person["joints"]
        if not closeup:
            if person["cuts"]:
                flags.append("cut")
            if person["joints"]:
                flags.append("limb_cut")
    elif sides and not closeup:
        if main["label"] == "人物":
            report["main"]["framing_unknown"] = True
        found = segment(lab, main["box"])
        if found is not None:
            report["main"]["contact"] = contact(found[0], sides)
        slight = report["main"]["contact"] is not None and report["main"]["contact"] < SLIGHT_CONTACT
        flags.append("cut_slight" if slight else "cut")
    members = []
    for detection in detections[1:12]:
        if detection["label"] != main["label"] or detection["score"] < 0.4:
            continue
        if not is_peer(detection["box"], main["box"]):
            continue  # passers-by at the edge are not part of the picture's subject
        edge = touching(detection["box"])
        if edge:
            found = segment(lab, detection["box"])
            members.append({"sides": edge, "contact": contact(found[0], edge) if found is not None else None})
    if members and not closeup:
        report["members"] = members
        flags.append("member_cut")
    return report, flags


MOTION_RATIO = 0.3  # directional sharpness ratio below which blur has a direction


def directional(gray) -> tuple[float, int] | None:
    """Edge sharpness measured along 12 directions: (weakest/strongest, weakest direction°).

    Each direction's value is second- over first-derivative magnitude on its strongest edges,
    i.e. how narrow those edges are, not how many there are; long straight edges (a fuselage)
    therefore stay near 0.4 or above while a motion streak drops towards 0.1. None when
    there are too few edges to measure."""
    g = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 0.8)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
    gxx, gyy, gxy = cv2.Sobel(g, cv2.CV_32F, 2, 0), cv2.Sobel(g, cv2.CV_32F, 0, 2), cv2.Sobel(g, cv2.CV_32F, 1, 1)
    values = []
    for angle in range(0, 180, 15):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))  # NumPy's would make it all float64
        first = np.abs(c * gx + s * gy)
        chosen = np.flatnonzero(first > max(8.0, float(np.percentile(first, 85))))
        if len(chosen) < 40:
            return None
        # The second derivative is needed on the strongest edges only, a seventh of the pixels.
        xx, xy, yy = gxx.ravel()[chosen], gxy.ravel()[chosen], gyy.ravel()[chosen]
        second = np.abs(c * c * xx + 2 * c * s * xy + s * s * yy)
        values.append(float(second.mean() / first.ravel()[chosen].mean()))
    weakest = int(np.argmin(values))
    return min(values) / max(values), weakest * 15


def background_cells(rgb, boxes, grid=3):
    """Grid cells that each detected subject box overlaps by at most 10%."""
    h, w = rgb.shape[:2]
    bounds = [_bounds(rgb.shape, box) for box in boxes]
    for row in range(grid):
        for column in range(grid):
            y0, y1 = row * h // grid, (row + 1) * h // grid
            x0, x1 = column * w // grid, (column + 1) * w // grid
            if all(
                max(0, min(x1, right) - max(x0, left)) * max(0, min(y1, bottom) - max(y0, top))
                <= 0.1 * (x1 - x0) * (y1 - y0)
                for left, top, right, bottom in bounds
            ):
                yield rgb[y0:y1, x0:x1]


def subject_exposure(rgb, box) -> dict:
    """Subject luma and clipping (outline pixels on plain backgrounds, else the whole box)."""
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    left, top, right, bottom = _bounds(rgb.shape, box)
    luma = cv2.cvtColor(rgb[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
    found = segment(lab, box)
    values = luma[found[0]] if found is not None else luma.ravel()
    result = {
        "subject": round(float(values.mean()), 1),
        "high": round(float((values >= 250).mean()), 4),
        "low": round(float((values <= 5).mean()), 4),
        "outline": found is not None,
        "background": None,
    }
    if found is not None:
        # LAB L* (0..255 in OpenCV) back to an approximate 8-bit luma for comparison.
        result["background"] = round(float(found[1][0]), 1)
    return result


def ear(points):
    a, b, c, d, e, f = points
    return float((np.linalg.norm(b - f) + np.linalg.norm(c - e)) / max(1, 2 * np.linalg.norm(a - d)))


_FACE_MIN = 38  # pixels; smaller faces give the mesh too little detail
_EYE_MIN = 9  # pixels between eye corners; shorter eyes give no reliable openness ratio
_FORESHORTENED = 0.6  # frontal faces measured 0.78-0.86 shorter/longer eye; turned faces 0.23-0.39


def _eye_marks(rgb, cx, cy, side):
    """Face-mesh eyes around (cx, cy) as (corner distance, centre x, centre y, openness ratio).

    Coordinates and distances are in ``rgb`` pixels. None means the mesh saw no clear face.
    """
    scale = 192 / side
    matrix = np.float32([[scale, 0, 96 - cx * scale], [0, scale, 96 - cy * scale]])
    crop = cv2.warpAffine(rgb, matrix, (192, 192), borderMode=cv2.BORDER_REPLICATE)
    points, logit = session("mesh.onnx").run(None, {"input": crop.transpose(2, 0, 1)[None].astype("f") / 255})
    if logit.item() < 2:
        return None
    marks = []
    for indices in ([33, 160, 158, 133, 153, 144], [362, 385, 387, 263, 373, 380]):
        eye = points[0, indices, :2]
        ex, ey = (eye.mean(0) - 96) / scale + [cx, cy]
        marks.append((float(np.linalg.norm(eye[0] - eye[3])) / scale, float(ex), float(ey), ear(eye)))
    return marks


def _native_eyes(image, shape, x, y, width, height):
    """Repeat the eye mesh on an unscaled crop of ``image``, the same picture at a higher resolution.

    Returns None when the original is not larger, frames differently, or the face is still too
    small; otherwise (eye marks or None, eye box function in normalized coordinates).
    """
    h, w = shape
    full_width, full_height = image.size
    factor = full_width / w
    if factor <= 1.05 or abs(full_height / full_width - h / w) > 0.01:
        return None
    if min(width, height) * factor < _FACE_MIN:
        return None
    cx, cy = (x + width / 2) * factor, (y + height / 2) * factor
    side = 1.45 * max(width, height) * factor
    left, top = max(0, int(cx - side)), max(0, int(cy - side))
    right, bottom = min(full_width, int(np.ceil(cx + side))), min(full_height, int(np.ceil(cy + side)))
    # Resample only the face neighbourhood, filtered, so the face spans the mesh's 192 px input;
    # warping a large original straight down to 192 px would alias.
    scale = 192 / side
    size = (max(1, round((right - left) * scale)), max(1, round((bottom - top) * scale)))
    source = image if image.mode == "RGB" else image.convert("RGB")
    crop = np.asarray(source.resize(size, Image.Resampling.LANCZOS, box=(left, top, right, bottom)))
    marks = _eye_marks(crop, (cx - left) * scale, (cy - top) * scale, 192)
    if marks is not None:
        marks = [(length / scale, ex / scale + left, ey / scale + top, ratio) for length, ex, ey, ratio in marks]
    return marks, lambda length, ex, ey: around(ex, ey, length * 0.85, full_width, full_height)


def faces(rgb, full=None):
    """Detect faces and estimate eye openness.

    ``full`` optionally returns the same picture at a higher resolution (a PIL image with the
    same framing). It is called at most once, only when a face or its eyes are too small for
    landmarks at this scale; eye landmarks are then measured on the original pixels. Face and
    eye detail scores always use ``rgb``, so they stay comparable between photos.
    """
    h, w = rgb.shape[:2]
    if min(w, h) < 32:
        return []
    if not hasattr(_local, "detector"):
        # Read here, not by OpenCV, which cannot open paths with Chinese characters on Windows.
        model = np.fromfile(MODELS / "yunet.onnx", np.uint8)
        _local.detector = cv2.FaceDetectorYN.create("onnx", model, np.empty(0, np.uint8), (w, h), 0.72)
    detector = _local.detector
    detector.setInputSize((w, h))
    _, boxes = detector.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    output = []
    if boxes is None:
        return output
    loaded = []

    def original():
        if not loaded:
            try:
                loaded.append(full())
            except Exception:  # a failed full decode only means no extra detail; keep this scale
                loaded.append(None)
        return loaded[0]

    for row in sorted(boxes, key=lambda v: v[0]):
        x, y, width, height = map(float, row[:4])
        cx, cy, side = x + width / 2, y + height / 2, 1.45 * max(width, height)
        bounds = around(cx, cy, side / 2, w, h)
        face = dict(box=bounds, state="眼部待确认", eyes=[], score=detail(pixels(rgb, bounds)))
        output.append(face)
        marks = None
        if width >= _FACE_MIN and height >= _FACE_MIN:
            marks = _eye_marks(rgb, cx, cy, side)
            if marks is None:
                face["state"] = "遮挡或角度待查"
                continue
        eyes = [
            (around(ex, ey, length * 0.85, w, h), ratio, length)
            for length, ex, ey, ratio in marks or []
            if length >= _EYE_MIN
        ]
        if len(eyes) < 2 and full is not None and original() is not None:
            retry = _native_eyes(original(), (h, w), x, y, width, height)
            if retry is not None:
                native, box = retry
                if native is None:
                    if marks is None:
                        face["state"] = "遮挡或角度待查"
                        continue
                else:
                    larger = [
                        (box(length, ex, ey), ratio, length) for length, ex, ey, ratio in native if length >= _EYE_MIN
                    ]
                    if len(larger) > len(eyes):
                        eyes = larger
                        face["native"] = True
        for box, _, _ in eyes:
            face["eyes"].append(dict(box=box, score=detail(pixels(rgb, box))))
        ratios = [ratio for _, ratio, _ in eyes]
        lengths = [length for _, _, length in eyes]
        if len(ratios) == 2 and min(lengths) < _FORESHORTENED * max(lengths):
            # A turned head foreshortens the far eye; its openness ratio is then meaningless.
            face["state"] = "遮挡或角度待查"
        elif len(ratios) == 2:
            face["ear"] = [round(i, 3) for i in ratios]
            face["state"] = (
                "疑似闭眼" if min(ratios) < 0.155 else "疑似半闭眼" if min(ratios) < 0.215 else "未见闭眼"
            )
        elif len(ratios) == 1:
            face["state"] = "遮挡或角度待查"
    return output


def animal_eyes(rgb, box):
    h, w = rgb.shape[:2]
    x, y, r, b = np.asarray(box) * [w, h, w, h]
    scale = min(192 / max(1, r - x), 256 / max(1, b - y)) / 1.25
    tx, ty = 96 - (r + x) * scale / 2, 128 - (b + y) * scale / 2
    crop = cv2.warpAffine(rgb, np.float32([[scale, 0, tx], [0, scale, ty]]), (192, 256))
    data = (crop.astype("f") / 255 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    maps = session("animal.onnx").run(None, {"input_0": data.transpose(2, 0, 1)[None].astype("f")})[0][0]
    eyes = []
    for plane in maps[:2]:
        j, i = np.unravel_index(plane.argmax(), plane.shape)
        px = (i * 192 / plane.shape[1] - tx) / scale
        py = (j * 256 / plane.shape[0] - ty) / scale
        if plane.max() >= 0.35 and x <= px <= r and y <= py <= b:
            eyes.append(around(px, py, max(10, 10 / scale), w, h))
    return eyes


def bird_candidates(region, box, width, height):
    """Dark round details, for inspection only. These are not verified eyes."""
    if min(region.shape[:2]) < 48:
        return []
    gray = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY)
    unit = min(gray.shape)
    radius = max(3, int(unit * 0.035))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
    contrast = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    mask = (contrast > max(28, np.percentile(contrast, 96))).astype("uint8")
    outlines, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    choices = []
    for outline in outlines:
        area = cv2.contourArea(outline)
        perimeter = cv2.arcLength(outline, True)
        roundness = 4 * np.pi * area / max(1, perimeter**2)
        if roundness < 0.58 or not 6 <= area <= np.pi * radius**2:
            continue
        (x, y), size = cv2.minEnclosingCircle(outline)
        if gray[int(y), int(x)] > 105:
            continue
        bounds = around(x + box[0] * width, y + box[1] * height, max(14, 4 * size), width, height)
        choices.append((roundness * size, bounds))
    return [bounds for _, bounds in sorted(choices, reverse=True)[:2]]


def features(rgb):
    small = cv2.resize(rgb, (72, 72))
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    colours = []
    for row in np.split(hsv, 3):
        hist = cv2.calcHist([row], [0, 1, 2], None, [10, 3, 3], [0, 180, 0, 256, 0, 256])
        colours.extend(np.sqrt(hist.ravel() / row.shape[0] / row.shape[1]).round(4).tolist())
    edges = cv2.Canny(small, 45, 120)
    shape = cv2.resize(edges, (12, 12), interpolation=cv2.INTER_AREA).ravel()
    return dict(colour=colours, shape=shape.tolist())


def enrich(image, subject, full=None):
    """Add review evidence; ``full`` optionally loads the original for small-face eyes (see faces)."""
    rgb = np.asarray(image.convert("RGB"))
    h, w = rgb.shape[:2]
    flags = []
    review = {"flags": flags}
    subject["review"] = review
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    noise = float(np.median(np.abs(cv2.Laplacian(gray, cv2.CV_32F)))) / 3.016
    review["noise"] = round(noise, 2)
    if noise > 12:
        flags.append("noise")
    found = faces(rgb, full) if "人物" in subject["labels"] or subject["primary"] in ("待确认", "其他") else []
    review["faces"] = found
    judged = foreground_faces(found, subject)
    for label, key in [
        ("疑似闭眼", "closed"),
        ("疑似半闭眼", "half"),
        ("遮挡或角度待查", "blocked"),
        ("眼部待确认", "uncertain"),
    ]:
        if any(f["state"] == label for f in judged):
            flags.append(key)
    people = [d for d in subject["detections"] if d["label"] == "人物" and d["score"] >= 0.55]
    if people:
        principal = subject["detections"][0]
        if principal["label"] != "人物":
            principal = max(people, key=lambda d: (d["box"][2] - d["box"][0]) * (d["box"][3] - d["box"][1]))
        people = [d for d in people if is_peer(d["box"], principal["box"])]
    if len(people) > len(found):
        flags.append("missing")
    if any(f["score"] is not None and f["score"] < 26 for f in judged):
        flags.append("soft_face")
    if not subject["detections"] or subject["confidence"] < 0.45:
        return
    box = subject["detections"][0]["box"]
    region = pixels(rgb, box)
    if min(region.shape[:2]) < 3:
        return
    review.update(box=box, **features(region))
    left, t, r, b = box
    review["area"] = round((r - left) * (b - t), 4)
    review["subject_pixels"] = int(min(region.shape[:2]))
    report, cut_flags = completeness(rgb, subject)
    review["completeness"] = report
    flags.extend(cut_flags)
    exposure = subject_exposure(rgb, box)
    review["exposure"] = exposure
    if not report["main"]["closeup"]:
        if exposure["high"] >= 0.05:
            flags.append("subject_bright")
        elif exposure["subject"] < DARK_SUBJECT and (
            exposure["background"] is None or exposure["background"] - exposure["subject"] >= 60
        ):
            flags.append("subject_dark")  # silhouette; milder darkness is only advised on
    targets = []
    primary = subject["primary"]
    if primary == "人物" and found:
        targets = [e["box"] for face in found for e in face["eyes"]]
    if primary == "动物" and subject["detections"][0]["label"] != "鸟":
        targets = animal_eyes(rgb, box)
    if primary == "动物" and subject["detections"][0]["label"] == "鸟":
        review["bird_candidates"] = bird_candidates(region, box, w, h)
    if primary == "飞机":
        # Compare both ends of the fuselage. The nose is not inferred from flight direction.
        gray = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY)
        yy, xx = np.where(cv2.Canny(gray, 40, 100) > 0)
        if len(xx) >= 20:
            _, axes = cv2.PCACompute(np.float32(np.column_stack((xx, yy))), mean=None)
            review["angle"] = round(float(np.degrees(np.arctan2(axes[0, 1], axes[0, 0]))) % 180, 1)
            coords = np.column_stack((xx, yy))
            projection = coords @ axes[0]
            for tail in (-1, 1):
                x, y = coords[tail * projection >= np.percentile(tail * projection, 90)].mean(0)
                targets.append(around(left * w + x, t * h + y, max(12, max(region.shape[:2]) * 0.11), w, h))
    review["targets"] = targets
    values = [detail(pixels(rgb, target)) for target in targets]
    scores = [v for v in values if v is not None]
    review["detail"] = round(float(np.median(scores)), 1) if scores else detail(region)
    cells = list(background_cells(rgb, [d["box"] for d in subject["detections"][:12]]))
    backgrounds = [(value, cell) for cell in cells if (value := detail(cell)) is not None]
    review["background_detail"] = max((v for v, _ in backgrounds), default=None)
    if review["detail"] is None or review["subject_pixels"] < 48:
        return  # too few preview pixels on the subject for a sharpness verdict
    streak = directional(cv2.cvtColor(region, cv2.COLOR_RGB2GRAY))
    if streak is not None:
        review["directional"] = [round(streak[0], 3), streak[1]]
    if streak is not None and streak[0] < MOTION_RATIO:
        # The same streak across the background means the camera moved, not the subject.
        shaken = False
        for _, cell in sorted(backgrounds, key=lambda item: -item[0])[:2]:
            other = directional(cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY))
            if other is not None and other[0] < MOTION_RATIO + 0.1:
                gap = abs(streak[1] - other[1])
                shaken = shaken or min(gap, 180 - gap) <= 20
        flags.append("shake" if shaken else "motion_blur")
    elif review["detail"] < 26:
        # Against open sky or night everything is at infinity: clouds and smoke are no focus
        # reference, so only a cluttered (real, nearer or farther) background can show a miss.
        reference = not exposure["outline"] and review["background_detail"] is not None
        if reference and review["background_detail"] >= review["detail"] + 12:
            flags.append("missed_focus")
        flags.append("soft_target" if scores else "soft_subject")


def evidence(record):
    return (record.get("subject") or {}).get("review", {})


def technical(record, weights=(50, 30, 20)):
    """Technical guidance only. Missing channels do not count as zero."""
    a = record.get("analysis") or {}
    ev = evidence(record)
    if record.get("error") or not a:
        return None
    sharp = a.get("sharpness") if a.get("focus_measurable", True) else None
    local = ev.get("detail")
    if local is None and sharp is None:
        return None
    exposure = max(0, 100 - 200 * (a.get("highlight_ratio", 0) + a.get("shadow_ratio", 0)))
    if sharp is not None:
        sharp = min(100, sharp)
    active = [(v, w) for v, w in zip((local, sharp, exposure), weights) if v is not None and w]
    if not active:
        return None
    score = sum(v * w for v, w in active) / sum(w for _, w in active)
    # One defect counts once: softness findings share a deduction, and clipping is already in the
    # exposure part. What the program could not make out ("blocked", "missing") is no defect.
    penalty = {"closed": 20, "half": 8, "cut": 5, "limb_cut": 4, "member_cut": 2}
    soft = {"soft_face": 8, "missed_focus": 8, "motion_blur": 6, "shake": 6}
    flags = set(ev.get("flags", []))
    lost = sum(penalty.get(k, 0) for k in flags) + max((soft[k] for k in flags & soft.keys()), default=0)
    return round(np.clip(score - lost, 0, 100).item())


def pose_distance(a, b):
    poses = []
    for record in (a, b):
        points = (record.get("subject") or {}).get("keypoints")
        if not points:
            return None
        p = np.array(points, dtype=float)
        p[:, 0] *= record["analysis"]["width"] / record["analysis"]["height"]
        poses.append(p)
    valid = (poses[0][:, 2] > 0.5) & (poses[1][:, 2] > 0.5)
    valid[:5] = False
    if valid.sum() < 5:
        return None
    shapes = []
    for p in poses:
        body = p[valid, :2]
        body -= body.mean(axis=0)
        shapes.append(body / max(0.001, np.linalg.norm(body)))
    return float(np.linalg.norm(shapes[0] - shapes[1]))


def likeness(a, b, mode):
    left, right = evidence(a), evidence(b)
    if not left.get("shape") or not right.get("shape"):
        return None
    if mode == "plane":
        x, y = np.array(left["shape"]), np.array(right["shape"])
        shape = 1 - x @ y / max(1, np.linalg.norm(x) * np.linalg.norm(y))
        if "angle" in left and "angle" in right:
            delta = abs(left["angle"] - right["angle"])
            return float(0.7 * shape + 0.3 * min(delta, 180 - delta) / 90)
        return float(shape)
    colour = 1 - np.dot(left["colour"], right["colour"]) / 3
    if mode == "pose":
        dist = pose_distance(a, b)
        return None if dist is None else float(0.5 * colour + 0.5 * dist)
    return float(colour)


def track(source, target, box):
    """Scale-search normalized cross correlation. Reject ambiguous peaks."""
    patch = pixels(source, box)
    if min(patch.shape[:2]) < 9 or patch.std(axis=(0, 1)).max() < 5:
        return None
    gray = cv2.cvtColor(target, cv2.COLOR_RGB2GRAY)
    template = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    if template.std() < 5:
        return None
    h, w = gray.shape
    best = None
    for ratio in (0.65, 0.82, 1.0, 1.22, 1.52):
        scale = w / source.shape[1] * ratio
        tw, th = round(template.shape[1] * scale), round(template.shape[0] * scale)
        if min(tw, th) < 8 or tw > w or th > h:
            continue
        match = cv2.matchTemplate(gray, cv2.resize(template, (tw, th)), cv2.TM_CCOEFF_NORMED)
        _, quality, _, (x, y) = cv2.minMaxLoc(match)
        if quality < 0.68 or (best and quality <= best[0]):
            continue
        match[max(0, y - th // 2) : y + th // 2 + 1, max(0, x - tw // 2) : x + tw // 2 + 1] = -1
        best = quality, quality - float(match.max()), [x / w, y / h, (x + tw) / w, (y + th) / h]
    return best[2] if best and best[1] > 0.045 else None
