"""Similarity tests cover realistic transforms, grouping rules and callbacks."""

import random
from copy import deepcopy
from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageEnhance

from frameshift import similarity
from frameshift.analysis import analyze
from frameshift.similarity import distance, group_similar


def scene(seed=51):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[:240, :320]
    background = np.stack((30 + x * 0.45, 40 + y * 0.6, 180 - x * 0.25), axis=-1)
    image = Image.fromarray(background.astype(np.uint8))
    draw = ImageDraw.Draw(image)
    for _ in range(45):
        left, top = (int(v) for v in rng.integers((0, 0), (270, 190)))
        color = tuple(int(v) for v in rng.integers(15, 235, 3))
        draw.ellipse((left, top, left + 45, top + 38), fill=color)
    return image


def record(identifier, analysis, digest=None):
    item = {"id": identifier, "analysis": analysis}
    if digest is not None:
        item["pixel_digest"] = digest
    return item


@pytest.fixture
def features():
    return analyze(scene())


def test_recompression_and_brightness_are_near_duplicates():
    image = scene()
    with BytesIO() as buffer:
        image.save(buffer, format="JPEG", quality=65)
        buffer.seek(0)
        with Image.open(buffer) as jpeg:
            recompressed = analyze(jpeg)
    original = analyze(image)
    brighter = analyze(ImageEnhance.Brightness(image).enhance(1.08))
    other = analyze(scene(800))
    assert distance(original, recompressed) <= 12
    assert distance(original, brighter) <= 12
    assert distance(original, other) > 12
    items = [
        record("a", original),
        record("b", recompressed),
        record("c", brighter),
        record("unrelated", other),
    ]
    assert group_similar(items) == [["a", "b", "c"]]


def test_distance_is_symmetric_bounded_and_does_not_mutate(features):
    different = analyze(scene(74))
    before = deepcopy((features, different))
    assert distance(features, features) == pytest.approx(0)
    assert 0 <= distance(features, different) <= 64
    assert distance(features, different) == pytest.approx(distance(different, features))
    assert (features, different) == before


def test_color_and_aspect_reject_hash_collisions_at_maximum_threshold(features):
    a, b = deepcopy(features), deepcopy(features)
    a["histogram"] = [0.0] * 48
    b["histogram"] = [0.0] * 48
    for channel in range(3):
        a["histogram"][channel * 16] = 1 / 3
        b["histogram"][channel * 16 + 15] = 1 / 3
    assert distance(a, b) > 24
    assert group_similar([record("a", a), record("b", b)], 24) == []
    portrait = deepcopy(features)
    portrait["width"], portrait["height"] = portrait["height"], portrait["width"]
    assert distance(features, portrait) > 24


@pytest.mark.parametrize("first,second", [("white", "black"), ("red", "blue"), (64, 192)])
def test_uniform_images_with_colliding_hashes_need_color_agreement(first, second):
    def flat(color):
        if isinstance(color, int):
            color = (color,) * 3
        return analyze(Image.new("RGB", (64, 64), color))

    a, b = flat(first), flat(second)
    assert a["phash"] == b["phash"]
    assert a["dhash"] == b["dhash"]
    assert distance(a, b) == 64
    assert group_similar([record("a", a), record("b", b)], threshold=24) == []


def test_exact_decoded_pixels_override_zero_threshold(features):
    # Digest is trusted decoded-pixel equality, even if cached analyses differ.
    other = analyze(scene(321))
    items = [
        record("b", other, "same-decoded-pixels"),
        record("a", features, "same-decoded-pixels"),
        record("different", other, "different-digest"),
    ]
    assert group_similar(items, threshold=0) == [["a", "b"]]


def test_empty_digest_is_not_an_equality_claim(features):
    other = deepcopy(features)
    other["phash"] = f"{int(features['phash'], 16) ^ ((1 << 64) - 1):016x}"
    assert group_similar([record("a", features, ""), record("b", other, "")], threshold=0) == []


def test_fixed_representative_prevents_transitive_chaining(features):
    def with_hash(value):
        result = deepcopy(features)
        result["phash"] = f"{value:016x}"
        result["dhash"] = "0000000000000000"
        return result

    a, b, c = with_hash(0), with_hash(0xF), with_hash(0xFF)
    assert distance(a, b) == distance(b, c) == 4
    assert distance(a, c) == 8
    items = [record("a", a), record("b", b), record("c", c)]
    for seed in range(8):
        random.Random(seed).shuffle(items)
        assert group_similar(items, threshold=4) == [["a", "b"]]


def test_nearest_representative_then_id_tie_break(features):
    items = []
    for identifier, value in (("a", 0), ("b", 0xFF), ("c", 0xF)):
        analysis = deepcopy(features)
        analysis["phash"] = f"{value:016x}"
        items.append(record(identifier, analysis))
    assert group_similar(items, threshold=4) == [["a", "c"]]
    items[-1]["analysis"]["phash"] = f"{0x7F:016x}"
    assert group_similar(items, threshold=4) == [["b", "c"]]


