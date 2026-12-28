"""Replace the installed program with a newer version that was downloaded and checked.

A running program cannot replace its own files on Windows, so the *new* version does it:

1. The running version unpacks the download into its data directory and starts the new
   program from there with ``--install-update plan.json``.
2. The new program reports its version in a ``ready`` file. That proves it starts on this
   computer; only then does the running version close.
3. The new program copies itself beside the installed one, swaps the two by renaming, and
   starts the installed copy. If anything fails, the previous files are put back.

Only the files a release contains are replaced; anything else in the program folder stays.
The option name, the plan's keys and the ``ready`` file are the agreement between an old
version and a newer one, so they must stay compatible.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from . import __version__

OPTION = "--install-update"
MACOS = sys.platform == "darwin"
NEW, OLD = ".frameshift-new", ".frameshift-old"  # beside the program, only while it is replaced
PLAN, READY, RESULT, UNPACKED = "plan.json", "ready", "result.json", "unpacked"
EXIT_TIMEOUT = 120.0  # seconds for the previous version to close
RENAME_TIMEOUT = 10.0  # virus scanners may hold fresh files for a moment


class Cancelled(Exception):
    pass


def version_key(text: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", text.strip())
    if not match:
        return None
    numbers = [int(part) for part in match[1].split(".")]
    while numbers and not numbers[-1]:  # 1.0 is the same version as 1.0.0
        numbers.pop()
    return tuple(numbers)


def newer(candidate: str, than: str) -> bool:
    first, second = version_key(candidate), version_key(than)
    return first is not None and second is not None and first > second


def program() -> Path | None:
    """The folder or ``.app`` this build runs from; None when it runs from source."""
    if not getattr(sys, "frozen", False):
        return None
    executable = Path(sys.executable).resolve()
    if MACOS:
        return next((folder for folder in executable.parents if folder.suffix == ".app"), None)
    return executable.parent


def executable(installed: Path) -> Path:
    if installed.suffix == ".app":
        return installed / "Contents" / "MacOS" / "frameshift"
    return installed / ("frameshift.exe" if sys.platform == "win32" else "frameshift")


def holder(installed: Path) -> Path:
    """The folder whose entries are swapped: around an ``.app``, otherwise the program folder."""
    return installed.parent if installed.suffix == ".app" else installed


def asset_name() -> str | None:
    """The release file for this computer, as named by .github/workflows/build.yml."""
    system = {"win32": "windows", "darwin": "macos", "linux": "linux"}.get(sys.platform)
    machine = {"amd64": "X64", "x86_64": "X64", "arm64": "ARM64", "aarch64": "ARM64"}.get(platform.machine().lower())
    return f"frameshift-{system}-{machine}.zip" if system and machine else None


def obstacle(installed: Path | None) -> str:
    """Why this copy cannot replace itself, or an empty string."""
    if installed is None:
        return "当前从源码运行，请用 Git 或下载页面更新。"
    if not (Path(__file__).parent / "resources" / "models" / "detect.onnx").is_file():
        return "当前是不含模型的精简版，请到下载页面手动更新。"
    # Creating a folder is the only reliable test: os.access ignores Windows permissions.
    probe = holder(installed) / f".frameshift-check-{os.getpid()}"
    try:
        probe.mkdir()
        probe.rmdir()
    except OSError:
        return "程序所在文件夹不可写入，请到下载页面手动更新。"
    return ""


def require_space(folder: Path, size: int) -> None:
    if shutil.disk_usage(folder).free < size:
        raise OSError(f"磁盘空间不足：{folder} 需要约 {size // 1_000_000 + 1} MB。")


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


# ----- unpacking ---------------------------------------------------------------------------
def unpack(archive: Path, folder: Path, cancel: threading.Event) -> Path:
    """Unpack a release into the empty ``folder`` and return the program inside it."""
    with ZipFile(archive) as bundle:
        entries = bundle.infolist()
        size = sum(entry.file_size for entry in entries)
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or ".." in path.parts or ":" in entry.filename:
                raise ValueError(f"安装包中的路径无效：{entry.filename}")
        require_space(folder, size)
        if MACOS:  # keeps the links, permissions and attributes the signature covers
            subprocess.run(["ditto", "-x", "-k", str(archive), str(folder)], check=True, capture_output=True)
        else:
            _unpack(bundle, entries, folder, cancel)
    source = folder / ("FrameShift.app" if MACOS else "frameshift")
    if not executable(source).is_file():
        raise ValueError("安装包内容不完整。")
    if MACOS:
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(source)], check=True, capture_output=True)
    return source


def _unpack(bundle: ZipFile, entries, folder: Path, cancel: threading.Event) -> None:
    links = []
    for entry in entries:
        if cancel.is_set():
            raise Cancelled
        mode = entry.external_attr >> 16
        if mode & 0o170000 == 0o120000:
            links.append(entry)
            continue
        target = Path(bundle.extract(entry, folder))
        if mode & 0o777 and sys.platform != "win32":
            target.chmod(mode & 0o777)
    for entry in links:  # last, so that no file is written through one
        target = folder / entry.filename
        destination = bundle.read(entry).decode()
        if not (target.parent / destination).resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"安装包中的路径无效：{entry.filename}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(destination)


# ----- replacing ---------------------------------------------------------------------------
def _rename(source: Path, target: Path) -> None:
    deadline = time.monotonic() + (RENAME_TIMEOUT if sys.platform == "win32" else 0)
    while True:
        try:
            source.rename(target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def _copy(source: Path, target: Path) -> None:
    if MACOS:
        subprocess.run(["ditto", str(source), str(target)], check=True, capture_output=True)
    elif source.is_dir() and not source.is_symlink():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target, follow_symlinks=False)


def _size(path: Path) -> int:
    return sum(file.lstat().st_size for file in (path, *path.rglob("*")) if not file.is_dir())


def replace(source: Path, installed: Path) -> None:
    """Swap ``installed`` for a copy of ``source``. After an error the old files are back.

    The slow copy comes first and changes nothing that is in use; the swap itself is a few
    renames within one folder. The previous files stay in OLD until the next start.
    """
    base = holder(installed)
    if installed.suffix == ".app":
        entries = {installed.name: source}  # the user may have renamed the app
    else:
        # Folders first: on Windows only they reveal that another copy is still running.
        entries = {e.name: e for e in sorted(source.iterdir(), key=lambda e: (not e.is_dir(), e.name))}
    fresh, previous = base / NEW, base / OLD
    remove(fresh)
    require_space(base, _size(source))
    fresh.mkdir()
    done: list[tuple[Path, Path]] = []
    try:
        for name, entry in entries.items():
            _copy(entry, fresh / name)
        remove(previous)
        previous.mkdir()
        for name in entries:
            if os.path.lexists(base / name):
                _rename(base / name, previous / name)
                done.append((base / name, previous / name))
        for name in entries:
            _rename(fresh / name, base / name)
            done.append((fresh / name, base / name))
    except BaseException:
        try:
            for before, after in reversed(done):
                _rename(after, before)
        except OSError as exc:
            raise OSError(f"更新中断，且无法自动恢复。请把 {previous} 中的文件移回上一级文件夹。") from exc
        raise
    finally:
        shutil.rmtree(fresh, ignore_errors=True)


def clean_up(directory: Path, installed: Path | None) -> None:
    """Remove what a finished or abandoned update left behind, but not a download that can
    still be resumed. The caller holds the update lock."""
    leftovers = [holder(installed) / name for name in (NEW, OLD)] if installed else []
    if directory.is_dir():
        leftovers += [directory / name for name in (UNPACKED, PLAN, READY)]
        leftovers += [part for part in directory.glob("*.part") if not newer(part.stem, __version__)]
    for path in leftovers:
        try:
            remove(path)
        except OSError:
            pass  # still in use; the next start tries again


# ----- starting the other version ----------------------------------------------------------
def _environment() -> dict[str, str]:
    """The environment for another copy: without this one's library folders."""
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    own = getattr(sys, "_MEIPASS", None)
    if own:
        for key in ("PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            if key in environment:
                kept = [p for p in environment[key].split(os.pathsep) if not p or not Path(p).is_relative_to(own)]
                environment[key] = os.pathsep.join(kept)
                if not environment[key]:
                    del environment[key]
    if sys.platform == "linux":
        original = environment.pop("LD_LIBRARY_PATH_ORIG", None)
        environment.pop("LD_LIBRARY_PATH", None)
        if original:
            environment["LD_LIBRARY_PATH"] = original
    return environment


def _start(command: list[str]) -> subprocess.Popen:
    # The home folder as working directory: an open folder cannot be removed on Windows.
    return subprocess.Popen(
        command, cwd=Path.home(), env=_environment(), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )


def launch(installed: Path, arguments: list[str]) -> None:
    if installed.suffix == ".app":
        _start(["open", "-n", str(installed), "--args", *arguments])
    else:
        _start([str(executable(installed)), *arguments])


def begin(directory: Path, source: Path, installed: Path, language: str) -> subprocess.Popen:
    """Start the new version as installer. It waits until this process has ended."""
    (directory / READY).unlink(missing_ok=True)
    (directory / RESULT).unlink(missing_ok=True)
    plan = directory / PLAN
    _write(plan, {"pid": os.getpid(), "program": str(installed), "arguments": sys.argv[1:], "language": language})
    return _start([str(executable(source)), OPTION, str(plan)])


def _write(path: Path, value) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def read(path: Path):
    """A JSON file of this update, or None while it does not exist."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def take_result(directory: Path) -> dict | None:
    """What the last update did; reported once."""
    result = read(directory / RESULT)
    if result is not None:
        (directory / RESULT).unlink(missing_ok=True)
    return result if isinstance(result, dict) else None


# ----- the new version, running as installer -------------------------------------------------
def _exit_waiter(pid: int):
    """A function that waits for that process to end. Made before the process is asked to
    close, so on Windows a reused process number cannot be mistaken for it."""
    if sys.platform != "win32":
        def wait(timeout: float) -> bool:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return True
                time.sleep(0.1)
            return False

        return wait
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    process = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not process:
        return lambda timeout: True  # already gone

    def wait(timeout: float) -> bool:
        try:
            return kernel.WaitForSingleObject(process, int(timeout * 1000)) == 0
        finally:
            kernel.CloseHandle(process)

    return wait


def install(plan_path: Path, source: Path) -> str:
    """Carry out a plan and start the installed program again. Returns an error text that
    nobody else can show, because no program was started that could."""
    directory = plan_path.parent
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    installed = Path(plan["program"])
    wait = _exit_waiter(plan["pid"])
    _write(directory / READY, {"version": __version__})
    if not wait(EXIT_TIMEOUT):
        return "旧版本没有退出，更新已取消。请关闭 FrameShift 后重试。"
    error = ""
    try:
        replace(source, installed)
    except PermissionError:
        traceback.print_exc()
        error = "程序文件正在使用中，可能还有另一个 FrameShift 在运行。"
    except Exception as exc:
        traceback.print_exc()
        error = str(exc) or type(exc).__name__
    _write(directory / RESULT, {"version": __version__, "error": error})
    try:
        launch(installed, plan["arguments"])
    except OSError as exc:
        return error or str(exc)
    return ""


def main(plan_path: Path) -> int:
    """``--install-update``: a small window while the files are replaced."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QProgressBar, QVBoxLayout, QWidget

    from . import i18n, theme
    from .i18n import say, tr
    from .widgets import alert, label

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    i18n.use(i18n.resolve(plan.get("language")))
    source = program()
    if source is None:
        raise SystemExit(f"{OPTION} needs a packaged build")
    application = QApplication(sys.argv[:1])
    application.setApplicationName("FrameShift")
    application.setQuitOnLastWindowClosed(False)
    theme.install(application)
    window = QWidget(None, Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint)
    window.setWindowTitle("FrameShift")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(24, 20, 24, 22)
    layout.setSpacing(12)
    layout.addWidget(label(tr("正在更新到 FrameShift {0}，完成后会自动打开…", __version__)))
    bar = QProgressBar()
    bar.setTextVisible(False)
    bar.setRange(0, 0)
    layout.addWidget(bar)
    window.setMinimumWidth(380)
    window.show()
    problem: list[str] = []

    def work():
        try:
            problem.append(install(plan_path, source))
        except Exception as exc:
            traceback.print_exc()
            problem.append(str(exc) or type(exc).__name__)

    thread = threading.Thread(target=work)
    thread.start()
    while thread.is_alive():
        application.processEvents()
        thread.join(0.03)
    window.hide()
    if problem[0]:
        alert(None, tr("更新未完成"), say(problem[0]))
        return 1
    return 0
