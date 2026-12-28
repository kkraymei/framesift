"""Asynchronous, size-bucketed thumbnail cache for the gallery and filmstrip.

Image files are decoded and scaled on worker threads (QImage is thread-safe);
only the cheap QImage→QPixmap conversion happens on the GUI thread. Painting never
blocks on disk: callers get ``None`` and are notified via ``ready`` when loaded.
"""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap

_BUCKETS = (96, 160, 240, 320, 480)


def bucket(size: int) -> int:
    return next((value for value in _BUCKETS if value >= size), _BUCKETS[-1])


class _Signals(QObject):
    loaded = Signal(str, int, QImage)


class _Load(QRunnable):
    def __init__(self, path: str, size: int, signals: _Signals):
        super().__init__()
        self.path, self.size, self.signals = path, size, signals
        self.setAutoDelete(True)

    @Slot()
    def run(self):
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)
        original = reader.size()
        if original.isValid() and max(original.width(), original.height()) > self.size:
            reader.setScaledSize(original.scaled(self.size, self.size, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if not image.isNull() and max(image.width(), image.height()) > self.size:
            image = image.scaled(
                self.size, self.size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        self.signals.loaded.emit(self.path, self.size, image)


class ThumbnailCache(QObject):
    ready = Signal(str)

    def __init__(self, capacity: int = 900, parent=None):
        super().__init__(parent)
        self.capacity = capacity
        self._pixmaps: OrderedDict[tuple[str, int], QPixmap] = OrderedDict()
        self._pending: set[tuple[str, int]] = set()
        self._failed: set[str] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        self._signals = _Signals()
        self._signals.loaded.connect(self._loaded, Qt.ConnectionType.QueuedConnection)

    def get(self, path: str, size: int) -> QPixmap | None:
        """Return a cached pixmap whose longest side is at least ``size`` device pixels."""
        if not path or path in self._failed:
            return None
        wanted = bucket(size)
        for candidate in _BUCKETS[_BUCKETS.index(wanted):]:
            pixmap = self._pixmaps.get((path, candidate))
            if pixmap is not None:
                self._pixmaps.move_to_end((path, candidate))
                return pixmap
        key = (path, wanted)
        if key not in self._pending:
            self._pending.add(key)
            self._pool.start(_Load(path, wanted, self._signals))
        # A smaller cached version is a better placeholder than nothing.
        for candidate in reversed(_BUCKETS[: _BUCKETS.index(wanted)]):
            pixmap = self._pixmaps.get((path, candidate))
            if pixmap is not None:
                return pixmap
        return None

    def _loaded(self, path: str, size: int, image: QImage):
        self._pending.discard((path, size))
        if image.isNull():
            self._failed.add(path)
            return
        self._pixmaps[(path, size)] = QPixmap.fromImage(image)
        while len(self._pixmaps) > self.capacity:
            self._pixmaps.popitem(last=False)
        self.ready.emit(path)

    def idle(self) -> bool:
        return not self._pending

    def clear(self):
        self._pixmaps.clear()
        self._failed.clear()
