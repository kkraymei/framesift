"""Side-by-side comparison of up to four photos, with a filmstrip of the current context."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QActionGroup, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .analysis import analyze
from .culling import ROUND
from .decoder import decode_asset, rawpy
from .desktop import MACOS, keys
from .i18n import say, tr
from .icons import paint_icon
from .judging import technical_label, usability_label
from .library import FLAG_NAMES
from .models import from_record
from .review import evidence
from .thumbcache import ThumbnailCache
from .viewer import PhotoPanel, af_marker, outline_subjects, panel_style, pil_to_qimage
from .widgets import (
    AdaptiveBar,
    ElidedLabel,
    SegmentedControl,
    button,
    link_button,
    menu_section,
    set_accent,
    tool_button,
)

MAX_PANELS = ROUND


class Filmstrip(QAbstractScrollArea):
    """Horizontal strip of the photos in context; click toggles a photo in the comparison."""

    toggled = Signal(str)
    HEIGHT = 92
    THUMB = 96

    def __init__(self, records: Callable[[str], dict | None], cache: ThumbnailCache, parent=None):
        super().__init__(parent)
        self.records, self.cache = records, cache
        self.ids: list[str] = []
        self.included: list[str] = []
        self.active: str | None = None
        self._hover = -1
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(self.HEIGHT + 12)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        cache.ready.connect(lambda _: self.viewport().update())

    def set_items(self, ids: list[str], included: list[str], active: str | None):
        self.ids, self.included, self.active = ids, included, active
        bar = self.horizontalScrollBar()
        total = len(ids) * (self.THUMB + 8) + 16
        bar.setRange(0, max(0, total - self.viewport().width()))
        bar.setPageStep(self.viewport().width())
        bar.setSingleStep(self.THUMB)
        if active in ids:
            x = 8 + ids.index(active) * (self.THUMB + 8) - bar.value()
            if x < 0 or x + self.THUMB > self.viewport().width():
                bar.setValue(max(0, 8 + ids.index(active) * (self.THUMB + 8) - self.viewport().width() // 3))
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_items(self.ids, self.included, self.active)

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        # Trackpads report exact pixels; a mouse wheel only reports steps.
        touch = event.phase() != Qt.ScrollPhase.NoScrollPhase and not event.pixelDelta().isNull()
        delta = event.pixelDelta() if touch else event.angleDelta()
        bar.setValue(bar.value() - delta.y() - delta.x())

    def _index(self, x: float) -> int:
        index = int((x + self.horizontalScrollBar().value() - 8) // (self.THUMB + 8))
        return index if 0 <= index < len(self.ids) else -1

    def mouseMoveEvent(self, event):
        index = self._index(event.position().x())
        if index != self._hover:
            self._hover = index
            record = self.records(self.ids[index]) if index >= 0 else None
            self.viewport().setToolTip(
                (Path(record["primary"]).name + (tr("\n点击移出对比") if self.ids[index] in self.included else tr("\n点击加入对比")))
                if record else ""
            )
            self.viewport().update()

    def leaveEvent(self, event):
        self._hover = -1
        self.viewport().update()

    def mousePressEvent(self, event):
        index = self._index(event.position().x())
        if index >= 0:
            self.toggled.emit(self.ids[index])

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.viewport().rect(), p.q("toolbar"))
        offset = self.horizontalScrollBar().value()
        first = max(0, (offset - 8) // (self.THUMB + 8))
        dpr = self.devicePixelRatioF()
        for index in range(first, len(self.ids)):
            x = 8 + index * (self.THUMB + 8) - offset
            if x > self.viewport().width():
                break
            identity = self.ids[index]
            record = self.records(identity) or {}
            rect = QRectF(x, 8, self.THUMB, self.HEIGHT - 12)
            path = QPainterPath()
            path.addRoundedRect(rect, 6, 6)
            painter.fillPath(path, p.q("control"))
            pixmap = self.cache.get(record.get("thumbnail", ""), int(self.THUMB * dpr))
            painter.save()
            if identity not in self.included:
                painter.setOpacity(0.55 if index != self._hover else 0.85)
            if pixmap is not None:
                painter.setClipPath(path)
                size = pixmap.size()
                scale = max(rect.width() / size.width(), rect.height() / size.height())
                w, h = size.width() * scale, size.height() * scale
                painter.drawPixmap(QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h), pixmap,
                                   QRectF(pixmap.rect()))
                painter.setClipping(False)
            painter.restore()
            if identity in self.included:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                # Blue marks the current photo only, as on the panels; the others are just on screen.
                colour = p.q("accent" if identity == self.active else "secondary")
                painter.setPen(QPen(colour, 3 if identity == self.active else 2))
                painter.drawRoundedRect(rect.adjusted(-1, -1, 1, 1), 7, 7)
                number = self.included.index(identity) + 1
                badge = QRectF(rect.right() - 20, rect.top() + 4, 16, 16)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(colour)
                painter.drawEllipse(badge)
                painter.setPen(p.q("accent_text" if identity == self.active else "photo_bg"))
                painter.setFont(theme.font(10, QFont.Weight.Bold))
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
            mark = record.get("mark", "")
            if mark:
                spec = {"keep": ("check.circle", "green"), "review": ("clock", "orange"),
                        "ignore": ("xmark.circle", "secondary")}
                name, role = spec[mark]
                circle = QRectF(rect.left() + 4, rect.top() + 4, 18, 18)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(theme.QColor("#FFFFFF"))
                painter.drawEllipse(circle.adjusted(1, 1, -1, -1))
                paint_icon(painter, name, circle, p.q(role), 2.0)
            rating = record.get("rating", 0)
            for star in range(rating):
                paint_icon(painter, "star.fill", QRectF(rect.left() + 4 + star * 10, rect.bottom() - 13, 9, 9),
                           p.q("yellow"))


class ComparePage(QWidget):
    back = Signal()
    activeChanged = Signal(object)  # record dict
    contextChanged = Signal()  # members of the comparison changed
    keepOnly = Signal()
    alsoKeep = Signal()  # keep the current photo and leave the others as they are
    ignoreProtected = Signal()  # also ignore the photos the last decision left alone
    advance = Signal()  # next round, next unfinished group, or done
    skipGroup = Signal()
    undoRequested = Signal()
    stepGroup = Signal(int)
    message = Signal(str)
    roiChanged = Signal(str)

    def __init__(self, records, cache: ThumbnailCache, submit, store_getter, parent=None):
        super().__init__(parent)
        self.records_lookup = records
        self.submit = submit
        self.store_getter = store_getter
        self.panels: list[PhotoPanel] = []
        self.active_panel: PhotoPanel | None = None
        self.generation = 0
        self.search_records = lambda: []
        self.context_ids: list[str] = []
        self.review_ids: list[str] = []
        self.context_title = ""
        self.has_groups = False
        self.judge = None  # set by the window: record -> judging.judge() result
        self.show_technical = False
        self.candidate: str | None = None
        self.next_step = "keep"  # what Return does: "keep" or "advance"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = AdaptiveBar(self._arrange_tools)
        bar.setObjectName("toolbar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._bar_halves = QBoxLayout(QBoxLayout.Direction.LeftToRight, bar)
        self._bar_halves.setContentsMargins(6, 5, 12, 5)
        self._bar_halves.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(3)
        self._bar_halves.addLayout(row, 1)
        self.back_button = button(tr("照片库"), "chevron.left", flat=True, tip=tr("返回照片库（Esc）"))
        self.back_button.clicked.connect(self.back)
        row.addWidget(self.back_button)
        self.title = ElidedLabel("", "windowTitle")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title)
        self.subtitle = ElidedLabel("", "caption")
        titles.addWidget(self.subtitle)
        self.title.setMinimumWidth(84)
        row.addLayout(titles, 1)
        self.prev_group = tool_button("chevron.up", tr("上一组（PageUp）"))
        self.prev_group.clicked.connect(lambda: self.stepGroup.emit(-1))
        self.next_group = tool_button("chevron.down", tr("下一组（PageDown）"))
        self.next_group.clicked.connect(lambda: self.stepGroup.emit(1))
        row.addWidget(self.prev_group)
        row.addWidget(self.next_group)
        row.addSpacing(8)
        self.zoom = SegmentedControl([(tr("适应"), "fit"), ("100%", "actual")],
                                     tips=[tr("完整显示各照片（F）"), tr("按当前载入像素 1:1 显示；判断合焦前请载入原始像素") + tr("（Z）")])
        self.zoom.setFixedWidth(max(118, self.zoom.sizeHint().width()))
        self.zoom.changed.connect(self._zoom_changed)
        row.addWidget(self.zoom)
        row = QHBoxLayout()
        row.setSpacing(3)
        self._bar_halves.addLayout(row)
        self._tool_row = row
        self.sync = tool_button("link", tr("同步各照片的缩放与位置（S）"), tr("同步"), checkable=True)
        self.sync.setChecked(True)
        row.addWidget(self.sync)
        self.overlay_button = tool_button("circle.half", tr("细节热力图与曝光覆盖"), tr("覆盖"))
        self.overlay_button.setPopupMode(self.overlay_button.ToolButtonPopupMode.InstantPopup)
        overlay_menu = QMenu(self.overlay_button)
        self.overlay_group = QActionGroup(self)
        for text, value in ((tr("无覆盖"), "none"), (tr("人脸与关键区域框"), "regions"), (tr("局部细节热力图"), "heat"), (tr("预览高光 ≥250（红）"), "high"), (tr("预览暗部 ≤8（蓝）"), "low")):
            action = overlay_menu.addAction(text)
            action.setCheckable(True)
            action.setData(value)
            action.setChecked(value == "none")
            self.overlay_group.addAction(action)
        self.overlay_group.triggered.connect(lambda *_: self.refresh_overlays())
        self.overlay_button.setMenu(overlay_menu)
        row.addWidget(self.overlay_button)
        self.focus_button = tool_button("scope", tr("焦点峰值：绿色标出细节边缘（不是相机 AF 点）") + tr("（P）"), tr("峰值"),
                                        checkable=True)
        self.focus_button.setPopupMode(self.focus_button.ToolButtonPopupMode.MenuButtonPopup)
        focus_menu = QMenu(self.focus_button)
        menu_section(focus_menu, tr("焦点峰值灵敏度"))
        self.focus_group = QActionGroup(self)
        for text, value in ((tr("低灵敏度"), 0.7), (tr("标准灵敏度"), 1.0), (tr("高灵敏度"), 1.5)):
            action = focus_menu.addAction(text)
            action.setCheckable(True)
            action.setData(value)
            action.setChecked(value == 1.0)
            self.focus_group.addAction(action)
        self.focus_group.triggered.connect(lambda *_: self.refresh_overlays())
        self.focus_button.setMenu(focus_menu)
        self.focus_button.toggled.connect(lambda *_: self.refresh_overlays())
        row.addWidget(self.focus_button)
        self.af_button = tool_button(
            "af", tr("相机对焦点：拍摄时相机对焦的位置（读取自索尼照片文件）。绿色为落在主要主体上，"
            "黄色为落在其他主体上或紧挨主体，橙色为离识别到的主体都较远，白色为没有识别主体可比较。"
            "只标位置，不判断是否合焦；点右侧箭头可 1:1 放大到对焦点并打开焦点峰值。") + tr("（A）"), tr("对焦点"), checkable=True,
        )
        self.af_button.setPopupMode(self.af_button.ToolButtonPopupMode.MenuButtonPopup)
        af_menu = QMenu(self.af_button)
        self.af_zoom_action = af_menu.addAction(tr("1:1 放大到对焦点（同时打开焦点峰值）"))
        self.af_zoom_action.triggered.connect(self.zoom_to_af)
        self.af_button.setMenu(af_menu)
        self.af_button.toggled.connect(lambda *_: self.refresh_overlays())
        row.addWidget(self.af_button)
        self.outline_button = tool_button(
            "outline", tr("主体描边：细虚线，按类别着色——黄色人物，青色飞机，紫色汽车，绿色动物，白色其他。"
            "主要主体线条稍粗；被画面边缘裁切的主体用红色短条标出出框的边。"
            "天空等纯净背景下沿轮廓描边，其余画出主体框。只描置信度不低于 40% 的检测，低置信度不描；主体是人物等时不描道具。"
            "需先识别主体。") + tr("（O）"), tr("描边"), checkable=True,
        )
        self.outline_button.toggled.connect(lambda *_: self.refresh_overlays())
        row.addWidget(self.outline_button)
        self.guide_button = tool_button(
            "grid", tr("构图线：显示识别出构图类型的依据。白线为三分线或中线，黄点为主体落点；"
            "橙色为对角线，蓝色为水平或竖直线，红色为汇聚线及汇聚点，绿色为对称轴。只描述构图，不评价好坏。") + tr("（G）"),
            tr("构图线"), checkable=True,
        )
        self.guide_button.toggled.connect(lambda *_: self.refresh_overlays())
        row.addWidget(self.guide_button)
        self.tools_button = tool_button("ellipsis.circle", tr("复核工具：人脸、关键区域、对齐、框选跟踪与找图"), tr("复核"))
        self.tools_button.setPopupMode(self.tools_button.ToolButtonPopupMode.InstantPopup)
        tools = QMenu(self.tools_button)
        for name, mode, tip in (
            (tr("合照人脸"), "faces", tr("列出每张脸的裁片，检查闭眼与表情")),
            (tr("关键区域"), "focus", tr("放大眼部或主体的关键位置")),
            (tr("主体对齐与闪烁"), "align", tr("对齐各张主体后交替显示或查看差异")),
            ("", "", ""),
            (tr("框选跟踪"), "track", tr("先按住 Shift 拖动框选，再在对比的照片中寻找同一部位")),
            (tr("框选找图"), "search", tr("先按住 Shift 拖动框选，再在全库缩略图中寻找相似部位")),
        ):
            if not mode:
                tools.addSeparator()
                continue
            action = tools.addAction(name)
            action.setToolTip(tip)
            action.triggered.connect(lambda _=False, m=mode: self.open_sheet(m))
        tools.setToolTipsVisible(True)
        self.tools_button.setMenu(tools)
        row.addWidget(self.tools_button)
        self.raw_button = button("RAW", tip=tr(
            "显示 RAW 显影而不是 JPEG：对比中有 RAW 的照片都改用中性显影，便于查看高光和暗部余量。"
            "显影与相机 JPEG 的色调不同。"))
        self.raw_button.setCheckable(True)
        self.raw_button.toggled.connect(self._raw_toggled)
        row.addWidget(self.raw_button)
        self.full_button = button(tr("原始像素"), tip=tr("载入当前照片的原始像素并复核清晰度；RAW＋JPEG 可选择 RAW 解码"))
        self.full_button.clicked.connect(self.load_full)
        row.addWidget(self.full_button)
        row.addStretch()
        layout.addWidget(bar)
        self.bar = bar
        self.named_tools = (self.sync, self.overlay_button, self.focus_button, self.af_button, self.outline_button,
                            self.guide_button, self.tools_button)
        self._named_width, self._named_row = bar.sizeHint().width(), row.sizeHint().width()
        self._name_tools(False)
        self._icon_width = bar.sizeHint().width()
        self._name_tools(True)

        self.tracked = None
        self.sheet_cancel = None
        self.panel_container = QWidget()
        self.panel_container.setStyleSheet(panel_style())
        theme.theme.changed.connect(lambda: self.panel_container.setStyleSheet(panel_style()))
        self.panel_grid = QGridLayout(self.panel_container)
        self.panel_grid.setContentsMargins(12, 6, 12, 8)
        self.panel_grid.setSpacing(10)
        layout.addWidget(self.panel_container, 1)
        self.filmstrip = Filmstrip(records, cache)
        self.filmstrip.toggled.connect(self.toggle_member)
        layout.addWidget(self.filmstrip)
        layout.addWidget(self._build_decisions())

    def _build_decisions(self) -> QWidget:
        """Everything that decides about photos, apart from the tools for looking at them. The
        filled button is the next step and is what Return does."""
        bar = AdaptiveBar(self._arrange_decisions)
        bar.setObjectName("toolbar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._decision_halves = QBoxLayout(QBoxLayout.Direction.LeftToRight, bar)
        self._decision_halves.setContentsMargins(12, 7, 12, 7)
        self._decision_halves.setSpacing(6)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.progress_text = ElidedLabel("", "windowTitle")
        self.effect_text = ElidedLabel("", "caption")
        texts.addWidget(self.progress_text)
        texts.addWidget(self.effect_text)
        self._decision_halves.addLayout(texts, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addStretch()
        self._decision_halves.addLayout(row)
        self.protected_button = link_button("", tr("这些照片之前已由你标为保留或待检查，本轮没有更改。点此也标为忽略。"))
        self.protected_button.clicked.connect(self.ignoreProtected)
        self.undo_button = button(tr("撤销"), flat=True, tip=keys(tr("撤销上一次标记或评分，并回到当时的一轮（Ctrl+Z）")))
        self.undo_button.clicked.connect(self.undoRequested)
        self.skip_button = button(tr("跳过本组"), flat=True, tip=tr("不标记剩下的照片，先去下一个未完成的组"))
        self.skip_button.clicked.connect(self.skipGroup)
        self.also_button = button(tr("也保留"), tip=tr("只把当前照片标为保留，其他照片不变（1）。同一组可以保留多张。"))
        self.also_button.clicked.connect(self.alsoKeep)
        self.advance_button = button(tr("继续本组"), tip=tr("回车"))
        self.advance_button.clicked.connect(self.advance)
        self.keep_button = button(tr("本轮只留这张"), "check.circle", accent=True)
        self.keep_button.clicked.connect(self.keepOnly)
        for widget in (self.protected_button, self.undo_button, self.skip_button, self.also_button, self.advance_button,
                       self.keep_button):
            row.addWidget(widget)
        return bar

    def show_decisions(self, progress: str, effect: str, *, keep: str, advance: str, can_advance: bool, step: str,
                       can_skip: bool, can_undo: bool, protected: int, note: str = ""):
        """Filled in by the window, which knows the marks and the groups. ``note`` replaces what
        the keep button would do once the round is decided."""
        self.progress_text.setText(progress)
        self.effect_text.setText(note or effect)
        self.keep_button.setText(keep)
        self.keep_button.setToolTip(effect)
        self.keep_button.setAccessibleDescription(effect)
        self.advance_button.setText(advance)
        self.advance_button.setEnabled(can_advance)
        self.skip_button.setVisible(self.has_groups)
        self.skip_button.setEnabled(can_skip)
        self.undo_button.setEnabled(can_undo)
        self.also_button.setEnabled(bool(self.active_panel) and self.active_panel.record.get("mark") != "keep")
        self.protected_button.setText(tr("另 {0} 张也忽略", protected) if protected else "")
        self.protected_button.setVisible(protected > 0)
        self.next_step = step
        set_accent(self.keep_button, "check.circle", step == "keep")
        set_accent(self.advance_button, None, step == "advance")

    def _name_tools(self, named: bool):
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if named else Qt.ToolButtonStyle.ToolButtonIconOnly
        for widget in self.named_tools:
            widget.setToolButtonStyle(style)

    def _arrange_tools(self, width: int):
        """Named tools while there is room, then icons alone, then a line of their own."""
        stacked = width < self._icon_width
        self._bar_halves.setDirection(
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
        self._name_tools(width >= (self._named_row + 18 if stacked else self._named_width))

    def _arrange_decisions(self, width: int):
        """A fixed limit: the photos would jump if it depended on the texts of each round."""
        self._decision_halves.setDirection(
            QBoxLayout.Direction.TopToBottom if width < 960 else QBoxLayout.Direction.LeftToRight)

    # ----- helpers ---------------------------------------------------------------------------
    @property
    def overlay_mode(self) -> str:
        action = self.overlay_group.checkedAction()
        return action.data() if action else "none"

    @property
    def focus_sensitivity(self) -> float:
        action = self.focus_group.checkedAction()
        return action.data() if action else 1.0

    def records(self) -> list[dict]:
        return [panel.record for panel in self.panels]

    def ids(self) -> list[str]:
        return [panel.record["id"] for panel in self.panels]

    # ----- building --------------------------------------------------------------------------
    def clear(self):
        self.generation += 1
        self.tracked = None
        if self.sheet_cancel:
            self.sheet_cancel.set()
        for panel in self.panels:
            self.panel_grid.removeWidget(panel)
            panel.deleteLater()
        self.panels = []
        self.active_panel = None

    def open(self, records: list[dict], context: list[str], title: str, active_id: str | None = None,
             has_groups: bool = False, candidate: str | None = None):
        self.candidate = candidate
        self.context_ids = [i for i in context if self.records_lookup(i) is not None] or [r["id"] for r in records]
        self.context_title = title
        self.has_groups = has_groups
        self.clear()
        generation = self.generation
        columns = {1: 1, 2: 2, 3: 3, 4: 2}[len(records)]
        for index, record in enumerate(records):
            panel = PhotoPanel(record)
            panel.candidate = record["id"] == candidate
            panel.set_number(index + 1 if len(self.context_ids) > 1 else 0)
            self._score_panel(panel)
            self.panel_grid.addWidget(panel, index // columns, index % columns)
            panel.activated.connect(self.activate_panel)
            panel.regionSelected.connect(self.analyze_region)
            panel.view.positionChanged.connect(lambda scale, x, y, p=panel: self.sync_views(p, scale, x, y))
            panel.view.broadcastFit.connect(lambda p=panel: self._fit_others(p))
            self.panels.append(panel)
            self.load_panel(panel, generation, full=False, raw=self._develops(record))
        for column in range(4):
            self.panel_grid.setColumnStretch(column, 1 if column < columns else 0)
        for row in range(2):
            self.panel_grid.setRowStretch(row, 1 if row < -(-len(records) // columns) else 0)
        active = next((p for p in self.panels if p.record["id"] == active_id), self.panels[0])
        self.zoom.set_value("fit")
        self.prev_group.setVisible(has_groups)
        self.next_group.setVisible(has_groups)
        self.activate_panel(active)
        self.message.emit(self.hint())

    @staticmethod
    def hint() -> str:
        """How to look around, shown in the status bar instead of a permanent line of text."""
        if MACOS:
            return tr("双指开合缩放 · 双指滑动移动 · 双击切换适应与 100% · 按住 Shift 拖动可框选局部")
        return tr("滚轮缩放 · 拖动移动 · 双击切换适应与 100% · 按住 Shift 拖动可框选局部")

    def _update_header(self):
        self.title.setText(say(self.context_title) or tr("对比"))
        count = len(self.panels)
        self.subtitle.setText(tr("共 {0} 张 · 本轮 {1} 张", len(self.context_ids), count) if count else "")
        self.keep_button.setEnabled(bool(self.panels))
        self.raw_button.setVisible(rawpy is not None and any(p.record.get("raw") for p in self.panels))
        self.filmstrip.set_items(self.context_ids, self.ids(),
                                 self.active_panel.record["id"] if self.active_panel else None)
        self.filmstrip.setVisible(len(self.context_ids) > 1)

    def toggle_member(self, identity: str):
        ids = self.ids()
        if identity in ids:
            if len(ids) == 1:
                return
            ids.remove(identity)
            active = self.active_panel.record["id"] if self.active_panel else None
            active = active if active in ids else ids[0]
        else:
            if len(ids) >= MAX_PANELS:
                self.message.emit(tr("最多同时对比 4 张；请先在下方移出一张。"))
                return
            ids.append(identity)
            active = identity
        ordered = [i for i in self.context_ids if i in ids]
        records = [self.records_lookup(i) for i in ordered]
        self.open(records, self.context_ids, self.context_title, active, self.has_groups, self.candidate)
        self.contextChanged.emit()

    def activate_panel(self, panel):
        if panel not in self.panels:
            return
        self.active_panel = panel
        self.full_button.setEnabled(not panel.loading)
        for other in self.panels:
            other.set_active(other is panel)
        self._update_header()
        self.activeChanged.emit(panel.record)

    def cycle(self, step: int):
        if self.panels and self.active_panel in self.panels:
            index = (self.panels.index(self.active_panel) + step) % len(self.panels)
            self.activate_panel(self.panels[index])

    def _score_panel(self, panel: PhotoPanel):
        result = self.judge(panel.record) if self.judge and not panel.record.get("error") else None
        text = ""
        if result and result["usability"] is not None:
            text = tr("可用 {0}", usability_label(result))
            if self.show_technical and result["technical"] is not None:
                text += " · " + tr("技术 {0}", technical_label(result))
        panel.set_score(text)

    def refresh_badges(self):
        for panel in self.panels:
            panel.refresh()
            self._score_panel(panel)
        self.filmstrip.viewport().update()

    # ----- loading ---------------------------------------------------------------------------
    def _develops(self, record: dict) -> bool:
        """Whether this photo is shown from its RAW file under the current RAW switch."""
        return self.raw_button.isChecked() and bool(record.get("raw"))

    def _raw_toggled(self, _):
        for panel in self.panels:
            if panel.record.get("raw"):
                self.load_panel(panel, self.generation, raw=self._develops(panel.record))

    def load_panel(self, panel: PhotoPanel, generation: int, full: bool = False, raw: bool = False):
        panel.loading = True
        panel.load_token += 1
        load_token = panel.load_token
        if self.active_panel is panel:
            self.full_button.setEnabled(False)
        record = panel.record
        panel.caption.setText(tr("正在读取原始像素…") if full else tr("正在读取预览…"))

        def work(_):
            try:
                decoded = decode_asset(from_record(record), mode="balanced", full=raw, limit=None if full else 2600)
                image = pil_to_qimage(decoded.image)
                refined = None
                if full:
                    refined = analyze(decoded.image, native_detail=True)
                    refined.update(decoded.sensor)
                return image, decoded, refined, None
            except Exception as exc:
                return None, None, None, str(exc)

        def done(result):
            if generation != self.generation or panel not in self.panels or panel.load_token != load_token:
                return
            panel.loading = False
            if self.active_panel is panel:
                self.full_button.setEnabled(True)
            image, decoded, refined, error = result
            if error:
                panel.caption.setText(tr("读取失败：{0}", say(error)))
                return
            panel.view.set_image(image)
            if self.zoom.value() == "actual":
                panel.view.actual_size()
            self.apply_overlay(panel)
            quality = (
                tr("原始像素") if full and (raw or not record.get("raw") or record["kind"] == "RAW＋JPEG") else tr("显示预览")
            )
            panel.caption.setText(f"{say(decoded.source)} · {image.width()} × {image.height()} · {quality}")
            if refined and raw:
                # A targeted RAW check is stored separately; the JPEG-first scan cache remains valid.
                record["raw_check"] = {"analysis": refined, "source": decoded.source}
                store = self.store_getter()
                if store is not None:
                    store.set_setting(f"raw_check:{record['id']}", record["raw_check"])
                self.show_raw_check(record, refined)
            elif refined:
                messages = [say(FLAG_NAMES[k]) for k in FLAG_NAMES if refined.get(k)]
                self.set_roi(tr("原始像素检查：") + (tr("、").join(messages) or tr("暂无自动提示")) + "\n" + say(refined.get("confidence", "")))

        self.submit(work, done)

    def load_full(self):
        if not self.active_panel:
            return
        panel = self.active_panel
        record = panel.record
        raw = record.get("raw") is not None
        if record["kind"] == "RAW＋JPEG" and not self.raw_button.isChecked():
            box = QMessageBox(self)
            box.setWindowTitle(tr("选择检查来源"))
            box.setText(tr("载入 JPEG 原始像素，还是完整解码并复核配对的 RAW？"))
            box.setInformativeText(tr("RAW 解码较慢，使用中性显影，不复刻相机或 IEDT 风格。"))
            jpeg_button = box.addButton(tr("JPEG 原始像素"), QMessageBox.ButtonRole.AcceptRole)
            raw_button = box.addButton(tr("RAW 解码与复核"), QMessageBox.ButtonRole.ActionRole)
            box.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(jpeg_button)
            box.exec()
            if box.clickedButton() not in (jpeg_button, raw_button):
                return
            raw = box.clickedButton() is raw_button
        self.load_panel(panel, self.generation, full=True, raw=raw)

    def show_raw_check(self, record, analysis):
        messages = [say(FLAG_NAMES[k]) for k in FLAG_NAMES if analysis.get(k)]
        text = tr("{0}\nRAW 中性显影复核：{1}\n", Path(record['primary']).name, tr("、").join(messages) or tr('暂无自动提示'))
        text += tr("清晰度 {0:.1f}；RAW 饱和采样 {1:.2%}。", analysis.get('sharpness', 0), analysis.get('raw_highlight_ratio', 0))
        self.set_roi(text + tr("\nJPEG 初筛结果保留在检查栏中。"))

    def set_roi(self, text: str):
        self.roiChanged.emit(text)

    # ----- navigation ------------------------------------------------------------------------
    def _zoom_changed(self, value):
        for panel in self.panels:
            if value == "fit":
                panel.view.fit_image()
            else:
                panel.view.actual_size()

    def fit_all(self):
        self.zoom.set_value("fit", emit=True)
        for panel in self.panels:
            panel.view.fit_image()

    def actual_all(self):
        self.zoom.set_value("actual")
        for panel in self.panels:
            panel.view.actual_size()

    def _fit_others(self, source):
        self.zoom.set_value("fit")
        if self.sync.isChecked():
            for panel in self.panels:
                if panel is not source:
                    panel.view.fit_image()

    def sync_views(self, source, scale, x, y):
        self.zoom.set_value("actual" if abs(source.view.zoom_percent() - 100) < 0.5 else None)
        if self.zoom.value() != "actual":
            self.zoom.index = -1
            self.zoom.update()
        if self.sync.isChecked():
            for panel in self.panels:
                if panel is not source:
                    panel.view.sync(scale, x, y)

    def apply_overlay(self, panel):
        info = evidence(panel.record)
        regions = []
        for face in info.get("faces", []):
            colour = {"未见闭眼": (41,204,117,245), "疑似闭眼": (255,63,56,245)}.get(face["state"], (255,182,10,245))
            regions.append((face["box"], colour))
        regions.extend((box, (18,160,255,240)) for box in info.get("targets", []))
        regions.extend((box, (255,182,10,245)) for box in info.get("bird_candidates", []))
        outlines = outline_subjects(panel.record.get("subject")) if self.outline_button.isChecked() else None
        guides = (panel.record.get("composition") or {}).get("guides") if self.guide_button.isChecked() else None
        af = af_marker(panel.record) if self.af_button.isChecked() else None
        panel.view.set_overlay(
            self.overlay_mode, self.focus_button.isChecked(), self.focus_sensitivity, regions, outlines, guides, af
        )

    def zoom_to_af(self, *_):
        """Each photo at 1:1 on its own AF point, with the AF frame and focus peaking shown:
        the quickest way to see whether the camera's focus point is actually sharp."""
        with QSignalBlocker(self.af_button), QSignalBlocker(self.focus_button):
            self.af_button.setChecked(True)
            self.focus_button.setChecked(True)
        self.zoom.set_value("actual")
        for panel in self.panels:
            point = (panel.record.get("af") or {}).get("point")
            if point:
                panel.view.zoom_to(*point)
            else:
                panel.view.actual_size()
        self.refresh_overlays()

    def refresh_overlays(self, *_):
        for panel in self.panels:
            self.apply_overlay(panel)

    def analyze_region(self, value):
        panel, box = value
        x, y, w, h = box
        self.tracked = panel.record, [x, y, x+w, y+h]
        self.activate_panel(panel)
        generation = self.generation
        images = [(Path(p.record["primary"]).name, p.view.image.copy()) for p in self.panels if not p.view.image.isNull()]

        def work(_):
            results = []
            for name, image in images:
                x, y, w, h = box
                crop = image.copy(
                    round(x * image.width()),
                    round(y * image.height()),
                    max(1, round(w * image.width())),
                    max(1, round(h * image.height())),
                ).convertToFormat(QImage.Format.Format_RGB888)
                pil = Image.frombytes("RGB", (crop.width(), crop.height()), bytes(crop.bits()), "raw", "RGB",
                                      crop.bytesPerLine())
                result = analyze(pil, native_detail=True)
                results.append((name, result["sharpness"], result.get("confidence", "")))
            return results

        def done(results):
            if generation != self.generation:
                return
            best = max(results, key=lambda r: r[1])[0] if results else ""
            lines = [f"{'★ ' if name == best and len(results) > 1 else ''}{name}：{score:.1f} · {say(evidence)}"
                     for name, score, evidence in results]
            self.set_roi(tr("局部清晰度（当前载入像素，越高边缘越窄）\n") + "\n".join(lines)
                         + tr("\n主体位置不同或预览分辨率不同会影响比较。"))

        self.set_roi(tr("正在比较同一相对位置的局部细节…"))
        self.submit(work, done)

    def open_sheet(self, mode):
        import threading

        from .studio import Sheet, crop_sheet
        if not self.active_panel:
            return
        selected = mode in ("track", "search")
        if selected and not self.tracked:
            self.message.emit(tr("请先按住 Shift，在参照片上拖动框选要跟踪的部位。"))
            return
        anchor, box = self.tracked if selected else (self.active_panel.record, None)
        ids = self.review_ids if mode == "track" and self.review_ids else self.ids()
        records = [anchor] + [self.records_lookup(i) for i in ids if i != anchor["id"] and self.records_lookup(i)]
        if self.sheet_cancel:
            self.sheet_cancel.set()
        cancel = self.sheet_cancel = threading.Event()
        if mode == "search":
            from .studio import find_patch
            pool = list(self.search_records())
            self.message.emit(tr("正在搜索 {0} 张照片的缩略图，返回照片库可取消。", len(pool)))
            def found(ids):
                if cancel.is_set():
                    return
                if not ids:
                    self.message.emit(tr("未找到可靠匹配，请框选更有纹理的区域。"))
                    return
                context = [anchor["id"], *ids]
                self.review_ids = context
                self.open([self.records_lookup(i) for i in context[:4]], context, tr("框选相似候选"), anchor["id"])
                self.contextChanged.emit()
            self.submit(lambda _: find_patch(anchor, box, pool, cancel), found)
            return
        self.message.emit(tr("正在读取 {0} 张原始照片，返回照片库可取消。", len(records)))

        def show(data):
            if not cancel.is_set() and data:
                dialog = Sheet(self, data, mode)
                dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                dialog.open()

        self.submit(lambda _: crop_sheet(records, mode, box, cancel), show)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.back.emit()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and not event.modifiers():
            self.cycle(-1 if key == Qt.Key.Key_Left else 1)
        elif key == Qt.Key.Key_Tab:
            self.cycle(1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ):
            if not event.isAutoRepeat():  # a key held down must not decide about several rounds
                self.take_next_step()
        elif key == Qt.Key.Key_PageUp and self.has_groups:
            self.stepGroup.emit(-1)
        elif key == Qt.Key.Key_PageDown and self.has_groups:
            self.stepGroup.emit(1)
        elif event.modifiers():
            event.ignore()
        elif key == Qt.Key.Key_F:
            self.fit_all()
        elif key == Qt.Key.Key_Z:
            self.fit_all() if self.zoom.value() == "actual" else self.actual_all()
        elif key in (tools := {Qt.Key.Key_S: self.sync, Qt.Key.Key_P: self.focus_button, Qt.Key.Key_A: self.af_button,
                               Qt.Key.Key_O: self.outline_button, Qt.Key.Key_G: self.guide_button}):
            tools[key].toggle()
        else:
            event.ignore()

    def take_next_step(self):
        (self.keepOnly if self.next_step == "keep" else self.advance).emit()

    def focusNextPrevChild(self, forward):
        # Tab cycles photo panels instead of moving keyboard focus around the toolbar.
        if self.panels:
            self.cycle(1 if forward else -1)
            return True
        return super().focusNextPrevChild(forward)
