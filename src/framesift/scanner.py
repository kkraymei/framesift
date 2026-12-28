"""Parallel, cache-aware library scan. Photos are only ever opened for reading.

Decoding, measuring and subject detection release the GIL (libjpeg, Pillow
resampling, OpenCV, NumPy and ONNX Runtime), so a small thread pool scales across
CPU cores without the pickling and memory cost of worker processes. Results are
consumed in discovery order on the calling thread, which alone touches the
database and the thumbnail folder; workers return thumbnail bytes in memory, so a
cancelled scan never leaves half-written files behind.

A scan can also run in two stages. ``scan(defer=True)`` only does what browsing and
grouping need (preview, measurements, grouping features) and marks its records
``deferred``; ``complete`` then adds subjects, faces, composition and the native AF
patch while the photos are already being reviewed. Grouping never uses the second
stage, so groups and their order do not change under the user.
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from . import accel, afpoint, afsharp, appearance, composition, embedding
from .analysis import analyze
from .decoder import Original, decode_asset
from .discovery import discover
from .models import Asset, from_record
from .similarity import shooting_order
from .storage import Store
from .subjects import VERSION, SubjectRecognizer

ANALYSIS_LIMIT = 1280
SAVE_TOGETHER = 64  # unchanged photos saved in one transaction
THUMBNAIL_SIZE = 480

_recognizer_lock = threading.Lock()
_recognizers: dict[object, SubjectRecognizer] = {}


def default_workers() -> int:
    return max(2, min(8, (os.cpu_count() or 2) - 1))


def background_workers() -> int:
    """Fewer threads than the scan, so that photos opened meanwhile still load quickly."""
    return max(1, default_workers() * 3 // 4)


class _Recognizer:
    """Load the shared ONNX recognizer once; a load failure is reported per photo, not retried."""

    def __init__(self):
        self.error: str | None = None

    def get(self) -> SubjectRecognizer:
        if self.error:
            raise RuntimeError(self.error)
        factory = SubjectRecognizer  # resolved at call time so tests can replace it
        with _recognizer_lock:
            key = (factory, accel.enabled())  # switching acceleration needs new sessions
            recognizer = _recognizers.get(key)
            if recognizer is None:
                try:
                    recognizer = factory()
                except Exception as exc:
                    self.error = str(exc)
                    raise
                _recognizers[key] = recognizer
            return recognizer

    def classify(self, image, full=None, af_point=None) -> dict:
        try:
            recognizer = self.get()
            # Keep the original two-argument call when there is no AF evidence, so simple
            # recognizers and test doubles do not need to know about the optional field.
            if af_point is None:
                return recognizer.classify(image, full)
            return recognizer.classify(image, full, af_point=af_point)
        except Exception as exc:
            return {"primary": "待确认", "action": "", "note": str(exc)}


class _Embedder:
    """Shared DINOv2 session for grouping features. A failure leaves the photo without
    features (grouping then uses its hash measurements); it never fails the scan."""

    def __init__(self):
        self.error: str | None = None

    def embed(self, image) -> dict | None:
        if self.error:
            return None
        try:
            embedder = embedding.shared()
        except Exception as exc:
            self.error = str(exc)
            return None
        try:
            return embedder.embed(image)
        except Exception:
            return None


def _thumbnail(image) -> bytes:
    thumb = image.copy()
    thumb.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE), reducing_gap=2.0)
    buffer = io.BytesIO()
    thumb.save(buffer, "JPEG", quality=85, optimize=False)
    return buffer.getvalue()


def _original(asset: Asset, mode: str) -> Original:
    """Memoised unscaled picture in the analysis image's framing. Small-face review and the
    native AF patch share one full decode; the patch alone reads only its neighbourhood."""
    return Original(asset, mode, decode=lambda *args, **kwargs: decode_asset(*args, **kwargs))


def _analyse(
    asset: Asset, fingerprint: str, mode: str, sensitivity: float, recognizer: _Recognizer | None,
    embedder: _Embedder | None = None, defer: bool = False,
):
    record = asset.as_dict()
    try:
        decoded = decode_asset(asset, mode=mode, limit=ANALYSIS_LIMIT)
        result = analyze(decoded.image, sensitivity=sensitivity)
        result.update(decoded.sensor)
        # The camera point is header-only evidence and must be available before the main
        # subject is chosen, since pose and local review follow that choice.
        af = afpoint.safe_analyse(asset)
        original = _original(asset, mode)
        subject = {}
        if recognizer:
            point = (af or {}).get("point")
            if point is None:
                subject = recognizer.classify(decoded.image, original)
            else:
                subject = recognizer.classify(decoded.image, original, af_point=point)
        arrangement = {} if defer else composition.safe_analyse(decoded.image, subject)
        features = embedder.embed(decoded.image) if embedder else None
        thumbnail = _thumbnail(decoded.image)
        point = (af or {}).get("point")
        patch = afsharp.from_original(original, point) if point is not None and not defer else None
        # Canonical preview digest is a decoded-image equality aid, not a file-hash claim.
        digest = hashlib.sha256(decoded.image.tobytes() + str(decoded.image.size).encode()).hexdigest()
        record.update(
            analysis=result,
            subject=subject,
            composition=arrangement,
            af=af,
            source=decoded.source,
            metadata=decoded.metadata,
            warnings=decoded.warnings,
            pixel_digest=digest,
            deferred=defer,
            # Always read from the thumbnail, so a library completed later gets the same values.
            appearance={} if defer else appearance.from_thumbnail(thumbnail, subject),
            error=None,
        )
        if patch is not None:
            record["af_patch"] = patch
        if features is not None:
            record["embedding"] = features
        # Detect files changed by another process while this scan was reading them.
        if asset.fingerprint(mode, sensitivity) != fingerprint:
            raise RuntimeError("照片在读取期间发生变化，请重新扫描。")
        return record, thumbnail
    except Exception as exc:
        record.update(
            error=f"{type(exc).__name__}: {exc}",
            analysis={},
            source="无法读取",
            metadata={},
            thumbnail="",
            warnings=[],
            pixel_digest="",
        )
        return record, None


def _refresh(
    asset: Asset, recognizer: _Recognizer | None, embedder: _Embedder | None, metadata: dict | None = None,
    subject: dict | None = None, compose: bool = False, af: dict | None = None, patch: bool = False,
    mode: str = "balanced", thumbnail: str = "",
) -> dict:
    """Bring a cached record's subject, composition and/or grouping features up to date from
    one decode. ``subject`` is the cached subject, used for the composition when the subject
    itself is not being refreshed. ``mode`` is the scan's decode mode, so refreshed fields are
    read from the same pixels as a fresh scan in that mode.

    Returns only the fields to replace; a preview decode failure updates the subject with its
    note and leaves features, native AF patch and composition absent. ``patch`` measures the
    1:1 AF neighbourhood: alone it skips the preview, and with the recognizer it reuses a
    full decode that small-face review already made; its own read failure is recorded in
    the patch, as in a fresh scan. With ``thumbnail``, the photo's appearance is measured on
    that stored file."""
    updates: dict = {}
    original = None
    decoded = None
    # A stale AF patch alone needs no preview: it reads its 1:1 neighbourhood directly.
    if recognizer or compose or embedder:
        try:
            decoded = decode_asset(asset, mode=mode, limit=ANALYSIS_LIMIT)
        except Exception as exc:
            if recognizer:
                updates["subject"] = {"primary": "待确认", "action": "", "note": str(exc)}
            return updates
    # Cached scans already carry the current AF header; direct callers can omit it.
    if recognizer or patch:
        af = afpoint.safe_analyse(asset) if af is None else af
    if recognizer:
        point = (af or {}).get("point")
        original = _original(asset, mode)
        if point is None:
            updates["subject"] = recognizer.classify(decoded.image, original)
        else:
            updates["subject"] = recognizer.classify(
                decoded.image, original, af_point=point
            )
        # Caches from before a field was read (RAW size, exposure compensation): add what is missing.
        missing = {k: v for k, v in decoded.metadata.items() if metadata is not None and k not in metadata}
        if missing:
            updates["metadata"] = {**metadata, **missing}
    if patch and (af or {}).get("point") is not None:
        original = original or _original(asset, mode)
        updates["af_patch"] = afsharp.from_original(original, af["point"])
    if compose:
        updates["composition"] = composition.safe_analyse(decoded.image, updates.get("subject", subject))
    if embedder:
        features = embedder.embed(decoded.image)
        if features is not None:
            updates["embedding"] = features
    if thumbnail:
        updates["appearance"] = appearance.from_thumbnail(thumbnail, updates.get("subject", subject))
    return updates


def _stale(record: dict, recognize) -> tuple[bool, bool, bool, bool]:
    """Whether a record's (subject, composition, native AF patch, appearance) must be analysed."""
    subject = bool(recognize) and (record.get("subject") or {}).get("version") != VERSION
    # A new subject moves what the composition is read from, so it is redone too.
    layout = subject or (record.get("composition") or {}).get("version") != composition.VERSION
    patch = bool((record.get("af") or {}).get("point")) and not afsharp.current(record)
    return subject, layout, patch, subject or not appearance.current(record)


