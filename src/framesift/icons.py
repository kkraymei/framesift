"""Monoline vector icons in the spirit of SF Symbols, drawn at paint time.

Drawing happens on a 24×24 grid with round caps, so icons stay crisp at any device
pixel ratio and pick up the current theme colour (or an explicit role colour).
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPainterPath, QPen, QPixmap

from . import theme

Draw = Callable[[QPainter, QPainterPath], None]
_REGISTRY: dict[str, Callable[[QPainterPath], bool]] = {}


def _icon(name):
    def register(function):
        _REGISTRY[name] = function
        return function

    return register


def _star_points(cx, cy, outer, inner):
    points = []
    for index in range(10):
        radius = outer if index % 2 == 0 else inner
        angle = -math.pi / 2 + index * math.pi / 5
        points.append(QPointF(cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _poly(path: QPainterPath, points, close=True):
    path.moveTo(points[0])
    for point in points[1:]:
        path.lineTo(point)
    if close:
        path.closeSubpath()


# Each painter returns True when the path should be filled instead of stroked.
@_icon("star")
def _star(path):
    _poly(path, _star_points(12, 12.6, 9.5, 4.1))
    return False


@_icon("star.fill")
def _star_fill(path):
    _poly(path, _star_points(12, 12.6, 9.5, 4.1))
    return True


@_icon("folder")
def _folder(path):
    path.moveTo(3, 7)
    path.lineTo(3, 18.5)
    path.quadTo(3, 20, 4.5, 20)
    path.lineTo(19.5, 20)
    path.quadTo(21, 20, 21, 18.5)
    path.lineTo(21, 9.5)
    path.quadTo(21, 8, 19.5, 8)
    path.lineTo(11.5, 8)
    path.lineTo(9.5, 5.5)
    path.lineTo(4.5, 5.5)
    path.quadTo(3, 5.5, 3, 7)
    path.moveTo(3, 11)
    path.lineTo(21, 11)
    return False


@_icon("arrow.clockwise")
def _refresh(path):
    path.arcMoveTo(QRectF(4.5, 4.5, 15, 15), 70)
    path.arcTo(QRectF(4.5, 4.5, 15, 15), 70, 300)
    path.moveTo(14.5, 3)
    path.lineTo(15.6, 5.4)
    path.lineTo(13.1, 6.9)
    return False


@_icon("slider")
def _slider(path):
    for y, x in ((7, 15), (12, 8), (17, 13)):
        path.moveTo(3.5, y)
        path.lineTo(20.5, y)
        path.addEllipse(QPointF(x, y), 2.2, 2.2)
    return False


@_icon("compare")
def _compare(path):
    path.addRoundedRect(QRectF(2.5, 5, 8.5, 14), 2, 2)
    path.addRoundedRect(QRectF(13, 5, 8.5, 14), 2, 2)
    return False


@_icon("magnifier")
def _magnifier(path):
    path.addEllipse(QPointF(10.5, 10.5), 6, 6)
    path.moveTo(15, 15)
    path.lineTo(20.5, 20.5)
    return False


@_icon("export")
def _export(path):
    path.moveTo(8.5, 9)
    path.lineTo(6.5, 9)
    path.quadTo(5, 9, 5, 10.5)
    path.lineTo(5, 19.5)
    path.quadTo(5, 21, 6.5, 21)
    path.lineTo(17.5, 21)
    path.quadTo(19, 21, 19, 19.5)
    path.lineTo(19, 10.5)
    path.quadTo(19, 9, 17.5, 9)
    path.lineTo(15.5, 9)
    path.moveTo(12, 15)
    path.lineTo(12, 3)
    path.moveTo(8.5, 6.5)
    path.lineTo(12, 3)
    path.lineTo(15.5, 6.5)
    return False


@_icon("question.circle")
def _question(path):
    path.addEllipse(QPointF(12, 12), 9, 9)
    path.moveTo(9.4, 9.6)
    path.cubicTo(9.4, 6.4, 14.6, 6.4, 14.6, 9.6)
    path.cubicTo(14.6, 11.6, 12, 11.6, 12, 13.8)
    path.addEllipse(QPointF(12, 16.9), 0.35, 0.35)
    return False


@_icon("sidebar.left")
def _sidebar_left(path):
    path.addRoundedRect(QRectF(3, 5, 18, 14), 2.5, 2.5)
    path.moveTo(9, 5)
    path.lineTo(9, 19)
    return False


@_icon("sidebar.right")
def _sidebar_right(path):
    path.addRoundedRect(QRectF(3, 5, 18, 14), 2.5, 2.5)
    path.moveTo(15, 5)
    path.lineTo(15, 19)
    return False


@_icon("chevron.left")
def _chevron_left(path):
    _poly(path, [QPointF(15, 4.5), QPointF(7.5, 12), QPointF(15, 19.5)], False)
    return False


@_icon("chevron.right")
def _chevron_right(path):
    _poly(path, [QPointF(9, 4.5), QPointF(16.5, 12), QPointF(9, 19.5)], False)
    return False


@_icon("chevron.down")
def _chevron_down(path):
    _poly(path, [QPointF(4.5, 9), QPointF(12, 16.5), QPointF(19.5, 9)], False)
    return False


@_icon("chevron.up")
def _chevron_up(path):
    _poly(path, [QPointF(4.5, 15), QPointF(12, 7.5), QPointF(19.5, 15)], False)
    return False


@_icon("photo")
def _photo(path):
    path.addRoundedRect(QRectF(3, 5, 18, 14), 2.5, 2.5)
    path.moveTo(3.5, 17)
    path.lineTo(9, 11.5)
    path.lineTo(13, 15.5)
    path.lineTo(15.5, 13)
    path.lineTo(20.5, 18)
    path.addEllipse(QPointF(16, 9), 1.5, 1.5)
    return False


@_icon("stack")
def _stack(path):
    path.addRoundedRect(QRectF(3, 8, 14, 12), 2, 2)
    path.moveTo(6, 5.5)
    path.lineTo(18.5, 5.5)
    path.quadTo(20, 5.5, 20, 7)
    path.lineTo(20, 16.5)
    return False


@_icon("warning")
def _warning(path):
    _poly(path, [QPointF(12, 3.5), QPointF(21.5, 20), QPointF(2.5, 20)])
    path.moveTo(12, 9.5)
    path.lineTo(12, 14)
    path.addEllipse(QPointF(12, 17), 0.35, 0.35)
    return False


@_icon("check.circle")
def _check_circle(path):
    path.addEllipse(QPointF(12, 12), 9, 9)
    _poly(path, [QPointF(7.8, 12.3), QPointF(10.8, 15.2), QPointF(16.3, 9.2)], False)
    return False


@_icon("clock")
def _clock(path):
    path.addEllipse(QPointF(12, 12), 9, 9)
    _poly(path, [QPointF(12, 7), QPointF(12, 12), QPointF(15.5, 14)], False)
    return False


@_icon("xmark.circle")
def _xmark_circle(path):
    path.addEllipse(QPointF(12, 12), 9, 9)
    path.moveTo(9, 9)
    path.lineTo(15, 15)
    path.moveTo(15, 9)
    path.lineTo(9, 15)
    return False


@_icon("xmark")
def _xmark(path):
    path.moveTo(6, 6)
    path.lineTo(18, 18)
    path.moveTo(18, 6)
    path.lineTo(6, 18)
    return False


@_icon("exclamation.octagon")
def _octagon(path):
    points = [QPointF(12 + 9.2 * math.cos(a), 12 + 9.2 * math.sin(a))
              for a in (math.pi / 8 + i * math.pi / 4 for i in range(8))]
    _poly(path, points)
    path.moveTo(12, 7.5)
    path.lineTo(12, 13)
    path.addEllipse(QPointF(12, 16.4), 0.35, 0.35)
    return False


@_icon("person")
def _person(path):
    path.addEllipse(QPointF(12, 8), 3.8, 3.8)
    path.moveTo(4.5, 20.5)
    path.cubicTo(4.5, 14, 19.5, 14, 19.5, 20.5)
    return False


@_icon("figure")
def _figure(path):
    path.addEllipse(QPointF(12, 4.8), 1.8, 1.8)
    _poly(path, [QPointF(6, 10), QPointF(12, 9), QPointF(18, 10)], False)
    _poly(path, [QPointF(12, 9), QPointF(12, 14.5), QPointF(8.5, 20.5)], False)
    path.moveTo(12, 14.5)
    path.lineTo(15.5, 20.5)
    return False


@_icon("airplane")
def _airplane(path):
    _poly(path, [
        QPointF(12, 2.5), QPointF(13.4, 4), QPointF(13.4, 9.5), QPointF(21, 14), QPointF(21, 15.8),
        QPointF(13.4, 13.4), QPointF(13.4, 18), QPointF(15.8, 20), QPointF(15.8, 21.4), QPointF(12, 20.3),
        QPointF(8.2, 21.4), QPointF(8.2, 20), QPointF(10.6, 18), QPointF(10.6, 13.4), QPointF(3, 15.8),
        QPointF(3, 14), QPointF(10.6, 9.5), QPointF(10.6, 4),
    ])
    return False


@_icon("car")
def _car(path):
    path.moveTo(3, 16.5)
    path.lineTo(3, 13)
    path.quadTo(3, 11.5, 4.5, 11.2)
    path.lineTo(6.5, 6.8)
    path.quadTo(7, 6, 8, 6)
    path.lineTo(16, 6)
    path.quadTo(17, 6, 17.5, 6.8)
    path.lineTo(19.5, 11.2)
    path.quadTo(21, 11.5, 21, 13)
    path.lineTo(21, 16.5)
    path.closeSubpath()
    path.moveTo(4.5, 11.2)
    path.lineTo(19.5, 11.2)
    path.addEllipse(QPointF(7.5, 18.5), 1.8, 1.8)
    path.addEllipse(QPointF(16.5, 18.5), 1.8, 1.8)
    return False


@_icon("pawprint")
def _paw(path):
    path.addEllipse(QPointF(12, 16), 4.6, 3.8)
    for x, y in ((5.5, 10.5), (9.2, 6.5), (14.8, 6.5), (18.5, 10.5)):
        path.addEllipse(QPointF(x, y), 1.9, 2.3)
    return False


@_icon("cube")
def _cube(path):
    _poly(path, [QPointF(12, 2.8), QPointF(20, 7.2), QPointF(20, 16.8), QPointF(12, 21.2),
                 QPointF(4, 16.8), QPointF(4, 7.2)])
    _poly(path, [QPointF(4, 7.2), QPointF(12, 11.6), QPointF(20, 7.2)], False)
    path.moveTo(12, 11.6)
    path.lineTo(12, 21.2)
    return False


@_icon("questionmark.square")
def _question_square(path):
    path.addRoundedRect(QRectF(3.5, 3.5, 17, 17), 3.5, 3.5)
    path.moveTo(9.4, 9.6)
    path.cubicTo(9.4, 6.4, 14.6, 6.4, 14.6, 9.6)
    path.cubicTo(14.6, 11.6, 12, 11.6, 12, 13.8)
    path.addEllipse(QPointF(12, 16.9), 0.35, 0.35)
    return False


@_icon("sparkles")
def _sparkles(path):
    for cx, cy, r in ((10, 12, 7), (18, 6, 3.2)):
        _poly(path, [QPointF(cx, cy - r), QPointF(cx + r * 0.25, cy - r * 0.25), QPointF(cx + r, cy),
                     QPointF(cx + r * 0.25, cy + r * 0.25), QPointF(cx, cy + r),
                     QPointF(cx - r * 0.25, cy + r * 0.25), QPointF(cx - r, cy),
                     QPointF(cx - r * 0.25, cy - r * 0.25)])
    return False


@_icon("ellipsis")
def _ellipsis(path):
    for x in (6, 12, 18):
        path.addEllipse(QPointF(x, 12), 1.4, 1.4)
    return True


@_icon("fit")
def _fit(path):
    for (x, y), (dx, dy) in (((4, 9), (0, -5)), ((20, 9), (0, -5)), ((4, 15), (0, 5)), ((20, 15), (0, 5))):
        path.moveTo(x, y)
        path.lineTo(x, y + dy)
        path.lineTo(x + (5 if x < 12 else -5), y + dy)
    return False


@_icon("scope")
def _scope(path):
    path.addEllipse(QPointF(12, 12), 7.5, 7.5)
    for (x1, y1, x2, y2) in ((12, 2.5, 12, 7), (12, 17, 12, 21.5), (2.5, 12, 7, 12), (17, 12, 21.5, 12)):
        path.moveTo(x1, y1)
        path.lineTo(x2, y2)
    return False


@_icon("outline")
def _outline(path):
    # Corner brackets around a small subject silhouette.
    for (x, y, dx, dy) in ((3, 3, 1, 1), (21, 3, -1, 1), (3, 21, 1, -1), (21, 21, -1, -1)):
        path.moveTo(x + 5 * dx, y)
        path.lineTo(x, y)
        path.lineTo(x, y + 5 * dy)
    path.moveTo(7.5, 13)
    path.lineTo(16.5, 13)
    path.moveTo(12, 8.5)
    path.lineTo(12, 17.5)
    return False


@_icon("circle.half")
def _half(path):
    path.addEllipse(QPointF(12, 12), 8.5, 8.5)
    path.moveTo(12, 3.5)
    path.lineTo(12, 20.5)
    return False


@_icon("link")
def _link(path):
    path.addRoundedRect(QRectF(2.5, 8.5, 10, 7), 3.5, 3.5)
    path.addRoundedRect(QRectF(11.5, 8.5, 10, 7), 3.5, 3.5)
    return False


@_icon("crown")
def _crown(path):
    _poly(path, [QPointF(4, 18), QPointF(3, 8), QPointF(8, 12), QPointF(12, 5), QPointF(16, 12),
                 QPointF(21, 8), QPointF(20, 18)])
    return False


@_icon("arrow.up.left.and.arrow.down.right")
def _expand(path):
    _poly(path, [QPointF(4, 10), QPointF(4, 4), QPointF(10, 4)], False)
    path.moveTo(4, 4)
    path.lineTo(10, 10)
    _poly(path, [QPointF(20, 14), QPointF(20, 20), QPointF(14, 20)], False)
    path.moveTo(20, 20)
    path.lineTo(14, 14)
    return False



# Quality categories (advice.CATEGORY_MARKS): one distinct glyph each, readable at 12 px.
@_icon("crop")
def _crop(path):
    _poly(path, [QPointF(7, 2.5), QPointF(7, 17), QPointF(21.5, 17)], False)
    _poly(path, [QPointF(2.5, 7), QPointF(17, 7), QPointF(17, 21.5)], False)
    return False


@_icon("focus")
def _focus(path):
    for (x, y, dx, dy) in ((3, 3, 1, 1), (21, 3, -1, 1), (3, 21, 1, -1), (21, 21, -1, -1)):
        path.moveTo(x + 4.5 * dx, y)
        path.lineTo(x, y)
        path.lineTo(x, y + 4.5 * dy)
    path.addEllipse(QPointF(12, 12), 3.2, 3.2)
    return False


@_icon("af")
def _af(path):
    # A camera AF frame: a square with a centre point and short ticks out to the frame edges.
    path.addRect(7, 7, 10, 10)
    path.addEllipse(QPointF(12, 12), 1.4, 1.4)
    for (x1, y1, x2, y2) in ((12, 2.5, 12, 5.5), (12, 18.5, 12, 21.5), (2.5, 12, 5.5, 12), (18.5, 12, 21.5, 12)):
        path.moveTo(x1, y1)
        path.lineTo(x2, y2)
    return False


@_icon("sun")
def _sun(path):
    path.addEllipse(QPointF(12, 12), 4, 4)
    for k in range(8):
        angle = k * math.pi / 4
        c, s = math.cos(angle), math.sin(angle)
        path.moveTo(12 + 6.8 * c, 12 + 6.8 * s)
        path.lineTo(12 + 9.3 * c, 12 + 9.3 * s)
    return False


@_icon("grid")
def _grid(path):
    path.addRoundedRect(QRectF(3, 3, 18, 18), 2.5, 2.5)
    for v in (9, 15):
        path.moveTo(v, 3)
        path.lineTo(v, 21)
        path.moveTo(3, v)
        path.lineTo(21, v)
    return False


@_icon("eye")
def _eye(path):
    path.moveTo(2.5, 12)
    path.quadTo(12, 2.5, 21.5, 12)
    path.quadTo(12, 21.5, 2.5, 12)
    path.addEllipse(QPointF(12, 12), 3, 3)
    return False


@_icon("gauge")
def _gauge(path):
    # Dial with a needle: the dual-track score toggle.
    path.arcMoveTo(QRectF(3, 5, 18, 18), 180)
    path.arcTo(QRectF(3, 5, 18, 18), 180, -180)
    path.moveTo(12, 14)
    path.lineTo(16.5, 9)
    path.addEllipse(QPointF(12, 14), 1.2, 1.2)
    path.moveTo(4, 19)
    path.lineTo(20, 19)
    return False


@_icon("filter")
def _filter(path):
    path.addEllipse(QPointF(12, 12), 9.5, 9.5)
    for y, half in ((8.6, 5), (12, 3.4), (15.4, 1.6)):
        path.moveTo(12 - half, y)
        path.lineTo(12 + half, y)
    return False


@_icon("checkmark")
def _checkmark(path):
    path.moveTo(5, 12.5)
    path.lineTo(10, 17.5)
    path.lineTo(19, 6.5)
    return False


@_icon("chevron.up.down")
def _chevron_up_down(path):
    for tip, base in ((5, 9.5), (19, 14.5)):
        path.moveTo(7, base)
        path.lineTo(12, tip)
        path.lineTo(17, base)
    return False


@_icon("ellipsis.circle")
def _ellipsis_circle(path):
    path.addEllipse(QPointF(12, 12), 9.5, 9.5)
    for x in (7.6, 12, 16.4):
        path.addEllipse(QPointF(x, 12), 0.6, 0.6)
    return False


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: QColor, weight: float = 1.6):
    builder = _REGISTRY.get(name)
    if builder is None:
        return
    path = QPainterPath()
    fill = builder(path)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale = min(rect.width(), rect.height()) / 24
    painter.translate(rect.center().x() - 12 * scale, rect.center().y() - 12 * scale)
    painter.scale(scale, scale)
    if fill:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
    else:
        pen = QPen(color, weight)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


class _Engine(QIconEngine):
    def __init__(self, name: str, role: str | None, color: str | None):
        super().__init__()
        self.name, self.role, self.color = name, role, color

    def clone(self):
        return _Engine(self.name, self.role, self.color)

    def _color(self, mode) -> QColor:
        palette = theme.current()
        if mode == QIcon.Mode.Disabled:
            return palette.q("tertiary")
        if mode == QIcon.Mode.Selected and self.role is None:
            return palette.q("accent_text")
        if self.color:
            return QColor(self.color)
        return palette.q(self.role or "label")

    def paint(self, painter, rect, mode, state):
        paint_icon(painter, self.name, QRectF(rect), self._color(mode))

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        return pixmap


def icon(name: str, role: str | None = None, color: str | None = None) -> QIcon:
    """``role`` names a theme colour (e.g. "accent", "secondary"); default follows label colour."""
    return QIcon(_Engine(name, role, color))


ICON_SIZE = QSize(18, 18)
