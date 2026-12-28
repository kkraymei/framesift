"""Offline desktop annotator for a small human-labelled focus/subject dataset.

Run with the project's Python.  Originals are only opened for reading; annotations are
atomically saved to one JSON file that must lie outside every photo directory.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from PySide6.QtCore import QPointF, QRectF, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from frameshift.annotation import FOCUS_STATES, AnnotationBook  # noqa: E402
from frameshift.decoder import decode_asset  # noqa: E402
from frameshift.discovery import discover  # noqa: E402
from frameshift.models import Asset  # noqa: E402


def candidates(sources: list[Path], recursive: bool, limit: int) -> list[Asset]:
    """Deterministic round-robin sample across source folders."""
    queues = []
    for source in sources:
        errors: list[str] = []
        assets = discover(source, recursive, lambda: False, errors.append)
        if errors:
            raise ValueError("; ".join(errors))
        queues.append(sorted(assets, key=lambda asset: str(asset.primary).lower()))
    found: list[Asset] = []
    while len(found) < limit and any(queues):
        for queue in queues:
            if queue and len(found) < limit:
                found.append(queue.pop(0))
    return found


class Canvas(QWidget):
    inspectPoint = Signal(float, float)
    boxDrawn = Signal(object)
    keyPressed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(640, 440)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.image: QImage | None = None
        self.detail = None
        self.zoom = 1
        self.box: list[float] | None = None
        self._anchor: QPointF | None = None
        self._preview: list[float] | None = None

    def set_photo(self, picture, box):
        rgb = picture.convert("RGB")
        data = rgb.tobytes("raw", "RGB")
        self.image = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
        self.box, self._anchor, self._preview = box, None, None
        self.update()

    def clear_photo(self):
        self.detail = None
        self.image, self.box, self._anchor, self._preview = None, None, None, None
        self.update()

    def target(self) -> QRectF:
        if self.image is None or self.image.isNull():
            return QRectF()
        margin = 10.0
        scale = min((self.width() - 2 * margin) / self.image.width(), (self.height() - 2 * margin) / self.image.height())
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _normal(self, position: QPointF, clamp=False) -> tuple[float, float] | None:
        target = self.target()
        if target.isEmpty():
            return None
        x, y = (position.x() - target.left()) / target.width(), (position.y() - target.top()) / target.height()
        if not clamp and not (0 <= x <= 1 and 0 <= y <= 1):
            return None
        return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))

    def mousePressEvent(self, event):
        if self.detail is not None:
            self.detail = None
            self.update()
            return
        point = self._normal(event.position())
        if event.button() == Qt.MouseButton.RightButton and point is not None and self._anchor is None:
            self.inspectPoint.emit(*point)
            return
        if event.button() == Qt.MouseButton.LeftButton and point is not None:
            self._anchor = event.position()
            self._preview = [*point, *point]
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._anchor is not None:
            start = self._normal(self._anchor)
            end = self._normal(event.position(), clamp=True)
            if start is not None and end is not None:
                self._preview = [min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])]
                self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._anchor is not None and event.button() == Qt.MouseButton.LeftButton:
            preview, self._anchor, self._preview = self._preview, None, None
            target = self.target()
            if preview is not None and (preview[2] - preview[0]) * target.width() >= 6 and (preview[3] - preview[1]) * target.height() >= 6:
                self.box = preview
                self.boxDrawn.emit(list(preview))
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self.detail is None:
            return super().wheelEvent(event)
        self.zoom = max(1, min(4, self.zoom * 2 if event.angleDelta().y() > 0 else self.zoom // 2))
        self.update()

    def keyPressEvent(self, event):
        if self.detail is not None and event.key() == Qt.Key.Key_Escape:
            self.detail = None
            self.update()
            return
        self.keyPressed.emit(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(24, 26, 31))
        if self.detail is not None:
            photo, x, y = self.detail
            scale = self.zoom / self.devicePixelRatioF()
            w = min(photo.width, max(1, int(self.width() / scale)))
            h = min(photo.height, max(1, int(self.height() / scale)))
            left = max(0, min(photo.width - w, round(x * photo.width - w / 2)))
            top = max(0, min(photo.height - h, round(y * photo.height - h / 2)))
            data = photo.crop((left, top, left + w, top + h)).convert("RGB").tobytes()
            crop = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888)
            rect = QRectF(0, 0, w * scale, h * scale)
            rect.moveCenter(QRectF(self.rect()).center())
            painter.drawImage(rect, crop)
            painter.fillRect(0, 0, 330, 30, QColor(0, 0, 0, 180))
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(10, 21, f"原图 {self.zoom * 100}% · 滚轮缩放 · 单击返回")
            return
        if self.image is None or self.image.isNull():
            painter.setPen(QColor(180, 184, 194))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "无法显示照片")
            return
        target = self.target()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, self.image)
        box = self._preview or self.box
        if box is not None:
            colour = QColor(90, 220, 160) if self._preview is None else QColor(255, 190, 60)
            painter.setPen(QPen(colour, 3))
            painter.drawRect(QRectF(
                target.left() + box[0] * target.width(), target.top() + box[1] * target.height(),
                (box[2] - box[0]) * target.width(), (box[3] - box[1]) * target.height(),
            ))
            painter.setPen(colour)
            painter.drawText(QPointF(target.left() + box[0] * target.width() + 5, target.top() + box[1] * target.height() - 6), "正确主体")


class Annotator(QMainWindow):
    def __init__(self, book: AnnotationBook, assets: dict[str, Asset]):
        super().__init__()
        self.book, self.assets = book, assets
        self.ids = list(book.items)
        self.index = next((i for i, identity in enumerate(self.ids) if not self._complete(book.items[identity])), 0)
        self.setWindowTitle("FrameShift · 对焦与主体人工标注")
        self.resize(1180, 820)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.canvas = Canvas()
        self.full_photo = None
        self.canvas.inspectPoint.connect(self.inspect_point)
        self.canvas.boxDrawn.connect(self._box_drawn)
        self.canvas.keyPressed.connect(self._key)
        layout.addWidget(self.canvas, 1)
        row = QHBoxLayout()

        def action(text, slot):
            widget = QPushButton(text)
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            widget.clicked.connect(slot)
            row.addWidget(widget)
            return widget

        action("← 上一张", lambda: self.go(-1))
        action("下一张 →", lambda: self.go(1))
        action("1 合焦", lambda: self.mark("sharp"))
        action("2 不实/抖动", lambda: self.mark("soft"))
        action("3 不确定", lambda: self.mark("uncertain"))
        action("U 无主体", self.no_subject)
        action("R 清除框", self.clear_box)
        row.addWidget(QLabel("右击看原图 · 滚轮缩放"))
        layout.addLayout(row)
        notes = QHBoxLayout()
        notes.addWidget(QLabel("备注："))
        self.note = QLineEdit()
        self.note.setPlaceholderText("可选；例如：背景清楚、主体因快门抖动模糊")
        self.note.editingFinished.connect(self._note)
        notes.addWidget(self.note, 1)
        layout.addLayout(notes)
        hint = QLabel("操作：拖拽画出正确的主要主体框 → 按 1/2/3 标记合焦状态并自动进入下一张。无主体按 U；重新框选直接拖拽；←/→ 翻页。原片只读，修改即时保存。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.show_current()

    @staticmethod
    def _complete(item: dict) -> bool:
        return item["focus"] in {"sharp", "soft", "uncertain"} and item["box_state"] in {"box", "none"}

    def identity(self) -> str:
        return self.ids[self.index]

    def inspect_point(self, x, y):
        asset = self.assets[self.identity()]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if self.full_photo is None:
                self.full_photo = decode_asset(asset, full=asset.primary == asset.raw).image
            self.canvas.zoom = 1
            self.canvas.detail = (self.full_photo, x, y)
            self.canvas.setFocus()
            self.canvas.update()
        except Exception as exc:
            self.status.setText(f"原图加载失败：{exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def show_current(self):
        self.full_photo = None
        if not self.ids:
            self.canvas.clear_photo()
            self.status.setText("没有可标注的照片")
            return
        item = self.book.items[self.identity()]
        self.note.blockSignals(True)
        self.note.setText(item["notes"])
        self.note.blockSignals(False)
        self.canvas.clear_photo()
        error = ""
        try:
            asset = self.assets[self.identity()]
            self.canvas.set_photo(decode_asset(asset, mode="balanced", limit=1600).image, item["box"])
        except Exception as exc:
            error = f" · 无法显示：{type(exc).__name__}: {exc}"
        counts = self.book.counts()
        focus = FOCUS_STATES[item["focus"]]
        box = "已框选" if item["box"] is not None else ("无主体" if item["box_state"] == "none" else "未标记")
        self.status.setText(
            f"{self.index + 1} / {len(self.ids)} · {Path(item['path']).name} · 主体框：{box} · 合焦：{focus}"
            f" · 已复核 {counts['reviewed']}/{counts['total']}（合焦 {counts['sharp']}，不实 {counts['soft']}）{error}"
        )
        self.canvas.setFocus()

    def go(self, step: int):
        if self.ids:
            self.index = min(len(self.ids) - 1, max(0, self.index + step))
            self.show_current()

    def _advance(self):
        if self.index + 1 < len(self.ids):
            self.index += 1
        self.show_current()

    def mark(self, state: str):
        if not self.ids:
            return
        identity = self.identity()
        complete = self.book.items[identity]["box_state"] in {"box", "none"}
        self.book.update(identity, focus=state, notes=self.note.text(), reviewed=complete)
        if complete:
            self._advance()
        else:
            self.show_current()
            self.status.setText(self.status.text() + " · 还需拖框标出正确主体，或按 U 标记没有主体")

    def _box_drawn(self, box):
        if not self.ids:
            return
        identity = self.identity()
        complete = self.book.items[identity]["focus"] in {"sharp", "soft", "uncertain"}
        self.book.update(identity, box=box, notes=self.note.text(), reviewed=complete)
        if complete:
            self._advance()
        else:
            self.show_current()
            self.status.setText(self.status.text() + " · 请按 1/2/3 标记合焦状态")

    def no_subject(self):
        if not self.ids:
            return
        identity = self.identity()
        complete = self.book.items[identity]["focus"] in {"sharp", "soft", "uncertain"}
        self.book.update(identity, box="none", notes=self.note.text(), reviewed=complete)
        if complete:
            self._advance()
        else:
            self.show_current()
            self.status.setText(self.status.text() + " · 无主体已记录，请按 1/2/3 标记合焦状态")

    def clear_box(self):
        if not self.ids:
            return
        identity = self.identity()
        item = self.book.items[identity]
        self.book.update(identity, box=None, box_state="", reviewed=False, notes=self.note.text())
        self.show_current()
        if item["focus"]:
            self.status.setText(self.status.text() + " · 已清除主体框")

    def _note(self):
        if self.ids:
            self.book.update(self.identity(), notes=self.note.text())
            self.canvas.setFocus()

    def _key(self, event):
        key = event.key()
        if key == Qt.Key.Key_1:
            self.mark("sharp")
        elif key == Qt.Key.Key_2:
            self.mark("soft")
        elif key == Qt.Key.Key_3:
            self.mark("uncertain")
        elif key == Qt.Key.Key_U:
            self.no_subject()
        elif key in (Qt.Key.Key_R, Qt.Key.Key_Backspace):
            self.clear_box()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.go(-1)
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.go(1)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="FrameShift: 人工标注正确主体框与合焦状态（不改写原片）")
    parser.add_argument("--photos", type=Path, nargs="+", required=True, help="一个或多个照片目录（只读）")
    parser.add_argument("--output", type=Path, required=True, help="标注 JSON；必须在所有照片目录之外")
    parser.add_argument("--limit", type=int, default=200, help="目标总条数（已有标注会保留并计入）")
    parser.add_argument("--no-recursive", action="store_true", help="不扫描子文件夹")
    options = parser.parse_args(argv)
    sources = [path.resolve() for path in options.photos]
    if any(not source.is_dir() for source in sources):
        parser.error("每个 --photos 路径都必须是照片目录")
    if options.limit < 1:
        parser.error("--limit 必须为正数")
    try:
        book = AnnotationBook(options.output.resolve(), sources)
        assets = {}
        for identity, item in book.items.items():
            path = Path(item["path"])
            raw = Path(item["raw"]) if item.get("raw") else None
            asset = Asset((path, raw) if raw else (path,), path, raw)
            assets[identity] = asset
        missing = max(0, options.limit - len(book.items))
        for asset in candidates(sources, not options.no_recursive, missing):
            identity = book.add_asset(asset)
            assets[identity] = asset
        book.save()
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    application = QApplication(sys.argv[:1])
    application.setApplicationName("FrameShift 标注")
    window = Annotator(book, assets)
    window.show()
    code = application.exec()
    counts = book.counts()
    print(f"标注已保存到 {book.output} · 已复核 {counts['reviewed']}/{counts['total']} · 不实 {counts['soft']}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