def _done(value) -> Future:
    future: Future = Future()
    future.set_result(value)
    return future


def rescan_share(
    store: Store, root: Path, records: list[dict], mode: str, sensitivity: float, sample: int = 60,
) -> tuple[float, float]:
    """The estimated shares of known photos the next scan analyses anew and only completes.
    Subjects and compositions do not count: ``complete`` adds them while the window is in use.

    Checks an even sample, as every check asks the disk for a file's size and date."""
    if not records:
        return 0.0, 0.0
    stored = store.fingerprints(root)
    chosen = records[:: -(-len(records) // sample)]
    features = embedding.available()
    fresh = partial = 0
    for record in chosen:
        try:
            same = stored.get(record["id"]) == from_record(record).fingerprint(mode, sensitivity)
        except OSError:
            continue  # gone or unreadable: the scan reports it
        if not same or record.get("error"):
            fresh += 1
        elif features and not embedding.current(record):
            partial += 1
    return fresh / len(chosen), partial / len(chosen)


def scan(
    root: Path,
    data_dir: Path,
    mode: str = "balanced",
    recursive: bool = True,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int, str], None] = lambda *_: None,
    ready: Callable[[dict], None] = lambda _: None,
    sensitivity: float = 1.0,
    workers: int | None = None,
    recognize: bool = True,
    defer: bool = False,
) -> tuple[list[dict], list[str], bool]:
    """Scan ``root``. With ``defer``, records that still need :func:`complete` are marked."""
    cancel = cancel or threading.Event()
    store = Store(data_dir, source_root=root)
    records: list[dict] = []
    errors: list[str] = []
    recognizer = _Recognizer() if recognize and not defer else None
    embedder = _Embedder() if embedding.available() else None
    workers = workers or default_workers()
    try:
        store.register_root(root)
        store.begin_scan(root)
        progress(0, 0, "正在查找照片并配对 RAW＋JPEG…")
        assets = discover(root, recursive, cancel.is_set, errors.append)
        total = len(assets)
        pending: deque[tuple[Asset, str, str, Future]] = deque()
        queue = iter(assets)
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="framesift-scan") as pool:

            def enqueue() -> bool:
                asset = next(queue, None)
                if asset is None:
                    return False
                try:
                    fingerprint = asset.fingerprint(mode, sensitivity)
                    cached = store.cached(asset.id, fingerprint)
                except Exception as exc:
                    fingerprint, cached = "", None
                    failure = asset.as_dict()
                    failure.update(
                        error=f"{type(exc).__name__}: {exc}", analysis={}, source="无法读取",
                        metadata={}, thumbnail="", warnings=[], pixel_digest="",
                    )
                    pending.append((asset, fingerprint, "fresh", _done((failure, None))))
                    return True
                if cached is None:
                    future = pool.submit(_analyse, asset, fingerprint, mode, sensitivity, recognizer, embedder, defer)
                    pending.append((asset, fingerprint, "fresh", future))
                    return True
                if not afpoint.current(cached):
                    # Read from the file header alone: no decode, so it is filled in here.
                    cached["af"] = afpoint.safe_analyse(asset)
                    store.save_fields(asset.id, {"af": cached["af"]})
                stale_features = embedder and not embedder.error and not embedding.current(cached)
                stale_subject, stale_layout, stale_patch, stale_look = _stale(cached, recognize)
                waiting = defer and (stale_subject or stale_layout or stale_patch or stale_look)
                if waiting:
                    stale_subject = stale_layout = stale_patch = stale_look = False
                if bool(cached.get("deferred")) != waiting:
                    cached["deferred"] = waiting
                    store.save_fields(asset.id, {"deferred": waiting})
                if stale_subject or stale_features or stale_layout or stale_patch or stale_look:
                    future = pool.submit(
                        _refresh, asset, recognizer if stale_subject else None,
                        embedder if stale_features else None, cached.get("metadata") or {},
                        cached.get("subject") or {}, stale_layout, cached.get("af") or {}, stale_patch, mode,
                        cached["thumbnail"] if stale_look else "",
                    )
                    pending.append((asset, fingerprint, "refresh", future))
                    cached_by_future[future] = cached
                else:
                    pending.append((asset, fingerprint, "cached", _done(cached)))
                return True

            cached_by_future: dict[Future, dict] = {}
            unchanged: list[dict] = []

            def report(record: dict) -> None:
                records.append(record)
                progress(len(records), total, Path(record["primary"]).name)
                ready(record)

            def save_unchanged() -> None:
                # An open transaction keeps the window from saving marks, so each one stays short.
                with store.batch():
                    for record in unchanged:
                        store.associate(root, record["id"])
                for record in unchanged:
                    report(record)
                unchanged.clear()

            window = workers * 2
            while len(pending) < window and enqueue():
                pass
            while pending and not cancel.is_set():
                asset, fingerprint, kind, future = pending.popleft()
                if kind == "cached":
                    unchanged.append(future.result())
                    if len(unchanged) >= SAVE_TOGETHER:
                        save_unchanged()
                    enqueue()
                    continue
                save_unchanged()  # results appear in order, and none waits for a slow photo
                outcome = future.result()
                if kind == "fresh":
                    record, thumbnail = outcome
                    if thumbnail is not None:
                        path = store.thumbnails / f"{asset.id}-{fingerprint[:16]}.jpg"
                        path.write_bytes(thumbnail)
                        record["thumbnail"] = str(path)
                    if record.get("error"):
                        errors.append(f"{asset.primary.name}: {record['error']}")
                    store.save(root, fingerprint, record)
                elif kind == "refresh":
                    record = cached_by_future.pop(future)
                    record.update(outcome)
                    if outcome:
                        store.save_fields(asset.id, outcome)
                    store.associate(root, asset.id)
                report(record)
                if not cancel.is_set():
                    enqueue()
            save_unchanged()
            for *_, future in pending:
                future.cancel()
        stopped = cancel.is_set()
        progress(len(records), total, "扫描已取消，已完成结果已保存" if stopped else "扫描完成")
        return records, errors, stopped
    finally:
        store.close()


