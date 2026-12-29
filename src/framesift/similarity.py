"""Deterministic grouping of similar photos.

Photos with a capture time and a content feature (see ``embedding``) are grouped as
shooting sequences: in time order, a photo joins a recent group when it resembles both
that group's latest photo and the group as a whole. Bursts of a small subject on a
plain sky then stay together, and look-alike frames taken far apart stay apart.

Other photos use the hash measurements: ``distance`` is a conservative 0..64
dissimilarity score, not a metric or a probability, and each photo is compared only
with group representatives whose pHash is within the threshold; candidates come from a
vectorised Hamming sweep, never from an all-pairs distance matrix.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .embedding import decode as _decode_vector

# A photo may continue a group whose latest photo was taken at most this long before it.
SEQUENCE_WINDOW = 30.0


def similarity_floor(threshold: int) -> float:
    """Minimum cosine similarity of content features for a tolerance of 0..24 (12 -> 0.80)."""
    return 0.92 - 0.01 * threshold


def capture_time(record: dict) -> float | None:
    """EXIF capture time in seconds (camera clock, no time zone), or None when absent."""
    value = (record.get("metadata") or {}).get("拍摄时间")
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.strptime(value.strip()[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return (moment - datetime(1970, 1, 1)).total_seconds()


def shooting_order(record: dict) -> tuple:
    """Sort key for reviewing in the order of shooting; photos without a capture time come last.

    EXIF times have one-second resolution, so file numbering orders the frames of a burst.
    """
    moment = capture_time(record)
    return (moment is None, moment or 0.0, str(record.get("primary") or "").casefold(), record["id"])


def _hash(value: object) -> int:
    if not isinstance(value, str) or len(value) != 16:
        raise ValueError("hashes must contain exactly 16 hexadecimal digits")
    if any(c not in "0123456789abcdefABCDEF" for c in value):
        raise ValueError("hashes must contain exactly 16 hexadecimal digits")
    return int(value, 16)


@dataclass(frozen=True)
class _Features:
    phash: int
    dhash: int
    histogram: np.ndarray
    mean: float
    spread: float
    aspect: float


def _features(analysis: dict) -> _Features:
    histogram = np.asarray(analysis["histogram"], dtype=np.float64)
    luma = np.asarray(analysis["luma_histogram"], dtype=np.float64)
    if (
        histogram.shape != (48,)
        or luma.shape != (256,)
        or not np.all(np.isfinite(histogram))
        or not np.all(np.isfinite(luma))
        or np.any(histogram < 0)
        or np.any(luma < 0)
        or histogram.sum() <= 0
        or luma.sum() <= 0
    ):
        raise ValueError("histograms must be finite nonnegative 48/256-bin vectors")
    # Store square roots once: every comparison then needs only a dot product (Hellinger form).
    histogram = np.sqrt(histogram / histogram.sum())
    luma = luma / luma.sum()
    levels = np.arange(256)
    average = float(luma @ levels)
    spread = float(np.sqrt(luma @ np.square(levels - average)))
    mean = float(analysis["mean_luma"])
    width, height = float(analysis["width"]), float(analysis["height"])
    if (
        not all(math.isfinite(v) for v in (mean, width, height))
        or not 0 <= mean <= 255
        or width <= 0
        or height <= 0
    ):
        raise ValueError("invalid mean_luma or image dimensions")
    return _Features(
        _hash(analysis["phash"]), _hash(analysis["dhash"]), histogram, mean, spread, width / height
    )


def _distance(a: _Features, b: _Features) -> float:
    ph = (a.phash ^ b.phash).bit_count()
    dh = (a.dhash ^ b.dhash).bit_count()
    # Hellinger distance is bounded, symmetric, and independent of image size.
    difference = a.histogram - b.histogram
    color = math.sqrt(float(difference @ difference) / 2)
    aspect = min(64.0, 128 * abs(math.log(a.aspect / b.aspect)))
    if min(a.spread, b.spread) < 6:
        # Flat scenes share structural hashes. Require almost identical color
        # and brightness instead of trusting a pHash collision.
        if color > 0.05 or abs(a.mean - b.mean) > 2 or ph != 0 or dh != 0:
            return 64.0
        return min(64.0, max(aspect, color * 64, abs(a.mean - b.mean) * 8))
    return min(64.0, max(float(ph), dh * 0.8, color * 32, aspect))


def distance(a: dict, b: dict) -> float:
    """Compare two analysis dictionaries; lower means more similar (0..64).

    Uses pHash Hamming distance, 0.8*dHash Hamming distance, 32*RGB Hellinger
    distance and aspect-ratio difference, taking their maximum. Flat images
    receive a stricter color/brightness gate. Invalid features raise ValueError
    (missing required dictionary fields raise KeyError).
    """
    return float(_distance(_features(a), _features(b)))


class _Cancelled(Exception):
    pass


class _HammingIndex:
    """Representative pHashes in one NumPy array, scanned with vectorised popcounts.

    A 12-bit radius covers most of a 64-bit Hamming space, where a BK-tree visits
    most nodes one Python step at a time. A linear XOR/popcount sweep returns the
    same candidate set in index order and stays fast as the library grows.
    """

    def __init__(self) -> None:
        self._keys = np.empty(64, dtype=np.uint64)
        self._size = 0

    def add(self, key: int) -> None:
        if self._size == len(self._keys):
            self._keys = np.concatenate((self._keys, np.empty_like(self._keys)))
        self._keys[self._size] = key
        self._size += 1

    def candidates(self, key: int, radius: int) -> np.ndarray:
        distances = np.bitwise_count(self._keys[: self._size] ^ np.uint64(key))
        return np.flatnonzero(distances <= radius)


def _default_vector(item: dict) -> np.ndarray | None:
    return _decode_vector(item.get("embedding"))


def group_similar(
    items: list[dict],
    threshold: int = 12,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
    feature: Callable[[dict], _Features] | None = None,
    vector: Callable[[dict], np.ndarray | None] | None = None,
) -> list[list[str]]:
    """Group IDs of similar photos. Threshold is an integer 0..24 inclusive (higher is looser).

    IDs must be unique strings. Units of identical nonempty ``pixel_digest`` are
    joined first, even at threshold zero; a unit's smallest ID supplies its data.

    Units with a capture time and a content feature are visited in (time, ``primary``
    path, ID) order: EXIF times have one-second resolution and file numbering orders a burst.
    A unit joins the open group, among those whose latest unit is at most
    ``SEQUENCE_WINDOW`` seconds older, that is most similar to the group's mean
    feature, provided the cosine similarity both to that mean and to the group's
    latest unit reaches ``similarity_floor(threshold)``; otherwise it starts a group.

    Other units are compared with fixed group representatives, without transitive
    chaining: processed in ID order, the closest representative within the hash
    ``distance`` threshold wins, ties broken by ID. The two kinds never share a group.

    Returned groups/members are lexicographically ordered; singletons are
    omitted. Cancellation returns only groups formed so far (possibly empty),
    never an exception. Progress reports (processed input items, total), starts
    at (0, total), and reaches total only on normal completion. Callbacks may
    raise their own exceptions. Inputs are never mutated. ``feature`` and ``vector``
    may supply caching equivalents of ``_features(item["analysis"])`` and the
    decoded ``item["embedding"]``.
    """
    if isinstance(threshold, bool) or not isinstance(threshold, int) or not 0 <= threshold <= 24:
        raise ValueError("threshold must be an integer between 0 and 24")

    def check() -> None:
        if cancelled is not None and cancelled():
            raise _Cancelled

    groups: list[list[str]] = []
    features: list[_Features] = []
    total = len(items)
    if progress is not None:
        progress(0, total)
    try:
        units: dict[tuple[str, str], list[dict]] = {}
        seen: set[str] = set()
        for item in items:
            check()
            identifier = item["id"]
            if not isinstance(identifier, str) or identifier in seen:
                raise ValueError("item ids must be unique strings")
            seen.add(identifier)
            digest = item.get("pixel_digest")
            if digest is not None and not isinstance(digest, str):
                raise ValueError("pixel_digest must be a string or None")
            key = ("digest", digest) if digest else ("id", identifier)
            units.setdefault(key, []).append(item)
        ordered = []
        for unit in units.values():
            check()
            unit.sort(key=lambda item: item["id"])
            ordered.append(unit)
        ordered.sort(key=lambda unit: unit[0]["id"])
        vector_of = vector or _default_vector
        sequenced: list[tuple[float, str, str, np.ndarray, list[dict]]] = []
        hashed: list[list[dict]] = []
        for unit in ordered:
            check()
            moment = capture_time(unit[0])
            content = vector_of(unit[0]) if moment is not None else None
            if content is None:
                hashed.append(unit)
            else:
                # EXIF times have one-second resolution; within a second the camera's file
                # numbering gives the shooting order.
                name = str(unit[0].get("primary") or "").casefold()
                sequenced.append((moment, name, unit[0]["id"], content, unit))
        sequenced.sort(key=lambda entry: entry[:3])

        processed = 0
        floor = similarity_floor(threshold)
        # Open sequence groups: [ids, summed feature, latest feature, latest time].
        open_groups: list[list] = []
        for moment, _, _, content, unit in sequenced:
            check()
            open_groups = [g for g in open_groups if moment - g[3] <= SEQUENCE_WINDOW]
            chosen: tuple[float, int] | None = None
            for position, (_, total_vector, latest, _) in enumerate(open_groups):
                centre = float(content @ total_vector) / float(np.linalg.norm(total_vector))
                if centre >= floor and float(content @ latest) >= floor:
                    if chosen is None or centre > chosen[0]:
                        chosen = (centre, position)
            identifiers = [item["id"] for item in unit]
            if chosen is None:
                group = [identifiers, content.astype(np.float64), content, moment]
                groups.append(identifiers)
                open_groups.append(group)
            else:
                group = open_groups[chosen[1]]
                group[0].extend(identifiers)
                group[1] = group[1] + content
                group[2], group[3] = content, moment
            processed += len(unit)
            if progress is not None:
                progress(processed, total)

        hash_groups: list[list[str]] = []
        index_of_keys = _HammingIndex()
        for unit in hashed:
            check()
            parsed = feature(unit[0]) if feature is not None else _features(unit[0]["analysis"])
            best: tuple[float, str, int] | None = None
            for index in index_of_keys.candidates(parsed.phash, threshold).tolist():
                check()
                score = _distance(parsed, features[index])
                if score <= threshold:
                    candidate = (score, hash_groups[index][0], index)
                    if best is None or candidate < best:
                        best = candidate
            check()
            identifiers = [item["id"] for item in unit]
            if best is None:
                index_of_keys.add(parsed.phash)
                hash_groups.append(identifiers)
                groups.append(identifiers)
                features.append(parsed)
            else:
                hash_groups[best[2]].extend(identifiers)
            processed += len(unit)
            if progress is not None:
                progress(processed, total)
    except _Cancelled:
        pass
    return sorted((sorted(group) for group in groups if len(group) >= 2), key=lambda group: group[0])
