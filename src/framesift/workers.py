from __future__ import annotations

import traceback
from collections.abc import Callable

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


class Signals(QObject):
    result = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)
    item = Signal(object)
    items = Signal(list)
    finished = Signal()


class Job(QRunnable):
    def __init__(self, function: Callable):
        super().__init__()
        self.function = function
        self.signals = Signals()

    @Slot()
    def run(self):
        try:
            self.signals.result.emit(self.function(self.signals))
        except Exception:
            self.signals.failed.emit(traceback.format_exc())
        finally:
            self.signals.finished.emit()
