from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path

from . import i18n
from .i18n import say, tr

SMOKE_TICKS = 240  # 500 ms ticks before a smoke test cancels the scan (2 minutes)
STOP_TICKS = 60  # further ticks allowed for the cancelled scan to wind down


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameShift · offline native photo comparison")
    parser.add_argument("folder", nargs="?", help="Open and scan this photo directory")
    parser.add_argument("--data-dir", type=Path, help="Keep database and caches in this separate directory")
    parser.add_argument("--smoke-test", action="store_true", help="Run a short offscreen startup check")
    parser.add_argument("--mode", choices=("fast", "balanced", "precise"), help="Initial scan mode")
    parser.add_argument("--screenshot", type=Path, help="Save a screenshot outside the photo directory")
    parser.add_argument("--install-update", type=Path, help=argparse.SUPPRESS)  # see installer.py
    parser.add_argument("--appearance", choices=("system", "light", "dark"),
                        help="Window appearance for this run (default: the one chosen in Settings)")
    parser.add_argument("--language", choices=("system", *i18n.LANGUAGES),
                        help="Interface language for this run (default: the one chosen in Settings)")
    options = parser.parse_args(argv)
    if options.install_update:
        from . import installer

        return installer.main(options.install_update)
    i18n.use(i18n.resolve(options.language))
    if options.data_dir:
        os.environ["FRAMESHIFT_DATA_DIR"] = str(options.data_dir.resolve())
    if options.folder:
        from .storage import data_directory, inside

        photo_root = Path(options.folder).resolve()
        cache_root = data_directory()
        if inside(cache_root, photo_root) or inside(photo_root, cache_root):
            parser.error(tr("照片目录与数据目录不能相互包含；请指定独立的 --data-dir。"))
        if options.screenshot and inside(options.screenshot.resolve(), photo_root):
            parser.error(tr("截图不能保存在照片目录内。"))
    if options.screenshot:
        from .storage import data_directory, inside

        if options.screenshot.exists():
            parser.error(tr("截图文件已存在，请换一个文件名：{0}", options.screenshot))
        if inside(options.screenshot.resolve(), data_directory()):
            parser.error(tr("截图不能保存在数据目录内。"))
    if options.smoke_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from . import theme
    from .app import MainWindow, reopen
    from .desktop import FolderOpener, install_translation
    from .settings import apply_appearance
    from .storage import Store

    application = QApplication(sys.argv[:1])
    application.setApplicationName("FrameShift")
    application.setOrganizationName("FrameShift")
    application.setWindowIcon(QIcon(str(Path(__file__).parent / "resources" / "frameshift.png")))
    opener = FolderOpener(application)
    theme.install(application)
    try:
        store = Store()
        i18n.use(i18n.resolve(options.language, store.get_setting("language")))
        install_translation(application, i18n.current())
        apply_appearance(options.appearance or store.get_setting("appearance", "system"))
        window = MainWindow(store)
    except Exception as exc:
        if options.smoke_test:
            raise
        QMessageBox.critical(None, tr("FrameShift 无法启动"), say(str(exc)))
        return 1
    window.show()

    def switch_language():
        nonlocal window
        i18n.use(i18n.resolve(window.store.get_setting("language")))
        install_translation(application, i18n.current())
        window = reopen(window)
        window.languageChanged.connect(switch_language, Qt.ConnectionType.QueuedConnection)
        opener.connect_handler(window.open_external_folder)

    window.languageChanged.connect(switch_language, Qt.ConnectionType.QueuedConnection)
    opener.connect_handler(window.open_external_folder)
    if options.mode:
        window.set_mode(options.mode)
    if options.folder:
        try:
            window.set_root(Path(options.folder))
            QTimer.singleShot(0, window.start_scan)
        except Exception as exc:
            if options.smoke_test:
                raise
            QMessageBox.warning(window, tr("无法打开照片文件夹"), say(str(exc)))
    if not options.smoke_test:
        QTimer.singleShot(0, window.start_updates)
    elapsed = 0
    timed_out = False
    timer = QTimer()
    if options.smoke_test:

        def finish(code: int):
            timer.stop()
            window.close()
            application.exit(code)

        def finish_check():
            # A slot that raises is only logged by Qt and the timer keeps firing, so any
            # failure here must end the run itself or the check never exits.
            nonlocal elapsed, timed_out
            elapsed += 1
            try:
                if not window.busy and not window.jobs and window.cache.idle():
                    if options.screenshot:
                        window.store.assert_export_safe(options.screenshot)
                        options.screenshot.parent.mkdir(parents=True, exist_ok=True)
                        if not window.grab().save(str(options.screenshot)):
                            raise OSError(f"Cannot save screenshot: {options.screenshot}")
                    finish(1 if window.errors or timed_out else 0)
                elif elapsed > SMOKE_TICKS + STOP_TICKS:
                    print("smoke test: scan did not stop after cancelling", file=sys.stderr)
                    finish(1)
                elif elapsed > SMOKE_TICKS and not timed_out:
                    timed_out = True
                    window.stop()
            except Exception:
                traceback.print_exc()
                finish(1)

        timer.timeout.connect(finish_check)
        timer.start(500)
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
