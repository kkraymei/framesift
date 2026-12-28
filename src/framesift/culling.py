"""Qt-free rules for picking photos round by round.

One round shows up to four photos. Keeping one ignores only the others *on screen*; photos of
the group that have not been shown stay unmarked and come up in the next round against the
photo kept so far. A photo kept this way is "provisional": a better one replaces it. Marks the
photographer set by hand are never changed by a round unless that is asked for.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

ROUND = 4  # photos compared at once

NEW, STARTED, REVIEW, DONE = "new", "started", "review", "done"


@dataclass(frozen=True)
class Tally:
    """How far a set of photos has been marked."""

    keep: int = 0
    review: int = 0
    ignore: int = 0
    unmarked: int = 0

    @property
    def total(self) -> int:
        return self.keep + self.review + self.ignore + self.unmarked

    @property
    def marked(self) -> int:
        return self.total - self.unmarked

    @property
    def state(self) -> str:
        if self.unmarked:
            return STARTED if self.marked else NEW
        return REVIEW if self.review else DONE


def tally(ids: Iterable[str], lookup: Callable[[str], dict | None]) -> Tally:
    counts = {"keep": 0, "review": 0, "ignore": 0, "": 0}
    for identity in ids:
        record = lookup(identity)
        if record is not None:
            counts[record.get("mark") or ""] += 1
    return Tally(counts["keep"], counts["review"], counts["ignore"], counts[""])


@dataclass(frozen=True)
class Decision:
    """What keeping one photo of a round changes."""

    keep: str
    ignore: list[str] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)  # marked by hand, left as they are


@dataclass
class Pass:
    """One run through a group, or through photos selected by hand."""

    scope: list[str]
    group: bool = False
    origin: list[str] = field(default_factory=list)  # selection to return to; empty for groups
    hidden: int = 0  # members of the group that a filter hides, never touched
    seen: set[str] = field(default_factory=set)
    candidate: str | None = None  # kept in an earlier round and compared again in this one
    winner: str | None = None  # kept in the round on screen
    protected: list[str] = field(default_factory=list)  # what the last decision left alone

    def copy(self) -> Pass:
        return replace(self, scope=list(self.scope), origin=list(self.origin), seen=set(self.seen),
                       protected=list(self.protected))

    def include(self, ids: Iterable[str]) -> None:
        """Photos on screen are part of the run, also those added from the filmstrip."""
        self.scope += [i for i in ids if i not in self.scope]
        self.seen.update(ids)


def decide(winner: str, showing: Iterable[str], lookup: Callable[[str], dict | None],
           provisional: set[str]) -> Decision:
    ignore, protected = [], []
    for identity in showing:
        if identity == winner:
            continue
        mark = (lookup(identity) or {}).get("mark") or ""
        chosen = mark in ("keep", "review") and identity not in provisional
        (protected if chosen else ignore).append(identity)
    return Decision(winner, ignore, protected)


def waiting(scope: Iterable[str], lookup: Callable[[str], dict | None], showing: Iterable[str] = (),
            seen: Iterable[str] = ()) -> list[str]:
    """Unmarked photos not on screen; those not looked at yet come first."""
    showing, seen = set(showing), set(seen)
    left = [i for i in scope if i not in showing and (r := lookup(i)) is not None and not r.get("mark")]
    return sorted(left, key=lambda i: i in seen)


def first_round(scope: list[str], lookup: Callable[[str], dict | None], provisional: set[str],
                start: str | None = None) -> tuple[list[str], str | None]:
    """Photos to begin (or resume) with, and the photo the others are measured against."""
    left = waiting(scope, lookup)
    if not left:  # finished: show the result, kept photos first
        rank = {"keep": 0, "review": 1}
        done = sorted(scope, key=lambda i: rank.get((lookup(i) or {}).get("mark"), 2))
        if start in scope:
            done = [start] + [i for i in done if i != start]
        return done[:ROUND], start if start in scope else None
    kept = [i for i in scope if i in provisional and (lookup(i) or {}).get("mark") == "keep"]
    candidate = start if start in scope else (kept[-1] if kept else None)
    lead = [candidate] if candidate else []
    if kept and kept[-1] not in lead:
        lead.append(kept[-1])
    return lead + [i for i in left if i not in lead][:ROUND - len(lead)], candidate


def next_round(run: Pass, lookup: Callable[[str], dict | None], showing: Iterable[str],
               provisional: set[str]) -> tuple[list[str], str | None]:
    """The photo kept so far and the next unmarked ones; empty when only the screen is left."""
    showing = list(showing)
    left = waiting(run.scope, lookup, showing, run.seen)
    if not left:
        return [], None
    kept = [i for i in showing if i in provisional and (lookup(i) or {}).get("mark") == "keep"]
    candidate = run.winner if run.winner in kept else (kept[-1] if kept else None)
    lead = [candidate] if candidate else []
    return lead + left[:ROUND - len(lead)], candidate
