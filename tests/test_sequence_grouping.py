"""Shooting-sequence grouping with content features, and how scans store those features."""

import random
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from frameshift import embedding, scanner
from frameshift.analysis import analyze
from frameshift.similarity import SEQUENCE_WINDOW, capture_time, group_similar, similarity_floor
from frameshift.storage import Store

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def unit(seed: int) -> np.ndarray:
    vector = np.random.default_rng(seed).normal(size=embedding.DIMENSIONS)
    return vector / np.linalg.norm(vector)


def blend(a: np.ndarray, b: np.ndarray, cosine: float) -> np.ndarray:
    """A unit vector at the given cosine similarity to ``a``, leaning towards ``b``."""
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    return cosine * a + np.sqrt(1 - cosine**2) * b


@pytest.fixture(scope="module")
def analysis():
    return analyze(Image.new("RGB", (64, 48), "#808890"))


def shot(identifier, second, vector, analysis, digest=None):
    minutes, seconds = divmod(second, 60)
    hours, minutes = divmod(minutes, 60)
    item = {
        "id": identifier,
        "analysis": analysis,
        "metadata": {"拍摄时间": f"2024:11:14 {11 + hours:02d}:{minutes:02d}:{seconds:02d}"},
        "embedding": embedding.encode(vector),
    }
    if digest:
        item["pixel_digest"] = digest
    return item


def test_capture_time_parses_exif_and_rejects_junk():
    assert capture_time({"metadata": {"拍摄时间": "2024:11:14 11:00:01"}}) - capture_time(
        {"metadata": {"拍摄时间": "2024:11:14 11:00:00"}}
    ) == 1
    for value in (None, "", "0000:00:00 00:00:00", "unknown", 5):
        assert capture_time({"metadata": {"拍摄时间": value}}) is None
    assert capture_time({}) is None


def test_feature_encoding_roundtrip_and_rejections():
    vector = unit(1)
    decoded = embedding.decode(embedding.encode(vector))
    assert decoded is not None and float(decoded @ vector) > 0.9999
    stale = embedding.encode(vector) | {"version": "old"}
    for value in (None, {}, stale, {"version": embedding.VERSION, "vector": "!!"},
                  {"version": embedding.VERSION, "vector": "AAAA"},
                  embedding.encode(np.zeros(embedding.DIMENSIONS))):
        assert embedding.decode(value) is None


def test_burst_of_a_moving_subject_stays_together_and_a_new_subject_starts_a_group(analysis):
    plane, formation = unit(1), unit(2)
    items = [shot(f"p{k}", k, blend(plane, unit(10 + k), 0.93), analysis) for k in range(6)]
    items += [shot(f"f{k}", 6 + k, blend(formation, unit(20 + k), 0.93), analysis) for k in range(3)]
    assert group_similar(items) == [[f"f{k}" for k in range(3)], [f"p{k}" for k in range(6)]]


def test_photos_within_one_second_follow_file_numbering_not_ids(analysis):
    # Simulate one-second EXIF times with content drifting frame to frame.
    # Visiting frame 4 before frame 2 (ID order) used to split the burst in two.
    start, end = unit(90), unit(91)
    path = [blend(start, end, np.cos(np.radians(angle))) for angle in (0, 20, 35, 45)]
    ids = ["zz", "bb", "yy", "aa"]
    items = []
    for k, (identifier, vector) in enumerate(zip(ids, path)):
        item = shot(identifier, min(k, 1), vector, analysis)
        item["primary"] = f"photos/frame_{k + 1:04d}.ARW"
        items.append(item)
    assert group_similar(items, 12) == [sorted(ids)]


def test_look_alike_photos_far_apart_in_time_are_not_grouped(analysis):
    sky = unit(3)
    items = [shot("morning", 0, sky, analysis), shot("noon", 3600, blend(sky, unit(4), 0.99), analysis)]
    assert group_similar(items, 24) == []
    late = shot("late", int(SEQUENCE_WINDOW) + 1, blend(sky, unit(5), 0.99), analysis)
    assert group_similar([items[0], late], 24) == []
    near = shot("near", int(SEQUENCE_WINDOW), blend(sky, unit(5), 0.99), analysis)
    assert group_similar([items[0], near], 0) == [["morning", "near"]]


def test_tolerance_maps_to_a_similarity_floor(analysis):
    base = unit(6)
    pair = [shot("a", 0, base, analysis), shot("b", 1, blend(base, unit(7), 0.78), analysis)]
    assert similarity_floor(12) == pytest.approx(0.80)
    assert group_similar(pair, 12) == []
    assert group_similar(pair, 15) == [["a", "b"]]


def test_drift_away_from_the_group_starts_a_new_group(analysis):
    # Each step is similar to the previous frame, but the content walks away from the start.
    start, end = unit(8), unit(9)
    path = [blend(start, end, np.cos(np.radians(angle))) for angle in range(0, 90, 12)]
    items = [shot(f"s{k}", k, vector, analysis) for k, vector in enumerate(path)]
    groups = group_similar(items, 12)
    assert len(groups) >= 2 and all(len(g) < len(items) for g in groups)


