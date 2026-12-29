"""Groups are reviewed in shooting order although photo IDs are unordered path hashes."""

import pytest

from framesift.culling import first_round
from framesift.library import Filters, Library


def photo(identity, name, time):
    return {
        "id": identity, "primary": f"/photos/{name}", "analysis": {}, "subject": {"primary": "人物", "action": ""},
        "metadata": {"拍摄时间": f"2026:05:01 {time}"} if time else {},
    }


RECORDS = [
    photo("f", "DSC01.JPG", "09:00:00"), photo("b", "DSC02.JPG", "09:00:00"),
    photo("a", "DSC50.JPG", "10:00:00"), photo("e", "DSC51.JPG", "10:00:01"),
    photo("d", "a.jpg", None), photo("c", "b.jpg", None),
]
STORED = [["a", "e"], ["b", "f"], ["c", "d"]]  # as grouping returns them and as older versions saved them
EXPECTED = [["f", "b"], ["a", "e"], ["d", "c"]]


@pytest.mark.parametrize("groups_first", [True, False])
def test_groups_and_members_follow_capture_time_then_file_name(groups_first):
    library = Library()
    steps = [lambda: library.set_groups(STORED), lambda: library.set_records(list(reversed(RECORDS)))]
    for step in steps if groups_first else reversed(steps):
        step()
    assert library.groups == EXPECTED
    sections = library.sections("similar", Filters())
    assert [s.representative for s in sections] == ["f", "a", "d"]
    assert [s.title for s in sections] == ["相似组 01", "相似组 02", "相似组 03"]
    assert [s.representative for s in library.sections("subject:人物", Filters()) if s.is_group] == ["f", "a", "d"]


def test_merging_and_splitting_keep_the_order():
    library = Library()
    library.set_records(RECORDS)
    library.set_groups(STORED)
    library.merge(["e", "f"])
    assert library.groups == [["f", "e"], ["d", "c"]]
    library.split(["e"])
    assert library.groups == [["d", "c"]]


def test_capture_time_sort():
    library = Library()
    library.set_records(list(reversed(RECORDS)))
    (section,) = library.sections("all", Filters(sort="time"))
    assert section.ids == ["f", "b", "a", "e", "d", "c"]


def test_picking_starts_with_the_earliest_photos():
    library = Library()
    library.set_records(RECORDS)
    library.set_groups([["a", "e", "b", "f", "c"]])
    (section,) = library.sections("similar", Filters(sort="time"))
    assert first_round(section.ids, library.by_id.get, set())[0] == ["f", "b", "a", "e"]
