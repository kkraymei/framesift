"""Updates: release information, download, verification, replacing the program and the window."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from zipfile import ZipFile

import pytest
from PySide6.QtWidgets import QApplication
from test_i18n import CHINESE, texts

from frameshift import __version__, i18n, installer, updating
from frameshift.app import MainWindow, reopen
from frameshift.storage import Store
from frameshift.update_dialog import UpdateDialog
from frameshift.updating import Updater, newer, parse_release, version_key

PROGRAM = "frameshift.exe" if sys.platform == "win32" else "frameshift"
ASSET = "frameshift-test.zip"
# Unpacking on macOS checks the signature of a real app, which these tests do not have.
not_macos = pytest.mark.skipif(sys.platform == "darwin", reason="needs a signed app bundle")


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def until(application, condition, timeout=20):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        application.processEvents()
        time.sleep(0.005)


def make_program(folder: Path, text: str, **extra: str) -> Path:
    (folder / "_internal" / "deep").mkdir(parents=True)
    (folder / PROGRAM).write_text(text)
    (folder / "_internal" / "deep" / "library.dll").write_text(text)
    for name, content in extra.items():
        (folder / name).write_text(content)
    return folder


def contents(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): p.read_text() for p in folder.rglob("*") if p.is_file()}


# ----- release information -------------------------------------------------------------------
@pytest.mark.parametrize(("candidate", "than", "expected"), [
    ("0.10.0", "0.9.9", True), ("v0.3", "0.2.9", True), ("0.2.0", "0.2.0", False), ("0.2", "0.2.0", False),
    ("0.1.9", "0.2.0", False), ("nightly", "0.2.0", False), ("0.3.0-beta", "0.2.0", False),
])
def test_version_order(candidate, than, expected):
    assert newer(candidate, than) is expected


def asset(**changes) -> dict:
    return {"name": ASSET, "state": "uploaded", "size": 10, "digest": "sha256:" + "a" * 64,
            "browser_download_url": updating.DOWNLOADS + "v9.0.0/" + ASSET} | changes


def test_release_file_is_accepted_only_when_it_can_be_verified():
    def url(**changes):
        return parse_release({"tag_name": "v9.0.0", "assets": [asset(**changes)]}, ASSET).url

    assert url()
    for changes in ({"digest": None}, {"digest": "md5:0"}, {"name": "other.zip"}, {"state": "new"}, {"size": 0},
                    {"browser_download_url": "https://example.com/frameshift-test.zip"}):
        assert url(**changes) == "", changes
    with pytest.raises(ValueError):
        parse_release({"tag_name": "nightly"}, ASSET)


def test_this_computer_has_a_release_file_name():
    workflow = (Path(__file__).parents[1] / ".github/workflows/build.yml").read_text(encoding="utf-8")
    system = installer.asset_name().split("-")[1]
    assert f"frameshift-{system}-${{{{ runner.arch }}}}.zip" in workflow
    assert updating.LATEST == "https://api.github.com/repos/kkraymei/frameshift/releases/latest"


# ----- replacing the program -------------------------------------------------------------------
def test_replace_swaps_released_files_and_keeps_the_rest(tmp_path):
    installed = make_program(tmp_path / "中文 app", "old", **{"my notes.txt": "mine"})
    source = make_program(tmp_path / "new", "new", **{"QUICKSTART.txt": "read me"})
    installer.replace(source, installed)
    assert contents(installed) == {
        PROGRAM: "new", "_internal/deep/library.dll": "new", "QUICKSTART.txt": "read me", "my notes.txt": "mine",
        f"{installer.OLD}/{PROGRAM}": "old", f"{installer.OLD}/_internal/deep/library.dll": "old",
    }
    installer.clean_up(tmp_path / "updates", installed)
    assert not (installed / installer.OLD).exists() and (installed / "my notes.txt").exists()


@pytest.mark.parametrize("failing", range(1, 5))
def test_failed_replacement_restores_the_previous_program(tmp_path, monkeypatch, failing):
    installed = make_program(tmp_path / "app", "old")
    source = make_program(tmp_path / "new", "new")
    before, calls, rename = contents(installed), [], installer._rename

    def unreliable(a, b):
        calls.append(a)
        if len(calls) == failing:
            raise PermissionError("in use")
        rename(a, b)

    monkeypatch.setattr(installer, "_rename", unreliable)
    with pytest.raises(PermissionError):
        installer.replace(source, installed)
    assert contents(installed) == before


def test_failed_copy_changes_nothing(tmp_path, monkeypatch):
    installed = make_program(tmp_path / "app", "old")
    before = contents(installed)
    monkeypatch.setattr(installer, "_copy", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        installer.replace(make_program(tmp_path / "new", "new"), installed)
    assert contents(installed) == before


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks files in use")
def test_program_in_use_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "RENAME_TIMEOUT", 0.3)
    installed = make_program(tmp_path / "app", "old")
    before = contents(installed)
    with (installed / "_internal" / "deep" / "library.dll").open("rb"):
        with pytest.raises(PermissionError):
            installer.replace(make_program(tmp_path / "new", "new"), installed)
    assert contents(installed) == before


def test_app_bundle_is_replaced_as_a_whole_under_its_own_name(tmp_path):
    installed, source = tmp_path / "Applications" / "Photos.app", tmp_path / "new" / "FrameShift.app"
    for bundle, text in ((installed, "old"), (source, "new")):
        (bundle / "Contents").mkdir(parents=True)
        (bundle / "Contents" / "file").write_text(text)
    installer.replace(source, installed)
    assert (installed / "Contents" / "file").read_text() == "new"
    assert sorted(p.name for p in installed.parent.iterdir()) == [installer.OLD, "Photos.app"]


@not_macos
@pytest.mark.parametrize("name", ["../outside.txt", "/outside.txt", "C:/outside.txt"])
def test_package_cannot_write_outside_its_folder(tmp_path, name):
    with ZipFile(tmp_path / "a.zip", "w") as bundle:
        bundle.writestr(name, "x")
    folder = tmp_path / "deep" / "unpacked"
    folder.mkdir(parents=True)
    with pytest.raises(ValueError, match="路径无效"):
        installer.unpack(tmp_path / "a.zip", folder, threading.Event())
    assert list(folder.iterdir()) == []


def test_installer_waits_replaces_reports_and_starts_the_program(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(installer, "launch", lambda *args: started.append(args))
    installed = make_program(tmp_path / "app", "old")
    source = make_program(tmp_path / "new", "new")
    updates = tmp_path / "updates"
    updates.mkdir()
    running = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    plan = updates / installer.PLAN
    plan.write_text(json.dumps({"pid": running.pid, "program": str(installed), "arguments": ["--mode", "fast"]}))
    outcome = []
    thread = threading.Thread(target=lambda: outcome.append(installer.install(plan, source)))
    thread.start()
    try:
        end = time.monotonic() + 10
        while not (updates / installer.READY).exists():
            assert time.monotonic() < end
            time.sleep(0.01)
        time.sleep(0.2)
        assert (installed / PROGRAM).read_text() == "old"  # nothing changes while it still runs
    finally:
        running.communicate(b"\n")
    thread.join(20)
    assert outcome == [""] and started == [(installed, ["--mode", "fast"])]
    assert (installed / PROGRAM).read_text() == "new"
    assert installer.take_result(updates) == {"version": __version__, "error": ""}
    assert installer.take_result(updates) is None


def test_clean_up_keeps_a_download_that_can_be_resumed(tmp_path):
    for name in ("999.0.0.part", f"{__version__}.part", "0.0.1.part", installer.PLAN, installer.READY):
        (tmp_path / name).write_text("x")
    (tmp_path / installer.UNPACKED / "frameshift").mkdir(parents=True)
    installer.clean_up(tmp_path, None)
    assert [p.name for p in tmp_path.iterdir()] == ["999.0.0.part"]


def test_other_copy_starts_without_this_ones_library_folders(monkeypatch):
    own, other = str(Path("bundle").resolve()), str(Path("tools").resolve())
    monkeypatch.setattr(sys, "_MEIPASS", own, raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([own, other]))
    monkeypatch.setenv("QT_PLUGIN_PATH", str(Path(own) / "plugins"))
    environment = installer._environment()
    assert environment["PATH"] == other and "QT_PLUGIN_PATH" not in environment
    assert environment["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


# ----- download --------------------------------------------------------------------------------
class Server:
    """A small stand-in for GitHub on this computer, with byte ranges and planned faults."""

    def __init__(self, package: bytes):
        self.package, self.version, self.status = package, "999.0.0", 200
        self.digest = hashlib.sha256(package).hexdigest()
        self.ranges, self.cut, self.supports_ranges, self.gate = [], None, True, None
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/latest":
                    self.reply(owner.status, json.dumps(owner.information()).encode())
                elif self.path.startswith("/start/"):  # GitHub redirects downloads to another host
                    self.send_response(302)
                    self.send_header("Location", "/files/" + ASSET)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    asked = self.headers.get("Range")
                    owner.ranges.append(asked)
                    first = int(asked[6:-1]) if asked and owner.supports_ranges else 0
                    self.reply(206 if first else 200, owner.package[first:], owner.cut, owner.gate)

            def reply(self, status, body, cut=None, gate=None):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:cut])
                self.wfile.flush()
                if gate is not None:
                    gate.wait(20)
                if cut is not None:
                    self.close_connection = True

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.http.server_port}/"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def information(self):
        return {"tag_name": "v" + self.version, "body": "**Notes** 更新说明", "assets": [asset(
            size=len(self.package), digest="sha256:" + self.digest, browser_download_url=self.address + "start/" + ASSET,
        )]}


@pytest.fixture
def server(tmp_path, monkeypatch):
    make_program(tmp_path / "release" / "frameshift", "new")
    # Large enough to arrive in several parts.
    (tmp_path / "release" / "frameshift" / "_internal" / "model.onnx").write_bytes(os.urandom(3_000_000))
    with ZipFile(tmp_path / "release.zip", "w") as bundle:
        for path in (tmp_path / "release").rglob("*"):
            bundle.write(path, path.relative_to(tmp_path / "release"))
    monkeypatch.setattr(installer, "asset_name", lambda: ASSET)
    created = Server((tmp_path / "release.zip").read_bytes())
    yield created
    created.http.shutdown()
    created.http.server_close()


@pytest.fixture
def updater(application, server, tmp_path):
    installed = make_program(tmp_path / "app", "old")
    created = Updater(tmp_path / "data", installed=installed, latest=server.address + "latest",
                      downloads=server.address)
    yield created
    created.stop()
    created.deleteLater()


def check(application, updater):
    updater.check()
    until(application, lambda: updater.state != "checking")


def test_check_reports_a_newer_version_only(application, updater, server):
    server.version = __version__
    check(application, updater)
    assert updater.state == "current"
    server.version = "999.0.0"
    check(application, updater)
    assert updater.state == "available" and updater.release.version == "999.0.0" and not updater.obstacle


def test_failed_check_says_why(application, updater, server):
    server.status = 403
    check(application, updater)
    assert updater.state == "idle" and "限制了访问次数" in updater.error
    server.status, server.version = 200, "nightly"
    check(application, updater)
    assert updater.state == "idle" and "无法识别" in updater.error


@not_macos
def test_download_is_verified_and_unpacked(application, updater):
    check(application, updater)
    updater.download()
    until(application, lambda: updater.state not in ("downloading", "preparing"))
    assert (updater.state, updater.error) == ("ready", "")
    assert (updater.source / PROGRAM).read_text() == "new"
    assert (updater.installed / PROGRAM).read_text() == "old"


@not_macos
@pytest.mark.parametrize("supports_ranges", [True, False])
def test_interrupted_download_continues(application, updater, server, supports_ranges):
    server.cut, server.supports_ranges = 1_000_000, supports_ranges
    check(application, updater)
    updater.download()
    until(application, lambda: updater.state != "downloading")
    assert updater.state == "available" and updater.error and updater.resumable
    server.cut = None
    updater.download()
    until(application, lambda: updater.state not in ("downloading", "preparing"))
    assert (updater.state, updater.error) == ("ready", "")
    assert server.ranges == [None, "bytes=1000000-"]


def test_wrong_checksum_is_refused_and_deleted(application, updater, server):
    server.digest = "0" * 64
    check(application, updater)
    updater.download()
    until(application, lambda: updater.state not in ("downloading", "preparing"))
    assert updater.state == "available" and "校验不一致" in updater.error
    assert not updater.resumable and updater.source is None


def test_cancelled_download_keeps_its_part_and_frees_the_lock(application, updater, server, tmp_path):
    server.cut, server.gate = 1_000_000, threading.Event()
    check(application, updater)
    updater.download()
    until(application, lambda: updater.received == 1_000_000)
    other = Updater(tmp_path / "data", installed=updater.installed)
    other.state, other.release = "available", updater.release
    other.download()
    assert "另一个 FrameShift" in other.error
    updater.cancel()
    server.gate.set()
    assert (updater.state, updater.error) == ("available", "") and updater.resumable
    assert updater._acquire()


def test_leftovers_go_even_after_the_check_and_a_download_waits_for_that(application, updater, monkeypatch):
    check(application, updater)
    old = updater.installed / installer.OLD
    old.mkdir()
    updater.directory.mkdir(parents=True)
    gate, clean = threading.Event(), installer.clean_up
    monkeypatch.setattr(installer, "clean_up", lambda *args: (gate.wait(10), clean(*args)))
    updater.clean_up()
    updater.download()
    assert updater.state == "available" and old.exists()
    gate.set()
    until(application, lambda: updater.state == "downloading")
    assert not old.exists()


def test_new_version_must_start_before_this_one_closes(application, updater, monkeypatch):
    closing = []
    updater.closeRequested.connect(lambda: closing.append(True))
    check(application, updater)
    updater.directory.mkdir(parents=True, exist_ok=True)

    def begin(answer):
        def start(directory, source, installed, language):
            (directory / installer.READY).unlink(missing_ok=True)
            if answer:
                installer._write(directory / installer.READY, {"version": answer})
            return subprocess.Popen([sys.executable, "-c", "input()" if answer else ""], stdin=subprocess.PIPE)
        return start

    # It ends at once, or it is not the version that was announced.
    for answer in ("", __version__):
        monkeypatch.setattr(installer, "begin", begin(answer))
        updater.state = "ready"
        updater.install()
        until(application, lambda: updater.state != "installing")
        assert updater.state == "available" and "无法在这台电脑上启动" in updater.error and not closing
        assert updater._process.poll() is not None
    monkeypatch.setattr(installer, "begin", begin("999.0.0"))
    updater.state = "ready"
    updater.install()
    until(application, lambda: closing)
    updater._process.communicate(b"\n")


# ----- interface ---------------------------------------------------------------------------------
@pytest.fixture
def window(application, updater, tmp_path):
    created = MainWindow(Store(tmp_path / "data"), updater)
    created.show()
    yield created
    if not created.replaced:
        created.close()


def test_start_checks_unless_turned_off(application, window, monkeypatch):
    calls = []
    monkeypatch.setattr(window.updater, "check", lambda: calls.append(True))
    window.store.set_setting("update_check", False)
    window.start_updates()
    assert not calls
    window.store.set_setting("update_check", True)
    window.start_updates()
    assert calls


def test_running_from_source_never_checks_by_itself(application, tmp_path):
    window = MainWindow(Store(tmp_path / "data"))
    window.start_updates()
    assert window.updater.state == "idle" and window.updater.installed is None
    assert "从源码运行" in window.updater.obstacle
    window.close()


def test_window_reports_the_finished_update(application, window, monkeypatch):
    shown = []
    monkeypatch.setattr("frameshift.app.alert", lambda *args: shown.append(args[2]))
    window.store.set_setting("update_check", False)
    window.updater.directory.mkdir(parents=True, exist_ok=True)
    result = window.updater.directory / installer.RESULT
    installer._write(result, {"version": __version__, "error": ""})
    window.start_updates()
    assert not shown and f"已更新到 FrameShift {__version__}" in window.statusMessage()
    installer._write(result, {"version": "9", "error": "安装包内容不完整。"})
    window.start_updates()
    assert shown == [f"安装包内容不完整。\n仍在使用 FrameShift {__version__}。"]


def test_update_waits_for_a_running_scan(application, window, monkeypatch):
    shown, calls = [], []
    monkeypatch.setattr("frameshift.app.alert", lambda *args: shown.append(args))
    monkeypatch.setattr(window.updater, "install", lambda: calls.append(True))
    window.busy = True
    window.install_update()
    window.busy = False
    assert shown and not calls
    window.install_update()
    assert calls


@not_macos
@pytest.mark.parametrize("language", ["zh", "en"])
def test_update_window_follows_the_download(application, window, language):
    i18n.use(language)
    try:
        window = reopen(window)  # the updater moves to the new window
        assert window.update_button.isHidden()
        window.check_for_updates()
        window.show_updates()
        dialog, = window.findChildren(UpdateDialog)
        seen = set()

        def look():
            seen.add(window.updater.state)
            if language == "en":
                left = {t for t in (*texts(dialog), window.update_button.text()) if CHINESE.search(t)}
                assert not left, (window.updater.state, left)

        window.updater.changed.connect(look)
        until(application, lambda: window.updater.state == "available")
        assert not window.update_button.isHidden() and "999.0.0" in window.update_button.text()
        assert "更新说明" in dialog.notes.toPlainText()
        dialog.action.click()
        until(application, lambda: window.updater.state == "ready")
        assert {"available", "downloading", "preparing", "ready"} <= seen
        assert dialog.action.text() == ("重新启动并安装" if language == "zh" else "Restart and Install")
        window.close()
    finally:
        i18n.use("zh")


def test_messages_from_the_updater_have_an_english_version():
    import re

    sources = [Path(m.__file__).read_text(encoding="utf-8") for m in (updating, installer)]
    messages = [m for text in sources for m in re.findall(r'f?"([^"\n]*[\u3400-\u9fff][^"\n]*)"', text)]
    assert len(messages) > 12
    i18n.use("en")
    try:
        for message in messages:
            filled = re.sub(r"\{[^}]*\}", "7", message)
            assert not CHINESE.search(i18n.say(filled)), message
    finally:
        i18n.use("zh")


def test_version_key_rejects_text():
    assert version_key("1.0.0") == (1,) and version_key("") is None