def test_grouping_and_callbacks_do_not_mutate_inputs(features):
    items = [record("c", features), record("a", features), record("b", features)]
    before = deepcopy(items)
    events = []
    assert group_similar(items, progress=lambda done, total: events.append((done, total))) == [
        ["a", "b", "c"]
    ]
    assert events == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert items == before


def test_cancellation_preserves_only_completed_groups(features):
    items = [record(str(index), features) for index in range(8)]
    events = []
    result = group_similar(
        items,
        cancelled=lambda: bool(events and events[-1][0] >= 2),
        progress=lambda done, total: events.append((done, total)),
    )
    assert result == [["0", "1"]]
    assert events[-1] == (2, 8)
    assert group_similar(items, cancelled=lambda: True) == []


def test_cancellation_is_checked_during_candidate_search(features, monkeypatch):
    items = []
    for index in range(50):
        analysis = deepcopy(features)
        analysis["phash"] = "0000000000000000"
        analysis["dhash"] = f"{index:016x}"
        items.append(record(f"{index:03}", analysis))
    comparisons = 0
    original = similarity._distance

    def counted(a, b):
        nonlocal comparisons
        comparisons += 1
        return original(a, b)

    monkeypatch.setattr(similarity, "_distance", counted)
    assert group_similar(items, 0, cancelled=lambda: comparisons >= 4) == []
    assert comparisons == 4


def test_hamming_index_filters_candidates_instead_of_all_pair_comparisons(features, monkeypatch):
    rng = random.Random(984)
    items = []
    for index in range(500):
        analysis = deepcopy(features)
        analysis["phash"] = f"{rng.getrandbits(64):016x}"
        analysis["dhash"] = f"{rng.getrandbits(64):016x}"
        items.append(record(f"{index:04}", analysis))
    comparisons = 0
    original = similarity._distance

    def counted(a, b):
        nonlocal comparisons
        comparisons += 1
        return original(a, b)

    monkeypatch.setattr(similarity, "_distance", counted)
    assert group_similar(items, threshold=2) == []
    assert comparisons < len(items)


def test_empty_and_single_item(features):
    events = []
    assert group_similar([], progress=lambda *event: events.append(event)) == []
    assert events == [(0, 0)]
    assert group_similar([record("only", features)]) == []


@pytest.mark.parametrize("threshold", [-1, 25, 1.5, True, "12"])
def test_invalid_threshold_is_rejected(threshold):
    with pytest.raises(ValueError, match="integer between 0 and 24"):
        group_similar([], threshold)


def test_invalid_features_and_duplicate_ids_are_rejected(features):
    with pytest.raises(ValueError, match="unique strings"):
        group_similar([record("same", features), record("same", features)])
    for key, value in (
        ("phash", "garbage"),
        ("dhash", "0" * 15 + "!"),
        ("histogram", [0.0] * 48),
        ("luma_histogram", [0] * 256),
        ("histogram", [float("nan")] * 48),
        ("width", 0),
    ):
        invalid = deepcopy(features)
        invalid[key] = value
        with pytest.raises(ValueError):
            distance(features, invalid)


def _reference_groups(items, threshold):
    """Brute-force restatement of the grouping rule, independent of any index."""
    units = {}
    for item in items:
        key = ("digest", item["pixel_digest"]) if item.get("pixel_digest") else ("id", item["id"])
        units.setdefault(key, []).append(item)
    ordered = sorted((sorted(unit, key=lambda item: item["id"]) for unit in units.values()),
                     key=lambda unit: unit[0]["id"])
    groups, representatives = [], []
    for unit in ordered:
        parsed = similarity._features(unit[0]["analysis"])
        scored = [
            (similarity._distance(parsed, other), groups[index][0], index)
            for index, other in enumerate(representatives)
        ]
        scored = [entry for entry in scored if entry[0] <= threshold]
        identifiers = [item["id"] for item in unit]
        if scored:
            groups[min(scored)[2]].extend(identifiers)
        else:
            groups.append(identifiers)
            representatives.append(parsed)
    return sorted((sorted(group) for group in groups if len(group) >= 2), key=lambda group: group[0])


@pytest.mark.parametrize("threshold", [0, 5, 12, 24])
def test_vectorised_index_matches_brute_force_beyond_initial_capacity(features, threshold):
    rng = random.Random(threshold)
    items = []
    for index in range(300):
        analysis = deepcopy(features)
        family = rng.getrandbits(64) if index % 7 == 0 else int(items[-1]["analysis"]["phash"], 16)
        analysis["phash"] = f"{family ^ (1 << rng.randrange(64)):016x}"
        analysis["dhash"] = f"{rng.getrandbits(64):016x}" if index % 2 else analysis["phash"]
        digest = f"d{index % 9}" if index % 11 == 0 else None
        items.append(record(f"{rng.getrandbits(32):08x}-{index}", analysis, digest))
    expected = _reference_groups(items, threshold)
    assert group_similar(items, threshold) == expected
    calls = []

    def feature(item):
        calls.append(item["id"])
        return similarity._features(item["analysis"])

    assert group_similar(items, threshold, feature=feature) == expected
    assert calls and len(calls) == len(set(calls))
