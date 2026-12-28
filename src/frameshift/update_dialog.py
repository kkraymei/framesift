"""Window for finding, downloading and installing a new version."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import QDialog, QHBoxLayout, QProgressBar, QTextBrowser, QVBoxLayout, QWidget

from . import __version__
from .i18n import say, tr
from .updating import PROJECT
from .widgets import button, label


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.0f} MB"


class UpdateDialog(QDialog):
    """Shows the updater's state. Closing the window does not stop a download."""

    def __init__(self, main):
        super().__init__(main)
        self.main, self.updater = main, main.updater
        self.setWindowTitle(tr("软件更新"))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        self.heading = label("", "title", wrap=True)
        layout.addWidget(self.heading)
        self.detail = label("", "secondary", wrap=True)
        layout.addWidget(self.detail)
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        self.notes.setMinimumHeight(240)
        layout.addWidget(self.notes, 1)
        self.filler = QWidget()  # keeps the texts together while there are no notes
        layout.addWidget(self.filler, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        self.problem = label("", wrap=True, selectable=True)
        layout.addWidget(self.problem)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.page = button(tr("打开下载页面"))
        self.page.clicked.connect(self._open_page)
        row.addWidget(self.page)
        row.addStretch()
        self.later = button("")
        self.later.clicked.connect(self._later)
        row.addWidget(self.later)
        self.action = button("", accent=True)
        self.action.setDefault(True)
        self.action.clicked.connect(self._act)
        row.addWidget(self.action)
        layout.addLayout(row)
        self._shown_notes = None
        self.updater.changed.connect(self._show)
        self._show()

    def _show(self):
        updater, release = self.updater, self.updater.release
        state = updater.state
        found = release is not None and state not in ("idle", "checking", "current")
        obstacle = say(updater.obstacle) if state == "available" else ""
        version = release.version if release else ""
        self.heading.setText({
            "idle": tr("检查更新"),
            "checking": tr("正在检查更新…"),
            "current": tr("已是最新版本"),
            "available": tr("有新版本 {0}", version),
            "downloading": tr("正在下载 FrameShift {0}", version),
            "preparing": tr("正在校验和解压…"),
            "ready": tr("FrameShift {0} 已准备好", version),
            "installing": tr("正在启动新版本…"),
        }[state])
        self.detail.setText({
            "available": tr("当前版本 {0}。", __version__)
            + (tr("下载大小 {0}。", megabytes(release.size)) if found and release.size else ""),
            "downloading": tr("{0}，共 {1}。可以继续使用 FrameShift。", megabytes(updater.received), megabytes(release.size))
            if found else "",
            "preparing": tr("可以继续使用 FrameShift。"),
            "ready": tr("安装时 FrameShift 会关闭，完成后自动重新打开。标记、评分和设置都会保留。"),
            "installing": tr("首次启动可能需要一些时间，FrameShift 随后会自动关闭并重新打开。"),
        }.get(state, tr("当前版本 {0}。", __version__)))
        if found and self._shown_notes != release:
            self._shown_notes = release
            self.notes.document().setMarkdown(release.notes, QTextDocument.MarkdownFeature.MarkdownNoHTML)
        notes = found and bool(release.notes)
        resize = notes == self.notes.isHidden()
        self.notes.setVisible(notes)
        self.filler.setVisible(not notes)
        self.progress.setVisible(state in ("checking", "downloading", "preparing", "installing"))
        if state == "downloading":
            self.progress.setRange(0, 1000)
            self.progress.setValue(updater.received * 1000 // release.size)
        else:
            self.progress.setRange(0, 0)
        self.problem.setText(say(updater.error) or obstacle)
        self.problem.setVisible(bool(self.problem.text()))
        stoppable = state in ("downloading", "preparing")
        self.later.setText(tr("取消下载") if stoppable else tr("以后再说") if found else tr("关闭"))
        self.later.setVisible(state != "installing")
        self.page.setVisible(found or bool(updater.error))
        self.action.setText({
            "available": tr("继续下载") if updater.resumable else tr("下载更新"),
            "ready": tr("重新启动并安装"),
        }.get(state, tr("再次检查")))
        self.action.setVisible(state in ("idle", "current", "ready") or (state == "available" and not obstacle))
        if resize:
            self.adjustSize()

    def _act(self):
        if self.updater.state == "available":
            self.updater.download()
        elif self.updater.state == "ready":
            self.main.install_update()
        else:
            self.updater.check()

    def _later(self):
        if self.updater.state in ("downloading", "preparing"):
            self.updater.cancel()
        else:
            self.close()

    def _open_page(self):
        release = self.updater.release
        QDesktopServices.openUrl(QUrl(release.page if release else f"{PROJECT}/releases/latest"))
