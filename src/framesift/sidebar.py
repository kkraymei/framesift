"""Source-list sidebar: library views, marks and subject categories with counts."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .i18n import say, tr
from .icons import paint_icon
from .library import UNSET_ACTION
from .subjects import SUBJECTS
from .widgets import label

KEY = Qt.ItemDataRole.UserRole
COUNT = Qt.ItemDataRole.UserRole + 1
ICON = Qt.ItemDataRole.UserRole + 2
HEADER = Qt.ItemDataRole.UserRole + 3

LIBRARY = [
    ("all", "所有照片", "photo", "accent"),
    ("similar", "相似组", "stack", "accent"),
    ("flagged", "质量提示", "warning", "orange"),
    ("errors", "无法读取", "exclamation.octagon", "red"),
]
MARK_ITEMS = [
    ("keep", "保留候选", "check.circle", "green"),
    ("review", "待检查", "clock", "orange"),
    ("ignore", "忽略", "xmark.circle", "secondary"),
]
SUBJECT_ICONS = {
    "人物": "person", "飞机": "airplane", "汽车": "car", "动物": "pawprint", "其他": "cube", "待确认": "questionmark.square",
}


class _Delegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 30 if index.data(HEADER) else 28)

    def paint(self, painter: QPainter, option, index):
        p = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(0, 1, -8, -1)
        if index.data(HEADER):
            painter.setPen(p.q("secondary"))
            painter.setFont(theme.font(theme.FONT_CAPTION, QFont.Weight.DemiBold))
            painter.drawText(rect.adjusted(6, 8, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             index.data(Qt.ItemDataRole.DisplayRole))
            painter.restore()
            return
        selected = option.state & QStyle.StateFlag.State_Selected
        hovered = option.state & QStyle.StateFlag.State_MouseOver
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("selection") if selected else p.q("control", 0.7))
            painter.drawRoundedRect(rect, 6, 6)
        icon_name, role = index.data(ICON) or ("", "")
        indent = 14 if index.parent().parent().isValid() else 0  # poses below 人物
        if icon_name:
            paint_icon(painter, icon_name, QRectF(rect.left() + 8 + indent, rect.center().y() - 8, 16, 16),
                       p.q(role or "accent"), 1.7)
        count = index.data(COUNT)
        painter.setFont(theme.font(theme.FONT_BODY, QFont.Weight.Medium if selected else QFont.Weight.Normal))
        painter.setPen(p.q("label"))
        room = 16 + painter.fontMetrics().horizontalAdvance(str(count)) if count else 8
        text_rect = rect.adjusted(32 + indent, 0, -room, 0)
        text = painter.fontMetrics().elidedText(index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight,
                                                int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        if count is not None:
            painter.setFont(theme.font(12))
            painter.setPen(p.q("secondary"))
            if count:  # a column of zeros is noise
                painter.drawText(rect.adjusted(0, 0, -8, 0),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(count))
        painter.restore()


class Sidebar(QWidget):
    viewChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(190)
        self.setMaximumWidth(300)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 0, 8)
        layout.setSpacing(6)
        self.tree = QTreeWidget()
        self.tree.setObjectName("sidebarTree")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemDelegate(_Delegate(self.tree))
        self.tree.setMouseTracking(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tree.currentItemChanged.connect(self._changed)
        self.tree.itemClicked.connect(self._clicked)
        layout.addWidget(self.tree, 1)
        self.footer = label("", "caption", wrap=True)
        self.footer.setContentsMargins(8, 0, 8, 0)
        layout.addWidget(self.footer)
        self.items: dict[str, QTreeWidgetItem] = {}
        self._build()
        theme.theme.changed.connect(self.tree.viewport().update)

    def _item(self, parent, key, text, icon_name="", role="") -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [text])
        item.setData(0, KEY, key)
        item.setData(0, ICON, (icon_name, role))
        item.setData(0, COUNT, 0)
        self.items[key] = item
        return item

    def _header(self, text) -> QTreeWidgetItem:
        item = QTreeWidgetItem(self.tree, [text])
        item.setData(0, HEADER, True)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setExpanded(True)
        return item

    def _build(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        self.items = {}
        library = self._header(tr("资料库"))
        for key, text, icon_name, role in LIBRARY:
            self._item(library, key, say(text), icon_name, role)
        marks = self._header(tr("标记"))
        for key, text, icon_name, role in MARK_ITEMS:
            self._item(marks, key, say(text), icon_name, role)
        subjects = self._header(tr("主体"))
        self._item(subjects, "subjects", tr("全部主体"), "sparkles", "accent")
        for primary in SUBJECTS:
            self._item(subjects, f"subject:{primary}", say(primary), SUBJECT_ICONS[primary], "accent")
        for header in (library, marks, subjects):
            header.setExpanded(True)
        self.tree.setCurrentItem(self.items["all"])
        self.tree.blockSignals(False)

    def current(self) -> str:
        item = self.tree.currentItem()
        return item.data(0, KEY) if item is not None and item.data(0, KEY) else "all"

    def select(self, key: str, notify: bool = True):
        item = self.items.get(key) or self.items["all"]
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        if not notify:
            self.tree.blockSignals(True)
        self.tree.setCurrentItem(item)
        if not notify:
            self.tree.blockSignals(False)

    def set_counts(self, counts: dict[str, int], actions: list[str]):
        current = self.current()
        person = self.items["subject:人物"]
        wanted = [f"subject:人物:{action}" for action in actions]
        existing = [person.child(i).data(0, KEY) for i in range(person.childCount())]
        if existing != wanted:
            self.tree.blockSignals(True)
            for index in reversed(range(person.childCount())):
                child = person.takeChild(index)
                self.items.pop(child.data(0, KEY), None)
            for action in actions:
                self._item(person, f"subject:人物:{action}", say(action or UNSET_ACTION), "figure", "secondary")
            person.setExpanded(True)
            if current in self.items:
                self.tree.setCurrentItem(self.items[current])
            self.tree.blockSignals(False)
        for key, item in self.items.items():
            item.setData(0, COUNT, counts.get(key, 0))
        errors = self.items["errors"]
        errors.setHidden(not counts.get("errors"))
        if current not in self.items or self.items[current].isHidden():
            self.select("all")
        self.tree.viewport().update()

    def _changed(self, current, previous):
        if current is not None and current.data(0, KEY):
            self.viewChanged.emit(current.data(0, KEY))

    def _clicked(self, item, column):
        if item.data(0, HEADER):
            item.setExpanded(not item.isExpanded())
