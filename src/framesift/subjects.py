"""Offline category detection and conservative, single-frame posture estimates.

Boxes and optional COCO keypoints use the supplied image's normalized coordinates.
``labels`` contains all retained semantic categories; detections carry finer COCO
labels. Scores below 0.15 are treated as background, 0.15--0.45 as uncertain.
This module neither identifies people nor infers motion from a photograph.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from . import accel
from .fusion import PRINCIPAL, choose_main

SUBJECTS = ("人物", "飞机", "汽车", "动物", "其他", "待确认")
ACTIONS = ("站立", "坐姿或蹲姿", "抬手", "横卧或倾斜", "动作待确认")
VERSION = "yolo11s-review-9"

_SIZE = 640
_CANDIDATE_SCORE = 0.15
_SUBJECT_SCORE = 0.45
_POSE_SCORE = 0.5
_KEYPOINT_SCORE = 0.6
_MAX_CANDIDATES = 300
_MAX_DETECTIONS = 100
_LOCAL_SHARES = (0.30, 0.55)  # two AF-centred retry crops, sides as shares of the long side
_WIDE_SHARE = 0.85  # one more crop, only when the two above cut the subject off
_LOCAL_CATEGORIES = PRINCIPAL
_POSE_HINT = 0.25  # enough for a pose to vouch that a box is a person of its own
_NESTED = 0.8  # share of the smaller box inside the larger one
_COCO_LABELS = (
    "人物",
    "自行车",
    "汽车",
    "摩托车",
    "飞机",
    "公交车",
    "火车",
    "卡车",
    "船",
    "交通灯",
    "消防栓",
    "停车标志",
    "停车计时器",
    "长椅",
    "鸟",
    "猫",
    "狗",
    "马",
    "羊",
    "牛",
    "大象",
    "熊",
    "斑马",
    "长颈鹿",
    "背包",
    "雨伞",
    "手提包",
    "领带",
    "行李箱",
    "飞盘",
    "滑雪板",
    "滑雪单板",
    "球",
    "风筝",
    "棒球棒",
    "棒球手套",
    "滑板",
    "冲浪板",
    "网球拍",
    "瓶子",
    "酒杯",
    "杯子",
    "叉子",
    "刀",
    "勺子",
    "碗",
    "香蕉",
    "苹果",
    "三明治",
    "橙子",
    "西兰花",
    "胡萝卜",
    "热狗",
    "披萨",
    "甜甜圈",
    "蛋糕",
    "椅子",
    "沙发",
    "盆栽",
    "床",
    "餐桌",
    "马桶",
    "电视",
    "笔记本电脑",
    "鼠标",
    "遥控器",
    "键盘",
    "手机",
    "微波炉",
    "烤箱",
    "烤面包机",
    "水槽",
    "冰箱",
    "书",
    "时钟",
    "花瓶",
    "剪刀",
    "泰迪熊",
    "吹风机",
    "牙刷",
)


def _subject(class_id: int) -> str:
    if class_id == 0:
        return "人物"
    if class_id == 4:
        return "飞机"
    if class_id in (2, 5, 7):
        return "汽车"
    if 14 <= class_id <= 23:
        return "动物"
    return "其他"


def category(label: str) -> str:
    """Subject category (one of ``SUBJECTS``) for a stored detection label."""
    if label in SUBJECTS:
        return label
    try:
        return _subject(_COCO_LABELS.index(label))
    except ValueError:
        return "其他"


@dataclass(frozen=True)
class _Geometry:
    width: int
    height: int
    left: int
    top: int

    def boxes(self, xywh: np.ndarray) -> np.ndarray:
        half = xywh[:, 2:] / 2
        boxes = np.concatenate((xywh[:, :2] - half, xywh[:, :2] + half), axis=1)
        return np.clip(
            (boxes - (self.left, self.top, self.left, self.top))
            / (self.width, self.height, self.width, self.height),
            0,
            1,
        )

    def keypoints(self, raw: np.ndarray) -> np.ndarray:
        points = np.asarray(raw, dtype=np.float64).reshape(17, 3).copy()
        points[:, :2] = (points[:, :2] - (self.left, self.top)) / (self.width, self.height)
        valid = np.isfinite(points).all(axis=1) & (points >= 0).all(axis=1) & (points <= 1).all(axis=1)
        # Padding and missing/nonfinite joints are unavailable, never edge evidence.
        points[~valid] = 0
        return points


def _letterbox(image: Image.Image) -> tuple[np.ndarray, _Geometry]:
    if not isinstance(image, Image.Image):
        raise TypeError("classify requires a PIL Image")
    if image.width <= 0 or image.height <= 0:
        raise ValueError("classify requires a nonempty image")
    scale = _SIZE / max(image.size)
    width = max(1, min(_SIZE, round(image.width * scale)))
    height = max(1, min(_SIZE, round(image.height * scale)))
    geometry = _Geometry(width, height, (_SIZE - width) // 2, (_SIZE - height) // 2)
    # Resize before RGB/NumPy conversion, so large inputs never create a full-size
    # RGB copy or float tensor. Never thumbnail or otherwise modify the caller's image.
    small = image.resize((width, height), Image.Resampling.BILINEAR).convert("RGB")
    pixels = np.full((_SIZE, _SIZE, 3), 114, dtype=np.uint8)
    pixels[geometry.top : geometry.top + height, geometry.left : geometry.left + width] = np.asarray(small)
    tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None], dtype=np.float32)
    tensor /= 255.0
    return tensor, geometry


@dataclass
class _Detection:
    class_id: int
    score: float
    box: np.ndarray
    raw_keypoints: np.ndarray | None = None
    # Recovered detections keep the local tensor, geometry and crop long enough for pose.
    local: tuple[np.ndarray, _Geometry, np.ndarray, tuple[int, int, int, int]] | None = field(
        default=None, repr=False, compare=False
    )
    recovered: bool = False  # an uncertain full-frame box that a local crop confirmed

    @property
    def principal(self) -> bool:
        return self.score >= _SUBJECT_SCORE and _subject(self.class_id) in PRINCIPAL

    @property
    def weight(self) -> float:
        area = float(np.prod(self.box[2:] - self.box[:2]))
        return self.score * (0.35 + 0.65 * area**0.5)

    def as_dict(self) -> dict:
        return {"label": _COCO_LABELS[self.class_id], "score": self.score, "box": self.box.tolist()}


def _iou(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    intersection = np.prod(
        np.maximum(0, np.minimum(box[2:], boxes[:, 2:]) - np.maximum(box[:2], boxes[:, :2])), axis=1
    )
    area = np.prod(box[2:] - box[:2])
    areas = np.prod(boxes[:, 2:] - boxes[:, :2], axis=1)
    return intersection / np.maximum(area + areas - intersection, 1e-12)


def _inside(small: np.ndarray, large: np.ndarray) -> float:
    """Share of ``small`` that lies inside ``large``."""
    width, height = np.maximum(0, np.minimum(small[2:], large[2:]) - np.maximum(small[:2], large[:2]))
    return float(width * height / max(1e-12, np.prod(small[2:] - small[:2])))


def _nested_people(detections: list[_Detection]) -> list[tuple[_Detection, _Detection]]:
    """(smaller, larger) person boxes, one inside the other: two people, or one seen twice."""
    people = sorted(
        (item for item in detections if item.class_id == 0), key=lambda item: float(np.prod(item.box[2:] - item.box[:2]))
    )
    return [
        (small, large)
        for index, small in enumerate(people)
        for large in people[index + 1 :]
        if _inside(small.box, large.box) >= _NESTED
    ]


def _merge_classes(detections: list[_Detection]) -> list[_Detection]:
    """One box per object: the detector's own suppression works within a single class, so one
    vehicle can be a car and a truck, or a costume a person and a chair. Weak guesses about
    objects on a confident subject (parts of a costume read as a bottle or vase) go too."""
    kept: list[_Detection] = []
    for item in sorted(detections, key=lambda item: (item.principal, item.score), reverse=True):
        kind = _subject(item.class_id)
        same_object = any(
            float(_iou(item.box, other.box[None])[0]) >= (0.55 if _subject(other.class_id) == kind else 0.75)
            for other in kept
            if other.class_id != item.class_id
        )
        costume = kind == "其他" and item.score < _SUBJECT_SCORE and any(
            other.principal and _inside(item.box, other.box) >= _NESTED for other in kept
        )
        if not same_object and not costume:
            kept.append(item)
    return kept


def _drop_fragments(detections: list[_Detection], poses: list[_Detection]) -> list[_Detection]:
    """Settle nested person boxes with body poses, so half a person is not a second subject.

    Two boxes with a pose each are two people. When both fit the same pose, the closer one
    stays; when only one has a pose, the other is a fragment of it or a box around several people.
    """

    def owner(item: _Detection) -> tuple[int | None, float]:
        if not poses:
            return None, 0.0
        overlaps = _iou(item.box, np.array([pose.box for pose in poses]))
        best = int(np.argmax(overlaps))
        return (best, float(overlaps[best])) if overlaps[best] >= 0.45 else (None, 0.0)

    dropped: set[int] = set()
    for small, large in _nested_people(detections):
        if id(small) in dropped or id(large) in dropped:
            continue
        (first, fit), (second, other_fit) = owner(small), owner(large)
        loser = None
        if first is not None and first == second:
            loser, winner = (small, large) if other_fit >= fit else (large, small)
            winner.score = max(small.score, large.score)  # the same person, seen twice
        elif first is None and large.score >= _SUBJECT_SCORE:
            loser = small if second is not None or small.score < _SUBJECT_SCORE else None
        elif second is None and small.score >= _SUBJECT_SCORE:
            loser = large
        # The full-frame pose pass is no evidence against a subject only a local crop could find.
        if loser is not None and loser.local is None:
            dropped.add(id(loser))
    return [item for item in detections if id(item) not in dropped]


def _valid_point(point) -> tuple[float, float] | None:
    try:
        x, y = (float(value) for value in point)
    except (TypeError, ValueError):
        return None
    return (x, y) if all(math.isfinite(value) and 0 <= value <= 1 for value in (x, y)) else None


def _needs_local_retry(detections: list[_Detection], point) -> bool:
    """Only an AF point clear of every confident box, or no confident subject, retries."""
    if _valid_point(point) is None:
        return False
    confident = [detection for detection in detections if detection.score >= _SUBJECT_SCORE]
    if not confident:
        return True
    from .afpoint import relation

    # The same near/inside margins as the overlay: moving subjects often lead the drawn
    # point, so ``near`` is useful evidence already and does not justify extra inference.
    found = relation({"point": list(point)}, {"detections": [item.as_dict() for item in confident]})
    return found is not None and found[0] == "off"


def _cut_by_crop(box: np.ndarray, crop: tuple[int, int, int, int], size: tuple[int, int]) -> bool:
    """Whether a crop-normalised box ends at a crop border that is not a photo border."""
    limits = (crop[0] > 0, crop[1] > 0, crop[2] < size[0], crop[3] < size[1])
    gaps = (box[0], box[1], 1 - box[2], 1 - box[3])
    return any(inner and gap <= 0.015 for inner, gap in zip(limits, gaps, strict=True))


def _local_crops(size: tuple[int, int], point, shares=_LOCAL_SHARES) -> list[tuple[int, int, int, int]]:
    """Complete square crops centred as closely as possible on the AF point, smaller first."""
    width, height = size
    centre = _valid_point(point)
    if centre is None or width < 1 or height < 1:
        return []
    x, y = centre
    found = []
    for share in shares:
        side = max(1, min(round(max(width, height) * share), width, height))
        left = max(0, min(width - side, round(x * width - side / 2)))
        top = max(0, min(height - side, round(y * height - side / 2)))
        crop = (left, top, left + side, top + side)
        if crop != (0, 0, width, height) and crop not in found:
            found.append(crop)
    return found


def _map_box(box: np.ndarray, crop: tuple[int, int, int, int], size: tuple[int, int]) -> np.ndarray:
    """Map a crop-normalised box back to full-image normalised coordinates."""
    left, top, right, bottom = crop
    width, height = size
    crop_width, crop_height = right - left, bottom - top
    return np.clip(
        np.array([
            (left + box[0] * crop_width) / width,
            (top + box[1] * crop_height) / height,
            (left + box[2] * crop_width) / width,
            (top + box[3] * crop_height) / height,
        ]),
        0,
        1,
    )


def _map_keypoints(points: np.ndarray, crop: tuple[int, int, int, int], size: tuple[int, int]) -> np.ndarray:
    """Map crop-local keypoints back to full-image normalised coordinates, keeping scores."""
    left, top, right, bottom = crop
    width, height = size
    mapped = np.zeros_like(points)
    valid = points[:, 2] > 0
    mapped[:, 2] = points[:, 2]
    mapped[valid, 0] = (left + points[valid, 0] * (right - left)) / width
    mapped[valid, 1] = (top + points[valid, 1] * (bottom - top)) / height
    return mapped


def _merge_recovered(detections: list[_Detection], candidate: _Detection) -> bool:
    """Add a local detection unless an equal-or-stronger box of its category already exists.

    Category (car/truck/bus, animal species, ...) is used rather than the fine COCO class:
    the full and local passes can name the same vehicle differently.  Different categories
    may legitimately overlap (a rider inside a vehicle) and remain separate subjects.
    """
    wanted = _subject(candidate.class_id)
    same = [index for index, item in enumerate(detections) if _subject(item.class_id) == wanted]
    if same:
        overlap = _iou(candidate.box, np.array([detections[index].box for index in same]))
        duplicates = [index for index, value in zip(same, overlap, strict=True) if value >= 0.45]
        if duplicates:
            if any(detections[index].score >= candidate.score for index in duplicates):
                return False
            for index in reversed(duplicates):
                del detections[index]
    detections.append(candidate)
    return True


def _decode(
    output: np.ndarray, geometry: _Geometry, *, pose: bool = False, floor: float | None = None
) -> list[_Detection]:
    rows = output[0].T
    if floor is None:
        floor = _POSE_SCORE if pose else _CANDIDATE_SCORE
    probabilities = rows[:, 4:5] if pose else rows[:, 4:]
    classes = np.argmax(probabilities, axis=1)
    scores = np.max(probabilities, axis=1)
    valid = (
        np.isfinite(rows[:, :4]).all(axis=1)
        & np.isfinite(probabilities).all(axis=1)
        & (probabilities >= 0).all(axis=1)
        & (probabilities <= 1).all(axis=1)
        & (rows[:, 2:4] > 0).all(axis=1)
        & (scores >= floor)
    )
    indices = np.flatnonzero(valid)
    # Clip/filter before capping so predictions entirely in padding cannot starve
    # real candidates. NMS is bounded even on dense or adversarial model outputs.
    boxes = geometry.boxes(rows[indices, :4].astype(np.float64))
    visible = (boxes[:, 2:] > boxes[:, :2]).all(axis=1)
    indices, boxes = indices[visible], boxes[visible]
    order = np.argsort(-scores[indices], kind="stable")[:_MAX_CANDIDATES]
    indices, boxes = indices[order], boxes[order]
    kept: list[_Detection] = []
    while len(indices) and len(kept) < _MAX_DETECTIONS:
        index, box = indices[0], boxes[0]
        kept.append(
            _Detection(int(classes[index]), float(scores[index]), box, rows[index, 5:] if pose else None)
        )
        overlap = _iou(box, boxes[1:])
        retain = (classes[indices[1:]] != classes[index]) | (overlap <= 0.45)
        indices, boxes = indices[1:][retain], boxes[1:][retain]
    return kept


def _angle(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    first, second = a - b, c - b
    length = float(np.linalg.norm(first) * np.linalg.norm(second))
    if length < 1e-6:
        return float("nan")
    return float(np.degrees(np.arccos(np.clip(np.dot(first, second) / length, -1, 1))))


def _posture(keypoints: np.ndarray, geometry: _Geometry) -> str:
    unknown = ACTIONS[-1]
    # Full, confident body evidence is deliberately required. Cropped portraits,
    # occlusion, and uncertain joints must not turn into confident action labels.
    if not (keypoints[5:, 2] >= _KEYPOINT_SCORE).all():
        return unknown
    points = keypoints[:, :2] * (geometry.width, geometry.height)
    shoulders = (points[5] + points[6]) / 2
    hips = (points[11] + points[12]) / 2
    torso = hips - shoulders
    length = float(np.linalg.norm(torso))
    if length < 8:
        return unknown
    # Reject collapsed limbs before using their positions as posture evidence.
    for a, b in ((5, 7), (7, 9), (6, 8), (8, 10), (11, 13), (13, 15), (12, 14), (14, 16)):
        if not 0.1 * length <= np.linalg.norm(points[a] - points[b]) <= 3 * length:
            return unknown
    if abs(torso[0]) >= abs(torso[1]):
        return "横卧或倾斜"
    if torso[1] <= 0:
        return unknown
    for shoulder, elbow, wrist in ((5, 7, 9), (6, 8, 10)):
        if points[wrist, 1] < points[shoulder, 1] - 0.2 * length and (
            points[elbow, 1] <= points[shoulder, 1] + 0.25 * length
        ):
            return "抬手"
    knees, hip_angles = [], []
    for shoulder, hip, knee, ankle in ((5, 11, 13, 15), (6, 12, 14, 16)):
        knees.append(_angle(points[hip], points[knee], points[ankle]))
        hip_angles.append(_angle(points[shoulder], points[hip], points[knee]))
    if all(angle <= 135 for angle in knees + hip_angles):
        return "坐姿或蹲姿"
    if abs(torso[0]) <= 0.35 * torso[1] and all(angle >= 160 for angle in knees + hip_angles):
        if all(
            points[hip, 1] < points[knee, 1] < points[ankle, 1]
            for hip, knee, ankle in ((11, 13, 15), (12, 14, 16))
        ):
            return "站立"
    return unknown


class SubjectRecognizer:
    """One recognizer per scan; sessions are reused and may be called from several threads.

    Both local model files are required. The detector is loaded once at construction;
    the pose session is loaded only on the first image that needs it (a dominant person, or
    person boxes inside each other). ``accel`` may add a hardware session. Each CPU
    session uses two intra-op threads and one sequential inter-op thread.
    """

    def __init__(self, model_directory: Path | None = None):
        self.model_directory = (
            Path(model_directory)
            if model_directory is not None
            else Path(__file__).resolve().parent / "resources" / "models"
        )
        for name in ("detect.onnx", "pose.onnx"):
            path = self.model_directory / name
            if not path.is_file():
                raise RuntimeError(
                    f"Subject recognition model missing: {path}. Bundle detect.onnx and pose.onnx locally."
                )
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("Subject recognition requires the onnxruntime CPU package.") from exc
        self._ort = ort
        self._lock = threading.Lock()
        self._detector, self._detect_input = self._load_session("detect.onnx", 84)
        self._pose = None
        self._pose_input = ""

    def _load_session(self, filename: str, channels: int):
        path = self.model_directory / filename
        try:
            options = self._ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            options.execution_mode = self._ort.ExecutionMode.ORT_SEQUENTIAL
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            options.add_session_config_entry("session.inter_op.allow_spinning", "0")
            options.enable_cpu_mem_arena = False  # see embedding.py
            session = self._ort.InferenceSession(
                str(path), sess_options=options, providers=["CPUExecutionProvider"]
            )
            inputs, outputs = session.get_inputs(), session.get_outputs()
            if len(inputs) != 1 or len(outputs) != 1:
                raise ValueError("expected one input and one output")
            self._check_metadata(inputs[0], (1, 3, _SIZE, _SIZE))
            self._check_metadata(outputs[0], (1, channels, 8400))
            session = accel.wrap(self._ort, str(path), options, session, (1, 3, _SIZE, _SIZE))
            return session, inputs[0].name
        except Exception as exc:
            raise RuntimeError(f"Cannot load subject recognition model {path}: {exc}") from exc

    @staticmethod
    def _check_metadata(node, expected: tuple[int, ...]) -> None:
        if (
            node.type != "tensor(float)"
            or len(node.shape) != len(expected)
            or any(
                isinstance(actual, int) and actual != wanted for actual, wanted in zip(node.shape, expected)
            )
        ):
            raise ValueError(f"expected tensor(float) {expected}, got {node.type} {node.shape}")

    @staticmethod
    def _run(session, name: str, tensor: np.ndarray, channels: int) -> np.ndarray:
        try:
            outputs = session.run(None, {name: tensor})
        except Exception as exc:
            raise RuntimeError(f"Subject recognition inference failed: {exc}") from exc
        expected = (1, channels, 8400)
        if (
            len(outputs) != 1
            or not isinstance(outputs[0], np.ndarray)
            or (outputs[0].shape != expected or outputs[0].dtype != np.float32)
        ):
            raise RuntimeError(
                f"Subject recognition expected float32 output {expected}; model output is incompatible."
            )
        return outputs[0]

    def _pose_session(self):
        with self._lock:
            if self._pose is None:
                self._pose, self._pose_input = self._load_session("pose.onnx", 56)
            return self._pose, self._pose_input

    def _poses(self, tensor: np.ndarray, geometry: _Geometry) -> list[_Detection]:
        session, name = self._pose_session()
        return _decode(self._run(session, name, tensor, 56), geometry, pose=True, floor=_POSE_HINT)

    @staticmethod
    def _whole_subject(detections: list[_Detection], part: _Detection, centre) -> _Detection | None:
        """The best uncertain full-frame box of the same category around a cut-off local box."""
        x, y = centre
        found = [
            item for item in detections
            if item.local is None and _subject(item.class_id) == _subject(part.class_id)
            and item.box[0] <= x <= item.box[2] and item.box[1] <= y <= item.box[3]
            and _inside(part.box, item.box) >= _NESTED
        ]
        return max(found, key=lambda item: item.score, default=None)

    def _local_retry(self, image: Image.Image, detections: list[_Detection], point) -> tuple[int, int, bool]:
        """Run two detector passes on AF-centred crops and merge accepted boxes.

        Returns (recovered boxes remaining, detector passes, failed).  Only person/aircraft/car/animal
        detections at the normal confident threshold whose full-image box contains the AF
        point are eligible; generic COCO objects (e.g. a hot dog in coloured smoke) cannot
        become a recovered subject.

        A box that ends at the crop's own border is only the part of the subject the crop
        shows. A complete box is preferred: from either crop, from a weak full-frame box
        around the part, or from one wider pass. The cut box is the last resort.
        """
        if not _needs_local_retry(detections, point):
            return 0, 0, False
        centre = _valid_point(point)
        size = image.size
        passes = 0
        failed = False
        complete = False
        partial: _Detection | None = None
        crops = _local_crops(size, centre)
        wide = [crop for crop in _local_crops(size, centre, (_WIDE_SHARE,)) if crop not in crops]
        while crops:
            crop = crops.pop(0)
            try:
                local_image = image.crop(crop)
                tensor, geometry = _letterbox(local_image)
                passes += 1
                local_detections = _decode(self._run(self._detector, self._detect_input, tensor, 84), geometry)
            except Exception:
                failed = True
                break
            for detection in local_detections:
                if detection.score < _SUBJECT_SCORE or _subject(detection.class_id) not in _LOCAL_CATEGORIES:
                    continue
                local_box = detection.box.copy()
                box = _map_box(local_box, crop, size)
                if not (box[0] <= centre[0] <= box[2] and box[1] <= centre[1] <= box[3]):
                    continue
                detection.box = box
                # Keep the genuine local box/tensor for pose matching if this person wins.
                detection.local = (tensor, geometry, local_box, crop)
                if _cut_by_crop(local_box, crop, size):
                    partial = detection  # later crops are larger and show more of it
                    continue
                complete = True
                _merge_recovered(detections, detection)
            if crops or complete or partial is None:
                continue
            whole = self._whole_subject(detections, partial, centre)
            if whole is not None:
                # Two passes agree: the full frame gives the extent, the crop the confidence.
                whole.score, whole.recovered = partial.score, True
                complete = True
            elif wide:
                crops, wide = wide, []
        if partial is not None and not complete:
            _merge_recovered(detections, partial)
        detections.sort(key=lambda detection: detection.weight, reverse=True)
        recovered = sum(detection.local is not None or detection.recovered for detection in detections)
        return recovered, passes, failed

    def classify(self, image: Image.Image, full=None, af_point=None) -> dict:
        """Classify ``image``; ``full`` optionally loads the original for small-face eyes.

        ``af_point`` is the camera's normalised focus location.  When it falls on a
        confident detection, that detection becomes the primary subject before pose and
        local review evidence are computed, so all of them describe the same subject.  If
        it is clear of every confident box (or none exists), two or three AF-centred crops
        are re-detected before that choice; recovered people also get local pose output.
        """
        tensor, geometry = _letterbox(image)
        detections = _decode(self._run(self._detector, self._detect_input, tensor, 84), geometry)
        detections.sort(key=lambda detection: detection.weight, reverse=True)
        recovered, local_passes, local_failed = self._local_retry(image, detections, af_point)
        detections = _merge_classes(detections)
        poses = None
        if any(large.score >= _SUBJECT_SCORE for _, large in _nested_people(detections)):
            poses = self._poses(tensor, geometry)
            detections = _drop_fragments(detections, poses)
        detections.sort(key=lambda detection: detection.weight, reverse=True)
        # Select the main subject on serialisable detections, then apply the same move to
        # the internal records that still carry raw pose keypoints.
        ranked = {"detections": [detection.as_dict() for detection in detections]}
        source = choose_main(ranked, af_point)
        if source == "af":
            chosen = ranked["detections"][0]
            index = next(index for index, detection in enumerate(detections) if detection.as_dict() == chosen)
            detections.insert(0, detections.pop(index))
        confident = [detection for detection in detections if detection.score >= _SUBJECT_SCORE]
        dominant = confident[0] if confident else None
        primary = _subject(dominant.class_id) if dominant else ("待确认" if detections else "其他")
        note = "仅估计画面类别与姿态，不识别人物身份。"
        if not detections:
            note += "未检测到目标；不代表画面中没有目标。"
        elif not dominant:
            note += "目标置信度较低，待人工确认。"
        if recovered:
            note += f"对焦点附近局部补检补充或更新了 {recovered} 个置信主体框。"
        elif local_failed:
            note += "对焦点附近的局部补检未完成。"
        result = {
            "primary": primary,
            "action": "动作待确认" if primary == "人物" else "",
            "labels": list(dict.fromkeys(_subject(detection.class_id) for detection in detections)),
            "detections": [detection.as_dict() for detection in detections],
            "confidence": dominant.score if dominant else max((d.score for d in detections), default=0.0),
            "main_source": source,
            # Structured counters let the offline evaluator separate local recovery from
            # full-frame AF reordering without parsing the human-readable note.
            "local_retry": {"attempted": local_passes > 0, "passes": local_passes,
                            "recovered": recovered, "failed": local_failed},
            "version": VERSION,
            "note": note,
        }
        if primary == "人物":
            if dominant.local is not None:
                pose_tensor, pose_geometry, pose_box, crop = dominant.local
            else:
                pose_tensor, pose_geometry, pose_box, crop = tensor, geometry, dominant.box, None
            if poses is None or crop is not None:
                poses = self._poses(pose_tensor, pose_geometry)
            matches = [
                (float(_iou(pose_box, pose.box[None])[0]), pose) for pose in poses if pose.score >= _POSE_SCORE
            ]
            matches = [(overlap, pose) for overlap, pose in matches if overlap >= 0.35]
            if matches:
                _, pose = max(matches, key=lambda match: match[0] * match[1].score)
                points = pose_geometry.keypoints(pose.raw_keypoints)
                posture_geometry = pose_geometry
                if crop is not None:
                    points = _map_keypoints(points, crop, image.size)
                    posture_geometry = _Geometry(image.width, image.height, 0, 0)
                result["keypoints"] = points.tolist()
                result["action"] = _posture(points, posture_geometry)
            if result["action"] == "动作待确认":
                result["note"] += "关键点不足或姿态不明确，动作待确认。"
        if (self.model_directory / "yunet.onnx").exists():
            from .review import enrich
            try:
                enrich(image, result, full)
            except Exception as exc:
                result["review"] = {"flags": ["incomplete"]}
                result["note"] += f"局部分析失败：{exc}"
                result.pop("version", None)
        return result