def complete(
    data_dir: Path,
    records: list[dict],
    mode: str = "balanced",
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] = lambda *_: None,
    ready: Callable[[str, dict], None] = lambda *_: None,
    workers: int | None = None,
    recognize: bool = True,
) -> tuple[list[str], int]:
    """Second stage of a deferred scan: analyse what ``records`` lack, in shooting order.

    ``ready`` receives each photo's ID and only its new fields, already stored, so marks made
    in the meantime are never overwritten. Photos that cannot be reached (an unplugged disk)
    stay marked for the next time. Returns the errors and how many photos remain.
    """
    cancel = cancel or threading.Event()
    recognizer = _Recognizer() if recognize else None
    queue = deque(sorted(
        (r for r in records if not r.get("error") and (r.get("deferred") or any(_stale(r, recognize)))),
        key=shooting_order,
    ))
    total, finished = len(queue), 0
    errors: list[str] = []
    workers = workers or background_workers()
    store = Store(data_dir)

    def work(record: dict) -> dict | None:
        asset = from_record(record)
        if cancel.is_set() or not asset.primary.is_file():
            return None
        subject, layout, patch, look = _stale(record, recognize)
        fields: dict = {}
        if subject or layout or patch or look:
            fields = _refresh(
                asset, recognizer if subject else None, None, record.get("metadata") or {}, record.get("subject") or {},
                layout, record.get("af") or {}, patch, mode, record.get("thumbnail", "") if look else "",
            )
            if not asset.primary.is_file():
                return None
        return {**fields, "deferred": False}

    try:
        progress(0, total)
        pending: deque[tuple[dict, Future]] = deque()
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="framesift-complete") as pool:
            while pending or (queue and not cancel.is_set()):
                while queue and len(pending) < workers * 2 and not cancel.is_set():
                    record = queue.popleft()
                    pending.append((record, pool.submit(work, record)))
                if not pending:
                    break
                record, future = pending.popleft()
                # Once stopped, only photos already being analysed are finished and kept.
                if cancel.is_set() and future.cancel():
                    continue
                try:
                    fields = future.result()
                except Exception as exc:
                    errors.append(f"{Path(record['primary']).name}: {type(exc).__name__}: {exc}")
                    fields = {"deferred": False}
                if fields is not None:
                    store.save_fields(record["id"], fields)
                    finished += 1
                    ready(record["id"], fields)
                    progress(finished, total)
        return errors, total - finished
    finally:
        store.close()


def complete_root(root: Path, data_dir: Path, **options) -> tuple[list[str], int]:
    """:func:`complete` for the photos of ``root`` that a deferred scan has marked."""
    store = Store(data_dir)
    try:
        records = [record for record in store.records(root) if record.get("deferred")]
    finally:
        store.close()
    return complete(data_dir, records, **options)
