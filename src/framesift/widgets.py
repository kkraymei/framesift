"""Small native-feeling controls: segmented control, star rating, grouped cards, histogram."""

from __future__ import annotations

from math import log1p

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyleOptionButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .desktop import keys
from .i18n import tr
from .icons import ICON_SIZE, icon, paint_icon


def label(text: str = "", role: str = "", wrap: bool = False, selectable: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


class ElidedLabel(QLabel):
    """Single-line label that shrinks with an ellipsis instead of forcing its layout wider."""

    def __init__(self, text: str = "", role: str = "", mode=Qt.TextElideMode.ElideRight):
        super().__init__(text)
        self.mode = mode
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(24)

    def minimumSizeHint(self):
        return QSize(24, super().minimumSizeHint().height())

    def setText(self, text: str):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        room = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), self.mode, room.width())
        painter.drawText(room, int(self.alignment() | Qt.AlignmentFlag.AlignVCenter), text)


class AdaptiveBar(QWidget):
    """A row of controls that is told when its width no longer fits, so it can use a second line."""

    def __init__(self, arrange):
        super().__init__()
        self.arrange = arrange  # called with the new width

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.arrange(event.size().width())


def button(text: str = "", icon_name: str | None = None, *, accent=False, flat=False, tip="") -> QPushButton:
    widget = QPushButton(text)
    if icon_name:
        widget.setIcon(icon(icon_name, "accent_text" if accent else None))
        widget.setIconSize(QSize(16, 16))
    if accent:
        widget.setProperty("accent", True)
    if flat:
        widget.setProperty("flat", True)
    if tip:
        widget.setToolTip(tip)
    return widget


def link_button(text: str, tip: str = "") -> QPushButton:
    """Text action inside a card. Only links show the pointing hand; buttons keep the arrow."""
    widget = button(text, flat=True, tip=tip)
    widget.setProperty("link", True)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


class Disclosure(QPushButton):
    """Shows or hides the part below it. The words stay the same, only the chevron turns."""

    def __init__(self, text: str = "", tip: str = ""):
        super().__init__(text)
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setProperty("disclosure", True)
        self.setIconSize(QSize(12, 12))
        self.toggled.connect(self._turn)
        theme.theme.changed.connect(self._turn)
        self._turn()

    def _turn(self, *_):
        self.setIcon(icon("chevron.down" if self.isChecked() else "chevron.right", "secondary"))
        self.setAccessibleDescription(tr("已展开") if self.isChecked() else tr("已收起"))


def set_accent(widget: QPushButton, icon_name: str | None, accent: bool) -> None:
    """Move the filled look between buttons, so that one of them is always the next step."""
    if bool(widget.property("accent")) == accent:
        return
    widget.setProperty("accent", accent)
    if icon_name:
        widget.setIcon(icon(icon_name, "accent_text" if accent else None))
    restyle(widget)


def tool_button(icon_name: str, tip: str, text: str = "", checkable=False) -> QToolButton:
    widget = QToolButton()
    widget.setIcon(icon(icon_name))
    widget.setIconSize(ICON_SIZE)
    widget.setToolTip(tip)
    # The icon alone says nothing to a screen reader; a short name reads better than the tip.
    widget.setAccessibleName(text or tip)
    if text:
        widget.setAccessibleDescription(tip)
    widget.setProperty("flat", True)
    widget.setCheckable(checkable)
    widget.setAutoRaise(True)
    if text:
        widget.setText(text)
        widget.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    return widget


class PopUpButton(QComboBox):
    """Pop-up button with the double chevron that marks a choice from a list."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        colour = theme.current().q("secondary" if self.isEnabled() else "tertiary")
        paint_icon(painter, "chevron.up.down", QRectF(self.width() - 19, self.height() / 2 - 6, 12, 12), colour, 2.4)

    def wheelEvent(self, event):
        # Scrolling the inspector must not change a value that passes under the pointer.
        event.ignore()


class CheckBox(QCheckBox):
    """The style sheet fills the box; the mark itself is drawn here."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            option = QStyleOptionButton()
            self.initStyleOption(option)
            box = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
            paint_icon(QPainter(self), "checkmark", QRectF(box).adjusted(1.5, 1.5, -1.5, -1.5),
                       theme.current().q("accent_text"), 3.4)


