"""FrameSift main window: library browsing, similar groups, comparison and culling."""

from __future__ import annotations

import csv
import gc
import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import __version__, accel, afpoint, afsharp, appearance, iedt, installer, theme
from .advice import CATEGORIES, CATEGORY_MARKS
from .compare import MAX_PANELS, ComparePage
from .composition import EXPLAIN as COMPOSITION_EXPLAIN
from .composition import TYPES as COMPOSITION_TYPES
from .composition import safe_analyse as compose
from .culling import Pass, decide, first_round, next_round, waiting
from .decoder import Original, capabilities, decode_asset
from .desktop import MACOS, keys
from .gallery import Gallery
from .glass import Glass
from .glass import supported as glass_supported
from .i18n import LANGUAGES, SYSTEM, current, resolve, say, tr
from .icons import icon
from .inspector import Inspector
from .judging import attained, measurements, recorded, standing
from .library import FLAG_NAMES, SORTS, Filters, Library, Section, effective_subject, flagged, view_title
from .models import MARKS, from_record
from .review import technical
from .scanner import rescan_share
from .scanprocess import complete
from .scanprocess import run as scan
from .settings import HelpDialog, SettingsDialog
from .sidebar import Sidebar
from .similarity import group_similar
from .storage import Store, new_folder
from .subjects import VERSION, SubjectRecognizer
from .thumbcache import ThumbnailCache
from .update_dialog import UpdateDialog
from .updating import Updater
from .widgets import (
    AdaptiveBar,
    ElidedLabel,
    EmptyState,
    PopUpButton,
    SearchField,
    alert,
    button,
    confirm,
    label,
    link_button,
    menu_section,
    tool_button,
)
from .workers import Job

MODES = [
    ("balanced", "平衡", "JPEG 优先；RAW 单片优先使用内嵌预览，必要时完整解码"),
    ("fast", "快速", "仅使用 JPEG 或 RAW 内嵌预览，不完整解码 RAW"),
    ("precise", "精细", "完整解码 RAW（最慢）"),
]
STREAM_INTERVAL = 180  # ms between updates of the gallery while photos arrive
RESCAN_NOTICE = 50  # photos to analyse anew before a scan says so first
SENSITIVITIES = [(0.7, "保守 · 减少提示"), (1.0, "标准"), (1.5, "敏感 · 更多提示")]

# Kept for callers of the previous module layout.
__all__ = ["MainWindow", "effective_subject", "flagged", "FLAG_NAMES"]


@dataclass
class Round:
    """The comparison as it was before a change, so undoing brings the same photos back."""

    ids: list[str]
    active: str
    context: list[str]
    title: str
    section: str | None
    review_ids: list[str]
    run: Pass


@dataclass
class Step:
    """One change that can be undone."""

    kind: str  # "mark" or "rating"
    values: list[tuple[str, object]]  # photo and its previous value
    provisional: set[str]  # which of these photos were kept by a round, not by hand
    view: Round | None = None


