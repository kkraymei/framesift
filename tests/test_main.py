import os
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src"


def run_smoke(tmp_path, *extra, timeout=90):
    photos = tmp_path / "photos"
    photos.mkdir(exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(SOURCE), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "frameshift", str(photos), "--data-dir", str(tmp_path / "data"), "--smoke-test", *extra],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )


def test_smoke_test_saves_screenshot(tmp_path):
    shot = tmp_path / "out" / "shot.png"
    result = run_smoke(tmp_path, "--screenshot", str(shot))
    assert result.returncode == 0, result.stderr
    assert shot.is_file()


def test_existing_screenshot_is_refused_before_start(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"keep")
    result = run_smoke(tmp_path, "--screenshot", str(shot))
    assert result.returncode == 2
    assert "截图文件已存在" in result.stderr
    assert shot.read_bytes() == b"keep"


def test_screenshot_inside_data_directory_is_refused(tmp_path):
    result = run_smoke(tmp_path, "--screenshot", str(tmp_path / "data" / "shot.png"))
    assert result.returncode == 2
    assert "数据目录" in result.stderr


def test_failure_while_finishing_exits_instead_of_hanging(tmp_path):
    # The screenshot folder cannot be created because a file has that name, so the
    # failure happens inside the event loop; before the fix this retried forever.
    blocker = tmp_path / "blocker"
    blocker.write_text("file, not a folder")
    result = run_smoke(tmp_path, "--screenshot", str(blocker / "shot.png"))
    assert result.returncode == 1
    assert "Traceback" in result.stderr


CLOSE_WHILE_BUSY = """
import sys, time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from frameshift.app import MainWindow
from frameshift.storage import Store

application = QApplication([])
window = MainWindow(Store(Path(sys.argv[1])))
window.show()

def close_during_job():
    window._submit(lambda _signals: time.sleep(1), lambda _result: None)
    QTimer.singleShot(200, window.close)

QTimer.singleShot(100, close_during_job)
QTimer.singleShot(15000, lambda: application.exit(99))  # watchdog: still running
sys.exit(application.exec())
"""


def test_closing_while_a_job_runs_still_quits(tmp_path):
    # The window hides until the job ends; the deferred close must then end the process.
    env = dict(os.environ, PYTHONPATH=str(SOURCE), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    result = subprocess.run(
        [sys.executable, "-c", CLOSE_WHILE_BUSY, str(tmp_path / "data")],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stderr