class NumberField(QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        colour = theme.current().q("secondary" if self.isEnabled() else "tertiary")
        paint_icon(painter, "chevron.up.down", QRectF(self.width() - 17, self.height() / 2 - 6, 12, 12), colour, 2.4)


def _alert_box(parent, title: str, text: str) -> QMessageBox:
    """macOS alert layout: app icon, one bold sentence, then the explanation."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(title)
    box.setInformativeText(text)
    box.setIconPixmap(QGuiApplication.windowIcon().pixmap(56, 56))
    if parent is not None:
        box.setWindowModality(Qt.WindowModality.WindowModal)  # a sheet on macOS
    return box


def alert(parent, title: str, text: str = "") -> None:
    box = _alert_box(parent, title, text)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def confirm(parent, title: str, text: str, action: str, cancel: str, risky: bool = False) -> bool:
    """Ask before an action. The button names what will happen instead of "yes". Return chooses
    a ``risky`` action only when its button was reached on purpose."""
    box = _alert_box(parent, title, text)
    accept = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    reject = box.addButton(cancel, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(reject if risky else accept)
    box.setEscapeButton(reject)
    box.exec()
    return box.clickedButton() is accept


def menu_section(menu: QMenu, title: str) -> None:
    """A visible group title; QMenu.addSection draws only a line in this style."""
    if menu.actions():
        menu.addSeparator()
    menu.addAction(title).setEnabled(False)


def separator() -> QFrame:
    line = QFrame()
    line.setObjectName("separator")
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


def restyle(widget: QWidget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class Card(QFrame):
    """Inset grouped section: a caption above a rounded card (iOS/macOS Settings style)."""

    def __init__(self, title: str = "", parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        self.title = label(title, "sectionHeader")
        self.title.setContentsMargins(10, 0, 0, 0)
        outer.addWidget(self.title)
        self.title.setVisible(bool(title))
        self.body = QFrame()
        self.body.setObjectName("card")
        self.layout_ = QVBoxLayout(self.body)
        self.layout_.setContentsMargins(12, 10, 12, 10)
        self.layout_.setSpacing(8)
        outer.addWidget(self.body)

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self.layout_.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout):
        self.layout_.addLayout(layout)
        return layout


def paint_focus(widget: QWidget, painter: QPainter, radius: float):
    """The accent ring that shows where the keyboard is; it appears with Tab, not on a click."""
    if widget.hasFocus():
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(theme.current().q("accent"), 2))
        painter.drawRoundedRect(QRectF(widget.rect()).adjusted(1, 1, -1, -1), radius, radius)


class SegmentedControl(QWidget):
    """Apple-style segmented control. ``changed`` emits the data of the chosen segment."""

    changed = Signal(object)

    def __init__(self, segments: list[tuple[str, object]], parent=None, *, tips: list[str] | None = None):
        super().__init__(parent)
        self.segments = segments
        self.tips = tips or []
        self.index = 0
        self._hover = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        theme.theme.changed.connect(self.update)

    def sizeHint(self):
        metrics = self.fontMetrics()
        width = sum(metrics.horizontalAdvance(text) + 24 for text, _ in self.segments)
        return QSize(width, 26)

    def minimumSizeHint(self):
        return QSize(40 * len(self.segments), 26)

    def value(self):
        return self.segments[self.index][1] if 0 <= self.index < len(self.segments) else None

    def set_value(self, value, emit: bool = False):
        for index, (_, data) in enumerate(self.segments):
            if data == value:
                if index != self.index:
                    self.index = index
                    self.update()
                    if emit:
                        self.changed.emit(data)
                return

    def _rects(self) -> list[QRectF]:
        width = (self.width() - 4) / max(1, len(self.segments))
        return [QRectF(2 + i * width, 2, width, self.height() - 4) for i in range(len(self.segments))]

    def _at(self, point) -> int:
        return next((i for i, r in enumerate(self._rects()) if r.contains(QPointF(point))), -1)

    def mouseMoveEvent(self, event):
        hover = self._at(event.position())
        if hover != self._hover:
            self._hover = hover
            if 0 <= hover < len(self.tips):
                self.setToolTip(self.tips[hover])
            self.update()

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def mousePressEvent(self, event):
        index = self._at(event.position())
        if index >= 0 and self.isEnabled():
            changed = index != self.index
            self.index = index
            self.update()
            if changed:
                self.changed.emit(self.segments[index][1])

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step:
            index = max(0, min(len(self.segments) - 1, self.index + step))
            if index != self.index:
                self.index = index
                self.update()
                self.changed.emit(self.segments[index][1])
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(p.q("control"))
        painter.drawRoundedRect(QRectF(self.rect()), 7, 7)
        rects = self._rects()
        for index, rect in enumerate(rects):
            if index == self.index:
                painter.setBrush(p.q("control_pressed" if p.dark else "window"))
                if not p.dark:
                    painter.setPen(QPen(p.q("separator"), 0.5))
                painter.drawRoundedRect(rect, 5, 5)
                painter.setPen(Qt.PenStyle.NoPen)
            elif index == self._hover and self.isEnabled():
                painter.setBrush(p.q("control_hover"))
                painter.drawRoundedRect(rect, 5, 5)
            elif index > 0 and index != self.index + 1:
                painter.setPen(QPen(p.q("separator"), 1))
                painter.drawLine(QPointF(rect.left(), rect.top() + 5), QPointF(rect.left(), rect.bottom() - 5))
                painter.setPen(Qt.PenStyle.NoPen)
        font = QFont(self.font())
        for index, (rect, (text, _)) in enumerate(zip(rects, self.segments)):
            font.setWeight(QFont.Weight.DemiBold if index == self.index else QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(p.q("label" if self.isEnabled() else "tertiary"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        paint_focus(self, painter, 7)


class GradeControl(SegmentedControl):
    """Grades 0–4, "can't tell" and "doesn't apply" side by side: one click instead of a menu.
    Clicking the chosen one again takes it back, as with the stars. Nothing chosen is None."""

    SEGMENT = 20

    def __init__(self, name: str, unknown, not_applicable, parent=None):
        super().__init__([*((str(n), n) for n in range(5)), ("?", unknown), ("–", not_applicable)], parent)
        self.setAccessibleName(name)
        self.setMinimumHeight(24)
        self.setFixedWidth(self.SEGMENT * len(self.segments) + 4)
        self.set_value(None)

    def set_value(self, value, emit: bool = False):
        if value is None:
            self.index = -1
            self.update()
        else:
            super().set_value(value, emit)
        self._describe()

    def _choose(self, index: int):
        self.index = -1 if index == self.index else index
        self.update()
        self._describe()
        self.changed.emit(self.value())

    def _describe(self):
        self.setAccessibleDescription(self.tips[self.index] if 0 <= self.index < len(self.tips) else tr("待你评"))

    def mousePressEvent(self, event):
        index = self._at(event.position())
        if index >= 0 and self.isEnabled():
            self._choose(index)

    def keyPressEvent(self, event):
        """Digits belong to the grade while it has the focus; elsewhere 0–3 mark the photo."""
        if event.text() in ("0", "1", "2", "3", "4") and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            if int(event.text()) != self.index:
                self._choose(int(event.text()))
        elif event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            if self.index >= 0:
                self._choose(self.index)
        else:
            super().keyPressEvent(event)
            self._describe()


class Metrics(QWidget):
    """A few figures side by side, each with what it counts underneath."""

    def __init__(self, count: int):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(8)
        self.columns = []
        for _ in range(count):
            column = QWidget()
            stack = QVBoxLayout(column)
            stack.setContentsMargins(0, 0, 0, 0)
            stack.setSpacing(0)
            value, name = label("", "figure"), label("", "caption", wrap=True)
            value.setFixedHeight(26)  # digits alone are lower than digits next to Chinese characters
            stack.addWidget(value)
            stack.addWidget(name)
            row.addWidget(column, 1, Qt.AlignmentFlag.AlignTop)
            self.columns.append((column, value, name))

    def set_values(self, values: list[tuple[str, str, str]]):
        """(figure, what it counts, explanation) per column; missing ones are hidden."""
        for index, (column, value, name) in enumerate(self.columns):
            column.setVisible(index < len(values))
            if index < len(values):
                value.setText(values[index][0])
                name.setText(values[index][1])
                column.setToolTip(values[index][2])
        self.setVisible(bool(values))


class StarRating(QWidget):
    """Five clickable stars; clicking the current rating clears it (0). Hover previews."""

    rated = Signal(int)

    def __init__(self, size: int = 20, parent=None):
        super().__init__(parent)
        self.value = 0
        self.star = size
        self._hover = 0
        self._mixed = False
        self.setMouseTracking(True)
        self.setFixedSize(size * 5 + 4 * 4, size + 4)
        self.setAccessibleName(tr("我的星级"))
        self.setToolTip(keys(tr("点击星标评分；再次点击当前星级可清除评分。快捷键 Ctrl+0–5")))
        theme.theme.changed.connect(self.update)

    def set_value(self, value: int, mixed: bool = False):
        self.value, self._mixed = value, mixed
        self.update()

    def _star_at(self, x: float) -> int:
        return max(0, min(5, int(x // (self.star + 4)) + 1))

    def mouseMoveEvent(self, event):
        self._hover = self._star_at(event.position().x())
        self.update()

    def leaveEvent(self, event):
        self._hover = 0
        self.update()

    def mousePressEvent(self, event):
        if not self.isEnabled():
            return
        star = self._star_at(event.position().x())
        value = 0 if star == self.value and not self._mixed else star
        self.value, self._mixed = value, False
        self.update()
        self.rated.emit(value)

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        shown = self._hover or self.value
        for index in range(5):
            rect = QRectF(index * (self.star + 4), 2, self.star, self.star)
            filled = index < shown and not (self._mixed and not self._hover)
            color = p.q("yellow") if filled else p.q("tertiary")
            if self._hover and index < self._hover:
                color = p.q("yellow", 0.75)
            if not self.isEnabled():
                color = p.q("tertiary", 0.5)
            paint_icon(painter, "star.fill" if filled else "star", rect, color, 1.4)


class Histogram(QWidget):
    def __init__(self):
        super().__init__()
        self.values: list = []
        self.setMinimumHeight(64)
        self.setMaximumHeight(80)
        theme.theme.changed.connect(self.update)

    def set_values(self, values: list):
        self.values = values
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(bounds, 6, 6)
        painter.setClipPath(clip)
        painter.fillRect(bounds, p.q("window"))
        if not self.values or not max(self.values):
            return
        peak = log1p(max(self.values))
        step = bounds.width() / len(self.values)
        path = QPainterPath(QPointF(0, bounds.height()))
        for index, count in enumerate(self.values):
            path.lineTo(index * step, bounds.height() - log1p(count) / peak * (bounds.height() - 6))
        path.lineTo(bounds.width(), bounds.height())
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(p.q("secondary", 0.45))
        painter.drawPath(path)
        # Clip zones: first and last few levels.
        painter.fillRect(QRectF(0, 0, step * 6, bounds.height()), p.q("accent", 0.10))
        painter.fillRect(QRectF(bounds.width() - step * 6, 0, step * 6, bounds.height()), p.q("red", 0.10))


class SearchField(QLineEdit):
    def __init__(self, placeholder: str):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.setAccessibleName(placeholder)
        self.setTextMargins(20, 0, 0, 0)
        self.setMinimumWidth(180)
        self.setMaximumWidth(260)

    def paintEvent(self, event):
        # Drawn here because a leading QAction sits off-centre once the field has padding.
        super().paintEvent(event)
        paint_icon(QPainter(self), "magnifier", QRectF(8, self.height() / 2 - 7.5, 15, 15),
                   theme.current().q("secondary"), 1.9)


class EmptyState(QWidget):
    """Centered placeholder: symbol, title, explanation and optional primary action."""

    def __init__(self, icon_name: str, title: str, text: str, action: str = "", parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        self.symbol = QWidget()
        self.symbol.setFixedSize(64, 64)
        self.symbol.paintEvent = self._paint_symbol
        layout.addWidget(self.symbol, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(10)
        self.title = label(title, "title")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title)
        self.text = label(text, "secondary", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text.setFixedWidth(420)
        layout.addWidget(self.text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.action = None
        if action:
            layout.addSpacing(12)
            self.action = button(action, accent=True)
            self.action.setMinimumWidth(160)
            layout.addWidget(self.action, 0, Qt.AlignmentFlag.AlignHCenter)
        self.footer = label("", "caption", wrap=True)
        self.footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.footer.setFixedWidth(420)
        layout.addSpacing(8)
        layout.addWidget(self.footer, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)

    def _paint_symbol(self, event):
        painter = QPainter(self.symbol)
        paint_icon(painter, self.icon_name, QRectF(4, 4, 56, 56), theme.current().q("tertiary"), 1.2)

    def set_text(self, title: str, text: str, footer: str = ""):
        self.title.setText(title)
        self.text.setText(text)
        self.footer.setText(footer)
        self.footer.setVisible(bool(footer))
        self._fit_heights()

    def _fit_heights(self):
        # Aligned widgets get no height-for-width from QBoxLayout; size wrapped text explicitly.
        for widget in (self.text, self.footer):
            widget.setFixedHeight(widget.heightForWidth(widget.width()) if widget.text() else 0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (event.Type.FontChange, event.Type.StyleChange):
            self._fit_heights()


class Row(QWidget):
    """Label on the left, value on the right; used inside cards."""

    def __init__(self, name: str, value: str = ""):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = label(name, "secondary")
        self.value = label(value, selectable=True)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value.setWordWrap(True)
        layout.addWidget(self.name)
        layout.addWidget(self.value, 1)