class MainWindow(QMainWindow):
    languageChanged = Signal()

    def __init__(self, store: Store | None = None, updater: Updater | None = None):
        super().__init__()
        if not getattr(theme.theme, "_applied", False):
            theme.theme.refresh()
        self.store = store or Store()
        self.updater = updater or Updater(self.store.directory)
        self.updater.setParent(self)
        self.updater.changed.connect(self._show_update_state)
        self.updater.closeRequested.connect(self._close_for_update)
        self.root: Path | None = None
        self.library = Library()
        self.cache = ThumbnailCache(parent=self)
        self.jobs: set[Job] = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.cancel = threading.Event()
        # Second scan stage: runs beside normal use, so it neither counts as busy nor takes a
        # thread from photo loading.
        self.background_pool = QThreadPool(self)
        self.background_pool.setMaxThreadCount(1)
        self.background: Job | None = None
        self.background_cancel = threading.Event()
        self.background_left = 0
        self._late: dict[str, dict] = {}
        self._late_shown: set[str] = set()  # merged, but not on screen yet
        self._late_timer = QTimer(self, singleShot=True, interval=1500, timeout=self._merge_late)
        self.busy = False
        self.closing = False
        self.converter = None  # the open HeicWindow, if any
        self.replaced = False  # another window took over (language change); closing must not quit
        self.errors: list[str] = []
        self._scan_timing: tuple[str, float] | None = None
        self.view = "all"
        self.filters = Filters()
        self._undo: list[Step] = []
        self._compare_section: str | None = None
        self._run = Pass([])  # the photos being picked from in the compare view (culling.py)
        self._context: list[str] = []  # the filmstrip that run belongs to
        self._provisional: set[str] = set()  # kept by a round: a better photo may replace them
        self._last_picked = ""  # a photo of the group worked on last, to continue there
        self._sidebar_before_compare = True
        self._pending_note: dict | None = None
        self._overview: dict[str, int] = {}  # library.progress() and mark counts, kept up to date
        self._note_timer = QTimer(self, singleShot=True, interval=400, timeout=self._flush_note)
        self._stream_timer = QTimer(self, singleShot=True, interval=STREAM_INTERVAL, timeout=self._show_arrived)
        self._regroup_timer = QTimer(self, singleShot=True, interval=350, timeout=self._threshold_settled)
        self.glass = Glass(self)
        if glass_supported():
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)  # only possible before it is shown
        self.setWindowTitle("FrameSift")
        self.resize(1480, 940)
        self.setMinimumSize(1000, 660)
        self.setAcceptDrops(True)
        self._build()
        self._shortcuts()
        self._restore()
        self.judging_button.setChecked(bool(self.store.get_setting("judging", False)))
        self.set_judging(self.judging_button.isChecked())  # the state is shown either way
        if MACOS:
            # macOS gives first focus to a text field, so 1/2/3 would type into the search
            # box of a freshly opened window instead of marking photos.
            (self.gallery if self.root else self).setFocus()

    # ----- compatibility accessors ---------------------------------------------------------
    def lookup(self, identity: str) -> dict | None:
        return self.library.by_id.get(identity)

    @property
    def records(self) -> list[dict]:
        return self.library.records

    @property
    def by_id(self) -> dict[str, dict]:
        return self.library.by_id

    @property
    def groups(self) -> list[list[str]]:
        return self.library.groups

    @property
    def panels(self):
        return self.compare.panels

    @property
    def active_panel(self):
        return self.compare.active_panel

    @property
    def note(self) -> QPlainTextEdit:
        return self.inspector.note

    @property
    def roi_result(self):
        return self.inspector.roi_result

    @property
    def comparing(self) -> bool:
        return self.pages.currentWidget() is self.compare

    # ----- construction --------------------------------------------------------------------
    def _build(self):
        central = QWidget()
        central.setObjectName("content")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_toolbar())
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        self.sidebar = Sidebar()
        self.sidebar.viewChanged.connect(self.change_view)
        self.splitter.addWidget(self.sidebar)

        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        self.welcome = EmptyState(
            "folder",
            tr("选择照片文件夹"),
            tr("FrameSift 在本机找出相似和连拍照片，按主体分组，便于并排比较、评分和挑选。原图始终只读。"),
            tr("选择文件夹…"),
        )
        self.welcome.action.clicked.connect(self.choose_folder)
        self.welcome.set_text(
            tr("选择照片文件夹"),
            tr("FrameSift 在本机找出相似和连拍照片，按主体分组，便于并排比较、评分和挑选。原图始终只读。"),
            tr("也可以把文件夹拖到窗口中 · 支持 JPEG、HEIF、PNG、TIFF、WebP 和相机 RAW"),
        )
        convert = link_button(tr("只转换格式：转换为 HEIC…"))
        convert.clicked.connect(lambda: self.open_converter())
        self.welcome.layout().insertWidget(self.welcome.layout().count() - 1, convert, 0, Qt.AlignmentFlag.AlignHCenter)
        self.pages.addWidget(self.welcome)
        self.pages.addWidget(self._build_library_page())
        self.compare = ComparePage(self.lookup, self.cache, self._submit, lambda: self.store)
        self.compare.search_records = lambda: self.records
        self.compare.back.connect(self.show_library)
        self.compare.activeChanged.connect(self._compare_active_changed)
        self.compare.contextChanged.connect(self._compare_members_changed)
        self.compare.keepOnly.connect(self.keep_only_active)
        self.compare.alsoKeep.connect(lambda: self.mark_selected("keep"))
        self.compare.ignoreProtected.connect(self.ignore_protected)
        self.compare.advance.connect(self.advance)
        self.compare.skipGroup.connect(self.skip_group)
        self.compare.undoRequested.connect(self.undo_last)
        self.compare.stepGroup.connect(self.step_group)
        self.compare.message.connect(self.notify)
        self.compare.roiChanged.connect(self.inspector_roi)
        self.pages.addWidget(self.compare)
        self.pages.currentChanged.connect(lambda _: self._page_changed())
        self.splitter.addWidget(self.pages)

        self.inspector = Inspector()
        self.inspector.peers = lambda record, keys: self.library.peers_without(record["id"], keys)
        self.inspector.members = lambda record: self.library.members(record["id"])
        self.inspector.pickingRequested.connect(self.start_culling)
        self.inspector.viewRequested.connect(self.sidebar.select)
        self.inspector.set_expert(bool(self.store.get_setting("expert_shown", False)))
        self.inspector.expertToggled.connect(lambda shown: self.store.set_setting("expert_shown", shown))
        self.inspector.set_axes(bool(self.store.get_setting("axes_shown", False)))
        self.inspector.axesToggled.connect(lambda shown: self.store.set_setting("axes_shown", shown))
        self.inspector.rated.connect(self.rate_selected)
        self.inspector.marked.connect(self.mark_selected)
        self.inspector.noteEdited.connect(self.save_note)
        self.inspector.subjectChosen.connect(self._save_subject_override)
        self.inspector.dismissToggled.connect(self.toggle_dismiss)
        self.inspector.judgementEdited.connect(self.save_judgement)
        self.inspector.taskChanged.connect(self.set_judging_task)
        self.inspector.tag_button.clicked.connect(lambda: self.edit_tags(self._targets()))
        self.tag_button = self.inspector.tag_button
        self.alternative_button = self.inspector.alternative_button
        self.alternative_button.clicked.connect(self.compare_alternatives)
        self.splitter.addWidget(self.inspector)
        self.splitter.setSizes([220, 960, 300])
        self.splitter.setStretchFactor(1, 1)

        status = self.statusBar()
        status.setSizeGripEnabled(False)
        self.status_text = ElidedLabel("", "caption")  # a long message must not widen the window
        self.status_text.setContentsMargins(10, 0, 0, 0)
        status.addWidget(self.status_text, 1)
        self.error_button = button("", flat=True)
        self.error_button.setProperty("link", True)
        self.error_button.clicked.connect(self.show_errors)
        self.error_button.hide()
        status.addPermanentWidget(self.error_button)
        self.background_button = button("", flat=True)
        self.background_button.setProperty("link", True)
        self.background_button.clicked.connect(self._toggle_background)
        self.background_button.hide()
        status.addPermanentWidget(self.background_button)
        self.update_button = button("", flat=True)
        self.update_button.setProperty("link", True)
        self.update_button.clicked.connect(self.show_updates)
        self.update_button.hide()
        status.addPermanentWidget(self.update_button)
        margin = QWidget()
        margin.setFixedWidth(6)
        status.addPermanentWidget(margin)
        self.size_control = QWidget()
        sizes = QHBoxLayout(self.size_control)
        sizes.setContentsMargins(0, 2, 12, 2)
        sizes.setSpacing(6)
        sizes.addWidget(label(tr("缩略图"), "caption"))
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(120, 340)
        self.size_slider.setValue(self.gallery.tile_width)
        self.size_slider.setFixedWidth(110)
        self.size_slider.setAccessibleName(tr("缩略图大小"))
        self.size_slider.setToolTip(keys(tr("缩略图大小（Ctrl＋加号／减号）")))
        self.size_slider.valueChanged.connect(self._tile_size_changed)
        sizes.addWidget(self.size_slider)
        status.addPermanentWidget(self.size_control)
        self.notify(tr("就绪 · {0} · 所有结果保存在独立数据库，原图只读", say(capabilities())))
        self._show_update_state()

    def _build_toolbar(self) -> QWidget:
        """Leading: navigation and scanning. Trailing: actions on photos, search, inspector.
        Compare is the only filled button, since it is the main action."""
        bar = QWidget()
        bar.setObjectName("toolbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(4)
        self.sidebar_toggle = tool_button("sidebar.left", keys(tr("显示或隐藏边栏（Ctrl+Alt+S）")), checkable=True)
        self.sidebar_toggle.setProperty("quiet", True)
        self.sidebar_toggle.setChecked(True)
        self.sidebar_toggle.toggled.connect(lambda shown: self.sidebar.setVisible(shown))
        row.addWidget(self.sidebar_toggle)
        self.folder_button = tool_button("folder", keys(tr("选择照片文件夹（Ctrl+O）")))
        self.folder_button.clicked.connect(self.choose_folder)
        row.addWidget(self.folder_button)
        self.window_title = ElidedLabel("FrameSift", "windowTitle")
        self.folder_label = ElidedLabel(tr("尚未选择文件夹"), "caption", Qt.TextElideMode.ElideMiddle)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.window_title)
        titles.addWidget(self.folder_label)
        self.scan_button = button(tr("扫描"), "arrow.clockwise", flat=True, tip=keys(tr("扫描新增和变化的照片（Ctrl+R）")))
        self.scan_button.clicked.connect(self.start_scan)
        self.scan_button.setEnabled(False)
        self.cancel_button = button(tr("停止"), "xmark", flat=True, tip=tr("停止扫描；已完成的结果会保留"))
        self.cancel_button.clicked.connect(self.stop)
        self.cancel_button.hide()
        self.options_button = tool_button("slider", tr("扫描选项"))
        self.options_button.setPopupMode(self.options_button.ToolButtonPopupMode.InstantPopup)
        self.options_button.setMenu(self._build_options_menu())
        self.scan_status = label("", "caption")
        self.scan_status.hide()
        scanning = (self.scan_button, self.cancel_button, self.options_button, self.scan_status)
        if MACOS:
            # The title bar already shows the folder name and its path menu.
            self.window_title.hide()
            self.folder_label.hide()
            for widget in scanning:
                row.addWidget(widget)
            row.addStretch(1)
        else:
            row.addLayout(titles, 1)
            for widget in reversed(scanning):
                row.addWidget(widget)
            row.addSpacing(6)

        self.judging_button = tool_button(
            "gauge", tr("逐项评价：按用途评 0–4 档，与同组比较"),
            checkable=True,
        )
        self.judging_button.toggled.connect(self.set_judging)
        row.addWidget(self.judging_button)
        self.export_button = tool_button("export", tr("导出"))
        self.export_button.setPopupMode(self.export_button.ToolButtonPopupMode.InstantPopup)
        export_menu = QMenu(self.export_button)
        export_menu.addAction(tr("选择清单（CSV／JSON）…"), self.export_results)
        export_menu.addAction(tr("评分副本（RAW＋XMP／JPEG）…"), self.export_ratings)
        export_menu.addAction(tr("HEIC 副本…"), self.export_heic)
        if sys.platform == "win32":  # IEDT drives the Windows version of Sony's Edit
            export_menu.addAction(tr("用索尼 Edit 显影 RAW…"), self.export_iedt)
        export_menu.addSeparator()
        export_menu.addAction(tr("转换其他照片为 HEIC…"), lambda: self.open_converter())
        self.export_button.setMenu(export_menu)
        row.addWidget(self.export_button)
        row.addSpacing(6)
        self.compare_button = button(tr("对比"), "compare", accent=True)
        self.compare_button.clicked.connect(self.main_action)
        self.compare_button.setEnabled(False)
        row.addWidget(self.compare_button)
        row.addSpacing(6)
        self.search = SearchField(tr("搜索"))
        self.search.setToolTip(tr("按文件名、路径、标签或构图类型搜索"))
        self.search.textChanged.connect(self._search_changed)
        row.addWidget(self.search)
        if not MACOS:  # on macOS these live in the application and Help menus
            settings_button = tool_button("ellipsis.circle", tr("设置"))
            settings_button.clicked.connect(self.show_settings)
            row.addWidget(settings_button)
            help_button = tool_button("question.circle", keys(tr("使用说明与快捷键（F1）")))
            help_button.clicked.connect(self.show_help)
            row.addWidget(help_button)
        self.inspector_toggle = tool_button("sidebar.right", keys(tr("显示或隐藏检查器（Ctrl+Alt+I）")), checkable=True)
        self.inspector_toggle.setProperty("quiet", True)
        self.inspector_toggle.setChecked(True)
        self.inspector_toggle.toggled.connect(lambda _: self._sync_inspector())
        row.addWidget(self.inspector_toggle)
        return bar

    def _build_options_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu_section(menu, tr("扫描模式"))
        self.mode_group = QActionGroup(self)
        for value, text, tip in MODES:
            action = menu.addAction(say(text))
            action.setToolTip(say(tip))
            action.setCheckable(True)
            action.setData(value)
            self.mode_group.addAction(action)
        self.mode_group.actions()[0].setChecked(True)
        self.mode_group.triggered.connect(lambda a: self.store.set_setting("mode", a.data()))
        menu.addSeparator()
        self.recursive = QAction(tr("包含子文件夹"), self, checkable=True, checked=True)
        self.recursive.toggled.connect(lambda v: self.store.set_setting("recursive", v))
        menu.addAction(self.recursive)
        menu_section(menu, tr("质量提示灵敏度（重新扫描后生效）"))
        self.sensitivity_group = QActionGroup(self)
        for value, text in SENSITIVITIES:
            action = menu.addAction(say(text))
            action.setCheckable(True)
            action.setData(value)
            self.sensitivity_group.addAction(action)
        self.sensitivity_group.actions()[1].setChecked(True)
        self.sensitivity_group.triggered.connect(lambda a: self.store.set_setting("sensitivity", a.data()))
        menu.addSeparator()
        self.subject_action = menu.addAction(tr("识别主体"), lambda: self.classify_subjects())
        self.subject_action.setToolTip(tr("跳过已识别的照片"))
        self.subject_action.setEnabled(False)
        self.auto_subject = menu.addAction(tr("扫描时识别主体"))
        self.auto_subject.setCheckable(True)
        models = Path(__file__).parent / "resources" / "models"
        self.models_present = all((models / name).is_file() for name in ("detect.onnx", "pose.onnx"))
        self.auto_subject.setChecked(self.models_present and self.store.get_setting("auto_subject", True))
        self.auto_subject.toggled.connect(lambda v: self.store.set_setting("auto_subject", v))
        self.hardware = menu.addAction(tr("GPU 加速"))
        self.hardware.setToolTip(tr("用 GPU 识别主体，结果与 CPU 一致；出错时自动改用 CPU"))
        self.hardware.setCheckable(True)
        self.hardware.setChecked(bool(self.store.get_setting("hardware_acceleration", True)))
        self.hardware.setVisible(self.models_present and accel.available())
        accel.set_enabled(self.hardware.isChecked())
        self.hardware.toggled.connect(self._set_hardware)
        if not self.models_present:
            self.auto_subject.setVisible(False)
            self.subject_action.setText(tr("未安装主体模型"))
        menu.addAction(tr("打开数据目录"), self.open_data_directory)
        return menu

    def _set_hardware(self, on: bool):
        self.store.set_setting("hardware_acceleration", on)
        accel.set_enabled(on)

    def _build_library_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = AdaptiveBar(self._arrange_header)
        self._header_lines = QVBoxLayout(header)
        self._header_lines.setContentsMargins(20, 14, 16, 6)
        self._header_lines.setSpacing(4)
        self._header_row = row = QHBoxLayout()
        row.setSpacing(8)
        self._header_lines.addLayout(row)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.heading = label(tr("所有照片"), "title")
        self.subheading = label("", "secondary")
        titles.addWidget(self.heading)
        titles.addWidget(self.subheading)
        row.addLayout(titles)
        row.addStretch()

        self.group_controls = QWidget()
        group_row = QHBoxLayout(self.group_controls)
        group_row.setContentsMargins(0, 0, 0, 0)
        group_row.setSpacing(6)
        group_row.addWidget(label(tr("严格"), "caption"))
        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(0, 24)
        self.threshold.setFixedWidth(120)
        self.threshold.setValue(int(self.store.get_setting("threshold", 12)))
        self.threshold.setToolTip(tr("相似度容差：越靠右，归为一组的照片越多"))
        group_row.addWidget(self.threshold)
        group_row.addWidget(label(tr("宽松"), "caption"))
        self.threshold_value = label(str(self.threshold.value()), "caption")
        self.threshold_value.setMinimumWidth(18)
        group_row.addWidget(self.threshold_value)
        self.threshold.valueChanged.connect(self._threshold_moved)
        self.threshold.sliderReleased.connect(self._threshold_settled)
        self.collapse_button = tool_button("chevron.up", tr("全部折叠或展开相似组"))
        self.collapse_button.clicked.connect(self._toggle_collapse)
        group_row.addWidget(self.collapse_button)
        row.addWidget(self.group_controls)

        self.sort_box = PopUpButton()
        for key, text in SORTS.items():
            self.sort_box.addItem(say(text), key)
        self.sort_box.setToolTip(tr("排序；相似组始终按最早一张的拍摄时间排列，组内默认按与比较基准的差异排列"))
        self.sort_box.currentIndexChanged.connect(self._filters_changed)
        row.addWidget(self.sort_box)
        self.filter_toggle = tool_button("filter", tr("显示或隐藏筛选条件"), checkable=True)
        row.addWidget(self.filter_toggle)
        self.studio_button = button(tr("工作台"), tip=tr("选片工作台：按组优选、人脸检查、跨时段比对和飞机时间轴"))
        self.studio_button.clicked.connect(self.open_studio)
        row.addWidget(self.studio_button)
        layout.addWidget(header)

        # Filters stay out of the way until asked for; the toggle is tinted while any is active.
        self.filter_bar = QWidget()
        review = QHBoxLayout(self.filter_bar)
        review.setSpacing(8)
        review.setContentsMargins(20, 0, 16, 8)
        self.rating_filter = PopUpButton()
        self.rating_filter.addItem(tr("全部星级"), 0)
        for stars in range(1, 6):
            self.rating_filter.addItem("★" * stars + ("" if stars == 5 else "＋"), stars)
        self.tag_filter = PopUpButton()
        self.tag_filter.addItem(tr("全部质量标签"), "")
        for key, name in FLAG_NAMES.items():
            self.tag_filter.addItem(say(name), key)
        self.tag_filter.addItem(tr("预览未见异常"), "clean")
        for category in CATEGORIES:
            self.tag_filter.addItem(icon(*CATEGORY_MARKS[category]), tr("全部{0}问题", say(category)), f"cat:{category}")
        self.replacement_filter = PopUpButton()
        self.replacement_filter.addItem(tr("不限替代片"), "")
        self.replacement_filter.addItem(tr("有提示 · 有替代片"), "yes")
        self.replacement_filter.addItem(tr("有提示 · 无替代片"), "no")
        self.replacement_filter.setToolTip(tr("仅查看有质量提示的照片，候选从完整相似组中查找"))
        self.composition_filter = PopUpButton()
        self.composition_filter.addItem(tr("全部构图"), "")
        for key, name in COMPOSITION_TYPES.items():
            self.composition_filter.addItem(say(name), key)
            self.composition_filter.setItemData(
                self.composition_filter.count() - 1, say(COMPOSITION_EXPLAIN[key]), Qt.ItemDataRole.ToolTipRole
            )
        self.composition_filter.setToolTip(tr("按构图类型筛选。只描述画面怎样安排，不评价好坏；需扫描后才有结果。"))
        self.progress_filter = PopUpButton()
        self.progress_filter.addItem(tr("不限进度"), "")
        self.progress_filter.addItem(tr("未完成的相似组"), "open")
        self.progress_filter.addItem(tr("待复核的相似组"), "review")
        self.progress_filter.addItem(tr("已完成的相似组"), "done")
        self.progress_filter.setToolTip(tr("按相似组的挑选进度筛选。还有未标记照片的组为未完成。"))
        self.filter_boxes = (self.progress_filter, self.rating_filter, self.tag_filter, self.replacement_filter,
                             self.composition_filter)
        for box in self.filter_boxes:
            # Long entries stay readable in the list without stretching the bar.
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
            box.view().setTextElideMode(Qt.TextElideMode.ElideNone)
            box.currentIndexChanged.connect(self._filters_changed)
            review.addWidget(box)
        self.clear_filters_button = link_button(tr("清除"), tr("清除筛选"))
        self.clear_filters_button.clicked.connect(self.clear_filters)
        self.clear_filters_button.hide()
        review.addWidget(self.clear_filters_button)
        review.addStretch()
        self.filter_bar.setVisible(bool(self.store.get_setting("filters_shown", False)))
        self.filter_toggle.setChecked(bool(self.store.get_setting("filters_shown", False)))
        self.filter_toggle.clicked.connect(self._toggle_filters)
        layout.addWidget(self.filter_bar)

        self.gallery = Gallery(self.lookup, self.cache)
        self.gallery.set_tile_width(int(self.store.get_setting("tile_width", 188)))
        self.gallery.selectionChanged.connect(self.selection_changed)
        self.gallery.activated.connect(lambda _: self.compare_selected())
        self.gallery.compareRequested.connect(self.compare_section)
        self.gallery.contextRequested.connect(self._context_menu)
        layout.addWidget(self.gallery, 1)
        self.library_page = page
        return page

    def _build_menu_bar(self) -> set[str]:
        """The macOS menu bar. Returns the shortcuts it owns: a second QShortcut for the same
        keys would make both ambiguous and neither would fire."""
        owned = set()
        bar = self.menuBar()

        def run(handler, sequence):
            # The menu bar stays live while the workbench or a crop window is in front. Keys
            # meant for that window must not rate or mark photos in the library behind it.
            modal, front = QApplication.activeModalWidget(), QApplication.activeWindow()
            if modal is None and front is not None and front is self.converter:
                if sequence == "Ctrl+W":
                    front.close()
                elif sequence in front.commands:
                    front.commands[sequence]()
                elif sequence in (None, "Ctrl+,", "Ctrl+M", "Ctrl+?"):
                    handler()
            elif modal is None:
                handler()
            elif sequence == "Ctrl+W":
                modal.close()

        def item(menu, text, handler, sequence=None, role=QAction.MenuRole.NoRole):
            action = menu.addAction(text)
            action.setMenuRole(role)  # otherwise Qt moves items between menus by their wording
            action.triggered.connect(lambda *_: run(handler, sequence))
            if sequence is not None:
                action.setShortcut(QKeySequence(sequence))
                owned.add(action.shortcut().toString())
            return action

        def available(menu, actions, allowed):
            menu.aboutToShow.connect(lambda: [action.setEnabled(bool(allowed())) for action in actions])
            # A disabled action also ignores its shortcut, and nothing updates it until the
            # menu opens again. The handlers check the state themselves.
            menu.aboutToHide.connect(lambda: [action.setEnabled(True) for action in actions])

        file = bar.addMenu(tr("文件"))
        item(file, tr("关于 FrameSift"), self.show_about, role=QAction.MenuRole.AboutRole)
        item(file, tr("检查更新…"), self.check_for_updates, role=QAction.MenuRole.ApplicationSpecificRole)
        item(file, tr("设置…"), self.show_settings, "Ctrl+,", QAction.MenuRole.PreferencesRole)
        opening = item(file, tr("打开照片文件夹…"), self.choose_folder, "Ctrl+O")
        scanning = item(file, tr("扫描"), self.start_scan, "Ctrl+R")
        file.addSeparator()
        export = file.addMenu(tr("导出"))
        item(export, tr("选择清单（CSV／JSON）…"), self.export_results)
        item(export, tr("评分副本（RAW＋XMP／JPEG）…"), self.export_ratings)
        item(export, tr("HEIC 副本…"), self.export_heic)
        exports = [export.menuAction()]
        item(file, tr("转换其他照片为 HEIC…"), lambda: self.open_converter())
        file.addSeparator()
        item(file, tr("在访达中显示数据目录"), self.open_data_directory)
        file.addSeparator()
        item(file, tr("关闭窗口"), self.close_front_window, "Ctrl+W")
        available(file, [opening], lambda: not self.busy)
        available(file, [scanning], lambda: self.root and not self.busy)
        available(file, exports, lambda: self.records and not self.busy)

        edit = bar.addMenu(tr("编辑"))
        undo = item(edit, tr("撤销标记或评分"), self.undo, "Ctrl+Z")
        available(edit, [undo], lambda: self._undo)
        item(edit, tr("搜索"), self.focus_search, "Ctrl+F")

        photo = bar.addMenu(tr("照片"))
        picking = item(photo, tr("开始或继续选片"), self.start_culling)
        available(photo, [picking], lambda: self._unfinished_groups() and not self.busy)
        chosen = [item(photo, tr("对比"), self.main_action, "Ctrl+Return")]
        photo.addSeparator()
        for text, mark in ((tr("保留  1"), "keep"), (tr("待检查  2"), "review"), (tr("忽略  3"), "ignore"), (tr("清除标记  0"), "")):
            chosen.append(item(photo, text, lambda m=mark: self.mark_selected(m)))
        photo.addSeparator()
        chosen.append(item(photo, tr("编辑标签…"), lambda: self.edit_tags(self._targets()), "Ctrl+T"))
        photo.addSeparator()
        for stars in range(6):
            text = "★" * stars or tr("清除评分")
            chosen.append(item(photo, text, lambda s=stars: self.rate_selected(s), f"Ctrl+{stars}"))
        available(photo, chosen, lambda: self.comparing or self.gallery.selected_ids())

        view = bar.addMenu(tr("显示"))

        def switch(show, hide, handler, sequence, shown):
            """One item that names what it will do next, as in Apple's own View menus."""
            action = item(view, show, handler, sequence)
            view.aboutToShow.connect(lambda: action.setText(hide if shown() else show))

        switch(tr("显示边栏"), tr("隐藏边栏"), self.sidebar_toggle.toggle, "Ctrl+Alt+S", self.sidebar_toggle.isChecked)
        switch(tr("显示检查器"), tr("隐藏检查器"), self.inspector_toggle.toggle, "Ctrl+Alt+I", self.inspector_toggle.isChecked)
        view.addSeparator()
        item(view, tr("放大缩略图"), lambda: self.size_slider.setValue(self.size_slider.value() + 30), "Ctrl++")
        item(view, tr("缩小缩略图"), lambda: self.size_slider.setValue(self.size_slider.value() - 30), "Ctrl+-")
        view.addSeparator()
        item(view, tr("上一张"), lambda: self.navigate(-1), "Alt+Left")
        item(view, tr("下一张"), lambda: self.navigate(1), "Alt+Right")
        view.addSeparator()
        switch(tr("显示筛选条件"), tr("隐藏筛选条件"), self.filter_toggle.click, "Ctrl+Alt+F", self.filter_toggle.isChecked)
        if glass_supported():
            frosted = item(view, tr("毛玻璃效果"), lambda: self.set_glass(not self.store.get_setting("glass", True)))
            frosted.setCheckable(True)
            view.aboutToShow.connect(lambda: frosted.setChecked(bool(self.store.get_setting("glass", True))))
        language = view.addMenu(tr("语言"))
        languages = QActionGroup(language)
        for key, name in ((SYSTEM, tr("跟随系统")), *LANGUAGES.items()):
            action = item(language, name, lambda k=key: self.choose_language(k))
            action.setCheckable(True)
            action.setData(key)
            languages.addAction(action)
        language.aboutToShow.connect(lambda: [
            action.setChecked(action.data() == self.store.get_setting("language", SYSTEM))
            for action in languages.actions()
        ])
        view.addSeparator()
        switch(tr("进入全屏幕"), tr("退出全屏幕"), self.toggle_full_screen, "Meta+Ctrl+F", self.isFullScreen)

        window = bar.addMenu(tr("窗口"))
        item(window, tr("最小化"), self.showMinimized, "Ctrl+M")
        item(window, tr("缩放"), lambda: self.showNormal() if self.isMaximized() else self.showMaximized())

        item(bar.addMenu(tr("帮助")), tr("使用说明与快捷键"), self.show_help, "Ctrl+?")
        return owned

    def toggle_full_screen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def open_data_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.directory)))

    def _shortcuts(self):
        owned = self._build_menu_bar() if MACOS else set()

        def add(sequence, handler):
            if QKeySequence(sequence).toString() in owned:
                return None
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(handler)
            return shortcut

        add("Ctrl+O", self.choose_folder)
        add("Ctrl+R", self.start_scan)
        add("Ctrl+F", self.focus_search)
        add("Ctrl+Return", self.main_action)
        add("Alt+Right", lambda: self.navigate(1))
        add("Alt+Left", lambda: self.navigate(-1))
        add("Ctrl+Z", self.undo)
        add("F1", self.show_help)
        add("Ctrl+,", self.show_settings)
        add("Ctrl+T", lambda: self.edit_tags(self._targets()))
        add("Ctrl+Alt+F", self.filter_toggle.click)
        add("Ctrl+Alt+S", self.sidebar_toggle.toggle)
        add("Ctrl+Alt+I", self.inspector_toggle.toggle)
        add("Ctrl+=", lambda: self.size_slider.setValue(self.size_slider.value() + 30))
        add("Ctrl++", lambda: self.size_slider.setValue(self.size_slider.value() + 30))
        add("Ctrl+-", lambda: self.size_slider.setValue(self.size_slider.value() - 30))
        for stars in range(6):
            add(f"Ctrl+{stars}", lambda s=stars: self.rate_selected(s))

    def keyPressEvent(self, event):
        """Marks: 1 keep, 2 review, 3 ignore, 0 clear — unless typing in a text field."""
        focus = QApplication.focusWidget()
        typing = isinstance(focus, (QLineEdit, QPlainTextEdit)) or (
            isinstance(focus, QComboBox) and focus.view().isVisible()
        )
        marks = {Qt.Key.Key_1: "keep", Qt.Key.Key_2: "review", Qt.Key.Key_3: "ignore", Qt.Key.Key_0: ""}
        if not typing and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier and event.key() in marks:
            self.mark_selected(marks[event.key()])
            return
        if event.key() == Qt.Key.Key_Escape and self.comparing:
            self.show_library()
            return
        super().keyPressEvent(event)

    # ----- persistence ----------------------------------------------------------------------
    def _restore(self):
        mode = self.store.get_setting("mode", "balanced")
        for action in self.mode_group.actions():
            action.setChecked(action.data() == mode)
        self.recursive.setChecked(self.store.get_setting("recursive", True))
        sensitivity = self.store.get_setting("sensitivity", 1.0)
        for action in self.sensitivity_group.actions():
            action.setChecked(action.data() == sensitivity)
        root = self.store.get_setting("last_root")
        if root and Path(root).is_dir():
            self.set_root(Path(root))
            self._load_saved()
        else:
            self.refresh()

    def _load_saved(self):
        """Show what the last scan of this folder found."""
        records = [r for r in self.store.records(self.root) if Path(r["primary"]).is_file()]
        self.library.set_groups(self.store.get_setting(f"groups:{self.root}", []))
        self.library.set_records(records)
        gc.freeze()  # see records_ready
        self.refresh()
        if records:
            self.notify(tr("已恢复上次结果与标记；点击“扫描”可检查新增和变化的照片。"))
        self.start_background()

    def set_mode(self, mode: str):
        for action in self.mode_group.actions():
            if action.data() == mode:
                action.setChecked(True)
                self.store.set_setting("mode", mode)

    @property
    def mode_value(self) -> str:
        action = self.mode_group.checkedAction()
        return action.data() if action else "balanced"

    @property
    def sensitivity_value(self) -> float:
        action = self.sensitivity_group.checkedAction()
        return action.data() if action else 1.0

    def set_root(self, root: Path):
        self.store.register_root(root)
        self.root = root.resolve()
        self.window_title.setText(self.root.name or str(self.root))
        self.folder_label.setText(str(self.root))
        self.setWindowTitle(self.root.name if MACOS else f"{self.root.name} — FrameSift {__version__}")
        if MACOS:
            self.setWindowFilePath(str(self.root))  # folder icon and path menu in the title bar
        self.store.set_setting("last_root", str(self.root))
        picking = self.store.get_setting(f"picking:{self.root}", {})
        self._provisional = set(picking.get("provisional", []))
        self._last_picked = picking.get("last", "")
        self.scan_button.setEnabled(not self.busy)

    def persist_groups(self):
        if self.root:
            self.store.set_setting(f"groups:{self.root}", self.library.groups)

    def _persist_picking(self):
        """Marks are saved one by one; this is what else is needed to continue another day."""
        if self.root:
            self.store.set_setting(
                f"picking:{self.root}", {"provisional": sorted(self._provisional), "last": self._last_picked}
            )

    # ----- folders & scanning -----------------------------------------------------------------
    def choose_folder(self):
        if self.busy:
            return
        folder = QFileDialog.getExistingDirectory(self, tr("选择照片文件夹"), str(self.root or Path.home()))
        if folder:
            self.open_folder(Path(folder))

    def open_folder(self, folder: Path):
        try:
            self.set_root(folder)
        except Exception as exc:
            alert(self, tr("无法打开文件夹"), say(str(exc)))
            return
        self.stop_background()
        self.library.set_records([])
        self.library.set_groups([])
        self.show_library()
        self.refresh()
        if not self.start_scan():
            self._load_saved()

    def open_external_folder(self, folder: Path):
        """A folder dropped on the Dock icon or opened from Finder."""
        if self.busy or self.closing:
            self.notify(tr("正在处理照片，请先停止或等待完成，再打开其他文件夹。"))
            return
        self.raise_()
        self.activateWindow()
        self.open_folder(folder)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).is_dir() and not self.busy:
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = Path(event.mimeData().urls()[0].toLocalFile())
        if path.is_dir():
            self.open_folder(path)

    def _submit(self, function, result, progress=False):
        job = Job(function)
        self.jobs.add(job)
        job.signals.result.connect(result, Qt.ConnectionType.QueuedConnection)
        job.signals.failed.connect(self.job_error, Qt.ConnectionType.QueuedConnection)
        if progress:
            job.signals.progress.connect(self.on_progress, Qt.ConnectionType.QueuedConnection)
            job.signals.items.connect(self.records_ready, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(lambda j=job: self.job_finished(j), Qt.ConnectionType.QueuedConnection)
        self.pool.start(job)

    def job_finished(self, job):
        self.jobs.discard(job)
        if self.closing and not self.jobs:
            self.close()

    def job_error(self, message):
        self.errors.append(message)
        self._update_errors()
        self.set_busy(False)
        self.notify(tr("任务未完成，请查看读取提示。"))
        if not self.closing:
            alert(self, tr("任务未完成"), say(message.splitlines()[-1]))

    def set_busy(self, busy: bool, text: str = ""):
        self.busy = busy
        self.folder_button.setEnabled(not busy)
        self.welcome.action.setEnabled(not busy)
        self.options_button.setEnabled(not busy)
        self.studio_button.setEnabled(not busy)
        self.threshold.setEnabled(not busy)
        self.scan_button.setVisible(not busy)
        self.scan_button.setEnabled(not busy and self.root is not None)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)
        self.scan_status.setVisible(busy)
        self.scan_status.setText(text)
        self.progress.setVisible(busy)
        self.subject_action.setEnabled(self.models_present and not busy and bool(self.records))
        if not self.comparing:
            self._sync_main_action(len(self.gallery.selected_ids()))
            self.inspector.show_overview(self._overview, busy)

    def stop(self):
        self.cancel.set()
        self.cancel_button.setEnabled(False)
        self.notify(tr("正在停止；当前照片处理完后停止，已完成的结果会保留。"))

    def _confirm_rescan(
        self, total: int, known: list[dict], mode: str, sensitivity: float
    ) -> tuple[bool, bool]:
        """Ask first if most known photos have to be analysed again, as after an update.
        ``known`` may be a sample of the ``total`` photos.
        Returns whether to scan, and whether every photo is analysed (to time the scan)."""
        fresh, partial = rescan_share(self.store, self.root, known, mode, sensitivity)
        count = round((fresh + partial) * total)
        everything = not known or fresh > 0.95
        if count < RESCAN_NOTICE or fresh + partial < 0.5:
            return True, everything
        before = self.store.get_setting(f"scan_options:{self.root}")
        changed = before is not None and before != [mode, sensitivity]
        text = tr("扫描模式或质量提示灵敏度已更改。") if changed else tr("分析方法已更新，或照片文件有变化。")
        text += tr("标记、星级、备注、标签和主体修正都会保留，原图不变。可以随时停止，已完成的结果会保留。")
        pace = self.store.get_setting(f"scan_pace:{mode}")
        if pace:
            minutes = max(1, round(count * pace / 60))
            text += "\n" + tr("按上次的速度，约需 {0} 分钟。", minutes)
        return confirm(self, tr("需要重新分析约 {0} 张照片", count), text, tr("开始分析"), tr("稍后")), everything

    def start_scan(self, *, ask: bool = True) -> bool:
        if self.busy or not self.root:
            return False
        recognize = self.auto_subject.isChecked()
        root, mode, recursive = self.root, self.mode_value, self.recursive.isChecked()
        sensitivity = self.sensitivity_value
        agreed, everything = True, False
        if ask:
            total, known = (len(self.records), self.records) if self.records else self.store.sample(root, 60)
            agreed, everything = self._confirm_rescan(total, known, mode, sensitivity)
        if not agreed:
            self.notify(tr("未重新扫描，仍显示上次的结果。"))
            return False
        self.stop_background()
        self.store.set_setting(f"scan_options:{root}", [mode, sensitivity])
        self._scan_timing = (mode, time.monotonic()) if everything else None
        self.store.set_setting("mode", mode)
        self.store.set_setting("recursive", recursive)
        self.store.set_setting("sensitivity", sensitivity)
        if self.comparing:
            self.show_library()
        self.compare.clear()
        self.library.set_records([])
        self.library.set_groups([])
        self.errors = []
        self._update_errors()
        self.refresh()
        self.cancel.clear()
        self.set_busy(True, tr("正在查找照片…"))
        self._submit(
            lambda signals: scan(
                root, self.store.directory, mode, recursive, self.cancel, signals.progress.emit, signals.items.emit,
                sensitivity, recognize, defer=True,
            ),
            self.scan_done,
            True,
        )
        return True

    def on_progress(self, current: int, total: int, text: str):
        self.progress.setRange(0, total if total else 0)
        self.progress.setValue(current)
        self.scan_status.setText(f"{current} / {total}" if total else tr("正在查找照片…"))
        if text:
            self.notify(f"{current} / {total if total else '…'}　{say(text)}")

    def records_ready(self, records):
        for record in records:
            self.library.add_record(record)
        gc.freeze()  # records hold no reference cycles; searching thousands of them stops the window
        if not self._stream_timer.isActive():
            self._stream_timer.start()

    def _show_arrived(self):
        """Show the photos a scan has finished. In a large library, or with a filter that needs
        every photo, an update takes longer: then they are fewer, so the window stays responsive."""
        started = time.perf_counter()
        self.refresh_gallery()
        self._stream_timer.setInterval(max(STREAM_INTERVAL, int((time.perf_counter() - started) * 10_000)))

    def scan_done(self, result):
        records, errors, cancelled = result
        if self._scan_timing and not cancelled and len(records) >= 20:
            mode, started = self._scan_timing
            self.store.set_setting(f"scan_pace:{mode}", (time.monotonic() - started) / len(records))
        self.errors.extend(errors)
        self._update_errors()
        shown = self.library.records
        if len(shown) != len(records) or any(a is not b for a, b in zip(shown, records)):
            self.library.set_records(records)
        self.set_busy(False)
        self.refresh()
        if not cancelled and not self.closing:
            if self.root and self.store.get_setting(f"groups_manual:{self.root}", False):
                saved = self.store.get_setting(f"groups:{self.root}", [])
                self.library.set_groups([[i for i in group if i in self.by_id] for group in saved])
                self.refresh()
                self.notify(tr("扫描完成，已保留手动分组。新增照片可手动合并或调整容差重新分组。"))
            else:
                self.regroup()
            self.start_background()  # grouping does not depend on it
        else:
            self.notify(tr("扫描已停止，保留 {0} 张已完成结果。", len(records)))

    # ----- background analysis ------------------------------------------------------------------
    def start_background(self):
        """Add subjects, faces, composition and AF sharpness while photos are being reviewed."""
        self.stop_background()
        if self.closing or not self.root or not any(record.get("deferred") for record in self.records):
            return
        root, directory = self.root, self.store.directory
        mode, recognize = self.mode_value, self.auto_subject.isChecked()
        cancel = self.background_cancel = threading.Event()

        def work(signals):
            return complete(
                root, directory, mode, cancel, lambda current, total: signals.progress.emit(current, total, ""),
                signals.items.emit, recognize,
            )

        job = Job(work)
        self.background = job
        self.jobs.add(job)
        queued = Qt.ConnectionType.QueuedConnection
        job.signals.items.connect(self._late_ready, queued)
        job.signals.progress.connect(lambda current, total, _, j=job: self._background_progress(j, current, total), queued)
        job.signals.result.connect(lambda result, j=job: self._background_done(j, *result), queued)
        job.signals.failed.connect(lambda message, j=job: self._background_done(j, [message], self.background_left), queued)
        job.signals.finished.connect(lambda j=job: self.job_finished(j), queued)
        self.background_pool.start(job)

    def stop_background(self):
        """Photos in progress are still stored; everything else stays marked for later."""
        self.background_cancel.set()
        self.background = None
        self.background_button.hide()

    def _toggle_background(self):
        if self.background is not None:
            self.background_cancel.set()
            self.background_button.setEnabled(False)
        else:
            self.start_background()

    def _background_progress(self, job, current: int, total: int):
        if job is self.background and total:
            self.background_left = total - current
            self.background_button.setText(tr("后台分析 {0} / {1}", current, total))
            self.background_button.setToolTip(tr("点按可暂停；可以照常筛查"))
            self.background_button.setEnabled(not self.background_cancel.is_set())
            self.background_button.show()

    def _background_done(self, job, errors: list[str], left: int):
        self._merge_late()
        if errors:
            self.errors.extend(errors)
            self._update_errors()
        if job is not self.background:
            return  # replaced by a new scan or another folder
        self.background = None
        self.background_left = left
        self.background_button.setEnabled(True)
        self.background_button.setVisible(left > 0)
        self.background_button.setText(tr("继续分析（剩 {0} 张）", left))
        self.background_button.setToolTip(tr("主体、人脸和构图还没有分析完"))

    def _late_ready(self, values):
        for identity, fields in values:
            self._late[identity] = {**self._late.get(identity, {}), **fields}
        if not self._late_timer.isActive():
            self._late_timer.start()

    def _merge_late(self):
        """Take over results in batches, and show them unless that would disturb a note being
        typed: rebuilding the inspector resets the text cursor."""
        if self.closing:
            return
        updates, self._late = self._late, {}
        self.library.update_records(updates)
        self._late_shown.update(updates)
        if not self._late_shown:
            return
        if self.note.hasFocus():
            self._late_timer.start()
            return
        started = time.monotonic()
        changed, self._late_shown = self._late_shown, set()
        self.refresh()
        if self.comparing:
            shown = [panel for panel in self.panels if panel.record["id"] in changed]
            for panel in shown:
                self.compare.apply_overlay(panel)
            self.compare.refresh_badges()
            if self.compare.active_panel in shown:
                self._compare_active_changed()
        # Large libraries take longer to lay out: keep this below about 5% of the time.
        self._late_timer.setInterval(max(1500, int(20_000 * (time.monotonic() - started))))

    def classify_subjects(self, force=False):
        if self.busy or not self.records:
            return
        self.stop_background()
        records = [dict(record) for record in self.records if not record.get("error")]
        directory = self.store.directory
        # Decode as the library was scanned, so subjects, patches and layouts match a fresh scan.
        mode = self.mode_value
        self.cancel.clear()
        self.set_busy(True, tr("正在识别主体…"))
        self.progress.setRange(0, len(records))
        self.progress.setValue(0)
        self.notify(tr("正在识别主体与人物动作…"))

        def work(signals):
            store = Store(directory)
            updates, layouts, looks, errors, skipped, focus, patches = {}, {}, {}, [], 0, {}, {}
            recognizer = None
            model_error = ""
            try:
                for number, record in enumerate(records, 1):
                    if self.cancel.is_set():
                        break
                    if not force and (record.get("subject") or {}).get("version") == VERSION:
                        skipped += 1
                    else:
                        try:
                            if recognizer is None and not model_error:
                                try:
                                    recognizer = SubjectRecognizer()
                                except Exception as exc:
                                    model_error = f"主体模型不可用：{exc}"  # stored with the photo, so untranslated
                            if model_error:
                                raise RuntimeError(model_error)
                            asset = from_record(record)
                            # Read the point before classifying so a re-recognised library
                            # makes the same AF-aware choice as a fresh scan.
                            af = afpoint.safe_analyse(asset)
                            if af != record.get("af"):
                                store.save_fields(record["id"], {"af": af})
                                focus[record["id"]] = af
                            decoded = decode_asset(asset, mode=mode, limit=1280)
                            if self.cancel.is_set():
                                break
                            full = Original(asset, mode)
                            point = (af or {}).get("point")
                            if point is None:
                                subject = recognizer.classify(decoded.image, full)
                            else:
                                subject = recognizer.classify(decoded.image, full, af_point=point)
                            # After classification: reuse a full frame small-face review
                            # decoded, otherwise read only the patch's neighbourhood.
                            if point is not None and not afsharp.current(record):
                                patches[record["id"]] = afsharp.from_original(full, point)
                            # The composition is read from the subject, so it follows it.
                            layouts[record["id"]] = compose(decoded.image, subject)
                            looks[record["id"]] = appearance.from_thumbnail(record.get("thumbnail"), subject)
                            store.save_fields(record["id"], {
                                "composition": layouts[record["id"]], "appearance": looks[record["id"]],
                            })
                        except Exception as exc:
                            subject = {
                                "primary": "待确认", "action": "", "labels": [], "detections": [],
                                "note": str(exc), "confidence": 0.0, "version": "error",
                            }
                            errors.append(tr("{0} · 主体识别：{1}", Path(record['primary']).name, exc))
                        store.save_subject(record["id"], subject)
                        updates[record["id"]] = subject
                    signals.progress.emit(number, len(records), Path(record["primary"]).name)
                return {
                    "subjects": updates, "compositions": layouts, "errors": errors, "skipped": skipped,
                    "af": focus, "patches": patches, "appearances": looks, "cancelled": self.cancel.is_set(),
                }
            finally:
                store.close()

        self._submit(work, self.subjects_done, True)

    def subjects_done(self, result):
        for identity, af in result.get("af", {}).items():
            if identity in self.by_id:
                self.by_id[identity]["af"] = af
        for identity, patch in result.get("patches", {}).items():
            if identity in self.by_id:
                self.by_id[identity]["af_patch"] = patch
                self.store.save_fields(identity, {"af_patch": patch})
        for identity, subject in result["subjects"].items():
            if identity in self.by_id:
                self.by_id[identity]["subject"] = subject
        for identity, layout in result.get("compositions", {}).items():
            if identity in self.by_id:
                self.by_id[identity]["composition"] = layout
                if self.by_id[identity].get("deferred"):  # nothing left for the background
                    self.by_id[identity]["deferred"] = False
                    self.store.save_fields(identity, {"deferred": False})
        for identity, look in result.get("appearances", {}).items():
            if identity in self.by_id:
                self.by_id[identity]["appearance"] = look
        self.errors.extend(result["errors"])
        self._update_errors()
        self.set_busy(False)
        self.refresh()
        pending = sum(effective_subject(record)["primary"] == "待确认" for record in self.records)
        state = tr("主体识别已停止，已完成结果已保存") if result["cancelled"] else tr("主体识别完成")
        self.notify(tr("{0} · 更新 {1} 张 · 跳过 {2} 张 · 待确认 {3} 张", state, len(result['subjects']), result['skipped'], pending))
        if not result["cancelled"]:
            self.start_background()

    # ----- grouping ---------------------------------------------------------------------------
    def regroup(self):
        if self.busy or not self.records:
            return
        self.cancel.clear()
        self.set_busy(True, tr("正在分组…"))
        threshold = self.threshold.value()
        self.store.set_setting("threshold", threshold)
        items = [r for r in self.records if not r.get("error")]

        def cancelled():
            time.sleep(0)  # hand over the interpreter lock, so the window need not wait for it
            return self.cancel.is_set()

        reported = 0.0

        def progress(signals, current, total):
            nonlocal reported
            now = time.monotonic()
            if now - reported > 0.05 or current == total:
                reported = now
                signals.progress.emit(current, total, "")

        def work(signals):
            return group_similar(
                items, threshold=threshold, cancelled=cancelled,
                progress=lambda current, total: progress(signals, current, total),
                feature=self.library.feature, vector=self.library.vector,
            )

        self._submit(work, self.group_done, True)

    def group_done(self, groups):
        cancelled = self.cancel.is_set()
        if not cancelled:
            self.library.set_groups(groups)
            self.persist_groups()
            if self.root:
                self.store.set_setting(f"groups_manual:{self.root}", False)
        self.set_busy(False)
        self.refresh()
        paired = sum(r["kind"] == "RAW＋JPEG" for r in self.records)
        grouped = sum(len(g) for g in self.groups)
        self.notify(
            tr("{0} · {1} 张 · {2} 对 RAW＋JPEG · {3} 个相似组（{4} 张）· {5} 条读取提示", tr('分组已取消') if cancelled else tr('完成'), len(self.records), paired, len(self.groups), grouped, len(self.errors))
        )

    def _threshold_moved(self, value):
        self.threshold_value.setText(str(value))
        if not self.threshold.isSliderDown():
            self._regroup_timer.start()

    def _threshold_settled(self):
        self._regroup_timer.stop()
        if self.busy or not self.records or self.threshold.value() == self.store.get_setting("threshold", 12):
            return
        if self.root and self.store.get_setting(f"groups_manual:{self.root}", False):
            if not confirm(
                self, tr("重新分组会替换手动结果"), tr("手动合并或移出的照片将按新的容差重新分组。"), tr("重新分组"), tr("取消")
            ):
                self.threshold.blockSignals(True)
                self.threshold.setValue(int(self.store.get_setting("threshold", 12)))
                self.threshold_value.setText(str(self.threshold.value()))
                self.threshold.blockSignals(False)
                return
        self.regroup()

    def merge_selected(self):
        identities = [r["id"] for r in self.selected_records()]
        if not self.library.merge(identities):
            self.notify(tr("至少选择两张照片以建立手动相似组。"))
            return
        self._groups_edited(tr("已将 {0} 张照片合并为一个相似组。", len(identities)))

    def split_selected(self):
        identities = [r["id"] for r in self.selected_records()]
        if self.library.split(identities):
            self._groups_edited(tr("已将 {0} 张照片移出相似组。", len(identities)))

    def _groups_edited(self, message):
        self.persist_groups()
        if self.root:
            self.store.set_setting(f"groups_manual:{self.root}", True)
        self.refresh()
        self.notify(message)

    def _toggle_collapse(self):
        collapse = not all(self.gallery.is_collapsed(s) for s in self.gallery.sections if s.level == 1)
        self.gallery.set_all_collapsed(collapse)
        self.collapse_button.setIcon(icon("chevron.down" if collapse else "chevron.up"))

    # ----- views -----------------------------------------------------------------------------
    def change_view(self, view: str):
        self.view = view
        if self.comparing:
            self.show_library()
        self.refresh_gallery()

    def _search_changed(self, text):
        self.filters.query = text
        self.refresh_gallery()

    def _filters_changed(self, *_):
        self.filters.tag = self.tag_filter.currentData()
        if self.filters.tag == "clean":
            self.replacement_filter.blockSignals(True)
            self.replacement_filter.setCurrentIndex(0)
            self.replacement_filter.blockSignals(False)
        self.replacement_filter.setEnabled(self.filters.tag != "clean")
        self.filters.replacement = self.replacement_filter.currentData()
        self.filters.composition = self.composition_filter.currentData()
        self.filters.progress = self.progress_filter.currentData()
        self.filters.sort = self.sort_box.currentData()
        self.filters.min_rating = self.rating_filter.currentData()
        self._sync_filter_toggle()
        self.refresh_gallery()

    def _filtering(self) -> bool:
        f = self.filters
        return bool(f.min_rating or f.tag or f.replacement or f.composition or f.progress)

    def _toggle_filters(self, shown: bool):
        self.filter_bar.setVisible(shown)
        self.store.set_setting("filters_shown", shown)
        self._sync_filter_toggle()

    def _sync_filter_toggle(self):
        active = self._filtering()
        self.filter_toggle.setIcon(icon("filter", "accent" if active else None))
        self.clear_filters_button.setVisible(active)
        if active and not self.filter_toggle.isChecked():
            # A filter that hides photos must never be invisible itself.
            self.filter_toggle.setChecked(True)
            self.filter_bar.show()

    def clear_filters(self):
        for box in self.filter_boxes:
            box.blockSignals(True)
            box.setCurrentIndex(0)
            box.blockSignals(False)
        self._filters_changed()

    def _tile_size_changed(self, value):
        self.gallery.set_tile_width(value)
        self.store.set_setting("tile_width", value)

    def refresh(self):
        self._sync_counts()
        if self.sidebar.current() != self.view:
            self.view = self.sidebar.current()
        self.refresh_gallery()
        self.subject_action.setEnabled(self.models_present and not self.busy and bool(self.records))

    def refresh_gallery(self):
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        if self.busy:
            self._sync_counts(appended=True)
        sections = self.library.sections(self.view, self.filters)
        grouped_view = self.view == "similar" or self.view == "subjects" or self.view.startswith("subject:")
        self.gallery.set_sections(sections, show_headers=grouped_view)
        visible = sum(len(s.ids) for s in sections if s.level == 1)
        title = say(view_title(self.view))
        self.heading.setText(title)
        if self.view == "similar":
            subtitle = tr("{0} 组 · {1} 张", len(sections), visible)
            if self._overview.get("started"):
                subtitle += tr(" · 未完成 {0} 组", self._overview["open"])
        else:
            subtitle = tr("{0} 张照片", visible)
        filtered = bool(self.filters.query) or self._filtering()
        if filtered:
            subtitle += tr(" · 已筛选")
        self.subheading.setText(subtitle)
        self.group_controls.setVisible(grouped_view)
        if self.view == "similar" and not sections:
            self.gallery.empty_text = tr("没有相似组") if self.records else tr("扫描完成后，相似和连拍的照片会在这里成组显示")
        elif filtered:
            self.gallery.empty_text = tr("没有符合筛选条件的照片")
        else:
            self.gallery.empty_text = tr("正在扫描…") if self.busy else tr("这里没有照片")
        if not self.comparing:
            self.pages.setCurrentWidget(self.library_page if (self.root or self.records) else self.welcome)
        self._sync_inspector()
        self.selection_changed()

    def _page_changed(self):
        self.size_control.setVisible(self.pages.currentWidget() is self.library_page)
        # The compare page has its own main button.
        self.compare_button.setVisible(not self.comparing)

    def _sync_inspector(self):
        """The inspector only appears once there is a library to inspect (and the user wants it)."""
        page = self.pages.currentWidget()
        self.inspector.setVisible(self.inspector_toggle.isChecked() and page is not self.welcome)
        self._page_changed()

    def show_library(self):
        returning = self.comparing
        ids = self.compare.ids()
        self.compare.clear()
        self.inspector.set_compare_mode(False)
        self.pages.setCurrentWidget(self.library_page if (self.root or self.records) else self.welcome)
        if returning:
            if self._sidebar_before_compare:
                self.sidebar_toggle.setChecked(True)
            self.refresh_gallery()
            self.notify("")  # the hint about zooming belongs to the compare view
            if ids:
                self.gallery.select(ids)
            self.gallery.setFocus()
        elif MACOS and not self.search.text():
            self.gallery.setFocus()
        self.selection_changed()

    # ----- selection --------------------------------------------------------------------------
    def selected_records(self) -> list[dict]:
        if self.comparing:
            return self.compare.records()
        return [self.by_id[i] for i in self.gallery.selected_ids() if i in self.by_id]

    def _targets(self) -> list[dict]:
        """Records an action applies to: the active compare photo, or the gallery selection."""
        if self.comparing:
            panel = self.compare.active_panel
            return [panel.record] if panel else []
        return self.selected_records()

    def selection_changed(self):
        if self.comparing:
            return
        values = self.selected_records()
        current = self.by_id.get(self.gallery.current_id() or "")
        active = current if current in values else (values[0] if values else None)
        self.inspector.show_records(values, active)
        count = len(values)
        self.tag_button.setEnabled(count > 0)
        alternative = count == 1 and bool(flagged(values[0]))
        self.alternative_button.setEnabled(alternative)
        self.alternative_button.setVisible(alternative)
        self._sync_main_action(count)

    def _sync_main_action(self, count: int):
        """The toolbar button works on the selected photos; without any it leads into picking."""
        if count:
            text, tip = self._compare_text(count), tr("空格或回车也可以打开")
            if count > MAX_PANELS:
                tip = tr("每轮并排最多 4 张，依次比较全部所选照片")
        elif self._unfinished_groups() and not self.busy:
            text = self._picking_text()
            tip = keys(tr("从上次停下的相似组开始，逐组挑选（Ctrl+回车）"))
        else:
            text, tip = tr("对比"), tr("先选择照片")
        self.compare_button.setText(text)
        self.compare_button.setToolTip(tip)
        self.compare_button.setEnabled(bool(count) or (self._unfinished_groups() > 0 and not self.busy))

    @staticmethod
    def _compare_text(count: int) -> str:
        if count == 1:
            return tr("查看")
        return tr("对比 {0} 张", count) if count <= MAX_PANELS else tr("分批对比 {0} 张", count)

    def _unfinished_groups(self) -> int:
        return self._overview.get("open", 0)

    def _picking_text(self) -> str:
        return tr("继续选片") if self._overview.get("started") else tr("开始选片")

    def main_action(self):
        if self.comparing or self.selected_records() or not self._unfinished_groups():
            self.compare_selected()
        else:
            self.start_culling()

    def inspector_roi(self, text: str):
        self.inspector.set_roi_text(text)

    def _compare_active_changed(self, *_):
        panel = self.compare.active_panel
        if panel is not None:
            self.inspector.show_records([panel.record], panel.record)
            self._sync_decisions()

    def _compare_members_changed(self):
        """Photos were added or removed below, or a search opened other photos."""
        ids = self.compare.ids()
        if self.compare.context_ids != self._context:
            self._run, self._compare_section, self._context = Pass([]), None, self.compare.context_ids
        self._run.include(ids)
        self._compare_active_changed()

    # ----- comparing ------------------------------------------------------------------------
    def open_studio(self):
        from .studio import Studio
        if not self.busy and self.records:
            dialog = Studio(self)
            dialog.exec()
            dialog.deleteLater()

    def edit_tags(self, rows):
        if not rows:
            return
        value, ok = QInputDialog.getText(self, tr("自定义标签"), tr("编辑 {0} 张照片，空格分隔。多选时追加标签。", len(rows)),
                                         text=rows[0].get("tags", "") if len(rows) == 1 else "")
        if not ok:
            return
        for r in rows:
            text = (r.get("tags", "")+" " if len(rows) > 1 else "") + value
            r["tags"] = " ".join(dict.fromkeys(text.split()))
            self.store.set_setting("tags:"+r["id"], r["tags"])
        self._after_annotation()

    def compare_alternatives(self):
        values = self.selected_records()
        if len(values) != 1 or not flagged(values[0]):
            return
        source = values[0]
        try:
            candidates = self.library.alternatives(source["id"], MAX_PANELS - 1)
        except (KeyError, TypeError, ValueError, OverflowError):
            self.notify(tr("缺少相似度数据，请重新扫描。"))
            return
        if not candidates:
            self.notify(tr("同组没有可用的替代片。请检查分组或手动选择照片。"))
            return
        records = [source, *candidates]
        self._compare_section = None
        self.open_compare(records, [r["id"] for r in records], tr("原片与同组候选 · 按相似度排列"), source["id"])

    def compare_selected(self):
        values = self.selected_records() if not self.comparing else self.compare.records()
        if not values:
            current = self.by_id.get(self.gallery.current_id() or "")
            values = [current] if current else []
        if not values:
            self.notify(keys(tr("先选择照片；按住 Ctrl 可多选，双击可直接打开。")))
            return
        ids = [r["id"] for r in values]
        section = self.gallery.section_of(ids[0])
        same_section = section is not None and all(self.gallery.section_of(i) is section for i in ids)
        in_group = same_section and section.is_group
        if same_section and (section.is_group or self.gallery.show_headers):
            context, title = section.ids, section.title
            self._compare_section = section.key
        else:
            # Many photos are compared in rounds, so the strip below shows just these.
            context = ids if len(ids) > MAX_PANELS else self.gallery.order()
            title = view_title(self.view)
            self._compare_section = section.key if section is not None and section.is_group else None
        # Within one group the rest of the group follows, so that no photo is forgotten.
        rest = [i for i in section.ids if i not in ids] if in_group else []
        run = Pass(ids + rest, group=in_group, origin=ids, hidden=self._hidden(section) if in_group else 0)
        self.open_compare(values[:MAX_PANELS], context, title, self.gallery.current_id(), run)
        if not in_group:
            self.compare.review_ids = []

    def _hidden(self, section: Section) -> int:
        return max(0, len(section.members) - len(section.ids))

    def compare_section(self, section: Section):
        """Pick from a whole group, continuing where it was left. A single photo selected in it
        comes first; a larger selection is what the toolbar button compares."""
        selected = [i for i in self.gallery.selected_ids() if i in section.ids]
        start = selected[0] if len(selected) == 1 else None
        ids, candidate = first_round(section.ids, self.lookup, self._provisional, start)
        self._compare_section = section.key
        self.gallery.select(ids, notify=False)
        run = Pass(list(section.ids), group=True, hidden=self._hidden(section), candidate=candidate)
        self.open_compare([self.by_id[i] for i in ids], section.ids, section.title, candidate, run)

    def start_culling(self):
        """Open the group worked on last, or the next one with unmarked photos."""
        if self.busy or not self._unfinished_groups():
            return
        if not any(s.is_group for s in self.gallery.sections):
            self.sidebar.select("similar")
        self.gallery.select([], notify=False)
        groups = [s for s in self.gallery.sections if s.is_group]
        last = next((n for n, s in enumerate(groups) if self._last_picked in s.ids), 0)
        section = next((s for s in groups[last:] + groups[:last] if waiting(s.ids, self.lookup)), None)
        if section is None:
            self.notify(tr("当前视图或筛选中没有未完成的相似组。请清除筛选，或在边栏打开“相似组”。"))
            self.selection_changed()
            return
        self.compare_section(section)

    def _next_unfinished(self) -> Section | None:
        """The next group with unmarked photos after the current one, starting over at the end."""
        groups = [s for s in self.gallery.sections if s.is_group]
        here = next((n for n, s in enumerate(groups) if s.key == self._compare_section), -1)
        others = groups[here + 1:] + groups[:max(here, 0)]
        return next((s for s in others if waiting(s.ids, self.lookup)), None)

    def skip_group(self):
        section = self._next_unfinished()
        if section is not None:
            self.gallery.select([], notify=False)
            self.compare_section(section)

    def advance(self):
        """The next step after a decision: more of this group, another group, or the result."""
        run, showing = self._run, self.compare.ids()
        ids, candidate = next_round(run, self.lookup, showing, self._provisional)
        if ids:
            run = run.copy()
            run.winner, run.candidate, run.protected = None, candidate, []
            self.open_compare([self.by_id[i] for i in ids], self.compare.context_ids, self.compare.context_title,
                              candidate, run)
        elif waiting(run.scope, self.lookup):
            self.notify(tr("本轮还有未标记的照片。"))
        elif run.group and self._next_unfinished() is not None:
            self.skip_group()
        else:
            self.show_library()
            self.gallery.select(run.origin)
            if run.group:
                self._announce_result()

    def _announce_result(self):
        o = self._overview
        if o["open"]:
            self.notify(tr("当前列表中的相似组已挑选完，照片库中还有 {0} 组未完成。", o["open"]))
        else:
            self.notify(tr("相似组已挑选完：保留 {0} 张，待检查 {1} 张，忽略 {2} 张。原图未改动。",
                           o["keep"], o["review"], o["ignore"]))

    def _arrange_header(self, width: int):
        """The grouping slider takes a second line where it would cover the title."""
        below = width < 780
        if below == (self._header_lines.indexOf(self.group_controls) >= 0):
            return
        (self._header_row if below else self._header_lines).removeWidget(self.group_controls)
        if below:
            self._header_lines.addWidget(self.group_controls, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self._header_row.insertWidget(self._header_row.indexOf(self.sort_box), self.group_controls)

    def _sync_decisions(self):
        """Say what the next click will do before it is made, and what is left afterwards."""
        panel, run = self.compare.active_panel, self._run
        if panel is None:
            return
        identity, showing = panel.record["id"], self.compare.ids()
        choice = decide(identity, showing, self.lookup, self._provisional)
        done = self.library.tally(run.scope)
        scope = tr("本组") if run.group else tr("所选")
        progress = tr("{0} {1} 张", scope, done.total) + "".join(
            tr(text, count) for text, count in ((" · 未标记 {0}", done.unmarked), (" · 已保留 {0}", done.keep),
                                                (" · 待检查 {0}", done.review), (" · 已忽略 {0}", done.ignore)) if count)
        if len(showing) == 1:
            keep, effect = tr("保留"), tr("只改变这一张")
        elif not choice.ignore:
            keep, effect = tr("保留"), tr("其他照片已由你标记，保持不变")
        else:
            keep = tr("只留这张")
            effect = tr("点“{0}”：第 {1} 张标为保留，本轮另 {2} 张标为忽略", keep, showing.index(identity) + 1,
                        len(choice.ignore))
            if choice.protected:
                effect += tr("；{0} 张已有你的标记，不变", len(choice.protected))
        if run.hidden:
            effect += tr("；另有 {0} 张被筛选隐藏，不受影响", run.hidden)
        settled = all(p.record.get("mark") for p in self.compare.panels)
        step = "advance" if settled and (run.winner is None or panel.record.get("mark") == "keep") else "keep"
        more = waiting(run.scope, self.lookup, showing)
        if done.unmarked:
            advance, can_advance = tr("继续"), bool(more)
            if more:
                advance += tr("（剩 {0} 张）", len(more))
        elif run.group:
            advance, can_advance = tr("下一组") if self._next_unfinished() else tr("完成"), True
        else:
            advance, can_advance = tr("完成"), True
        note = tr("本轮已决定，按回车：{0}。要改选，点另一张再决定。", advance) if step == "advance" and can_advance else ""
        protected = [i for i in run.protected if self.by_id.get(i, {}).get("mark") in ("keep", "review")]
        self.compare.show_decisions(
            progress, effect, keep=keep, advance=advance, can_advance=can_advance, step=step,
            can_skip=run.group and done.unmarked > 0 and self._next_unfinished() is not None,
            can_undo=bool(self._undo), protected=len(protected), note=note,
        )

    def open_compare(self, records: list[dict], context: list[str], title: str, active: str | None = None,
                     run: Pass | None = None):
        if not self.comparing:
            self._sidebar_before_compare = self.sidebar_toggle.isChecked()
            if self.width() < 1500:
                self.sidebar_toggle.setChecked(False)
        has_groups = any(s.is_group for s in self.gallery.sections)
        self.inspector.set_compare_mode(True)
        self.inspector.set_roi_text(
            tr("在对比视图中按住 Shift 拖动框选主体，比较各照片同一相对位置的细节。结果仅供本次检查。"))
        self.pages.setCurrentWidget(self.compare)
        self.compare.review_ids = list(context)
        self._run = run or Pass(list(context))
        self._run.include([r["id"] for r in records])
        if self._run.group:
            self._last_picked = records[0]["id"]
            self._persist_picking()
        kept = self._run.candidate if self._run.candidate in self._provisional else None
        self.compare.open(records, context, title, active, has_groups, kept)
        self._context = self.compare.context_ids
        self.compare.setFocus()

    def step_group(self, step: int):
        groups = [s for s in self.gallery.sections if s.is_group]
        if not groups:
            return
        keys = [s.key for s in groups]
        index = keys.index(self._compare_section) if self._compare_section in keys else (-1 if step > 0 else 0)
        target = index + step
        if not 0 <= target < len(groups):
            message = tr("已经是最后一组。") if step > 0 else tr("已经是第一组。")
            left = sum(bool(waiting(s.ids, self.lookup)) for s in groups)
            self.notify(message + (tr("还有 {0} 组未完成。", left) if left else ""))
            return
        self.gallery.select([], notify=False)
        self.compare_section(groups[target])

    def activate_panel(self, panel):
        self.compare.activate_panel(panel)

    def load_full(self):
        self.compare.load_full()

    def analyze_region(self, value):
        self.compare.analyze_region(value)

    def navigate(self, offset):
        order = self.gallery.order()
        if not order:
            return
        current = self.compare.active_panel.record["id"] if self.comparing and self.compare.active_panel else (
            self.gallery.current_id())
        index = order.index(current) if current in order else -1
        target = index + offset
        if 0 <= target < len(order):
            self.gallery.select([order[target]], order[target])
            if self.comparing:
                self.compare_selected()

    # ----- annotations ----------------------------------------------------------------------
    def _remember(self, kind: str, records: list[dict]):
        view = None
        if self.comparing and self.compare.active_panel is not None:
            page = self.compare
            view = Round(page.ids(), page.active_panel.record["id"], list(page.context_ids), page.context_title,
                         self._compare_section, list(page.review_ids), self._run.copy())
        ids = {r["id"] for r in records}
        self._undo.append(Step(kind, [(r["id"], r.get(kind, "" if kind == "mark" else 0)) for r in records],
                               self._provisional & ids, view))
        del self._undo[:-50]

    def _after_annotation(self):
        self._sync_counts()
        if self.comparing:
            self.compare.refresh_badges()
            self._compare_active_changed()
        else:
            self.refresh_gallery()

    def _sync_counts(self, appended: bool = False):
        counts = self.library.counts(appended)
        self.sidebar.set_counts(counts, self.library.person_actions(counts))
        self._overview = {**self.library.progress(), **{k: counts[k] for k in ("keep", "review", "ignore", "flagged")}}
        self.inspector.show_overview(self._overview, self.busy)

    def mark_selected(self, mark: str, records: list[dict] | None = None, message: str | None = None):
        values = records if records is not None else self._targets()
        if not values:
            self.notify(tr("先选择照片，再按 1 保留、2 待检查、3 忽略、0 清除。"))
            return
        self._remember("mark", values)
        for record in values:
            record["mark"] = mark
            self._provisional.discard(record["id"])  # set by hand from now on
            if self._run.winner == record["id"] and mark != "keep":
                self._run.winner = None
        self.store.annotate_many((r["id"], mark, r.get("note", ""), r.get("dismissed", [])) for r in values)
        self._persist_picking()
        self._after_annotation()
        self.notify(message or tr("已将 {0} 张照片标记为：{1}。{2} 撤销 · 原图未改动。", len(values), say(MARKS[mark]), keys('Ctrl+Z')))

    def keep_only_active(self):
        """Keep the current photo and ignore the others on screen. Photos not shown yet are never
        touched, and photos marked by hand keep their mark."""
        panel = self.compare.active_panel
        if panel is None:
            return
        record, run = panel.record, self._run
        choice = decide(record["id"], self.compare.ids(), self.lookup, self._provisional)
        by_hand = record.get("mark") == "keep" and record["id"] not in self._provisional
        self._set_marks({record["id"]: "keep", **dict.fromkeys(choice.ignore, "ignore")})
        self._provisional.difference_update(choice.ignore)
        if not by_hand:
            self._provisional.add(record["id"])
        run.winner, run.protected = record["id"], choice.protected
        self._persist_picking()
        self._after_annotation()
        text = tr("已保留 {0}", Path(record["primary"]).name)
        if choice.ignore:
            text += tr("，本轮另 {0} 张标为忽略", len(choice.ignore))
        left = self.library.tally(run.scope).unmarked
        text += tr("，还有 {0} 张未标记。", left) if left else tr("，已全部看完。")
        self.notify(text + tr("{0} 撤销，回车继续。", keys("Ctrl+Z")))

    def ignore_protected(self):
        """Asked for explicitly: photos marked by hand give way to this round's choice as well."""
        ids = [i for i in self._run.protected if i in self.by_id]
        if ids:
            self._set_marks(dict.fromkeys(ids, "ignore"))
            self._run.protected = []
            self._persist_picking()
            self._after_annotation()
            self.notify(tr("已将 {0} 张照片标记为：{1}。{2} 撤销 · 原图未改动。", len(ids), say(MARKS["ignore"]), keys("Ctrl+Z")))

    def _set_marks(self, marks: dict[str, str]):
        records = [self.by_id[i] for i in marks]
        self._remember("mark", records)
        for record in records:
            record["mark"] = marks[record["id"]]
        self.store.annotate_many((r["id"], r["mark"], r.get("note", ""), r.get("dismissed", [])) for r in records)

    def rate_selected(self, rating: int, records=None):
        values = records if records is not None else self._targets()
        if not values:
            return
        self._remember("rating", values)
        for record in values:
            record["rating"] = rating
        self.store.rate_many([r["id"] for r in values], rating)
        self._after_annotation()
        self.notify(tr("已为 {0} 张照片设置 {1} 星。{2} 撤销 · 原图未改动。", len(values), rating, keys('Ctrl+Z')))

    def undo(self):
        if not isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit)):
            self.undo_last()

    def undo_last(self):
        if not self._undo:
            return
        step = self._undo.pop()
        kind, values = step.kind, step.values
        for identity, previous in values:
            record = self.by_id.get(identity)
            if record is None:
                continue
            if kind == "mark":
                record["mark"] = previous
                self.store.annotate(identity, previous, record.get("note", ""), record.get("dismissed", []))
            else:
                record["rating"] = previous
                self.store.rate(identity, previous)
        if kind == "mark":
            self._provisional = (self._provisional - {i for i, _ in values}) | step.provisional
            self._persist_picking()
        if self.comparing and step.view is not None:
            self._return_to(step.view)
        self._after_annotation()
        self.notify(tr("已撤销对 {0} 张照片的{1}更改。", len(values), tr('标记') if kind == 'mark' else tr('评分')))

    def _return_to(self, view: Round):
        """Show the round a change was made in, as undoing it out of sight would go unnoticed."""
        page, ids = self.compare, [i for i in view.ids if i in self.by_id]
        if not ids:
            return
        if ids != page.ids() or view.context != page.context_ids:
            self._compare_section = view.section
            self.open_compare([self.by_id[i] for i in ids], view.context, view.title, view.active, view.run.copy())
            page.review_ids = list(view.review_ids)
        else:
            self._run = view.run.copy()
            page.activate_panel(next((p for p in page.panels if p.record["id"] == view.active), page.active_panel))

    def save_note(self, text: str):
        record = self.inspector.active
        if record is None:
            return
        record["note"] = text
        self._pending_note = record
        self._note_timer.start()

    def _flush_note(self):
        record, self._pending_note = self._pending_note, None
        if record is not None:
            self.store.annotate(record["id"], record.get("mark", ""), record.get("note", ""), record.get("dismissed", []))

    def toggle_dismiss(self):
        record = self.inspector.active
        if record is None:
            return
        record["dismissed"] = [] if record.get("dismissed") else flagged(record)
        self.store.annotate(record["id"], record.get("mark", ""), record.get("note", ""), record["dismissed"])
        self._after_annotation()
        self.inspector.show_records(self.inspector.records, record)

    # ----- judgement --------------------------------------------------------------------------
    def set_judging(self, shown: bool):
        """Show the axes in the inspector; state and suggestion are always there (judging.py). Remembered."""
        self.store.set_setting("judging", bool(shown))
        task = self.store.get_setting("judging_genre", "")  # setting name from the first standard
        self.inspector.judging, self.inspector.task = bool(shown), task
        self.inspector.scores = self.gallery.judge = self.compare.judge = self.library.scores
        self.gallery.figures = self.compare.figures = bool(shown)
        self.library.judging_task = task
        self.compare.refresh_badges()
        self.gallery.viewport().update()
        self._show_inspector_again()

    def set_judging_task(self, task: str):
        self.store.set_setting("judging_genre", task)
        self.set_judging(self.judging_button.isChecked())
        if self.filters.sort == "score":
            self.refresh_gallery()

    def save_judgement(self, value: dict):
        record = self.inspector.active
        if record is None:
            return
        self.store.set_judgement(record["id"], value or None)
        record["judgement"] = dict(value)
        self.gallery.viewport().update()
        self.compare.refresh_badges()
        if self.filters.sort == "score" and not self.comparing:
            self.refresh_gallery()
        self._show_inspector_again()

    def _show_inspector_again(self):
        active = self.inspector.active
        if active is not None:
            self.inspector.show_records(self.inspector.records or [active], active)

    def _save_subject_override(self, subject):
        active = self.inspector.active
        values = [active] if self.comparing else (self.inspector.records or [active])
        for record in values:
            self.store.override_subject(record["id"], subject)
            record["subject_override"] = dict(subject) if subject is not None else None
        if self.comparing:
            self._after_annotation()
        else:
            self.refresh()
        self.inspector.show_records(values if not self.comparing else [active], active)
        self.notify(tr("主体已人工修正。") if subject is not None else tr("已恢复自动识别的主体。"))

    def override_subject(self, primary: str, action: str = ""):
        self._save_subject_override({"primary": primary, "action": action if primary == "人物" else ""})

    def clear_subject_override(self):
        self._save_subject_override(None)

    # ----- context menu -----------------------------------------------------------------------
    def _context_menu(self, ids: list[str], position):
        if not ids:
            return
        menu = QMenu(self)
        count = len(ids)
        menu.addAction(self._compare_text(count), self.compare_selected)
        menu.addSeparator()
        for text, mark in ((tr("保留  1"), "keep"), (tr("待检查  2"), "review"), (tr("忽略  3"), "ignore"), (tr("清除标记  0"), "")):
            menu.addAction(text, lambda m=mark: self.mark_selected(m))
        rating = menu.addMenu(tr("评分"))
        for stars in range(6):
            rating.addAction(("★" * stars or tr("清除评分")) + keys(f"   Ctrl+{stars}"), lambda s=stars: self.rate_selected(s))
        menu.addSeparator()
        menu.addAction(tr("编辑标签…"), lambda: self.edit_tags(self.selected_records()))
        alternative = menu.addAction(tr("对比替代片"), self.compare_alternatives)
        alternative.setVisible(count == 1 and bool(flagged(self.by_id[ids[0]])))
        menu.addSeparator()
        merge = menu.addAction(tr("合并为一个相似组"), self.merge_selected)
        merge.setEnabled(count >= 2)
        split = menu.addAction(tr("移出相似组"), self.split_selected)
        split.setEnabled(any(self.library.group_of(i) is not None for i in ids))
        menu.addSeparator()
        menu.addAction(tr("导出 HEIC 副本…"), self.export_heic).setEnabled(not self.busy)
        if sys.platform == "win32" and any(iedt.sony_raw(self.by_id[i]) for i in ids):
            develop = menu.addAction(tr("用索尼 Edit 显影 RAW…"), lambda: self.export_iedt(selected=True))
            develop.setEnabled(not self.busy)
        reveal = menu.addAction(self._reveal_text(), lambda: self.reveal(self.by_id[ids[0]]))
        reveal.setEnabled(count == 1)
        menu.exec(position)

    @staticmethod
    def _reveal_text() -> str:
        return {"win32": tr("在资源管理器中显示"), "darwin": tr("在访达中显示")}.get(sys.platform, tr("打开所在文件夹"))

    def reveal(self, record: dict):
        path = Path(record["primary"])
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        except OSError as exc:
            self.notify(tr("无法打开文件夹：{0}", exc))

    # ----- export ---------------------------------------------------------------------------
    def _choose_export(self, rated: bool) -> list[dict]:
        from .export_dialog import ExportDialog

        dialog = ExportDialog(self, rated)
        records = dialog.records() if dialog.exec() == QDialog.DialogCode.Accepted else []
        dialog.deleteLater()
        return records

    def export_ratings(self):
        if not self.root or not self.records or self.busy:
            return
        chosen = self._choose_export(rated=True)
        if not chosen:
            return
        parent = QFileDialog.getExistingDirectory(self, tr("选择输出位置：将在其中新建“FrameSift评分副本”目录"))
        if not parent:
            return
        from .rating_export import export_rated_copies

        target = Path(parent) / tr("FrameSift评分副本")
        try:
            self.store.assert_export_safe(target)
        except ValueError as exc:
            alert(self, tr("无法导出"), say(str(exc)))
            return
        records = [dict(r) for r in chosen if not r.get("error")]
        self.set_busy(True, tr("正在导出评分副本…"))
        self.cancel_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.notify(tr("正在生成带评分副本；原图只读。RAW 使用 XMP，JPEG 写入副本元数据…"))
        root = self.root

        def done(report):
            self.set_busy(False)
            alert(self,
                tr("评分副本已导出"),
                tr("输出：{0}\n文件数：{1}\n未支持的文件：{2}\n请将副本导入 Adobe 软件；相机是否识别评分取决于机型，未经验证。", target, report['files'], len(report['unsupported']))
                + (tr("\n跳过：\n") + "\n".join(report["unsupported"][:10]) if report["unsupported"] else ""),
            )

        self._submit(lambda _: export_rated_copies(records, root, target), done)

    def export_heic(self):
        if not self.root or not self.records or self.busy:
            return
        try:
            from .heic import export_heic_copies
            from .heic_dialog import HeicDialog
        except ImportError:
            alert(self, tr("无法导出"), tr("未安装 HEIC 支持。请安装 pillow-heif。"))
            return
        dialog = HeicDialog(self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        records, size = [dict(r) for r in dialog.records()], dialog.size.currentData()
        dialog.deleteLater()
        if not accepted:
            return
        parent = QFileDialog.getExistingDirectory(self, tr("选择输出位置：将在其中新建“FrameSift HEIC”文件夹"))
        if not parent:
            return
        target = new_folder(Path(parent), "FrameSift HEIC")
        try:
            self.store.assert_export_safe(target)
        except ValueError as exc:
            alert(self, tr("无法导出"), say(str(exc)))
            return
        self.cancel.clear()
        self.set_busy(True, tr("正在导出 HEIC 副本…"))
        self.notify(tr("正在导出 HEIC 副本；原图只读…"))
        root = self.root

        def done(report):
            self.set_busy(False)
            count = report["converted"] + report["copied"]
            title = tr("导出已停止") if report["cancelled"] else tr("HEIC 副本已导出")
            self.notify(tr("已导出 {0} 张 HEIC 副本：{1}", count, target) if count else tr("没有导出任何照片。"))
            if self.closing:
                return
            lines = [tr("输出：{0}", target) if count else tr("没有导出任何照片。")]
            if report["converted"]:
                before, after = (f"{report[key] / 1e6:.1f} MB" for key in ("before", "after"))
                lines.append(tr("已转换 {0} 张，{1} → {2}", report["converted"], before, after))
            if report["copied"]:
                lines.append(tr("已是 HEIC，直接复制 {0} 张", report["copied"]))
            if report["raw"]:
                lines.append(tr("只有 RAW，已跳过 {0} 张", len(report["raw"])))
            if report["failed"]:
                lines.append(tr("失败 {0} 张", len(report["failed"])))
                lines += [f"{name}: {say(reason)}" for name, reason in report["failed"][:10]]
            alert(self, title, "\n".join(lines))

        self._submit(
            lambda signals: export_heic_copies(
                records, root, target, size, self.cancel.is_set, signals.progress.emit
            ),
            done,
            True,
        )

    def export_iedt(self, *, selected: bool = False):
        """Develop RAW files with Sony's Edit: choose, prepare a plan, show it, and run it if agreed."""
        if not self.root or not self.records or self.busy:
            return
        from .iedt_dialog import IedtDialog

        dialog = IedtDialog(self, selected)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        records = [dict(r) for r in dialog.records()]
        program, recipe, form = dialog.program, dialog.recipe.currentData(), dialog.form.currentData()
        settings = f"{dialog.recipe.currentText()} · {'JPEG' if form == 'jpg' else 'TIFF'}"
        dialog.deleteLater()
        if not accepted:
            return
        parent = QFileDialog.getExistingDirectory(self, tr("选择输出位置：将在其中新建“FrameSift RAW”文件夹"))
        if not parent:
            return
        target, root = new_folder(Path(parent), "FrameSift RAW"), self.root
        try:
            self.store.assert_export_safe(target)
        except ValueError as exc:
            alert(self, tr("无法导出"), say(str(exc)))
            return
        self.cancel.clear()

        def start(text, work, done):
            def guarded(signals):
                try:
                    return work(signals)
                except iedt.IedtError as error:
                    return error

            def finished(result):
                self.set_busy(False)
                if isinstance(result, iedt.IedtError):
                    self.notify(tr("没有导出任何照片。"))
                    if not self.closing:
                        alert(self, tr("无法显影"), str(result))
                else:
                    done(result)

            self.set_busy(True, text)
            self._submit(guarded, finished, True)

        def prepared(plan):
            if plan is None or self.closing or self.cancel.is_set():
                if plan is not None:
                    iedt.discard(plan)
                self.notify(tr("没有导出任何照片。"))
                return
            lines = [
                tr("照片：{0} 张 ARW", len(plan.names)), tr("设置：{0}", settings), tr("输出：{0}", target),
                tr("预计最多占用 {0:.1f} GB，可用 {1:.1f} GB", plan.need / 1e9, plan.free / 1e9),
            ]
            if plan.damaged:
                lines.append(tr("{0} 张 RAW 不完整，会失败", plan.damaged))
            if plan.failed:
                lines.append(tr("{0} 张无法读取，已跳过", len(plan.failed)))
            # This is the approval IEDT asks for: it covers this plan only, and the plan runs once.
            if not confirm(self, tr("开始用索尼 Edit 显影？"), "\n".join(lines), tr("开始显影"), tr("取消")):
                iedt.discard(plan)
                self.notify(tr("没有导出任何照片。"))
                return
            self.notify(tr("索尼 Edit 正在后台显影，请不要打开 Edit；原片只读…"))
            start(tr("正在显影 RAW…"), lambda signals: iedt.develop(plan, self.cancel.is_set, signals.progress.emit), developed)

        def developed(report):
            count = report["developed"]
            self.notify(tr("已显影 {0} 张 RAW：{1}", count, target) if count else tr("没有导出任何照片。"))
            if self.closing:
                return
            lines = [tr("输出：{0}", target) if count else tr("没有导出任何照片。")]
            if count:
                lines.append(tr("已显影 {0} 张", count))
            if report["plain"]:
                lines.append(tr("{0} 张的相机不支持所选外观，已沿用相机设置", report["plain"]))
            if report["error"]:
                lines.append(tr("提前停止：{0}", report["error"]))
            if report["failed"]:
                lines.append(tr("失败 {0} 张", len(report["failed"])))
                lines += [f"{name}: {reason}" for name, reason in report["failed"][:10]]
            stopped = report["cancelled"] or report["error"]
            title = tr("显影已停止") if stopped else tr("RAW 显影完成") if count else tr("无法显影")
            alert(self, title, "\n".join(lines))

        self.notify(tr("正在准备显影；原片只读…"))
        start(
            tr("正在准备显影…"),
            lambda signals: iedt.prepare(
                program, records, root, target, form, recipe, self.cancel.is_set, signals.progress.emit
            ),
            prepared,
        )

    def open_converter(self, paths: list[Path] | None = None):
        """The window that converts any photos, in the library or not."""
        if self.converter is None:
            try:
                from .heic_window import HeicWindow
            except ImportError:
                alert(self, tr("无法转换"), tr("未安装 HEIC 支持。请安装 pillow-heif。"))
                return
            self.converter = HeicWindow(self)
        self.converter.show()
        self.converter.raise_()
        self.converter.activateWindow()
        self.converter.add(paths or [])

    @property
    def converting(self) -> bool:
        return self.converter is not None and self.converter.converting

    def export_results(self):
        if not self.records:
            return
        records = self._choose_export(rated=False)
        if not records:
            return
        filename, selected_filter = QFileDialog.getSaveFileName(
            self,
            tr("导出标记与分析清单（不会复制或修改照片）"),
            str(Path.home() / "framesift-selection.csv"),
            tr("CSV 清单 (*.csv);;JSON 清单 (*.json)"),
        )
        if filename:
            self.write_report(Path(filename), selected_filter, records)

    def write_report(self, target: Path, selected_filter: str = "", records: list[dict] | None = None):
        if not target.suffix:
            target = target.with_suffix(".json" if selected_filter.startswith("JSON") else ".csv")
        try:
            self.store.assert_export_safe(target)
            rows = [
                {
                    tr("文件"): r["primary"],
                    tr("关联文件"): " | ".join(r["paths"]),
                    tr("类型"): r["kind"],
                    tr("标记"): say(MARKS.get(r.get("mark", ""), tr("未标记"))),
                    tr("备注"): r.get("note", ""),
                    tr("星级"): r.get("rating", 0),
                    tr("自定义标签"): r.get("tags", ""),
                    tr("交付状态"): say((judged := self.library.scores(r))["state"]),
                    tr("评价用途"): say(judged["task"]),
                    tr("同组建议"): say(judged["suggestion"] or ""),
                    tr("逐项评价"): recorded(judged),
                    tr("重要轴数"): (count := attained(judged)).asked,
                    tr("重要轴已评"): count.graded,
                    tr("重要轴达成"): count.met,
                    tr("同组胜"): (pairs := standing(r, group := self.library.members(r["id"]), judged)) and pairs.won,
                    tr("同组负"): pairs and pairs.lost,
                    tr("同组持平"): pairs and pairs.tied,
                    tr("测量值"): " | ".join(f"{axis} {say(m.text)}" for axis, m in measurements(r, group).items()),
                    tr("初筛参考分"): technical(r),
                    tr("质量提示"): " | ".join(say(FLAG_NAMES[k]) for k in flagged(r)),
                    tr("分析来源"): say(r.get("source", "")),
                    tr("清晰度"): r.get("analysis", {}).get("sharpness", ""),
                    tr("相似组"): (lambda g: "" if g is None else g + 1)(self.library.group_of(r["id"])),
                    tr("主体"): say(effective_subject(r)["primary"]),
                    tr("读取错误"): say(r.get("error") or ""),
                }
                for r in (self.records if records is None else records)
            ]
            if target.suffix.lower() == ".json":
                with target.open("x", encoding="utf-8") as stream:
                    json.dump(rows, stream, ensure_ascii=False, indent=2)
            else:
                # Prefix user-controlled formula text to keep spreadsheet viewers from evaluating it.
                for row in rows:
                    for key, value in row.items():
                        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                            row[key] = "'" + value
                with target.open("x", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                    writer.writeheader()
                    writer.writerows(rows)
            waiting = sum(bool(record.get("deferred")) for record in self.records)
            self.notify(tr("已导出 {0} 张照片的清单：{1}", len(rows), target) + (
                tr(" · 其中 {0} 张的主体与质量提示还在后台分析，可稍后重新导出", waiting) if waiting else ""))
            return target
        except Exception as exc:
            alert(self, tr("导出失败"), say(str(exc)))
            return None

    # ----- messages ---------------------------------------------------------------------------
    def notify(self, text: str):
        self.status_text.setText(text)

    def statusMessage(self) -> str:  # noqa: N802 - mirrors Qt naming for tests/tools
        return self.status_text.text()

    def _update_errors(self):
        self.error_button.setText(tr("{0} 条读取提示", len(self.errors)))
        self.error_button.setVisible(bool(self.errors))

    def show_errors(self):
        box = QMessageBox(self)
        box.setWindowTitle(tr("读取提示"))
        box.setText(tr("本次任务有 {0} 条读取提示。", len(self.errors)))
        box.setInformativeText(tr("无法解码的文件不代表原片损坏；RAW 支持取决于 rawpy/LibRaw。"))
        box.setDetailedText("\n\n".join(map(say, self.errors)) or tr("没有读取错误。"))
        box.exec()

    def show_about(self):
        QMessageBox.about(
            self,
            tr("关于 FrameSift"),
            tr("FrameSift {0}\n\n在本机分析、只读的照片比较与选片工具。\n以 AGPL-3.0-only 发布，不提供任何担保。", __version__),
        )

    def show_help(self):
        dialog = HelpDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def show_settings(self):
        """Settings stay open beside the library; asking again brings the same window forward."""
        dialog = self.findChild(SettingsDialog)
        if dialog is None:
            dialog = SettingsDialog(self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    # ----- updates ----------------------------------------------------------------------------
    def start_updates(self):
        """Once per start: report and tidy up the last update, then look for a new one."""
        result = installer.take_result(self.updater.directory)
        if result is not None:
            if result.get("error"):
                alert(self, tr("更新未完成"), tr("{0}\n仍在使用 FrameSift {1}。", say(result["error"]), __version__))
            else:
                self.notify(tr("已更新到 FrameSift {0}。", __version__))
        # The version that installed this one may still be closing, so its files go later.
        QTimer.singleShot(5000, self.updater, self.updater.clean_up)
        if self.updater.installed is not None and self.store.get_setting("update_check", True):
            self.updater.check()

    def check_for_updates(self):
        self.updater.check()
        self.show_updates()

    def show_updates(self):
        dialog = self.findChild(UpdateDialog)
        if dialog is None:
            dialog = UpdateDialog(self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _show_update_state(self):
        """A failed or empty automatic check stays silent; only news reaches the status bar."""
        updater = self.updater
        text = ""
        if updater.state in ("available", "preparing", "ready", "installing"):
            text = {
                "available": tr("有新版本 {0}", updater.release.version),
                "preparing": tr("正在准备更新…"),
                "ready": tr("重新启动以更新到 {0}", updater.release.version),
                "installing": tr("正在启动新版本…"),
            }[updater.state]
        elif updater.state == "downloading":
            text = tr("正在下载更新 {0}%", updater.received * 100 // updater.release.size)
        self.update_button.setText(text)
        self.update_button.setVisible(bool(text))

    def install_update(self):
        if self.busy or self.converting:
            alert(self, tr("暂时不能更新"), tr("请等当前任务完成，或先停止扫描。"))
            return
        self.updater.install()

    def _close_for_update(self):
        for widget in QApplication.topLevelWidgets():
            if widget is not self and isinstance(widget, QDialog) and widget.isVisible():
                widget.close()
        self.close()
        if not self.closing:  # otherwise closeEvent quits as soon as the running jobs end
            QApplication.quit()

    def close_front_window(self):
        front = QApplication.activeWindow()
        (front if isinstance(front, (SettingsDialog, UpdateDialog)) else self).close()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_glass()

    def _apply_glass(self):
        wanted = glass_supported() and bool(self.store.get_setting("glass", True))
        # Without the blur the window must be opaque, or the desktop would show through.
        theme.theme.set_glass(self.glass.show(wanted) and wanted)

    def set_glass(self, enabled: bool):
        self.store.set_setting("glass", bool(enabled))
        self._apply_glass()

    def choose_language(self, choice: str):
        """Store the choice; the window is rebuilt because every label is set when it is built."""
        if self.busy or self.converting or choice == self.store.get_setting("language", SYSTEM):
            return
        self.store.set_setting("language", choice)
        if resolve(choice) != current():
            self.languageChanged.emit()

    def closeEvent(self, event):
        if self.converter is not None and not self.converter.close():  # still converting, and should go on
            event.ignore()
            return
        self._flush_note()
        if self.jobs:
            self.closing = True
            self.cancel.set()
            self.background_cancel.set()
            self.hide()
            event.ignore()
            return
        self.store.close()
        event.accept()
        if self.closing:
            # The window was hidden while the jobs wound down, and Qt only quits on the
            # last *visible* window closing, so this deferred close must quit by itself or
            # the process lingers with no window.
            application = QApplication.instance()
            if application is not None and application.quitOnLastWindowClosed() and not self.replaced:
                application.quit()


def reopen(old: MainWindow) -> MainWindow:
    """A fresh window in the current language, showing what ``old`` showed.

    Every label is set while the window is built, so rebuilding it is simpler and safer
    than keeping a second code path that relabels hundreds of widgets.
    """
    application = QApplication.instance()
    geometry, view, selected = old.saveGeometry(), old.view, old.gallery.selected_ids()
    converting = None if old.converter is None else [photo.path for photo in old.converter.photos()]
    quits = application.quitOnLastWindowClosed()
    application.setQuitOnLastWindowClosed(False)
    old.replaced = True
    try:
        old.close()
        old.updater.changed.disconnect(old._show_update_state)
        old.updater.closeRequested.disconnect(old._close_for_update)
        window = MainWindow(Store(old.store.directory), old.updater)  # a running download goes on
        window.restoreGeometry(geometry)
        window.show()
        window.sidebar.select(view)
        window.gallery.select(selected)
        if converting is not None:
            window.open_converter(converting)
    finally:
        application.setQuitOnLastWindowClosed(quits)
    old.deleteLater()
    return window