def test_two_interleaved_subjects_form_two_groups(analysis):
    a, b = unit(11), unit(12)
    items = []
    for k in range(4):
        items.append(shot(f"a{k}", 2 * k, blend(a, unit(30 + k), 0.95), analysis))
        items.append(shot(f"b{k}", 2 * k + 1, blend(b, unit(40 + k), 0.95), analysis))
    assert group_similar(items) == [[f"a{k}" for k in range(4)], [f"b{k}" for k in range(4)]]


def test_result_does_not_depend_on_input_order(analysis):
    rng = random.Random(4)
    subjects = [unit(50 + k) for k in range(5)]
    items = [
        shot(f"x{k:03d}", k // 2, blend(subjects[k // 12], unit(100 + k), 0.9), analysis) for k in range(60)
    ]
    expected = group_similar(items)
    for _ in range(3):
        rng.shuffle(items)
        assert group_similar(items) == expected


def test_photos_without_time_or_current_features_use_hash_measurements(analysis):
    vector = unit(13)
    timed = [shot("t1", 0, vector, analysis), shot("t2", 1, vector, analysis)]
    untimed = [{"id": "u1", "analysis": analysis}, {"id": "u2", "analysis": analysis}]
    stale = shot("s1", 2, vector, analysis)
    stale["embedding"] = stale["embedding"] | {"version": "old"}
    assert group_similar(timed + untimed + [stale]) == [["s1", "u1", "u2"], ["t1", "t2"]]


def test_identical_pixels_join_even_when_features_differ(analysis):
    items = [shot("a", 0, unit(14), analysis, "same"), shot("b", 3000, unit(15), analysis, "same")]
    assert group_similar(items, 0) == [["a", "b"]]


def test_vector_callback_is_used_once_per_timed_unit(analysis):
    items = [shot(f"v{k}", k, unit(60), analysis) for k in range(4)]
    calls = []

    def vector(item):
        calls.append(item["id"])
        return embedding.decode(item["embedding"])

    assert group_similar(items, vector=vector) == [[f"v{k}" for k in range(4)]]
    assert sorted(calls) == [f"v{k}" for k in range(4)]


def test_progress_and_cancellation_cover_sequence_groups(analysis):
    items = [shot(f"c{k}", k, unit(70), analysis) for k in range(5)]
    events = []
    assert group_similar(items, progress=lambda *event: events.append(event)) == [[f"c{k}" for k in range(5)]]
    assert events[0] == (0, 5) and events[-1] == (5, 5)
    assert group_similar(items, cancelled=lambda: True) == []


def make_photo(path: Path, offset: int):
    image = Image.new("RGB", (320, 240), "#9aa0a8")
    ImageDraw.Draw(image).polygon([(100 + offset, 120), (160 + offset, 100), (170 + offset, 140)], fill="#202428")
    image.save(path, quality=92)


needs_model = pytest.mark.skipif(not embedding.available(), reason="content feature model not bundled")


@needs_model
def test_scan_stores_features_and_backfills_cached_records(tmp_path, monkeypatch):
    photos = tmp_path / "photos"
    photos.mkdir()
    for k in range(2):
        make_photo(photos / f"DSC0{k}.JPG", 6 * k)
    data = tmp_path / "data"
    first, _, _ = scanner.scan(photos, data, recognize=False)
    assert all(embedding.current(r) for r in first)
    store = Store(data)
    for record in first:
        store.save_fields(record["id"], {"embedding": None})
    store.close()

    def forbidden(*args, **kwargs):
        raise AssertionError("cached photos must not be analysed again")

    monkeypatch.setattr(scanner, "_analyse", forbidden)
    second, errors, _ = scanner.scan(photos, data, recognize=False)
    assert not errors and all(embedding.current(r) for r in second)
    store = Store(data)
    stored = store.records(photos)
    store.close()
    assert all(embedding.current(r) for r in stored)
    a, b = (embedding.decode(r["embedding"]) for r in second)
    assert float(a @ b) > similarity_floor(12)


def test_scan_without_the_model_keeps_records_without_features(tmp_path, monkeypatch):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "DSC0.JPG", 0)
    monkeypatch.setattr(embedding, "available", lambda model=embedding.MODEL: False)
    records, errors, _ = scanner.scan(photos, tmp_path / "data", recognize=False)
    assert not errors and "embedding" not in records[0]


@needs_model
@pytest.mark.skipif(not (ARTIFACTS / "subject-dog.jpg").is_file(), reason="sample photos not present")
def test_real_features_tell_a_reframed_photo_from_a_different_subject():
    embedder = embedding.shared()
    with Image.open(ARTIFACTS / "subject-dog.jpg") as dog, Image.open(ARTIFACTS / "subject-bus.jpg") as bus:
        width, height = dog.size
        reframed = dog.crop((width // 20, height // 20, width, height))
        original, shifted, other = (embedder.vector(i) for i in (dog, reframed, bus))
    assert float(original @ shifted) > 0.9
    assert float(original @ other) < similarity_floor(24)
