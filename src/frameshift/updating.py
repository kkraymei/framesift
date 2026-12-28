"""Find and download new releases from the project's GitHub page.

This is the only part of FrameShift that uses the network. A check asks GitHub for the latest
release and sends nothing about the user, the computer or the photos. Nothing is downloaded
or installed without a click. A download is used only if its SHA-256 matches the one GitHub
published for that file. installer.py replaces the program.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLockFile, QObject, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxyFactory, QNetworkReply, QNetworkRequest

from . import __version__, installer
from .i18n import current
from .installer import newer, version_key
from .workers import Job

PROJECT = "https://github.com/kkraymei/frameshift"
LATEST = "https://api.github.com/repos/kkraymei/frameshift/releases/latest"
DOWNLOADS = f"{PROJECT}/releases/download/"
CHECK_TIMEOUT = 20_000  # ms without any data
DOWNLOAD_TIMEOUT = 45_000
READY_TIMEOUT = 120.0  # s for the new version to start; a virus scanner may read all of it first


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    page: str
    url: str = ""  # the file for this computer; empty if the release has none
    size: int = 0
    sha256: str = ""


def parse_release(data: dict, asset: str | None, downloads: str = DOWNLOADS) -> Release:
    tag = str(data["tag_name"])
    if version_key(tag) is None:
        raise ValueError(f"unexpected release name {tag!r}")
    release = Release(tag.removeprefix("v"), str(data.get("body") or ""), f"{PROJECT}/releases/tag/{tag}")
    for item in data.get("assets") or ():
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(item.get("digest") or ""))
        url, size = str(item.get("browser_download_url")), item.get("size")
        if item.get("name") == asset and item.get("state") == "uploaded" and digest \
                and url.startswith(downloads) and type(size) is int and size > 0:
            return Release(release.version, release.notes, release.page, url, size, digest[1])
    return release


class Updater(QObject):
    """States: idle, checking, current, available, downloading, preparing, ready, installing.

    ``error`` holds the last failure (Chinese source text) until the next step starts; the
    state then is the one from which the user can try again.
    """

    changed = Signal()
    closeRequested = Signal()  # the new version waits for this process to end

    def __init__(self, directory: Path, parent: QObject | None = None, *,
                 installed: Path | None = None, latest: str = LATEST, downloads: str = DOWNLOADS):
        super().__init__(parent)
        self.directory = directory / "updates"
        self.installed = installed or installer.program()
        self.latest, self.downloads = latest, downloads
        self.state, self.error = "idle", ""
        self.release: Release | None = None
        self.received = 0
        self.source: Path | None = None  # the unpacked new version
        self._network: QNetworkAccessManager | None = None
        self._reply: QNetworkReply | None = None
        self._file = None
        self._lock: QLockFile | None = None
        self._cancel = threading.Event()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._job: Job | None = None
        self._process = None
        self._deadline = 0.0
        self._download_wanted = False
        self._poll = QTimer(self, interval=200, timeout=self._wait_for_new_version)
        if application := QCoreApplication.instance():
            application.aboutToQuit.connect(self.stop)

    def _set(self, state: str, error: str = "") -> None:
        self.state, self.error = state, error
        self.changed.emit()

    @property
    def obstacle(self) -> str:
        """Why the available version cannot be installed from here, or an empty string."""
        if self.release is not None and not self.release.url:
            return "这个版本没有适用于当前系统的安装包，请到下载页面查看。"
        return installer.obstacle(self.installed)

    # ----- lock and leftovers --------------------------------------------------------------
    def _acquire(self) -> bool:
        """One update at a time for this data directory, across all running copies."""
        if self._lock is None:
            self.directory.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(self.directory / "lock"))
            lock.setStaleLockTime(0)  # a large download takes long; only a dead owner is stale
            if not lock.tryLock(0):
                return False
            self._lock = lock
        return True

    def _release_lock(self) -> None:
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None

    def clean_up(self) -> None:
        """Remove what the previous update left behind, in the background."""
        if self.state not in ("idle", "checking", "current", "available") or self._job \
                or not self.directory.is_dir() or not self._acquire():
            return
        directory, installed = self.directory, self.installed

        def finished(_):
            self._release_lock()
            if self._download_wanted:
                self.download()

        self._work(lambda: installer.clean_up(directory, installed), finished, finished)

    def _work(self, function, done, failed) -> None:
        """Run in the background; ``failed`` receives the exception."""
        def run(_):
            try:
                return function(), None
            except Exception as exc:
                return None, exc

        def finished(outcome):
            self._job = None
            result, exc = outcome
            failed(exc) if exc is not None else done(result)

        self._job = job = Job(run)
        self._finished = finished  # keeps the closure alive until the signal arrives
        job.signals.result.connect(self._job_done, Qt.ConnectionType.QueuedConnection)
        self._pool.start(job)

    def _job_done(self, outcome) -> None:
        self._finished(outcome)

    # ----- network ---------------------------------------------------------------------------
    def _get(self, url: str, timeout: int) -> QNetworkRequest:
        if self._network is None:
            QNetworkProxyFactory.setUseSystemConfiguration(True)
            self._network = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "FrameShift")  # GitHub requires one
        request.setTransferTimeout(timeout)
        return request

    @staticmethod
    def _status(reply: QNetworkReply) -> int:
        return reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0

    def _network_error(self, reply: QNetworkReply) -> str:
        status = self._status(reply)
        if status in (403, 429):
            return "GitHub 暂时限制了访问次数，请稍后再试。"
        if status == 404:
            return "GitHub 上没有找到发布的版本。"
        if reply.error() == QNetworkReply.NetworkError.OperationCanceledError:
            return "连接 GitHub 超时，请检查网络或代理设置。"
        return f"无法连接 GitHub（{reply.errorString()}）。"

    def check(self) -> None:
        if self.state not in ("idle", "current", "available") or self._reply:
            return
        self._set("checking")
        request = self._get(self.latest, CHECK_TIMEOUT)
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        self._reply = self._network.get(request)
        self._reply.finished.connect(self._checked)

    def _checked(self) -> None:
        reply, self._reply = self._reply, None
        reply.deleteLater()
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._set("idle", self._network_error(reply))
            return
        try:
            self.release = parse_release(json.loads(bytes(reply.readAll())), installer.asset_name(), self.downloads)
        except (ValueError, KeyError, TypeError, AttributeError):
            self._set("idle", "GitHub 返回的版本信息无法识别。")
            return
        self._set("available" if newer(self.release.version, __version__) else "current")

    @property
    def _part(self) -> Path:
        return self.directory / f"{self.release.version}.part"

    @property
    def resumable(self) -> bool:
        return self.release is not None and self._part.is_file()

    def download(self) -> None:
        """Fetch the release file, continuing where an earlier attempt stopped."""
        if self.state != "available" or self.obstacle:
            return
        self._download_wanted = self._job is not None  # clean_up is running; it continues here
        if self._download_wanted:
            return
        release, part = self.release, self._part
        try:
            if not self._acquire():
                self._set("available", "另一个 FrameShift 正在下载或安装更新。")
                return
            for other in self.directory.glob("*.part"):
                if other != part:
                    other.unlink()
            self.received = part.stat().st_size if part.is_file() else 0
            if self.received > release.size:
                part.unlink()
                self.received = 0
            # The download, and about twice its size once unpacked.
            installer.require_space(self.directory, release.size * 3 - self.received)
            if self.received < release.size:
                self._file = part.open("ab")
        except OSError as exc:
            self._fail(str(exc))
            return
        self._cancel.clear()
        if self.received == release.size:
            self._prepare()
            return
        request = self._get(release.url, DOWNLOAD_TIMEOUT)
        if self.received:
            request.setRawHeader(b"Range", b"bytes=%d-" % self.received)
        self._reply = self._network.get(request)
        self._reply.metaDataChanged.connect(self._answered)
        self._reply.readyRead.connect(self._receive)
        self._reply.finished.connect(self._downloaded)
        self._set("downloading")

    def _answered(self) -> None:
        if self._reply is not None and self._status(self._reply) == 200 and self.received:
            self._file.truncate(0)  # the server sends the whole file again
            self.received = 0

    def _receive(self) -> None:
        if self._reply is None or self._status(self._reply) not in (200, 206):
            return
        try:
            data = self._reply.readAll()
            self._file.write(data.data())
            self.received += data.size()
        except OSError as exc:
            self._stop_transfer()
            self._fail(str(exc))
            return
        if self.received > self.release.size:
            self._stop_transfer()
            self._part.unlink(missing_ok=True)
            self._fail("下载的文件校验不一致，已删除。请重新下载。")
            return
        self.changed.emit()

    def _stop_transfer(self) -> None:
        reply, self._reply = self._reply, None  # its signals are ignored from here on
        if reply is not None:
            reply.finished.disconnect(self._downloaded)
            reply.abort()
            reply.deleteLater()
        if self._file is not None:
            self._file.close()
            self._file = None

    def _downloaded(self) -> None:
        reply = self._reply
        if reply is None:
            return
        self._receive()
        if self._reply is None:  # writing the last part failed
            return
        error = "" if reply.error() == QNetworkReply.NetworkError.NoError else self._network_error(reply)
        self._stop_transfer()
        if error or self.received != self.release.size:
            self._fail(error or "下载中断，已保留完成的部分。")
        else:
            self._prepare()

    def _fail(self, error: str) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        self._release_lock()
        self._set("available", error)

    def cancel(self) -> None:
        """Stop downloading or unpacking. What was downloaded is kept for the next attempt."""
        if self.state == "downloading":
            self._stop_transfer()
            self._fail("")
        elif self.state == "preparing":
            self._cancel.set()

    # ----- checking and unpacking --------------------------------------------------------------
    def _prepare(self) -> None:
        self._set("preparing")
        part, digest, folder, cancel = self._part, self.release.sha256, self.directory, self._cancel

        def work():
            verify(part, digest, cancel)
            unpacked = folder / installer.UNPACKED
            installer.remove(unpacked)
            unpacked.mkdir()
            return installer.unpack(part, unpacked, cancel)

        def done(source):
            self.source = source
            self._set("ready")

        self._work(work, done, lambda exc: self._fail("" if isinstance(exc, installer.Cancelled) else str(exc)))

    # ----- installing --------------------------------------------------------------------------
    def install(self) -> None:
        """Start the new version as installer; ``closeRequested`` follows once it runs."""
        if self.state != "ready":
            return
        try:
            self._process = installer.begin(self.directory, self.source, self.installed, current())
        except OSError as exc:
            self._set("ready", str(exc))
            return
        self._deadline = time.monotonic() + READY_TIMEOUT
        self._set("installing")
        self._poll.start()

    def _wait_for_new_version(self) -> None:
        answer = installer.read(self.directory / installer.READY)
        # It must be the announced version, or every start would offer this update again.
        if answer and version_key(answer["version"]) == version_key(self.release.version):
            self._poll.stop()
            self._release_lock()
            self.closeRequested.emit()
        elif answer or self._process.poll() is not None or time.monotonic() > self._deadline:
            self._poll.stop()
            self._process.kill()
            self._process.wait()
            self._release_lock()
            self._set("available", "新版本无法在这台电脑上启动，当前版本没有改动。")

    def stop(self) -> None:
        """The application ends: leave nothing running. A partial download is kept."""
        self._poll.stop()
        self._stop_transfer()
        self._cancel.set()
        self._pool.waitForDone()
        self._release_lock()


def verify(path: Path, sha256: str, cancel: threading.Event) -> None:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            if cancel.is_set():
                raise installer.Cancelled
            digest.update(block)
    if digest.hexdigest() != sha256:
        path.unlink()
        raise ValueError("下载的文件校验不一致，已删除。请重新下载。")
