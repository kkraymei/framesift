"""Camera AF evidence chooses the main subject without guessing depth or focus quality."""

import pytest

from framesift.fusion import MAIN_SCORE, choose_main


def detection(label, score, box):
    return {"label": label, "score": score, "box": box}


def subject(*detections, primary="汽车", confidence=None):
    return {
        "primary": primary,
        "confidence": confidence if confidence is not None else max(d["score"] for d in detections),
        "detections": list(detections),
    }


def test_point_on_a_confident_other_subject_makes_it_the_main_subject():
    car = detection("汽车", 0.9, [0.1, 0.1, 0.9, 0.9])
    plane = detection("飞机", 0.8, [0.4, 0.4, 0.6, 0.6])
    dog = detection("狗", 0.7, [0.7, 0.7, 0.9, 0.9])
    result = subject(car, plane, dog)
    assert choose_main(result, {"point": [0.5, 0.5]}) == "af"
    assert result["detections"] == [plane, car, dog], "the relative order of the others is kept"
    assert result["primary"] == "飞机" and result["confidence"] == 0.8
    assert result["main_source"] == "af"


def test_nested_boxes_under_the_point_choose_the_smallest_confident_one():
    crowd = detection("人物", 0.9, [0.1, 0.1, 0.9, 0.9])
    single = detection("人物", 0.7, [0.45, 0.4, 0.55, 0.65])
    tiny_uncertain = detection("其他", MAIN_SCORE - 0.01, [0.49, 0.48, 0.51, 0.52])
    result = subject(crowd, single, tiny_uncertain)
    assert choose_main(result, {"point": [0.5, 0.5]}) == "af"
    assert result["detections"][0] is single and result["confidence"] == 0.7


def test_a_prop_under_the_point_does_not_replace_the_person_holding_it():
    person = detection("人物", 0.9, [0.2, 0.1, 0.6, 0.9])
    tie = detection("领带", 0.8, [0.35, 0.3, 0.4, 0.5])
    result = subject(person, tie, primary="人物")
    assert choose_main(result, (0.37, 0.4)) == "af" and result["primary"] == "人物"
    # Mostly on the person, with the point just beside the person's box.
    fan = detection("雨伞", 0.8, [0.4, 0.2, 0.7, 0.4])
    result = subject(person, fan, primary="人物")
    assert choose_main(result, (0.65, 0.3)) == "af" and result["primary"] == "人物"
    # A product photographed next to somebody is still the subject.
    bottle = detection("瓶子", 0.8, [0.7, 0.4, 0.9, 0.9])
    result = subject(person, bottle, primary="人物")
    assert choose_main(result, (0.8, 0.6)) == "af" and result["detections"][0] is bottle


@pytest.mark.parametrize("point", [None, [], [0.5], [0.05, 0.05], [float("nan"), 0.5], [0.5, "bad"]])
def test_no_usable_containing_point_keeps_the_size_order(point):
    car = detection("汽车", 0.9, [0.1, 0.1, 0.9, 0.9])
    plane = detection("飞机", 0.8, [0.4, 0.4, 0.6, 0.6])
    result = subject(car, plane)
    assert choose_main(result, point) == "size"
    assert result["detections"] == [car, plane]
    assert result["primary"] == "汽车" and result["confidence"] == 0.9 and result["main_source"] == "size"


def test_a_point_near_or_on_an_uncertain_box_does_not_change_the_main_subject():
    car = detection("汽车", 0.9, [0.1, 0.1, 0.4, 0.4])
    faint_plane = detection("飞机", 0.449, [0.6, 0.6, 0.9, 0.9])
    result = subject(car, faint_plane)
    assert choose_main(result, {"point": [0.7, 0.7]}) == "size", "inside, but below the confidence floor"
    assert choose_main(result, {"point": [0.55, 0.55]}) == "size", "nearby is not on the subject"
    assert result["detections"] == [car, faint_plane] and result["primary"] == "汽车"


def test_confident_boundary_is_inclusive_and_accepts_a_bare_point_or_record():
    for wrapped in ((0.3, 0.3), {"point": [0.3, 0.3]}, {"af": {"point": [0.3, 0.3]}}):
        result = subject(
            detection("汽车", 0.9, [0.1, 0.1, 0.9, 0.9]),
            detection("飞机", MAIN_SCORE, [0.3, 0.3, 0.6, 0.6]),
        )
        assert choose_main(result, wrapped) == "af"
        assert result["detections"][0]["label"] == "飞机" and result["confidence"] == MAIN_SCORE


def test_without_any_detection_the_source_is_still_explicit():
    result = {"primary": "其他", "confidence": 0.0, "detections": []}
    assert choose_main(result, {"point": [0.5, 0.5]}) == "size"
    assert result["main_source"] == "size" and result["detections"] == []
