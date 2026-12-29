"""Synthetic YOLO tensors: no downloads, model files, or ONNX runtime required."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from framesift import subjects
from framesift.subjects import ACTIONS, SUBJECTS, VERSION, SubjectRecognizer


def detection_output(*detections):
    output = np.zeros((1, 84, 8400), dtype=np.float32)
    for index, (class_id, score, box) in enumerate(detections):
        x1, y1, x2, y2 = box
        output[0, :4, index] = ((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1)
        output[0, 4 + class_id, index] = score
    return output


def body_points(action="站立"):
    points = np.zeros((17, 3), dtype=np.float32)
    points[:, 2] = 0.95
    points[:5, :2] = (300, 120)
    points[5:, :2] = (
        (260, 180),
        (340, 180),
        (250, 260),
        (350, 260),
        (240, 320),
        (360, 320),
        (270, 330),
        (330, 330),
        (270, 450),
        (330, 450),
        (270, 570),
        (330, 570),
    )
    if action == "抬手":
        points[7, :2], points[9, :2] = (240, 110), (230, 40)
    elif action == "坐姿或蹲姿":
        points[13:, :2] = ((400, 350), (460, 350), (400, 500), (460, 500))
    elif action == "横卧或倾斜":
        points[:, :2] = np.column_stack((640 - points[:, 1], points[:, 0]))
    elif action == "动作待确认":
        points[13:, :2] = ((370, 420), (230, 420), (270, 570), (330, 570))
    return points


def pose_output(*poses):
    output = np.zeros((1, 56, 8400), dtype=np.float32)
    for index, (score, box, points) in enumerate(poses):
        x1, y1, x2, y2 = box
        output[0, :5, index] = ((x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, score)
        output[0, 5:, index] = points.reshape(-1)
    return output


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    directory = tmp_path / "models"
    directory.mkdir()
    for name in ("detect.onnx", "pose.onnx"):
        (directory / name).write_bytes(b"synthetic model placeholder")
    state = SimpleNamespace(
        directory=directory,
        outputs={"detect.onnx": [detection_output()], "pose.onnx": [pose_output()]},
        sequences={},
        sessions=[],
        input_shape=[1, 3, 640, 640],
        output_shapes={"detect.onnx": [1, 84, 8400], "pose.onnx": [1, 56, 8400]},
        input_type="tensor(float)",
        output_type="tensor(float)",
        load_error=None,
        run_error=None,
    )

    class Options:
        def __init__(self):
            self.config = {}

        def add_session_config_entry(self, name, value):
            self.config[name] = value

    class Session:
        def __init__(self, path, *, sess_options, providers):
            if state.load_error:
                raise state.load_error
            self.path = Path(path)
            self.options = sess_options
            self.providers = providers
            self.calls = []
            state.sessions.append(self)

        def get_inputs(self):
            return [SimpleNamespace(name="images", shape=state.input_shape, type=state.input_type)]

        def get_outputs(self):
            return [
                SimpleNamespace(
                    name="output0", shape=state.output_shapes[self.path.name], type=state.output_type
                )
            ]

        def run(self, names, feeds):
            assert names is None
            assert set(feeds) == {"images"}
            self.calls.append(feeds["images"].copy())
            if state.run_error:
                raise state.run_error
            queued = state.sequences.get(self.path.name)
            # Multi-call tests supply a queue for full-frame and local retry passes.
            return [queued.pop(0)] if queued else state.outputs[self.path.name]

    state.module = SimpleNamespace(
        SessionOptions=Options,
        InferenceSession=Session,
        ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", state.module)
    return state


def recognize(runtime, output, image=None, pose=None, af_point=None):
    runtime.sequences.pop("detect.onnx", None)
    if isinstance(output, list):
        runtime.sequences["detect.onnx"] = list(output)
    else:
        runtime.outputs["detect.onnx"] = [output]
    if pose is not None:
        runtime.outputs["pose.onnx"] = [pose]
    return SubjectRecognizer(runtime.directory).classify(
        image if image is not None else Image.new("RGB", (640, 640)), af_point=af_point
    )


def test_public_contract_and_no_detection(runtime):
    assert SUBJECTS == ("人物", "飞机", "汽车", "动物", "其他", "待确认")
    assert ACTIONS == ("站立", "坐姿或蹲姿", "抬手", "横卧或倾斜", "动作待确认")
    assert VERSION == "yolo11s-review-9"
    result = recognize(runtime, detection_output())
    assert set(result) == {
        "primary", "action", "labels", "detections", "confidence", "version", "note", "main_source",
        "local_retry",
    }
    assert result["primary"] == "其他"
    assert result["action"] == ""
    assert result["confidence"] == 0.0
    assert result["labels"] == result["detections"] == []
    assert result["version"] == VERSION
    assert result["main_source"] == "size"
    assert result["local_retry"] == {"attempted": False, "passes": 0, "recovered": 0, "failed": False}
    assert "未检测到" in result["note"]
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize(
    "score,primary", [(0.01, "其他"), (0.14, "其他"), (0.2, "待确认"), (0.44, "待确认"), (0.8, "飞机")]
)
def test_background_and_weak_evidence_are_distinct(runtime, score, primary):
    result = recognize(runtime, detection_output((4, score, (100, 100, 540, 540))))
    assert result["primary"] == primary
    assert result["action"] == ""
    if primary == "待确认":
        assert result["confidence"] == pytest.approx(score)
        assert result["labels"] == ["飞机"]
        assert "置信度较低" in result["note"]


@pytest.mark.parametrize(
    "class_id,primary,label",
    [
        (0, "人物", "人物"),
        (4, "飞机", "飞机"),
        (2, "汽车", "汽车"),
        (5, "汽车", "公交车"),
        (7, "汽车", "卡车"),
    ]
    + [
        (i, "动物", label)
        for i, label in enumerate(("鸟", "猫", "狗", "马", "羊", "牛", "大象", "熊", "斑马", "长颈鹿"), 14)
    ]
    + [
        (1, "其他", "自行车"),
        (6, "其他", "火车"),
        (13, "其他", "长椅"),
        (24, "其他", "背包"),
        (79, "其他", "牙刷"),
    ],
)
def test_coco_mapping(runtime, class_id, primary, label):
    result = recognize(runtime, detection_output((class_id, 0.8, (100, 100, 540, 540))))
    assert result["primary"] == primary
    assert result["labels"] == [primary]
    assert result["detections"][0]["label"] == label
    assert result["confidence"] == pytest.approx(0.8)
    assert result["action"] == ("动作待确认" if primary == "人物" else "")
    assert len(runtime.sessions) == (2 if primary == "人物" else 1)


def test_dominance_uses_area_and_confidence_and_keeps_multiple_labels(runtime):
    result = recognize(
        runtime,
        detection_output(
            (0, 0.95, (10, 10, 70, 70)),
            (4, 0.85, (100, 100, 600, 600)),
            (16, 0.8, (10, 400, 100, 600)),
            (2, 0.6, (300, 300, 500, 500)),
        ),
    )
    assert result["primary"] == "飞机"
    assert result["confidence"] == pytest.approx(0.85)
    assert set(result["labels"]) == {"人物", "飞机", "动物", "汽车"}
    assert len(result["detections"]) == 4
    assert len(runtime.sessions) == 1  # Secondary people do not trigger pose inference.


def test_weak_large_subject_cannot_overrule_confident_detection(runtime):
    result = recognize(runtime, detection_output((4, 0.3, (0, 0, 640, 640)), (16, 0.9, (10, 10, 90, 90))))
    assert result["primary"] == "动物"


def test_one_vehicle_named_twice_is_one_subject_and_separate_instances_stay(runtime):
    result = recognize(
        runtime,
        detection_output(
            (2, 0.9, (100, 100, 400, 400)),
            (2, 0.8, (105, 105, 405, 405)),
            (7, 0.85, (100, 100, 400, 400)),
            (2, 0.7, (450, 450, 620, 620)),
        ),
    )
    # The car box also came back as a truck; the detector suppresses only within one class.
    assert sorted(d["score"] for d in result["detections"]) == pytest.approx([0.7, 0.9])
    assert result["labels"] == ["汽车"]


def test_detector_has_no_objectness_channel(runtime):
    output = detection_output((4, 0.8, (100, 100, 400, 400)))
    output[0, 4, 0] = 0.1  # Person class probability, not objectness.
    result = recognize(runtime, output)
    assert result["primary"] == "飞机"
    assert result["confidence"] == pytest.approx(0.8)


@pytest.mark.parametrize(
    "size,box,expected",
    [
        ((1000, 500), (64, 192, 576, 448), (0.1, 0.1, 0.9, 0.9)),
        ((500, 1000), (192, 64, 448, 576), (0.1, 0.1, 0.9, 0.9)),
        ((1000, 333), (64, 234, 576, 404), (0.1, 21 / 213, 0.9, 191 / 213)),
        ((640, 640), (-10, -20, 700, 690), (0, 0, 1, 1)),
    ],
)
def test_letterbox_inversion_rounding_and_clipping(runtime, size, box, expected):
    result = recognize(runtime, detection_output((4, 0.8, box)), Image.new("RGB", size))
    assert result["detections"][0]["box"] == pytest.approx(expected)


def test_padding_only_and_degenerate_predictions_are_discarded(runtime):
    output = detection_output(
        (4, 0.9, (100, 20, 500, 100)),
        (2, 0.9, (100, 200, 100, 300)),
        (16, 0.9, (500, 300, 100, 400)),
        (5, 0.9, (700, 200, 800, 400)),
    )
    result = recognize(runtime, output, Image.new("RGB", (1000, 500)))
    assert result["primary"] == "其他"
    assert result["detections"] == []


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -0.3, 1.2])
def test_invalid_detection_scores_are_never_serialized(runtime, value):
    output = detection_output((4, value, (100, 100, 500, 500)))
    result = recognize(runtime, output)
    assert result["primary"] == "其他"
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_nonfinite_boxes_are_discarded(runtime, value):
    output = detection_output((4, 0.9, (100, 100, 500, 500)))
    output[0, 0, 0] = value
    assert recognize(runtime, output)["detections"] == []


@pytest.mark.parametrize(
    "mode,size",
    [("RGB", (2000, 1000)), ("RGBA", (17, 29)), ("L", (1, 1)), ("P", (3, 5000)), ("CMYK", (100, 50))],
)
def test_preprocessing_is_bounded_and_does_not_mutate_input(runtime, monkeypatch, mode, size):
    image = Image.new(mode, size)
    image.info["example"] = "unchanged"
    image.getexif()[274] = 6
    before = image.tobytes(), image.size, image.mode, image.info.copy(), image.getexif().tobytes()
    original_convert = Image.Image.convert
    converted_sizes = []

    def bounded_convert(self, *args, **kwargs):
        converted_sizes.append(self.size)
        assert max(self.size) <= 640
        return original_convert(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "convert", bounded_convert)
    recognize(runtime, detection_output(), image)
    tensor = runtime.sessions[0].calls[0]
    assert tensor.shape == (1, 3, 640, 640)
    assert tensor.dtype == np.float32 and tensor.flags.c_contiguous
    assert np.isfinite(tensor).all() and tensor.min() >= 0 and tensor.max() <= 1
    assert converted_sizes
    assert (image.tobytes(), image.size, image.mode, image.info, image.getexif().tobytes()) == before


def test_preprocessing_uses_rgb_and_gray_padding(runtime):
    recognize(runtime, detection_output(), Image.new("RGB", (1000, 500), (255, 64, 0)))
    tensor = runtime.sessions[0].calls[0]
    assert tensor[0, :, 320, 320] == pytest.approx([1, 64 / 255, 0])
    assert tensor[0, :, 0, 0] == pytest.approx([114 / 255] * 3)


def test_dense_predictions_have_bounded_nms_and_result_size(runtime):
    output = detection_output(
        *[
            (i % 80, 0.8, ((i % 40) * 16, (i // 40) * 16, (i % 40) * 16 + 8, (i // 40) * 16 + 8))
            for i in range(1000)
        ]
    )
    result = recognize(runtime, output)
    assert 1 <= len(result["detections"]) <= 100
    assert len(result["labels"]) == len(set(result["labels"]))


@pytest.mark.parametrize("action", ACTIONS)
def test_conservative_posture_categories(runtime, action):
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output((0.9, (80, 20, 600, 620), body_points(action))),
    )
    assert result["primary"] == "人物"
    assert result["action"] == action
    assert np.asarray(result["keypoints"]).shape == (17, 3)
    assert np.asarray(result["keypoints"])[:, :2] == pytest.approx(body_points(action)[:, :2] / 640)
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("joint", range(5, 17))
def test_missing_or_uncertain_body_joint_means_unknown_posture(runtime, joint):
    points = body_points()
    points[joint, 2] = 0.2
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output((0.9, (80, 20, 600, 620), points)),
    )
    assert result["action"] == "动作待确认"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -100, 700])
def test_nonfinite_and_outside_keypoints_are_unavailable(runtime, value):
    points = body_points()
    points[15, 0] = value
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output((0.9, (80, 20, 600, 620), points)),
    )
    assert result["action"] == "动作待确认"
    assert result["keypoints"][15] == [0, 0, 0]
    json.dumps(result, allow_nan=False)


def test_face_keypoints_do_not_determine_posture(runtime):
    points = body_points()
    points[:5, 2] = 0
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output((0.9, (80, 20, 600, 620), points)),
    )
    assert result["action"] == "站立"


def test_degenerate_pose_cannot_establish_action(runtime):
    points = body_points()
    points[:, :2] = 320
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output((0.9, (80, 20, 600, 620), points)),
    )
    assert result["action"] == "动作待确认"


def test_pose_coordinates_use_image_aspect_ratio_and_unletterbox_keypoints(runtime):
    points = body_points("横卧或倾斜")
    points[:, :2] *= (1, 0.5)
    points[:, 1] += 160
    result = recognize(
        runtime,
        detection_output((0, 0.9, (20, 170, 620, 470))),
        Image.new("RGB", (1000, 500)),
        pose=pose_output((0.9, (20, 170, 620, 470), points)),
    )
    assert result["action"] == "横卧或倾斜"
    assert np.asarray(result["keypoints"])[:, :2] == pytest.approx(body_points("横卧或倾斜")[:, :2] / 640)


@pytest.mark.parametrize("score,box", [(0.4, (80, 20, 600, 620)), (0.9, (0, 0, 50, 100))])
def test_weak_or_unmatched_pose_is_unknown(runtime, score, box):
    result = recognize(
        runtime, detection_output((0, 0.9, (80, 20, 600, 620))), pose=pose_output((score, box, body_points()))
    )
    assert result["action"] == "动作待确认"
    assert "keypoints" not in result


def test_pose_is_matched_to_dominant_person_instead_of_top_pose_score(runtime):
    result = recognize(
        runtime,
        detection_output((0, 0.9, (80, 20, 600, 620))),
        pose=pose_output(
            (0.99, (0, 0, 50, 100), body_points("抬手")),
            (0.8, (80, 20, 600, 620), body_points("站立")),
        ),
    )
    assert result["action"] == "站立"


def test_af_point_chooses_the_small_confident_subject_under_it(runtime):
    result = recognize(
        runtime,
        detection_output(
            (2, 0.90, (40, 20, 600, 620)),   # large car: top by weighted area
            (4, 0.80, (330, 270, 400, 330)), # smaller plane inside it, under the AF point
        ),
        af_point=(0.57, 0.47),
    )
    assert result["main_source"] == "af"
    assert result["primary"] == "飞机" and result["labels"][0] == "飞机"
    assert result["confidence"] == pytest.approx(0.80)
    assert result["detections"][0]["box"] == pytest.approx([330 / 640, 270 / 640, 400 / 640, 330 / 640])
    assert [item["label"] for item in result["detections"]] == ["飞机", "汽车"]
    assert "按相机对焦点" not in result["note"]  # inspector presents provenance; model note stays explanatory


def test_pose_follows_the_subject_selected_by_the_af_point(runtime):
    large = (20, 20, 620, 620)
    small = (390, 340, 600, 620)
    result = recognize(
        runtime,
        detection_output((0, 0.90, large), (0, 0.80, small)),
        pose=pose_output(
            (0.99, large, body_points("抬手")),
            (0.80, small, body_points("站立")),
        ),
        af_point=(0.78, 0.75),
    )
    assert result["main_source"] == "af" and result["primary"] == "人物"
    assert result["detections"][0]["box"] == pytest.approx([390 / 640, 340 / 640, 600 / 640, 620 / 640])
    assert result["action"] == "站立"
    assert result["confidence"] == pytest.approx(0.80)


WHOLE, UPPER = (100, 20, 500, 620), (180, 30, 420, 300)


def test_part_of_a_person_is_not_a_second_subject_even_under_the_af_point(runtime):
    result = recognize(
        runtime, detection_output((0, 0.9, WHOLE), (0, 0.7, UPPER)),
        pose=pose_output((0.9, WHOLE, body_points())), af_point=(0.47, 0.25),
    )
    assert len(result["detections"]) == 1 and result["main_source"] == "af"
    assert result["detections"][0]["box"] == pytest.approx([v / 640 for v in WHOLE])


def test_nested_people_with_a_pose_each_both_stay(runtime):
    result = recognize(
        runtime, detection_output((0, 0.9, WHOLE), (0, 0.7, UPPER)),
        pose=pose_output((0.9, WHOLE, body_points()), (0.3, UPPER, body_points())),
    )
    assert len(result["detections"]) == 2, "a faint pose is enough to vouch for an occluded companion"


def test_a_box_around_several_people_gives_way_to_them(runtime):
    left, right = (60, 40, 280, 600), (340, 40, 580, 600)
    result = recognize(
        runtime, detection_output((0, 0.6, (50, 30, 600, 610)), (0, 0.9, left), (0, 0.8, right)),
        pose=pose_output((0.9, left, body_points()), (0.9, right, body_points())),
    )
    assert sorted(d["score"] for d in result["detections"]) == pytest.approx([0.8, 0.9])


def test_the_same_person_seen_twice_keeps_the_higher_confidence(runtime):
    result = recognize(
        runtime, detection_output((0, 0.3, WHOLE), (0, 0.8, (120, 20, 480, 380)), (0, 0.5, (0, 0, 640, 640))),
        pose=pose_output((0.9, WHOLE, body_points())),
    )
    assert result["primary"] == "人物" and max(d["score"] for d in result["detections"]) == pytest.approx(0.8)


def test_weak_objects_on_a_costume_are_dropped_and_confident_or_free_ones_stay(runtime):
    result = recognize(runtime, detection_output(
        (0, 0.9, WHOLE), (39, 0.3, (250, 200, 300, 300)), (39, 0.6, (320, 200, 370, 300)), (56, 0.3, (520, 400, 630, 600)),
    ))
    assert [(d["label"], round(d["score"], 1)) for d in result["detections"]] == [("人物", 0.9), ("瓶子", 0.6), ("椅子", 0.3)]


@pytest.mark.parametrize("weak_whole", [True, False])
def test_a_recovered_box_cut_by_the_crop_is_replaced_by_the_whole_subject(runtime, weak_whole):
    whole = (4, 0.3, (100, 100, 540, 540))
    cut = detection_output((4, 0.8, (0, 0, 640, 640)))
    runtime.sequences["detect.onnx"] = [
        detection_output(whole) if weak_whole else detection_output(), cut, cut,
        detection_output((4, 0.7, (60, 60, 580, 580))),
    ]
    result = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 640)), af_point=(0.5, 0.5))
    (found,) = result["detections"]
    if weak_whole:
        assert found["box"] == pytest.approx([100 / 640, 100 / 640, 540 / 640, 540 / 640])
        assert found["score"] == pytest.approx(0.8) and result["local_retry"]["passes"] == 2
    else:
        inset, side = 48 / 640, 544 / 640  # the wider pass covers 85% of the frame
        assert found["box"] == pytest.approx([inset + side * v / 640 for v in (60, 60, 580, 580)])
        assert result["local_retry"]["passes"] == 3
    assert result["local_retry"]["recovered"] == 1 and result["main_source"] == "af"


def test_af_selection_ignores_uncertain_boxes_and_falls_back_to_size(runtime):
    result = recognize(
        runtime,
        detection_output((4, 0.80, (40, 20, 280, 300)), (0, 0.44, (330, 270, 400, 330))),
        af_point=(0.57, 0.47),
    )
    assert result["main_source"] == "size" and result["primary"] == "飞机"
    assert result["detections"][0]["label"] == "飞机"


@pytest.mark.parametrize(("class_id", "primary"), [(4, "飞机"), (2, "汽车"), (5, "汽车"), (14, "动物"), (23, "动物")])
def test_af_off_or_no_subject_recovers_allowed_classes_from_a_local_crop(runtime, class_id, primary):
    runtime.sequences["detect.onnx"] = [
        detection_output(),
        detection_output((class_id, 0.82, (80, 80, 560, 560))),
        detection_output(),
    ]
    result = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 480)), af_point=(0.5, 0.5))
    assert result["primary"] == primary and result["confidence"] == pytest.approx(0.82)
    assert result["main_source"] == "af" and result["version"] == VERSION
    # The 0.30-long-side crop is 192 px at (224,144) in this 640x480 image; the local
    # box occupies 1/8..7/8 of it.  Coordinates must come back in the full frame.
    assert result["detections"][0]["box"] == pytest.approx([248 / 640, 168 / 480, 392 / 640, 312 / 480])
    assert "局部补检" in result["note"] and "1 个" in result["note"]
    assert result["local_retry"] == {"attempted": True, "passes": 2, "recovered": 1, "failed": False}
    assert len(runtime.sessions[0].calls) == 3, "one full pass plus exactly two AF crops"


def test_recovered_person_pose_is_matched_and_mapped_from_the_local_crop(runtime):
    local_box = (80, 80, 560, 560)
    runtime.sequences["detect.onnx"] = [
        detection_output(), detection_output((0, 0.90, local_box)), detection_output(),
    ]
    runtime.outputs["pose.onnx"] = [pose_output((0.90, local_box, body_points("站立")))]
    result = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 480)), af_point=(0.5, 0.5))
    assert result["primary"] == "人物" and result["action"] == "站立" and result["main_source"] == "af"
    raw = body_points("站立")
    expected = np.column_stack(((224 + raw[:, 0] * 192 / 640) / 640, (144 + raw[:, 1] * 192 / 640) / 480))
    assert np.asarray(result["keypoints"])[:, :2] == pytest.approx(expected)
    assert np.asarray(result["keypoints"])[:, 2] == pytest.approx(raw[:, 2])
    assert len(runtime.sessions[0].calls) == 3 and len(runtime.sessions[1].calls) == 1


def test_local_retry_ignores_generic_objects_weak_scores_and_boxes_off_the_point(runtime):
    full = detection_output((25, 0.92, (20, 120, 180, 380)))  # confident umbrella, far from the AF point
    runtime.sequences["detect.onnx"] = [
        full,
        detection_output(
            (79, 0.95, (100, 100, 540, 540)),  # hot dog: plausible-looking but wrong category
            (4, 0.44, (100, 100, 540, 540)),   # below the confident threshold
            (0, 0.90, (500, 100, 620, 540)),   # person-shaped, but box is to the right of AF
        ),
        detection_output(),
    ]
    result = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 480)), af_point=(0.5, 0.5))
    assert result["primary"] == "其他" and result["confidence"] == pytest.approx(0.92)
    assert result["main_source"] == "size" and [d["label"] for d in result["detections"]] == ["雨伞"]
    assert result["local_retry"] == {"attempted": True, "passes": 2, "recovered": 0, "failed": False}
    assert "局部补检" not in result["note"] and len(runtime.sessions[0].calls) == 3


def test_local_retry_upgrades_an_uncertain_duplicate_instead_of_adding_a_second_box(runtime):
    # The full detector sees the same small plane only weakly; AF is inside it.  With no
    # confident subject the local pass runs and its stronger mapped box replaces it.
    runtime.sequences["detect.onnx"] = [
        detection_output((4, 0.44, (280, 290, 360, 350))),  # 80 px top letterbox in 640x480
        detection_output((4, 0.82, (186.667, 220, 453.333, 420))),
        detection_output(),
    ]
    result = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 480)), af_point=(0.5, 0.5))
    assert len(result["detections"]) == 1 and result["primary"] == "飞机"
    assert result["detections"][0]["score"] == pytest.approx(0.82)
    assert result["detections"][0]["box"] == pytest.approx([280 / 640, 210 / 480, 360 / 640, 270 / 480], abs=0.002)
    assert result["main_source"] == "af" and "补充或更新" in result["note"]


def test_local_retry_runs_only_for_missing_confident_subjects_or_a_clear_miss(runtime):
    # Detections exist but AF is just beside the moving subject: no extra passes.
    near = detection_output((4, 0.90, (50, 180, 250, 300)))
    near_result = recognize(runtime, near, Image.new("RGB", (640, 480)), af_point=(0.43, 0.5))
    assert near_result["primary"] == "飞机" and len(runtime.sessions[0].calls) == 1

    # No camera point at all, or a point already inside a confident box: likewise one pass.
    plain = SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (640, 480)))
    assert plain["primary"] == "飞机" and len(runtime.sessions[-1].calls) == 1
    inside = recognize(runtime, near, Image.new("RGB", (640, 480)), af_point=(0.25, 0.35))
    assert inside["primary"] == "飞机" and len(runtime.sessions[-1].calls) == 1


def test_sessions_are_reused_lazy_cpu_only_and_bounded(runtime):
    recognizer = SubjectRecognizer(runtime.directory)
    assert len(runtime.sessions) == 1
    for _ in range(2):
        recognizer.classify(Image.new("RGB", (1, 1)))
    assert len(runtime.sessions) == 1
    runtime.outputs["detect.onnx"] = [detection_output((0, 0.9, (80, 20, 600, 620)))]
    for _ in range(2):
        recognizer.classify(Image.new("RGB", (640, 640)))
    assert len(runtime.sessions) == 2
    assert [len(session.calls) for session in runtime.sessions] == [4, 2]
    for session in runtime.sessions:
        assert session.providers == ["CPUExecutionProvider"]
        assert session.options.intra_op_num_threads == 2
        assert session.options.inter_op_num_threads == 1
        assert session.options.execution_mode == "sequential"
        assert session.options.config["session.intra_op.allow_spinning"] == "0"


def test_default_models_are_resolved_relative_to_package(runtime, monkeypatch):
    monkeypatch.setattr(subjects, "__file__", str(runtime.directory.parent / "subjects.py"))
    # Point the package root at a synthetic resources/models without any cwd lookup.
    resources = runtime.directory.parent / "resources"
    resources.mkdir()
    runtime.directory.rename(resources / "models")
    recognizer = SubjectRecognizer()
    assert recognizer.model_directory == resources / "models"


@pytest.mark.parametrize("filename", ["detect.onnx", "pose.onnx"])
def test_missing_model_is_descriptive_and_never_downloaded(runtime, filename):
    (runtime.directory / filename).unlink()
    before = list(runtime.directory.iterdir())
    with pytest.raises(RuntimeError, match=filename):
        SubjectRecognizer(runtime.directory)
    assert list(runtime.directory.iterdir()) == before
    assert runtime.sessions == []


def test_runtime_dependency_error_is_descriptive(runtime, monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(RuntimeError, match="onnxruntime CPU"):
        SubjectRecognizer(runtime.directory)


def test_session_load_error_is_descriptive(runtime):
    runtime.load_error = ValueError("corrupt model")
    with pytest.raises(RuntimeError, match="detect.onnx.*corrupt model"):
        SubjectRecognizer(runtime.directory)


@pytest.mark.parametrize("shape", [[1, 3, 320, 320], [1, 640, 640, 3], [3, 640, 640]])
def test_wrong_input_metadata_is_rejected(runtime, shape):
    runtime.input_shape = shape
    with pytest.raises(RuntimeError, match="expected tensor"):
        SubjectRecognizer(runtime.directory)


def test_nonfloat_model_input_is_rejected(runtime):
    runtime.input_type = "tensor(uint8)"
    with pytest.raises(RuntimeError, match="tensor.float"):
        SubjectRecognizer(runtime.directory)


@pytest.mark.parametrize("pose", [False, True])
def test_wrong_output_metadata_is_rejected(runtime, pose):
    runtime.output_shapes["pose.onnx" if pose else "detect.onnx"] = [1, 8400, 56 if pose else 84]
    with pytest.raises(RuntimeError, match="expected tensor"):
        recognize(runtime, detection_output((0, 0.9, (80, 20, 600, 620))))


@pytest.mark.parametrize(
    "bad_output",
    [
        np.zeros((1, 8400, 84), dtype=np.float32),
        np.zeros((1, 85, 8400), dtype=np.float32),
        np.zeros((1, 84, 10), dtype=np.float32),
        np.zeros((1, 84, 8400), dtype=np.float64),
    ],
)
def test_actual_detector_shape_and_dtype_are_checked_even_with_dynamic_metadata(runtime, bad_output):
    runtime.input_shape = ["batch", 3, "height", "width"]
    runtime.output_shapes["detect.onnx"] = ["batch", "channels", "anchors"]
    with pytest.raises(RuntimeError, match="float32 output"):
        recognize(runtime, bad_output)


def test_actual_pose_shape_is_checked(runtime):
    runtime.output_shapes["pose.onnx"] = [None, None, None]
    with pytest.raises(RuntimeError, match="56, 8400"):
        recognize(
            runtime, detection_output((0, 0.9, (80, 20, 600, 620))), pose=np.zeros((1, 57, 8400), np.float32)
        )


@pytest.mark.parametrize("outputs", [[], [detection_output(), detection_output()], [None]])
def test_missing_or_extra_runtime_output_is_rejected(runtime, outputs):
    runtime.outputs["detect.onnx"] = outputs
    with pytest.raises(RuntimeError, match="incompatible"):
        SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (1, 1)))


def test_runtime_inference_failure_is_descriptive_for_scanner_fallback(runtime):
    runtime.run_error = ValueError("failed kernel")
    with pytest.raises(RuntimeError, match="inference failed.*failed kernel"):
        SubjectRecognizer(runtime.directory).classify(Image.new("RGB", (1, 1)))


def test_input_validation(runtime):
    recognizer = SubjectRecognizer(runtime.directory)
    with pytest.raises(TypeError, match="PIL Image"):
        recognizer.classify(np.zeros((10, 10, 3)))
    with pytest.raises(ValueError, match="nonempty"):
        recognizer.classify(Image.new("RGB", (0, 10)))
