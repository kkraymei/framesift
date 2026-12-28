"""Round-by-round picking rules, without any interface."""

from __future__ import annotations

import pytest

from frameshift.culling import DONE, NEW, REVIEW, STARTED, Pass, decide, first_round, next_round, tally


def photos(count, **marks):
    return {f"p{n}": {"id": f"p{n}", "mark": marks.get(f"p{n}", "")} for n in range(1, count + 1)}


def play(records, choose):
    """Keep ``choose(round)`` until nothing is left. Returns the rounds that were shown."""
    provisional, scope = set(), list(records)
    ids, _ = first_round(scope, records.get, provisional)
    run, rounds = Pass(scope), []
    while ids:
        run.include(ids)
        rounds.append(ids)
        choice = decide(choose(ids), ids, records.get, provisional)
        records[choice.keep]["mark"] = "keep"
        provisional.add(choice.keep)
        for identity in choice.ignore:
            records[identity]["mark"] = "ignore"
            provisional.discard(identity)
        run.winner = choice.keep
        ids, _ = next_round(run, records.get, ids, provisional)
    return rounds


@pytest.mark.parametrize(("count", "sizes"), [(1, [1]), (4, [4]), (5, [4, 2]), (8, [4, 4, 2])])
@pytest.mark.parametrize("best", ["first", "last"])
def test_one_photo_is_kept_and_every_photo_is_shown(count, sizes, best):
    records = photos(count)
    rounds = play(records, lambda ids: ids[0] if best == "first" else ids[-1])
    assert [len(r) for r in rounds] == sizes
    assert {i for r in rounds for i in r} == set(records)
    result = tally(records, records.get)
    assert (result.keep, result.ignore, result.unmarked) == (1, count - 1, 0)
    assert result.state == DONE


def test_a_decision_leaves_unseen_photos_and_marks_set_by_hand_alone():
    records = photos(8, p2="keep", p3="review", p4="ignore")
    choice = decide("p1", ["p1", "p2", "p3", "p4"], records.get, set())
    assert choice.ignore == ["p4"] and choice.protected == ["p2", "p3"]
    # A photo kept in an earlier round gives way to a better one.
    choice = decide("p1", ["p1", "p2", "p3", "p4"], records.get, {"p2"})
    assert choice.ignore == ["p2", "p4"] and choice.protected == ["p3"]


def test_next_round_prefers_photos_not_looked_at():
    records = photos(7)
    run = Pass(list(records))
    run.include(["p1", "p2", "p3", "p4"])  # looked at, nothing marked
    ids, candidate = next_round(run, records.get, ["p1", "p2", "p3", "p4"], set())
    assert ids == ["p5", "p6", "p7"] and candidate is None
    run.include(ids)
    ids, _ = next_round(run, records.get, ids, set())
    assert ids == ["p1", "p2", "p3", "p4"], "skipped photos come back instead of being forgotten"


def test_resuming_starts_from_the_photo_kept_so_far():
    records = photos(8, p2="keep", p1="ignore", p3="ignore", p4="ignore")
    assert first_round(list(records), records.get, {"p2"}) == (["p2", "p5", "p6", "p7"], "p2")
    assert first_round(list(records), records.get, {"p2"}, "p6") == (["p6", "p2", "p5", "p7"], "p6")
    # Kept by hand: not up for replacement, so it does not take a place.
    assert first_round(list(records), records.get, set()) == (["p5", "p6", "p7", "p8"], None)


def test_states():
    lookup = photos(4, p1="keep", p2="review", p3="ignore").get
    assert tally(["p4"], lookup).state == NEW
    assert tally(["p1", "p4"], lookup).state == STARTED
    assert tally(["p1", "p2"], lookup).state == REVIEW
    assert tally(["p1", "p3"], lookup).state == DONE
    assert tally(["p1", "p2", "p3", "p4", "gone"], lookup).total == 4
