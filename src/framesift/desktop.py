"""Small desktop-integration helpers, mostly for macOS conventions."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QLibraryInfo, QObject, QTimer, QTranslator

MACOS = sys.platform == "darwin"


def keys(text: str, macos: bool = MACOS) -> str:
    """Show shortcuts the way the platform writes them: Ctrl+Alt+S becomes ⌥⌘S on macOS.

    Qt already maps "Ctrl" in key sequences to the Command key, so only the wording differs.
    """
    if not macos:
        return text
    text = re.sub(r"Ctrl[+＋]Alt[+＋]", "⌥⌘", text)
    text = re.sub(r"Ctrl[+＋]", "⌘", text)
    text = re.sub(r"Alt[+＋]", "⌥", text)
    return text.replace("Ctrl", "⌘").replace("F1", "⌘?")


_translators: list[QTranslator] = []


def install_translation(application, language: str) -> None:
    """Match what Qt itself provides (application menu, dialog buttons) to the interface."""
    # Only translators without Python code: Qt also asks them in the threads that read images,
    # where waiting for the interpreter can block two threads for good.
    while _translators:
        application.removeTranslator(_translators.pop())
    translator = QTranslator(application)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if language == "zh" and translator.load("qtbase_zh_CN", folder):
        _translators.append(translator)
    # Qt still names the application menu's item "Preferences"; macOS 13 renamed it.
    menu = QTranslator(application)
    if menu.load(f"menu_{language}.qm", str(Path(__file__).parent / "resources")):
        _translators.append(menu)  # asked first, because it is installed last
    for installed in _translators:
        application.installTranslator(installed)


class FolderOpener(QObject):
    """Receive folders dropped on the Dock icon or opened with the app from Finder.

    macOS sends these as events, not arguments, and may do so before the window exists.
    """

    def __init__(self, application):
        super().__init__(application)
        self._handler: Callable[[Path], None] | None = None
        self._pending: Path | None = None
        application.installEventFilter(self)

    def connect_handler(self, handler: Callable[[Path], None]) -> None:
        self._handler = handler
        if self._pending is not None:
            folder, self._pending = self._pending, None
            QTimer.singleShot(0, lambda: handler(folder))

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.FileOpen:
            return False
        folder = Path(event.file()) if event.file() else None
        if folder is None or not folder.is_dir():
            return False
        if self._handler is None:
            self._pending = folder
        else:
            # Leave the event handler first: opening a folder may show a dialog.
            QTimer.singleShot(0, lambda: self._handler(folder))
        return True
