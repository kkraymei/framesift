"""Convert any photos to HEIC, without opening them as a library: a list to drop photos and
folders on, the image size, and where to save. The originals are only read."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QThreadPool, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QKeySequence, QPainter, QPainterPath, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .desktop import MACOS
from .heic import CONVERTIBLE, SIZES, collect_photos, convert_photos, plan_outputs, size_mark
from .i18n import tr
from .icons import paint_icon
from .widgets import Card, CheckBox, EmptyState, PopUpButton, button, confirm, label, link_button
from .workers import Job

ROW = 52
THUMB = 40


def file_size(count: int) -> str:
    for unit in ("KB", "MB", "GB"):
        count /= 1000
        if count < 999.5 or unit == "GB":
            return f"{count:.1f} {unit}" if count < 10 and unit != "KB" else f"{count:.0f} {unit}"


class Photo(QListWidgetItem):
    def __init__(self, number: int, path: Path, key: str, size: int):
        super().__init__(path.name)
        self.number, self.path, self.key, self.size = number, path, key, size
        self.setToolTip(str(path))
        self.setSizeHint(QSize(0, ROW))
        self.show("waiting")

    def show(self, state: str, output: Path | None = None, detail: str = "", saved_size: int = 0):
        self.state, self.output, self.saved_size = state, output, saved_size
        original = f"{file_size(self.size)} · {self.path.parent.name}"
        self.detail = {
            "waiting": original,
            "working": original,
            "converted": f"{file_size(self.size)} → {file_size(saved_size)} · "
            + (tr("存为 {0}", output.name) if output and output.stem != self.path.stem else self.path.parent.name),
            "skipped": tr("已跳过，同名的 HEIC 已存在"),
            "failed": detail,
        }[state]
        spoken = {"working": tr("正在转换"), "converted": tr("已转换"), "failed": tr("未能转换")}.get(state)
        self.setData(Qt.ItemDataRole.AccessibleTextRole, "，".join(filter(None, (self.text(), spoken, self.detail))))
        if self.listWidget():
            self.listWidget().viewport().update()

    @property
    def file(self) -> Path:
        """What to open or show in its folder: the HEIC file once there is one."""
        return self.output if self.state in ("converted", "skipped") and self.output else self.path


class _Rows(QStyledItemDelegate):
    STATES = {"working": ("clock", "accent"), "converted": ("check.circle", "green"),
              "skipped": ("ellipsis", "secondary"), "failed": ("warning", "red")}

    def __init__(self, photos: QListWidget, cache):
        super().__init__(photos)
        self.photos, self.cache = photos, cache

    def paint(self, painter: QPainter, option, index):
        photo, p = self.photos.itemFromIndex(index), theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(option.rect).adjusted(4, 1, -4, -1)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("selection"))
            painter.drawRoundedRect(area, 6, 6)
        square = QRectF(area.left() + 6, area.center().y() - THUMB / 2, THUMB, THUMB)
        shape = QPainterPath()
        shape.addRoundedRect(square, 5, 5)
        painter.fillPath(shape, p.q("tile"))
        pixmap = self.cache.get(str(photo.path), round(THUMB * 1.5 * self.photos.devicePixelRatioF()))
        if pixmap is None:
            paint_icon(painter, "photo", square.adjusted(10, 10, -10, -10), p.q("tertiary"), 1.6)
        else:
            side = min(pixmap.width(), pixmap.height())
            painter.save()
            painter.setClipPath(shape)
            painter.drawPixmap(square, pixmap, QRectF(
                (pixmap.width() - side) / 2, (pixmap.height() - side) / 2, side, side))
            painter.restore()
        glyph = self.STATES.get(photo.state)
        text = QRectF(square.right() + 10, area.top(), area.right() - square.right() - (44 if glyph else 20), area.height())
        font = QFont(option.font)
        painter.setFont(font)
        painter.setPen(p.q("label"))
        self._line(painter, text.adjusted(0, 7, 0, -text.height() / 2), photo.text(), Qt.TextElideMode.ElideMiddle)
        font.setPixelSize(theme.FONT_CAPTION)
        painter.setFont(font)
        painter.setPen(p.q("red" if photo.state == "failed" else "secondary"))
        self._line(painter, text.adjusted(0, text.height() / 2, 0, -6), photo.detail, Qt.TextElideMode.ElideRight)
        if glyph:
            paint_icon(painter, glyph[0], QRectF(area.right() - 28, area.center().y() - 9, 18, 18), p.q(glyph[1]), 1.8)
        painter.restore()

    @staticmethod
    def _line(painter: QPainter, area: QRectF, text: str, elide):
        shown = painter.fontMetrics().elidedText(text, elide, int(area.width()))
        painter.drawText(area, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)


class HeicWindow(QDialog):
    """Phases: ready, converting, finished."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.phase = "ready"
        self.cancel = threading.Event()
        self.collecting = 0  # folders are searched in the background
        self.removed: list[list[Photo]] = []  # what undo brings back, latest last
        self.closed = False
        self._jobs: set[Job] = set()
        self._numbers = 0
        self._done = self._total = 0
        self._problem = ""
        self._pool = QThreadPool(self)  # of its own, so that a long conversion never delays the library
        self._pool.setMaxThreadCount(1)
        self.setWindowTitle(tr("转换为 HEIC"))
        self.setWindowFlags(Qt.WindowType.Window)
        self.setAcceptDrops(True)
        self.setMinimumSize(560, 480)
        self.resize(720, 640)
        self._build()
        saved = main.store.get_setting("heic_output")
        # The folder may be gone or on a disk that is not connected.
        self._set_output(Path(saved) if saved and os.path.isdir(saved) else None)
        self._refresh()

    # ----- layout ---------------------------------------------------------------------------
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.summary = label("", "secondary")
        self.files_button, self.folder_button = button(tr("选择图片…"), "photo"), button(tr("选择文件夹…"), "folder")
        self.files_button.clicked.connect(self.choose_files)
        self.folder_button.clicked.connect(self.choose_folder)
        self.clear_button = button(tr("清空列表"))
        self.clear_button.clicked.connect(self.clear)
        row.addWidget(self.summary)
        row.addStretch()
        for widget in (self.clear_button, self.files_button, self.folder_button):
            row.addWidget(widget)
        layout.addLayout(row)

        self.pages = QStackedWidget()
        self.empty = EmptyState("photo", "", "")
        self.empty.set_text(tr("拖入照片或文件夹"), tr("支持 JPG、PNG、TIFF、BMP、WebP 和 GIF。\n拍摄时间、位置等信息会保留。"))
        self.pages.addWidget(self.empty)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName(tr("照片列表"))
        self.list.setItemDelegate(_Rows(self.list, self.main.cache))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.list.itemDoubleClicked.connect(self.open)
        self.list.itemSelectionChanged.connect(self._refresh)
        self.main.cache.ready.connect(self._thumbnail_ready)
        self.pages.addWidget(self.list)
        layout.addWidget(self.pages, 1)

        card = Card()
        self.options = card
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        # Always starts at the actual size, so that no one shrinks photos without noticing.
        self.size_box = PopUpButton()
        for key, text in zip(SIZES, (tr("实际大小"), tr("大（长边 1280）"), tr("中（长边 640）"), tr("小（长边 320）"))):
            self.size_box.addItem(text, key)
        self.size_box.setToolTip(tr("较小的照片不会放大；缩小的照片会在文件名后注明大小"))
        self.output_box = PopUpButton()
        self.output_box.activated.connect(self._output_chosen)
        self.replace = CheckBox(tr("替换同名的 HEIC"))
        self.replace.toggled.connect(self._show_replace)
        self.replace_note = label("", "caption")
        form.addRow(label(tr("图像大小")), self.size_box)
        form.addRow(label(tr("保存到")), self.output_box)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.replace)
        row.addWidget(self.replace_note)
        row.addStretch()
        form.addRow(label(""), row)
        card.add_layout(form)
        layout.addWidget(card)
        self._show_replace()

        self.footer = QStackedWidget()
        self.footer.setSizePolicy(self.footer.sizePolicy().horizontalPolicy(), self.footer.sizePolicy().Policy.Fixed)
        self.message = label("", "caption")
        self.undo_button = link_button(tr("撤销"))
        self.undo_button.clicked.connect(self.undo)
        self.convert_button = button("", accent=True)
        self.convert_button.clicked.connect(self.convert)
        self._footer(self.message, self.undo_button, None, self.convert_button)

        progress = QVBoxLayout()
        progress.setSpacing(6)
        self.progress_text = label("", "caption")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(tr("转换进度"))
        progress.addWidget(self.progress_text)
        progress.addWidget(self.progress)
        self.stop_button = button(tr("取消"))
        self.stop_button.clicked.connect(self.stop)
        self._footer(progress, self.stop_button)

        result = QVBoxLayout()
        result.setSpacing(2)
        self.result_title = label("", "headline")
        self.result_detail = label("", "caption")
        result.addWidget(self.result_title)
        result.addWidget(self.result_detail)
        self.reveal_button = button(self.main._reveal_text())
        self.reveal_button.clicked.connect(self._reveal_result)
        self.done_button = button(tr("完成"), accent=True)
        self.done_button.clicked.connect(self.clear_finished)
        self._footer(result, None, self.reveal_button, self.done_button)
        layout.addWidget(self.footer)

        for widget in self.findChildren(QPushButton):
            widget.setAutoDefault(False)  # Return belongs to the phase, see keyPressEvent
        self.commands = {"Ctrl+O": self.choose_files, "Ctrl+Shift+O": self.choose_folder, "Ctrl+Z": self.undo,
                         "Ctrl+Return": self._main_action, "Ctrl+A": self.list.selectAll}
        for sequence, handler in self.commands.items():
            # The macOS menu bar owns these keys and passes them on (MainWindow._build_menu_bar).
            if not (MACOS and sequence in ("Ctrl+O", "Ctrl+Z", "Ctrl+Return")):
                QShortcut(QKeySequence(sequence), self).activated.connect(handler)
        for sequence in ("Delete", "Backspace"):
            QShortcut(QKeySequence(sequence), self).activated.connect(self.remove_selected)

    def _footer(self, *parts):
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for part in parts:
            if part is None:
                row.addStretch()
            elif isinstance(part, QVBoxLayout):
                row.addLayout(part, 1)
            else:
                row.addWidget(part)
        self.footer.addWidget(page)

    # ----- state ----------------------------------------------------------------------------
    def photos(self) -> list[Photo]:
        return [self.list.item(row) for row in range(self.list.count())]

    @property
    def converting(self) -> bool:
        return self.phase == "converting"

    def _refresh(self):
        photos, chosen = self.photos(), self.list.selectedItems()
        idle = not self.converting
        self.pages.setCurrentWidget(self.list if photos else self.empty)
        if self.collecting:
            self.summary.setText(tr("正在查找照片…"))
        elif len(chosen) > 1:
            self.summary.setText(tr("已选择 {0} 张，共 {1} 张", len(chosen), len(photos)))
        else:
            self.summary.setText(tr("{0} 张照片，{1}", len(photos), file_size(sum(p.size for p in photos))) if photos else "")
        for widget in (self.files_button, self.folder_button, self.options):
            widget.setEnabled(idle)
        self.clear_button.setEnabled(idle and bool(photos))
        # The whole list is converted. Say so when only part of it is selected.
        self.convert_button.setText(tr("全部转换") if 0 < len(chosen) < len(photos) else tr("转换"))
        self.convert_button.setEnabled(bool(photos) and not self.collecting)
        self.undo_button.setVisible(bool(self.removed))
        self.footer.setCurrentIndex(("ready", "converting", "finished").index(self.phase))
        self._show_progress()
        stopping = self.cancel.is_set()
        self.stop_button.setText(tr("正在取消…") if stopping else tr("取消"))
        self.stop_button.setEnabled(not stopping)

    def _show_progress(self):
        self.progress.setRange(0, max(1, self._total))
        self.progress.setValue(self._done)
        self.progress_text.setText(tr("正在转换，已完成 {0} / {1}", self._done, self._total))

    def _thumbnail_ready(self, _):
        self.list.viewport().update()

    def _show_replace(self, *_):
        self.replace_note.setText(tr("已有的同名 HEIC 会被覆盖，无法恢复") if self.replace.isChecked()
                                  else tr("已有同名 HEIC 的照片会跳过"))

    # ----- background work ------------------------------------------------------------------
    def _submit(self, function, result):
        job = Job(function)
        self._jobs.add(job)
        self.main.jobs.add(job)  # so that quitting waits until the files being written are complete
        job.signals.item.connect(self._photo_changed, Qt.ConnectionType.QueuedConnection)
        job.signals.result.connect(result, Qt.ConnectionType.QueuedConnection)
        job.signals.failed.connect(self._failed, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(lambda: self._job_finished(job), Qt.ConnectionType.QueuedConnection)
        self._pool.start(job)

    def _job_finished(self, job):
        self._jobs.discard(job)
        if self.closed and not self._jobs:
            self.deleteLater()
        self.main.job_finished(job)

    def _failed(self, message: str):
        reason = message.splitlines()[-1]
        if self.converting:
            self._finished({"converted": 0, "skipped": 0, "failed": 0}, reason)
        else:
            self.collecting = max(0, self.collecting - 1)
            self.message.setText(reason)
            self._refresh()

    # ----- the list -------------------------------------------------------------------------
    def choose_files(self):
        if self.converting:
            return
        patterns = " ".join(f"*{suffix}" for suffix in sorted(CONVERTIBLE))
        names, _ = QFileDialog.getOpenFileNames(self, tr("选择图片"), str(self.main.root or Path.home()),
                                                f"{tr('图片')} ({patterns})")
        self.add([Path(name) for name in names])

    def choose_folder(self):
        if self.converting:
            return
        folder = QFileDialog.getExistingDirectory(self, tr("选择文件夹"), str(self.main.root or Path.home()))
        self.add([Path(folder)] if folder else [])

    def add(self, paths: list[Path]):
        """Photos and folders, subfolders included. Searching a network drive may take long."""
        if not paths or self.converting:
            return

        def collect(_):
            found = []
            for path in collect_photos(paths):
                try:
                    found.append((path, os.path.normcase(os.path.realpath(path)), path.stat().st_size))
                except OSError:
                    continue
            return found

        self.collecting += 1
        self.message.clear()
        self._refresh()
        self._submit(collect, self._collected)

    def _collected(self, found: list[tuple[Path, str, int]]):
        self.collecting -= 1
        known = {photo.key for photo in self.photos()}
        new = [entry for entry in found if entry[1] not in known and not known.add(entry[1])]
        if new and self.phase == "finished":
            self.clear_finished()  # new photos begin a new batch
        for path, key, size in new:
            self._numbers += 1
            self.list.addItem(Photo(self._numbers, path, key, size))
        if new:
            self.list.setFocus()  # Return now converts, instead of choosing more photos
        else:
            self.message.setText(tr("这些照片已经在列表中") if found else tr("没有找到支持的照片"))
        self._refresh()

    def _take(self, photos: list[Photo]):
        for photo in photos:
            self.list.takeItem(self.list.row(photo))

    def remove(self, photos: list[Photo]):
        if not photos or self.phase != "ready":
            return
        last = self.list.row(photos[-1])
        self._take(photos)
        self.removed.append(photos)
        if self.list.count():
            self.list.setCurrentRow(min(max(0, last - len(photos) + 1), self.list.count() - 1))
        self.message.setText(tr("已移除 {0} 张照片", len(photos)))
        self._refresh()

    def remove_selected(self):
        self.remove(sorted(self.list.selectedItems(), key=self.list.row))

    def clear(self):
        if self.phase == "finished":
            self.clear_finished()
        self.remove(self.photos())

    def undo(self):
        if not self.removed or self.phase != "ready":
            return
        known = {photo.key for photo in self.photos()}  # the same photo may have been added again
        back = [photo for photo in self.removed.pop() if photo.key not in known]
        order = [photo.number for photo in self.photos()]
        self.list.clearSelection()
        for photo in back:
            row = sum(number < photo.number for number in order)
            self.list.insertItem(row, photo)
            order.insert(row, photo.number)
            photo.setSelected(True)
        self.message.clear()
        self._refresh()

    def _menu(self, position):
        photo = self.list.itemAt(position)
        if photo is None:
            return
        menu = QMenu(self)
        menu.addAction(tr("打开"), lambda: self.open(photo))
        menu.addAction(self.main._reveal_text(), lambda: self.reveal(photo))
        menu.addSeparator()
        menu.addAction(tr("从列表中移除"), self.remove_selected).setEnabled(self.phase == "ready")
        menu.exec(self.list.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _exists(self, photo: Photo) -> bool:
        if photo.file.exists():
            return True
        self.message.setText(tr("找不到这个文件"))
        return False

    def open(self, photo: Photo):
        if self._exists(photo):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(photo.file)))

    def reveal(self, photo: Photo):
        if self._exists(photo):
            self.main.reveal({"primary": str(photo.file)})

    def _reveal_result(self):
        for state in ("converted", "skipped"):
            for photo in self.photos():
                if photo.state == state:
                    self.reveal(photo)
                    return

    # ----- where to save --------------------------------------------------------------------
    def _set_output(self, folder: Path | None):
        self.output = folder
        self.output_box.clear()
        self.output_box.addItem(tr("原图旁边"), "")
        if folder:
            self.output_box.addItem(folder.name or str(folder), str(folder))
            self.output_box.setCurrentIndex(1)
        self.output_box.addItem(tr("其他文件夹…"), None)
        self.output_box.setToolTip(str(folder) if folder else "")

    def _output_chosen(self, _):
        choice = self.output_box.currentData()
        folder = Path(choice) if choice else None
        if choice is None:
            chosen = QFileDialog.getExistingDirectory(self, tr("选择保存位置"), str(self.output or Path.home()))
            folder = Path(chosen) if chosen else self.output
        self._set_output(folder)
        self.main.store.set_setting("heic_output", str(folder) if folder else None)

    # ----- converting -----------------------------------------------------------------------
    def convert(self):
        photos = self.photos()
        if self.phase != "ready" or not photos or self.collecting:
            return
        for photo in photos:
            photo.show("waiting")
        self.removed.clear()
        self.message.clear()
        self.list.clearSelection()  # its colour would distract from the results
        self.cancel.clear()
        self._done, self._total, self.phase = 0, len(photos), "converting"
        self._refresh()
        self.stop_button.setFocus()
        numbers = {photo.path: photo.number for photo in photos}
        files = [(photo.path, self.output or photo.path.parent) for photo in photos]
        size, replace = self.size_box.currentData(), self.replace.isChecked()
        mark, cancelled = size_mark(size), self.cancel.is_set

        def work(signals):
            def emit(source, state, target, reason):
                written = target.stat().st_size if state == "converted" else 0
                signals.item.emit((numbers[source], state, target, reason, written))

            return convert_photos(plan_outputs(files, SIZES[size], mark), SIZES[size], replace,
                                  cancelled=cancelled, emit=emit)

        self._by_number = {photo.number: photo for photo in photos}
        self._submit(work, self._finished)

    def _photo_changed(self, event):
        number, state, target, reason, written = event
        self._by_number[number].show(state, target, reason, written)
        if state != "working":
            self._done += 1
            self._show_progress()

    def stop(self):
        if self.converting:
            self.cancel.set()
            self._refresh()

    def _finished(self, counts: dict, problem: str = ""):
        self.phase = "finished"
        done = [photo for photo in self.photos() if photo.state == "converted"]
        saved = sum(photo.size - photo.saved_size for photo in done)
        parts = [tr("节省 {0}", file_size(saved)) if saved >= 0 else tr("体积增加 {0}", file_size(-saved))] if done else []
        if counts["skipped"]:
            parts.append(tr("跳过 {0} 张", counts["skipped"]))
        if counts["failed"]:
            parts.append(tr("{0} 张未能转换", counts["failed"]))
        count = counts["converted"]
        self.result_title.setText(
            tr("转换未完成") if problem
            else tr("已取消，完成了 {0} 张", count) if self.cancel.is_set() else tr("已转换 {0} 张照片", count)
        )
        self.result_detail.setText(problem or tr("，").join(parts))
        self.reveal_button.setVisible(bool(counts["converted"] + counts["skipped"]))
        self._refresh()
        if self.closed:
            return
        self.done_button.setFocus()
        failed = next((photo for photo in self.photos() if photo.state == "failed"), None)
        if failed:
            self.list.scrollToItem(failed, QAbstractItemView.ScrollHint.PositionAtCenter)
        QApplication.alert(self)  # only noticeable while another app is in front

    def clear_finished(self):
        """Photos that failed or were not begun stay, ready for another try."""
        self._take([photo for photo in self.photos() if photo.state in ("converted", "skipped")])
        self.phase = "ready"
        self._refresh()
        self.list.setFocus()

    # ----- window ---------------------------------------------------------------------------
    def _main_action(self):
        {"ready": self.convert, "finished": self.clear_finished}.get(self.phase, lambda: None)()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            focus = QApplication.focusWidget()
            focus.click() if isinstance(focus, QPushButton) else self._main_action()
            return
        super().keyPressEvent(event)

    def reject(self):
        """Escape stops the conversion or clears the selection; it does not close the window."""
        self.stop() if self.converting else self.list.clearSelection()

    def dragEnterEvent(self, event):
        if not self.converting and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.message.setText(tr("松手即可添加"))

    def dragLeaveEvent(self, event):
        self.message.clear()

    def dropEvent(self, event):
        self.message.clear()
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.add([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])

    def closeEvent(self, event):
        if self.converting and not confirm(
            self, tr("还有照片正在转换"), tr("现在关闭会停止转换。已经转换好的照片会保留。"),
            tr("停止并关闭"), tr("继续转换"), risky=True,
        ):
            event.ignore()
            return
        self.cancel.set()
        self.closed = True
        self.main.converter = None
        event.accept()
        if not self._jobs:
            self.deleteLater()
