"""Virtualized, sectioned photo grid.

Only rows intersecting the viewport are painted, so tens of thousands of photos cost
no widgets at all. Sections (similar groups, subject buckets) have collapsible headers
with a first-photo preview, the group's progress and a one-click compare action. Selection follows desktop
conventions: click, Ctrl/⌘-click to toggle, Shift-click/arrow for ranges.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from . import theme
from .advice import CATEGORY_MARKS
from .culling import DONE, NEW, REVIEW, ROUND, tally
from .i18n import say, tr
from .icons import paint_icon
from .judging import technical_label, usability_label, usability_role
from .library import Section, flagged, problem_categories
from .thumbcache import ThumbnailCache

MARGIN = 20
SPACING = 16
TEXT_HEIGHT = 42
HEADING_HEIGHT = 46
GROUP_HEADER_HEIGHT = 54
SECTION_GAP = 10
TOP = 6


@dataclass
class _Block:
    y: int
    height: int
    section: int
    row: int  # -1 for header


class Gallery(QAbstractScrollArea):
    selectionChanged = Signal()
    activated = Signal(str)
    compareRequested = Signal(object)  # Section
    contextRequested = Signal(object, QPoint)  # list of ids, global position
    layoutChanged = Signal()

    def __init__(self, records: Callable[[str], dict | None], cache: ThumbnailCache, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self.records = records
        self.cache = cache
        # Set by the window: record -> judging.judge() result, and whether to show the technical score too.
        self.judge: Callable[[dict], dict] | None = None
        self.show_technical = False
        self.sections: list[Section] = []
        self.show_headers = False
        self.collapsed: set[str] = set()
        self.tile_width = 188
        self.empty_text = tr("没有照片")
        self._selected: set[str] = set()
        self._current: str | None = None
        self._anchor: str | None = None
        self._hover: tuple | None = None
        self._blocks: list[_Block] = []
        self._block_tops: list[int] = []
        self._columns = 1
        self._cell_width = float(self.tile_width)
        self._height = 0
        self._order: list[str] = []
        self._position: dict[str, tuple[int, int]] = {}
        cache.ready.connect(lambda _: self.viewport().update())
        theme.theme.changed.connect(self.viewport().update)

    # ----- data -----------------------------------------------------------------------------
    def set_sections(self, sections: list[Section], show_headers: bool):
        self.sections = sections
        self.show_headers = show_headers
        self._relayout()
        visible = set(self._position)
        self._selected &= visible
        if self._current not in visible:
            self._current = next(iter(self._selected), None)
        if self._anchor not in visible:
            self._anchor = self._current
        self.viewport().update()

    def refresh(self):
        self.viewport().update()

    def set_tile_width(self, width: int):
        self.tile_width = max(110, min(360, width))
        current = self._current
        self._relayout()
        if current:
            self.ensure_visible(current)
        self.viewport().update()

    # ----- selection --------------------------------------------------------------------------
    def selected_ids(self) -> list[str]:
        return [identity for identity in self._order if identity in self._selected]

    def current_id(self) -> str | None:
        return self._current

    def order(self) -> list[str]:
        return list(self._order)

    def section_of(self, identity: str) -> Section | None:
        position = self._position.get(identity)
        return self.sections[position[0]] if position else None

    def select(self, ids, current: str | None = None, notify: bool = True):
        ids = [i for i in ids if i in self._position]
        self._selected = set(ids)
        self._current = current if current in self._selected else (ids[0] if ids else None)
        self._anchor = self._current
        if self._current:
            self._expand_for(self._current)
            self.ensure_visible(self._current)
        self.viewport().update()
        if notify:
            self.selectionChanged.emit()

    def select_all(self):
        self._selected = set(self._order)
        self.viewport().update()
        self.selectionChanged.emit()

    def clear_selection(self):
        self.select([])

    def _expand_for(self, identity: str):
        section = self.section_of(identity)
        if section and section.key in self.collapsed:
            self.collapsed.discard(section.key)
            self._relayout()

    # ----- collapsing -----------------------------------------------------------------------
    def toggle(self, key: str):
        if key in self.collapsed:
            self.collapsed.discard(key)
        else:
            self.collapsed.add(key)
        self._relayout()
        self._prune_hidden()
        self.viewport().update()

    def _prune_hidden(self):
        """Photos inside collapsed sections are deselected, as in Finder's list view."""
        hidden = self._selected - set(self._position)
        if hidden:
            self._selected -= hidden
            if self._current not in self._selected:
                self._current = next((i for i in self._order if i in self._selected), None)
            self.selectionChanged.emit()

    def set_all_collapsed(self, collapsed: bool):
        keys = {s.key for s in self.sections if s.level == 1}
        self.collapsed = (self.collapsed | keys) if collapsed else (self.collapsed - keys)
        self._relayout()
        self._prune_hidden()
        self.viewport().update()

    def is_collapsed(self, section: Section) -> bool:
        return self.show_headers and section.key in self.collapsed

    # ----- layout ---------------------------------------------------------------------------
    def _tile_height(self) -> float:
        return self._cell_width * 0.75 + TEXT_HEIGHT

    def _relayout(self):
        width = max(1, self.viewport().width())
        usable = width - 2 * MARGIN
        self._columns = max(1, int((usable + SPACING) // (self.tile_width + SPACING)))
        self._cell_width = (usable - (self._columns - 1) * SPACING) / self._columns
        row_height = int(self._tile_height() + SPACING)
        blocks: list[_Block] = []
        order: list[str] = []
        position: dict[str, tuple[int, int]] = {}
        y = TOP
        for index, section in enumerate(self.sections):
            if self.show_headers:
                height = HEADING_HEIGHT if section.level == 0 else GROUP_HEADER_HEIGHT
                if section.level == 0 and index:
                    y += SECTION_GAP
                blocks.append(_Block(y, height, index, -1))
                y += height
            if section.level == 0 or self.is_collapsed(section):
                continue
            for item_index, identity in enumerate(section.ids):
                order.append(identity)
                position[identity] = (index, item_index)
            rows = -(-len(section.ids) // self._columns)
            for row in range(rows):
                blocks.append(_Block(y, row_height, index, row))
                y += row_height
            if self.show_headers:
                y += SECTION_GAP
        self._blocks = blocks
        self._block_tops = [b.y for b in blocks]
        self._order = order
        self._position = position
        self._height = y + MARGIN
        bar = self.verticalScrollBar()
        bar.setPageStep(self.viewport().height())
        bar.setSingleStep(48)
        bar.setRange(0, max(0, self._height - self.viewport().height()))
        self.layoutChanged.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def _tile_rect(self, section: int, index: int) -> QRectF | None:
        row, column = divmod(index, self._columns)
        for block in self._blocks:
            if block.section == section and block.row == row:
                x = MARGIN + column * (self._cell_width + SPACING)
                return QRectF(x, block.y - self.verticalScrollBar().value(), self._cell_width, self._tile_height())
        return None

    def ensure_visible(self, identity: str):
        position = self._position.get(identity)
        if not position:
            return
        rect = self._tile_rect(*position)
        if rect is None:
            return
        bar = self.verticalScrollBar()
        top = rect.top() + bar.value()
        if rect.top() < 0:
            bar.setValue(int(top - 8 - (GROUP_HEADER_HEIGHT if self.show_headers and position[1] < self._columns else 0)))
        elif rect.bottom() > self.viewport().height():
            bar.setValue(int(top + rect.height() - self.viewport().height() + 8))

    # ----- group headers ----------------------------------------------------------------------
    def _progress(self, section: Section):
        return tally(section.members or section.ids, self.records)

    def _action_text(self, section: Section) -> str:
        """The header button always works on the whole group, whatever is selected."""
        shown = tally(section.ids, self.records)
        if not shown.unmarked:
            return tr("重新对比")
        if shown.marked:
            return tr("继续对比 · 剩 {0} 张", shown.unmarked)
        return tr("对比 {0} 张", shown.total) if shown.total <= ROUND else tr("逐批对比 {0} 张", shown.total)

    @staticmethod
    def _state_text(progress) -> tuple[str, str]:
        """State of a group and the colour role of its label."""
        if progress.state == NEW:
            return tr("尚未挑选"), ""
        if progress.state == DONE:
            return tr("保留 {0} 张，忽略 {1} 张", progress.keep, progress.ignore), "green"
        if progress.state == REVIEW:
            return tr("{0} 张待检查", progress.review), "orange"
        return tr("已处理 {0}/{1} 张", progress.marked, progress.total), "accent"

    # ----- hit testing ------------------------------------------------------------------------
    def _block_at(self, y: float) -> _Block | None:
        content_y = y + self.verticalScrollBar().value()
        index = bisect.bisect_right(self._block_tops, content_y) - 1
        if 0 <= index < len(self._blocks):
            block = self._blocks[index]
            if content_y < block.y + block.height:
                return block
        return None

    def _header_parts(self, block: _Block) -> dict[str, QRectF]:
        top = block.y - self.verticalScrollBar().value()
        width = self.viewport().width()
        section = self.sections[block.section]
        parts = {"body": QRectF(MARGIN - 6, top, width - 2 * MARGIN + 12, block.height)}
        if section.level == 1:
            parts["chevron"] = QRectF(MARGIN - 4, top + block.height / 2 - 10, 20, 20)
            if section.is_group and section.ids:
                text = QFontMetrics(theme.font(12, QFont.Weight.DemiBold)).horizontalAdvance(self._action_text(section))
                size = text + 42  # icon, gap and equal padding on both sides
                parts["compare"] = QRectF(width - MARGIN - size, top + block.height / 2 - 13, size, 26)
        return parts

    def _hit(self, point: QPointF):
        block = self._block_at(point.y())
        if block is None:
            return None
        if block.row < 0:
            parts = self._header_parts(block)
            for name in ("compare", "chevron"):
                if name in parts and parts[name].contains(point):
                    return ("header", block.section, name)
            return ("header", block.section, "body")
        if point.x() < MARGIN:
            return None
        column = int((point.x() - MARGIN) // (self._cell_width + SPACING))
        if column >= self._columns or point.x() - MARGIN - column * (self._cell_width + SPACING) > self._cell_width:
            return None
        if (point.y() + self.verticalScrollBar().value()) - block.y > self._tile_height():
            return None
        index = block.row * self._columns + column
        section = self.sections[block.section]
        if index < len(section.ids):
            return ("tile", section.ids[index])
        return None

    # ----- mouse ----------------------------------------------------------------------------
    def mouseMoveEvent(self, event):
        hit = self._hit(event.position())
        if hit != self._hover:
            self._hover = hit
            self.viewport().update()
            if hit and hit[0] == "tile":
                record = self.records(hit[1]) or {}
                self.viewport().setToolTip("\n".join([*record.get("paths", []), *self._difference_tip(hit[1])]))
            elif hit and hit[0] == "header" and hit[2] == "compare":
                self.viewport().setToolTip(
                    tr("每轮并排最多 4 张，保留的一张与剩下的照片继续比较，直到整组看完。组内只选中一张时从它开始。")
                )
            else:
                self.viewport().setToolTip("")

    def _difference_tip(self, identity: str) -> list[str]:
        section = self.section_of(identity)
        if section is None or not section.is_group:
            return []
        if identity == section.representative:
            return [tr("比较基准：组内其他照片的差异都以它为准，不代表它最好。")]
        difference = section.differences.get(identity)
        if difference is None:
            return []
        return [tr("与比较基准的差异 {0:.1f}：越小越相似，与技术分和星级无关。", difference)]

    def leaveEvent(self, event):
        self._hover = None
        self.viewport().update()

    def mousePressEvent(self, event):
        self.setFocus()
        hit = self._hit(event.position())
        modifiers = event.modifiers()
        if hit is None:
            if event.button() == Qt.MouseButton.LeftButton and not modifiers:
                self.select([])
            return
        if hit[0] == "header":
            section = self.sections[hit[1]]
            if event.button() == Qt.MouseButton.RightButton:
                self.select(section.ids)
                self.contextRequested.emit(self.selected_ids(), event.globalPosition().toPoint())
            elif hit[2] == "compare":
                self.compareRequested.emit(section)
            elif section.level == 1:
                self.toggle(section.key)
            return
        identity = hit[1]
        if event.button() == Qt.MouseButton.RightButton:
            if identity not in self._selected:
                self.select([identity], identity)
            self.contextRequested.emit(self.selected_ids(), event.globalPosition().toPoint())
            return
        toggle = modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        if modifiers & Qt.KeyboardModifier.ShiftModifier and self._anchor in self._position:
            self._select_range(self._anchor, identity, extend=bool(toggle))
        elif toggle:
            if identity in self._selected:
                self._selected.discard(identity)
                self._current = identity
            else:
                self._selected.add(identity)
                self._current = identity
            self._anchor = identity
        else:
            self._selected = {identity}
            self._current = self._anchor = identity
        self.viewport().update()
        self.selectionChanged.emit()

    def mouseDoubleClickEvent(self, event):
        hit = self._hit(event.position())
        if hit and hit[0] == "tile":
            self.select([hit[1]], hit[1])
            self.activated.emit(hit[1])
        elif hit and hit[0] == "header" and hit[2] == "body":
            pass  # single click already toggles; a double-click must not toggle twice into the same state
        else:
            super().mouseDoubleClickEvent(event)

    def _select_range(self, start: str, end: str, extend: bool = False):
        a, b = self._order.index(start), self._order.index(end)
        span = self._order[min(a, b): max(a, b) + 1]
        self._selected = (self._selected | set(span)) if extend else set(span)
        self._current = end

    # ----- keyboard ---------------------------------------------------------------------------
    def _neighbour(self, identity: str, key) -> str | None:
        index = self._order.index(identity)
        if key == Qt.Key.Key_Left:
            return self._order[index - 1] if index > 0 else None
        if key == Qt.Key.Key_Right:
            return self._order[index + 1] if index + 1 < len(self._order) else None
        if key == Qt.Key.Key_Home:
            return self._order[0]
        if key == Qt.Key.Key_End:
            return self._order[-1]
        section_index, item = self._position[identity]
        section = self.sections[section_index]
        column = item % self._columns
        if key == Qt.Key.Key_Up:
            if item - self._columns >= 0:
                return section.ids[item - self._columns]
            for other in range(section_index - 1, -1, -1):
                ids = self._visible_ids(other)
                if ids:
                    last_row = (len(ids) - 1) // self._columns
                    return ids[min(len(ids) - 1, last_row * self._columns + column)]
            return None
        if key == Qt.Key.Key_Down:
            if item + self._columns < len(section.ids):
                return section.ids[item + self._columns]
            if item // self._columns < (len(section.ids) - 1) // self._columns:
                return section.ids[-1]
            for other in range(section_index + 1, len(self.sections)):
                ids = self._visible_ids(other)
                if ids:
                    return ids[min(len(ids) - 1, column)]
        return None

    def _visible_ids(self, index: int) -> list[str]:
        section = self.sections[index]
        return [] if section.level == 0 or self.is_collapsed(section) else section.ids

    def keyPressEvent(self, event):
        key = event.key()
        modifiers = event.modifiers()
        moves = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End)
        if key in moves and self._order:
            start = self._current if self._current in self._position else None
            target = self._neighbour(start, key) if start else self._order[0]
            if target:
                if modifiers & Qt.KeyboardModifier.ShiftModifier and self._anchor in self._position:
                    self._select_range(self._anchor, target)
                else:
                    self._selected = {target}
                    self._anchor = target
                self._current = target
                self.ensure_visible(target)
                self.viewport().update()
                self.selectionChanged.emit()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and not (
            modifiers & Qt.KeyboardModifier.ControlModifier
        ):
            if self._current:
                self.activated.emit(self._current)
            return
        if key == Qt.Key.Key_A and modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            self.select_all()
            return
        if key == Qt.Key.Key_Escape and self._selected:
            self.select([])
            return
        event.ignore()

    # ----- painting -----------------------------------------------------------------------------
    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.viewport().rect(), p.q("window"))
        if not self._order and not any(s.level == 0 or self.is_collapsed(s) for s in self.sections):
            painter.setPen(p.q("secondary"))
            painter.setFont(theme.font(theme.FONT_HEADLINE))
            painter.drawText(QRectF(self.viewport().rect()), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        scroll = self.verticalScrollBar().value()
        bottom = scroll + self.viewport().height()
        start = max(0, bisect.bisect_right(self._block_tops, scroll) - 1)
        dpr = self.devicePixelRatioF()
        for block in self._blocks[start:]:
            if block.y > bottom:
                break
            if block.y + block.height < scroll:
                continue
            section = self.sections[block.section]
            if block.row < 0:
                self._paint_header(painter, block, section, p, dpr)
                continue
            first = block.row * self._columns
            for column, identity in enumerate(section.ids[first: first + self._columns]):
                x = MARGIN + column * (self._cell_width + SPACING)
                rect = QRectF(x, block.y - scroll, self._cell_width, self._tile_height())
                self._paint_tile(painter, rect, identity, section, p, dpr)

    def _paint_header(self, painter: QPainter, block: _Block, section: Section, p, dpr):
        parts = self._header_parts(block)
        top = block.y - self.verticalScrollBar().value()
        if section.level == 0:
            title = say(section.title)
            painter.setPen(p.q("label"))
            painter.setFont(theme.font(17, QFont.Weight.Bold))
            metrics = QFontMetrics(painter.font())
            painter.drawText(QPointF(MARGIN, top + 30), title)
            painter.setFont(theme.font(theme.FONT_BODY))
            painter.setPen(p.q("secondary"))
            painter.drawText(QPointF(MARGIN + metrics.horizontalAdvance(title) + 10, top + 30),
                             tr("{0} 张", section.total))
            return
        hovered = self._hover and self._hover[0] == "header" and self._hover[1] == block.section
        body = parts["body"].adjusted(0, 4, 0, -4)
        if hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("tile_hover" if p.dark else "tile"))
            painter.drawRoundedRect(body, 10, 10)
        collapsed = self.is_collapsed(section)
        paint_icon(painter, "chevron.right" if collapsed else "chevron.down", parts["chevron"].adjusted(4, 4, -4, -4),
                   p.q("secondary"), 2.2)
        x = MARGIN + 22
        representative = self.records(section.representative or (section.ids[0] if section.ids else ""))
        if representative is not None and section.is_group:
            thumb = QRectF(x, top + (block.height - 34) / 2, 46, 34)
            pixmap = self.cache.get(representative.get("thumbnail", ""), int(64 * dpr))
            self._draw_pixmap(painter, thumb, pixmap, p, radius=5, fill=True)
            x += 56
        painter.setPen(p.q("label"))
        painter.setFont(theme.font(theme.FONT_HEADLINE, QFont.Weight.DemiBold))
        title = say(section.title)
        painter.drawText(QPointF(x, top + block.height / 2 - 2), title)
        if section.is_group:
            state, role = self._state_text(self._progress(section))
            painter.setFont(theme.font(theme.FONT_CAPTION, QFont.Weight.DemiBold if role else QFont.Weight.Normal))
            painter.setPen(p.q(role or "secondary"))
            left = x + QFontMetrics(theme.font(theme.FONT_HEADLINE, QFont.Weight.DemiBold)).horizontalAdvance(title) + 10
            right = parts["compare"].left() if "compare" in parts else self.viewport().width() - MARGIN
            state = QFontMetrics(painter.font()).elidedText(state, Qt.TextElideMode.ElideRight, int(max(right - left - 10, 0)))
            painter.drawText(QPointF(left, top + block.height / 2 - 2), state)
        painter.setPen(p.q("secondary"))
        painter.setFont(theme.font(theme.FONT_CAPTION))
        count = tr("{0} 张", len(section.ids)) if len(section.ids) == section.total else tr("{0} / {1} 张", len(section.ids), section.total)
        detail = count
        if section.is_group and representative is not None:
            detail += tr("  ·  比较基准 {0}", Path(representative['primary']).name)
            if section.note:
                detail += f"  ·  {say(section.note)}"
        room = (parts["compare"].left() if "compare" in parts else self.viewport().width() - MARGIN) - x - 10
        detail = QFontMetrics(painter.font()).elidedText(detail, Qt.TextElideMode.ElideRight, int(max(room, 40)))
        painter.drawText(QPointF(x, top + block.height / 2 + 14), detail)
        if "compare" in parts:
            rect = parts["compare"]
            active = self._hover == ("header", block.section, "compare")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("accent") if active else p.q("control"))
            painter.drawRoundedRect(rect, 13, 13)
            color = p.q("accent_text") if active else p.q("accent")
            paint_icon(painter, "compare", QRectF(rect.left() + 10, rect.top() + 5, 16, 16), color, 1.8)
            painter.setPen(color)
            painter.setFont(theme.font(12, QFont.Weight.DemiBold))
            painter.drawText(rect.adjusted(30, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             self._action_text(section))

    def _draw_pixmap(self, painter: QPainter, rect: QRectF, pixmap, p, radius=7, fill=False, bottom=False):
        path = QPainterPath()
        if pixmap is None or pixmap.isNull():
            path.addRoundedRect(rect, radius, radius)
            painter.fillPath(path, p.q("control"))
            paint_icon(painter, "photo", rect.adjusted(rect.width() / 2 - 12, rect.height() / 2 - 12,
                                                       -(rect.width() / 2 - 12), -(rect.height() / 2 - 12)),
                       p.q("tertiary"), 1.4)
            return path
        size = pixmap.size()
        if fill:
            scale = max(rect.width() / size.width(), rect.height() / size.height())
        else:
            scale = min(rect.width() / size.width(), rect.height() / size.height())
        width, height = size.width() * scale, size.height() * scale
        target = QRectF(rect.center().x() - width / 2, rect.center().y() - height / 2, width, height)
        if bottom:  # keep the name close to a wide photo
            target.moveBottom(rect.bottom())
        visible = target.intersected(rect)
        path.addRoundedRect(visible, radius, radius)
        painter.save()
        painter.setClipPath(path)
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        painter.restore()
        return path

    def _paint_tile(self, painter: QPainter, rect: QRectF, identity: str, section: Section, p, dpr):
        record = self.records(identity)
        if record is None:
            return
        selected = identity in self._selected
        hovered = self._hover == ("tile", identity)
        image_rect = QRectF(rect.left(), rect.top(), rect.width(), rect.width() * 0.75)
        painter.save()
        if record.get("mark") == "ignore" and not selected:
            painter.setOpacity(0.42)
        if hovered and not selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("tile"))
            painter.drawRoundedRect(rect.adjusted(-5, -5, 5, 3), 11, 11)
        pixmap = None
        if record.get("error"):
            path = QPainterPath()
            path.addRoundedRect(image_rect, 7, 7)
            painter.fillPath(path, p.q("control"))
            paint_icon(painter, "exclamation.octagon", QRectF(image_rect.center().x() - 16, image_rect.center().y() - 22,
                                                             32, 32), p.q("red"), 1.6)
            painter.setPen(p.q("secondary"))
            painter.setFont(theme.font(theme.FONT_CAPTION))
            painter.drawText(image_rect.adjusted(0, 40, 0, 0), Qt.AlignmentFlag.AlignCenter, tr("无法读取"))
            photo_path = path
        else:
            pixmap = self.cache.get(record.get("thumbnail", ""), int(max(image_rect.width(), image_rect.height()) * dpr))
            photo_path = self._draw_pixmap(painter, image_rect, pixmap, p, bottom=True)
        if selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(p.q("accent"), 3))
            bounds = photo_path.boundingRect().adjusted(-2.5, -2.5, 2.5, 2.5)
            painter.drawRoundedRect(bounds, 9.5, 9.5)
        bounds = photo_path.boundingRect()
        self._paint_badges(painter, bounds, record, section, identity, p)
        # Caption: file name, then stars and kind.
        text_top = image_rect.bottom() + 7
        painter.setFont(theme.font(12))
        metrics = QFontMetrics(painter.font())
        name = metrics.elidedText(Path(record["primary"]).name, Qt.TextElideMode.ElideMiddle, int(rect.width()) - 14)
        if selected:  # the name is highlighted like a selected icon in Finder
            width = metrics.horizontalAdvance(name) + 14
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.q("accent"))
            painter.drawRoundedRect(QRectF(rect.center().x() - width / 2, text_top - 1, width, 18), 5, 5)
        painter.setPen(p.q("accent_text" if selected else "label"))
        painter.drawText(QRectF(rect.left(), text_top, rect.width(), 16), Qt.AlignmentFlag.AlignHCenter, name)
        rating = record.get("rating", 0)
        meta_top = text_top + 19
        kind = record.get("kind", "")
        painter.setFont(theme.font(theme.FONT_CAPTION))
        kind_width = QFontMetrics(painter.font()).horizontalAdvance(kind)
        star = 11
        stars_width = rating * (star + 1)
        total = stars_width + (8 if rating else 0) + kind_width
        x = rect.center().x() - total / 2
        for index in range(rating):
            paint_icon(painter, "star.fill", QRectF(x + index * (star + 1), meta_top + 1, star, star), p.q("yellow"))
        x += stars_width + (8 if rating else 0)
        painter.setPen(p.q("secondary"))
        painter.drawText(QPointF(x, meta_top + 10.5), kind)
        painter.restore()

    def _pill(self, painter: QPainter, x: float, y: float, text: str, p, align_right=False, color=None) -> QRectF:
        painter.setFont(theme.font(10, QFont.Weight.DemiBold))
        width = QFontMetrics(painter.font()).horizontalAdvance(text) + 12
        rect = QRectF(x - width if align_right else x, y, width, 17)
        painter.setPen(Qt.PenStyle.NoPen)
        if color is not None:
            painter.setBrush(color)
        else:
            painter.setBrush(p.q("photo_bg", 0.72) if p.dark else theme.QColor(0, 0, 0, 140))
        painter.drawRoundedRect(rect, 8.5, 8.5)
        painter.setPen(theme.QColor("#FFFFFF"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        return rect

    def _paint_badges(self, painter: QPainter, bounds: QRectF, record: dict, section: Section, identity: str, p):
        mark = record.get("mark", "")
        if mark:
            spec = {"keep": ("check.circle", "green"), "review": ("clock", "orange"), "ignore": ("xmark.circle", "secondary")}
            name, role = spec[mark]
            circle = QRectF(bounds.left() + 6, bounds.top() + 6, 22, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.QColor("#FFFFFF"))
            painter.drawEllipse(circle.adjusted(1, 1, -1, -1))
            paint_icon(painter, name, circle, p.q(role), 2.0)
        # One mark per kind of problem, right to left: the kind is readable without opening the photo.
        marks = [CATEGORY_MARKS[c] for c in problem_categories(record)]
        if flagged(record) and not marks:
            marks = [("warning", "orange")]
        right = bounds.right() - 6
        for name, role in marks:
            circle = QRectF(right - 22, bounds.top() + 6, 22, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.QColor(0, 0, 0, 135))
            painter.drawEllipse(circle)
            paint_icon(painter, name, circle.adjusted(4, 4, -4, -4), p.q(role), 2.0)
            right -= 25
        if self.judge is not None and not record.get("error"):
            result = self.judge(record)
            x, y = bounds.left() + (34 if mark else 6), bounds.top() + 8
            if result["usability"] is not None:
                role = usability_role(result)
                text = say("不符用途") if result["state"] == "不符用途" else tr("可用 {0}", usability_label(result))
                self._pill(painter, x, y, text, p, color=p.q(role) if role else None)
                if self.show_technical and result["technical"] is not None:
                    self._pill(painter, x, y + 20, tr("技术 {0}", technical_label(result)), p)
        if section.is_group:
            if identity == section.representative:
                self._pill(painter, bounds.left() + 6, bounds.bottom() - 23, tr("比较基准"), p)
            else:
                difference = section.differences.get(identity)
                text = tr("差异 —") if difference is None else tr("差异 {0:.1f}", difference)
                if bounds.width() >= 150 and difference is not None:
                    text = tr("与基准差异 {0:.1f}", difference)
                self._pill(painter, bounds.right() - 6, bounds.bottom() - 23, text, p, align_right=True)

