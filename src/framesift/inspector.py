"""Right-hand inspector: rating, marks, quality hints, subject correction, EXIF and notes."""

from __future__ import annotations

import re
from pathlib import Path
from statistics import median

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .advice import CATEGORIES, CATEGORY_MARKS, CATEGORY_OF, advise
from .afpoint import focus_summary
from .afpoint import summary as af_summary
from .composition import EXPLAIN as COMPOSITION_EXPLAIN
from .desktop import keys
from .i18n import say, tr
from .icons import icon
from .intent import describe
from .judging import (
    AXES,
    GRADES,
    KEYS,
    NOT_APPLICABLE,
    STANDARD,
    STATES,
    TASKS,
    UNKNOWN,
    attained,
    entries,
    judge,
    legacy,
    measurements,
    role,
    standing,
    with_entries,
)
from .library import FLAG_NAMES, effective_subject, flagged
from .models import MARKS
from .review import evidence as review_evidence
from .review import technical
from .subjects import ACTIONS, SUBJECTS
from .widgets import (
    Card,
    Disclosure,
    ElidedLabel,
    GradeControl,
    Histogram,
    Metrics,
    PopUpButton,
    Row,
    SegmentedControl,
    StarRating,
    button,
    label,
    link_button,
)

MARK_SEGMENTS = [("未标记", ""), ("保留", "keep"), ("待检查", "review"), ("忽略", "ignore")]
MARK_TIPS = ["清除标记（0）", "保留候选（1）", "待检查（2）", "忽略（3）"]


def grade_texts(anchors: str) -> list[str]:
    """What each grade means for one axis, from "0 …；1 …；2 …"."""
    return [text[2:] for text in re.split(r"[；;]\s*(?=[1-4] )", anchors)]


def _clear_layout(layout) -> None:
    """Remove and hide old blocks at once; deferred deletion alone leaves them painted.

    Taking a widget out of a layout does not hide it.  Until its DeferredDelete event is
    delivered, the old block stays over the new blocks at its previous geometry.  That
    showed up as overlapping advice lines when the inspector was updated quickly in compare
    view.  Detaching immediately prevents stale widgets from taking part in painting.
    """
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


class Inspector(QWidget):
    rated = Signal(int)
    marked = Signal(str)
    noteEdited = Signal(str)
    subjectChosen = Signal(object)  # dict, or None to clear the manual correction
    dismissToggled = Signal()
    judgementEdited = Signal(object)  # the active photo's manual entries (dict), {} to clear
    taskChanged = Signal(str)  # "" for automatic (by subject)
    pickingRequested = Signal()  # overview: start or continue with the similar groups
    viewRequested = Signal(str)  # overview: a sidebar view
    expertToggled = Signal(bool)
    axesToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inspector")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(300)
        self.setMaximumWidth(420)
        self._updating = False
        self.comparing = False
        self.records: list[dict] = []
        self.active: dict | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 14, 16, 14)
        layout.setSpacing(18)

        header = QVBoxLayout()
        header.setSpacing(2)
        self.detail_name = label(tr("尚未选择照片"), "headline", wrap=True, selectable=True)
        header.addWidget(self.detail_name)
        self.detail_source = label("", "caption", wrap=True)
        header.addWidget(self.detail_source)
        layout.addLayout(header)
        self.overview: dict[str, int] = {}
        self.busy = False
        self.overview_card = self._build_overview()
        layout.addWidget(self.overview_card)

        # In the order of deciding: the photographer's own choice, what speaks for or against the
        # photo, how it compares with its group, and only then the measurements behind that.
        rating_card = Card(tr("我的选择"))
        stars_row = QHBoxLayout()
        stars_row.addWidget(label(tr("我的星级"), "secondary"))
        stars_row.addStretch()
        self.rating = StarRating(19)
        self.rating.rated.connect(self._rated)
        stars_row.addWidget(self.rating)
        rating_card.add_layout(stars_row)
        self.marks = SegmentedControl([(tr(text), mark) for text, mark in MARK_SEGMENTS], tips=[tr(t) for t in MARK_TIPS])
        self.marks.changed.connect(self._marked)
        rating_card.add(self.marks)
        tags_row = QHBoxLayout()
        tags_row.addWidget(label(tr("标签"), "secondary"))
        self.tags = ElidedLabel("")
        self.tags.setAlignment(Qt.AlignmentFlag.AlignRight)
        tags_row.addWidget(self.tags, 1)
        self.tag_button = link_button(tr("编辑…"), tr("编辑选中照片的自定义标签，可在搜索框中查找"))
        tags_row.addWidget(self.tag_button)
        rating_card.add_layout(tags_row)
        self.selection_hint = label("", "caption", wrap=True)
        rating_card.add(self.selection_hint)
        layout.addWidget(rating_card)
        self.judging_card = self._build_judging()  # the other card the photographer fills in
        layout.addWidget(self.judging_card)

        # Set by the window: axes shown (toolbar toggle), the chosen task ("" = by subject) and
        # Library.scores(), which adds the suggestion to a cached judge().
        self.judging = False
        self.task = self.judged_task = ""
        self.scores = None

        quality = Card(tr("选片建议"))
        quality.title.setToolTip(tr("由程序自动给出，供挑选时参考，不会改变你的标记和星级。"))
        self._build_state(quality)
        self.detail_flags = label("", wrap=True)
        quality.add(self.detail_flags)
        # One block per kind of problem, headed by the same mark the gallery tiles show.
        self.advice = QWidget()
        self.advice.setToolTip(tr("按类别列出问题、能否后期补救和修改建议。原因由测量值与拍摄参数推断，仅供参考。"))
        self.advice_layout = QVBoxLayout(self.advice)
        self.advice_layout.setContentsMargins(0, 0, 0, 0)
        self.advice_layout.setSpacing(14)
        quality.add(self.advice)
        # Set by the window: (record, flag keys) -> same-group photos without those problems.
        self.peers = None
        self.dismiss_button = link_button(tr("隐藏提示"))
        self.dismiss_button.setToolTip(tr("仅隐藏当前已有提示，保留测量值。再次点击可恢复提示。"))
        self.dismiss_button.clicked.connect(self.dismissToggled)
        self.alternative_button = button(tr("对比替代片"), "compare", tip=tr("查看同组最多 3 张无提示候选"))
        self.alternative_button.hide()
        quality.add(self.alternative_button)
        quality.add(self.dismiss_button)

        # Same-group facts, so that a number is never read without what it is compared to.
        self.members = None  # set by the window: record -> its whole similar group
        self.basis_card = Card(tr("与同组比较"))
        self.basis = label("", "secondary", wrap=True, selectable=True)
        self.basis_card.add(self.basis)
        self.intent = label("", "caption", wrap=True, selectable=True)
        self.intent.setToolTip(tr("把同一相似组（连拍）放在一起看得出的拍摄意图：整组都这样拍按有意处理，只有个别张不同按失误处理。"))
        self.basis_card.add(self.intent)

        expert = Card(tr("专业数据"))
        self.expert_toggle = Disclosure(tr("直方图与测量值"))
        self.expert_toggle.clicked.connect(lambda shown: self.set_expert(shown, notify=True))
        expert.add(self.expert_toggle)
        self.expert_body = QWidget()
        measurements = QVBoxLayout(self.expert_body)
        measurements.setContentsMargins(0, 0, 0, 0)
        measurements.setSpacing(8)
        expert.add(self.expert_body)
        self.summary = label("", wrap=True)
        measurements.addWidget(self.summary)
        self.histogram = Histogram()
        measurements.addWidget(self.histogram)
        self.histogram.setToolTip(tr("亮度直方图 · 对数纵轴（左蓝：暗部 · 右红：高光）"))
        self.histogram.setAccessibleName(tr("亮度直方图"))
        self.metric_rows = {key: Row(name) for key, name in (
            ("sharpness", tr("清晰度指标")), ("highlight", tr("极亮区域")), ("shadow", tr("极暗区域")),
            ("luma", tr("平均亮度")), ("raw", tr("RAW 饱和采样")),
        )}
        for row in self.metric_rows.values():
            measurements.addWidget(row)
        self.detail_evidence = label("", "caption", wrap=True, selectable=True)
        measurements.addWidget(self.detail_evidence)
        layout.addWidget(quality)
        layout.addWidget(self.basis_card)

        # Describes how the frame is arranged; deliberately carries no score or verdict.
        self.composition_card = Card(tr("构图"))
        self.composition_card.title.setToolTip(tr("只描述构图类型，不评价好坏。在对比视图中打开“构图线”可查看识别依据。"))
        self.composition_frame = label("", "secondary", wrap=True, selectable=True)
        self.composition_card.add(self.composition_frame)
        self.composition_list = QWidget()
        self.composition_layout = QVBoxLayout(self.composition_list)
        self.composition_layout.setContentsMargins(0, 0, 0, 0)
        self.composition_layout.setSpacing(6)
        self.composition_card.add(self.composition_list)

        self.roi_card = Card(tr("局部比较"))
        self.roi_result = label(
            tr("在对比视图中按住 Shift 拖动框选主体，比较各照片同一相对位置的细节。结果仅供本次检查。"), "caption", wrap=True,
            selectable=True,
        )
        self.roi_card.add(self.roi_result)
        layout.addWidget(self.roi_card)
        layout.addWidget(expert)
        layout.addWidget(self.composition_card)

        subject = Card(tr("主体分类"))
        self.subject_primary = PopUpButton()
        self.subject_primary.setMinimumContentsLength(4)
        self.subject_primary.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for primary in SUBJECTS:
            self.subject_primary.addItem(say(primary), primary)
        self.subject_primary.currentIndexChanged.connect(self._subject_changed)
        self.subject_action = PopUpButton()
        self.subject_action.setMinimumContentsLength(4)
        self.subject_action.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.subject_action.addItem(tr("未确定动作"), "")
        for action in ACTIONS:
            self.subject_action.addItem(say(action), action)
        self.subject_action.currentIndexChanged.connect(self._subject_changed)
        grid = QHBoxLayout()
        grid.addWidget(self.subject_primary, 1)
        grid.addWidget(self.subject_action, 1)
        subject.add_layout(grid)
        self.subject_note = label("", "caption", wrap=True)
        subject.add(self.subject_note)
        self.subject_reset = link_button(tr("恢复自动识别"), tr("清除人工修正，改回程序识别的主体"))
        self.subject_reset.clicked.connect(lambda: self._emit_subject(None))
        subject.add(self.subject_reset)
        layout.addWidget(subject)

        exif = Card(tr("拍摄信息"))
        self.detail_metadata = label("", "secondary", wrap=True, selectable=True)
        exif.add(self.detail_metadata)
        layout.addWidget(exif)

        notes = Card(tr("个人备注"))
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText(tr("只保存在软件中，不写入照片…"))
        self.note.setFixedHeight(84)
        self.note.textChanged.connect(self._note_changed)
        notes.add(self.note)
        layout.addWidget(notes)

        self.cards = [rating_card, quality, expert, self.composition_card, subject, exif, notes]
        self.set_expert(False)
        layout.addStretch()
        layout.addWidget(label(tr("自动提示用于辅助检查，不能确定摄影意图；JPEG 提示不代表 RAW 数据已丢失。"), "caption", wrap=True))
        for box in body.findChildren(PopUpButton):
            box.setMinimumWidth(90)  # shrink rather than push the cards out of the panel
        self.set_compare_mode(False)
        self.show_records([], None)

    # ----- overview ------------------------------------------------------------------------
    def _build_overview(self) -> Card:
        """Shown while no photo is selected: what the scan found and where to go from there."""
        card = Card()
        self.overview_rows = {key: card.add(Row(name)) for key, name in (
            ("photos", tr("照片数")), ("groups", tr("相似组")), ("progress", tr("挑选进度")), ("marks", tr("保留／待检查／忽略")),
        )}
        self.picking_button = card.add(button(tr("开始选片"), "compare", accent=True))
        self.picking_button.clicked.connect(self.pickingRequested)
        self.overview_links = {}
        for key, view in (("keep", "keep"), ("review", "review"), ("flagged", "flagged"), ("all", "all")):
            link = card.add(link_button(""))
            link.clicked.connect(lambda _=False, v=view: self.viewRequested.emit(v))
            self.overview_links[key] = link
        self.overview_note = card.add(label(tr("有质量提示的照片也可能在相似组中。"), "caption", wrap=True))
        card.hide()
        return card

    def show_overview(self, data: dict[str, int], busy: bool):
        self.overview, self.busy = data, busy
        if self.active is None:
            self._show_overview()

    def _show_overview(self):
        data = self.overview
        self.overview_card.setVisible(bool(data.get("photos")) and not self.busy)
        if self.busy:
            self.detail_name.setText(tr("正在处理照片…"))
            self.detail_source.setText(tr("可以先浏览已完成的照片。"))
            return
        if not data.get("photos"):
            self.detail_name.setText(tr("尚未选择照片"))
            self.detail_source.setText(keys(tr("在照片库中点按照片查看详情；按住 Ctrl 可多选。")))
            return
        groups, left = data["groups"], data["open"]
        if not groups:
            title = tr("没有相似组")
        elif left:
            title = tr("选片进度") if data["started"] else tr("可以开始选片")
        else:
            title = tr("相似组已全部挑选")
        self.detail_name.setText(title)
        self.detail_source.setText(keys(tr("点按照片查看详情；按住 Ctrl 可多选。")))
        rows = self.overview_rows
        rows["photos"].value.setText(tr("{0} 张", data["photos"]))
        rows["groups"].value.setText(tr("{0} 组 · {1} 张", groups, data["grouped"]))
        rows["progress"].value.setText(tr("已完成 {0}/{1} 组", groups - left, groups))
        rows["marks"].value.setText(f"{data['keep']} / {data['review']} / {data['ignore']}")
        rows["groups"].setVisible(groups > 0)
        rows["progress"].setVisible(groups > 0)
        rows["marks"].setVisible(bool(data["keep"] or data["review"] or data["ignore"]))
        self.picking_button.setVisible(left > 0)
        self.picking_button.setText(tr("继续选片") if data["started"] else tr("开始选片"))
        texts = {
            "keep": tr("保留 {0} 张", data["keep"]) if data["keep"] else "",
            "review": tr("待检查 {0} 张", data["review"]) if data["review"] else "",
            "flagged": tr("质量提示 {0} 张", data["flagged"]) if data["flagged"] else "",
            "all": tr("所有照片"),
        }
        for key, link in self.overview_links.items():
            link.setText(texts[key])
            link.setVisible(bool(texts[key]))
        self.overview_note.setVisible(bool(groups and data["flagged"]))

    # ----- outgoing -----------------------------------------------------------------------
    def _rated(self, value: int):
        if not self._updating:
            self.rated.emit(value)

    def _marked(self, value: str):
        if not self._updating:
            self.marked.emit(value)

    def _note_changed(self):
        if not self._updating and self.active is not None:
            self.noteEdited.emit(self.note.toPlainText())

    def _subject_changed(self, *_):
        if self._updating or self.active is None:
            return
        primary = self.subject_primary.currentData()
        self.subject_action.setEnabled(primary == "人物")
        self._emit_subject({"primary": primary, "action": self.subject_action.currentData() if primary == "人物" else ""})

    def _emit_subject(self, value):
        if not self._updating and self.active is not None:
            self.subjectChosen.emit(value)

    def set_expert(self, shown: bool, notify: bool = False):
        self.expert_shown = shown
        self.expert_body.setVisible(shown)
        self.expert_toggle.setChecked(shown)
        if notify:
            self.expertToggled.emit(shown)

    def set_axes(self, shown: bool, notify: bool = False):
        """The axes that don't decide for this purpose stay folded until asked for."""
        self.other_axes.setVisible(shown)
        self.axes_toggle.setChecked(shown)
        if notify:
            self.axesToggled.emit(shown)

    # ----- incoming ---------------------------------------------------------------------------
    def set_compare_mode(self, comparing: bool):
        self.comparing = comparing
        self.roi_card.setVisible(comparing)

    def show_records(self, records: list[dict], active: dict | None):
        """``records`` receive rating/mark/subject changes; ``active`` supplies the details."""
        self._updating = True
        try:
            self.records = records
            self.active = active
            enabled = active is not None
            for widget in (self.rating, self.marks, self.subject_primary, self.note):
                widget.setEnabled(enabled)
            for card in self.cards:
                card.setVisible(enabled)
            if not active:
                self._show_overview()
                self.basis_card.hide()
                self.rating.set_value(0)
                self.marks.set_value("")
                self.selection_hint.clear()
                self.selection_hint.hide()
                self.detail_flags.clear()
                self.dismiss_button.hide()
                self.judging_card.hide()
                self.state_block.hide()
                self.histogram.set_values([])
                for row in self.metric_rows.values():
                    row.hide()
                self.detail_evidence.clear()
                self.subject_primary.setCurrentIndex(self.subject_primary.findData("待确认"))
                self.subject_action.setCurrentIndex(0)
                self.subject_action.setEnabled(False)
                self.subject_note.clear()
                self.subject_reset.hide()
                self.detail_metadata.clear()
                self.note.clear()
                return
            self.overview_card.hide()
            many = len(records) > 1
            self.detail_name.setText(tr("已选 {0} 张照片", len(records)) if many else Path(active["primary"]).name)
            source = tr("{0} · 分析来源：{1}", active['kind'], say(active.get('source', tr('未知'))))
            self.detail_source.setText((tr("详情显示：") + Path(active["primary"]).name + "\n" if many else "") + source)
            ratings = {r.get("rating", 0) for r in records}
            self.rating.set_value(active.get("rating", 0), mixed=len(ratings) > 1)
            marks = {r.get("mark", "") for r in records}
            self.marks.set_value(active.get("mark", "") if len(marks) == 1 else None)
            tags = {r.get("tags", "") for r in records}
            self.tags.setText((tags.pop() or tr("无")) if len(tags) == 1 else tr("多个值"))
            if len(marks) > 1:
                self.marks.index = -1
                self.marks.update()
            self.selection_hint.setVisible(many)
            self.selection_hint.setText(tr("评分、标记与主体修正将同时应用到所选照片。") if many else "")
            self._show_quality(active)
            self._show_basis(active)
            self._show_composition(active)
            self._show_judging(active, many)
            subject = effective_subject(active)
            self.subject_primary.setCurrentIndex(self.subject_primary.findData(subject["primary"]))
            if self.subject_action.findData(subject["action"]) < 0:
                self.subject_action.addItem(say(subject["action"]), subject["action"])
            self.subject_action.setCurrentIndex(self.subject_action.findData(subject["action"]))
            self.subject_action.setEnabled(subject["primary"] == "人物")
            automatic = active.get("subject") or {}
            overridden = active.get("subject_override") is not None
            origin = tr("人工修正") if overridden else tr("自动识别")
            if not overridden and automatic.get("main_source") == "af":
                origin += tr(" · 按相机对焦点选定")
            waiting = active.get("deferred") and not automatic and not overridden
            self.subject_note.setText(tr("后台分析还没有轮到这张照片，主体和相关提示稍后出现。") if waiting else (
                origin + (f" · {say(automatic['note'])}" if automatic.get("note") else "")))
            self.subject_reset.setVisible(overridden)
            metadata = [tr("{0}：{1}", say(k), v) for k, v in active.get("metadata", {}).items() if str(v).strip()]
            focus_point = af_summary(active)
            if focus_point:
                metadata.append(tr("相机对焦点：{0}", say(focus_point)))
            focus_distance = focus_summary(active)
            if focus_distance:
                metadata.append(tr("对焦距离：{0}", say(focus_distance)))
            self.detail_metadata.setText("\n".join(metadata) or tr("未读取到拍摄信息"))
            self.detail_metadata.setToolTip("\n".join(active["paths"]))
            self.note.setEnabled(not many)
            self.note.setPlainText(active.get("note", "") if not many else "")
            self.note.setPlaceholderText(tr("多选时不编辑备注") if many else tr("只保存在软件中，不写入照片…"))
        finally:
            self._updating = False

    def _show_quality(self, record: dict):
        a = record.get("analysis", {})
        messages = [FLAG_NAMES[k] for k in flagged(record)]
        dismissed = set(record.get("dismissed", []))
        peers = (lambda keys: self.peers(record, keys)) if self.peers else None
        items = [i for i in advise(record, peers) if i["key"] not in dismissed]
        covered = {i["category"] for i in items if i["level"] == "问题"}
        unexplained = [say(FLAG_NAMES[k]) for k in flagged(record) if CATEGORY_OF.get(k) not in covered]
        if record.get("error"):
            self.detail_flags.setProperty("role", "warning")
            self.detail_flags.setText(tr("无法读取：") + say(record["error"]))
        elif messages:
            self.detail_flags.setProperty("role", "warning")
            self.detail_flags.setText("\n".join(unexplained))
        else:
            self.detail_flags.setProperty("role", "secondary")
            self.detail_flags.setText(
                tr("本张质量提示已隐藏") if record.get("dismissed") else tr("暂无自动提示（不代表质量合格）")
            )
        self.detail_flags.style().unpolish(self.detail_flags)
        self.detail_flags.style().polish(self.detail_flags)
        # The findings below already say it; repeat only what they leave out.
        self.detail_flags.setVisible(bool(self.detail_flags.text()))
        self._show_advice(items)
        info = review_evidence(record)
        score = technical(record)
        parts = [tr("初筛参考 {0} / 100", score) if score is not None else tr("初筛参考待确认")]
        if info.get("detail") is not None:
            parts.append(tr("局部 {0:.1f}", info['detail']))
        if info.get("faces"):
            parts.append(tr("检出 {0} 张人脸", len(info['faces'])))
        if "angle" in info:
            parts.append(tr("主轴 {0:.1f}°", info['angle']))
        self.summary.setText(" · ".join(parts))
        self.summary.setToolTip(tr("工作台初筛用的快速参考：局部 50、全图 30、曝光 20，缺项重新分配。同一现象只扣一次。它不是照片的评价。"))
        has_flags = bool(messages or record.get("dismissed"))
        self.dismiss_button.setVisible(has_flags and len(self.records) <= 1)
        self.dismiss_button.setText(tr("恢复提示") if record.get("dismissed") else tr("隐藏提示"))
        self.histogram.set_values(a.get("luma_histogram", []))
        values = {
            "sharpness": f"{a.get('sharpness', 0):.1f}",
            "highlight": f"{a.get('highlight_ratio', 0):.1%}",
            "shadow": f"{a.get('shadow_ratio', 0):.1%}",
            "luma": f"{a.get('mean_luma', 0):.1f} / 255",
            "raw": f"{a['raw_highlight_ratio']:.2%}" if "raw_highlight_ratio" in a else "",
        }
        for key, row in self.metric_rows.items():
            row.value.setText(values[key])
            row.setVisible(bool(a) and bool(values[key]))
        evidence = [str(a.get("confidence", "")), str(a.get("sensor_note", ""))]
        evidence += record.get("warnings", [])
        if record["kind"] == "RAW＋JPEG":
            evidence.append(
                tr("RAW＋JPEG 按同目录同名关联，并排除已知 EXIF 冲突；信息缺失时无法确认同源。可单独核对 RAW。")
            )
        text = "\n".join(say(e) for e in evidence if e)
        self.detail_evidence.setText(text)
        self.detail_evidence.setVisible(bool(text))

    def _show_basis(self, record: dict):
        members = self.members(record) if self.members else []
        others = [m for m in members if m["id"] != record["id"]]
        intent = describe(record.get("_group"))
        self.intent.setText(tr("拍摄意图：") + say(intent) if intent else "")
        self.intent.setVisible(bool(intent))
        self.basis_card.setVisible(bool(others))
        if not others:
            return

        def value(photo, key):
            analysis = photo.get("analysis") or {}
            return None if photo.get("error") else analysis.get(key)

        lines = []
        # No narrow edges means nothing to measure, so such photos can't be ranked.
        measured = [value(m, "sharpness") for m in members
                    if value(m, "sharpness") and value(m, "focus_measurable") is not False]
        own = value(record, "sharpness")
        if own and value(record, "focus_measurable") is not False and len(measured) > 1:
            place = 1 + sum(v > own for v in measured)
            lines.append(tr("清晰度：本组第 {0}／{1}，仅供参考", place, len(measured)))
        else:
            lines.append(tr("清晰度：可比较的样本不足，未排序"))
        clean = sum(not flagged(m) for m in others)
        if own_flags := len(flagged(record)):
            lines.append(tr("质量提示：本张 {0} 项，同组另有 {1} 张没有提示", own_flags, clean) if clean
                         else tr("质量提示：本张 {0} 项，同组其他照片也都有提示", own_flags))
        elif clean < len(others):
            lines.append(tr("质量提示：本张没有，同组另有 {0} 张有提示", len(others) - clean))
        else:
            lines.append(tr("质量提示：整组都没有"))
        luma = [v for m in others if (v := value(m, "mean_luma")) is not None]
        if luma and value(record, "mean_luma") is not None:
            difference = value(record, "mean_luma") - median(luma)
            if abs(difference) >= 10:
                lines.append(tr("亮度：比同组中间值亮 {0:.0f}", difference) if difference > 0
                             else tr("亮度：比同组中间值暗 {0:.0f}", -difference))
        self.basis.setText("\n".join(lines))

    def _show_advice(self, items: list[dict]):
        _clear_layout(self.advice_layout)
        p = theme.current()
        for category in CATEGORIES:
            chosen = [i for i in items if i["category"] == category]
            if not chosen:
                continue
            name, role = CATEGORY_MARKS[category]
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(4)
            head = QHBoxLayout()
            head.setSpacing(6)
            mark = QLabel()
            mark.setPixmap(icon(name, role).pixmap(16, 16))
            head.addWidget(mark)
            title = label(say(category))
            problems = sum(i["level"] == "问题" for i in chosen)
            title.setStyleSheet(f"color: {getattr(p, role)}; font-weight: 600;")
            head.addWidget(title)
            head.addStretch()
            head.addWidget(label(tr("{0} 个问题", problems) if problems else tr("仅提示"), "caption"))
            column.addLayout(head)
            for item in chosen:
                column.addWidget(label(say(item["title"]), wrap=True, selectable=True))
                if item["suggestion"]:
                    column.addWidget(label(say(item["suggestion"]), "caption", wrap=True, selectable=True))
                if item["fix"]:
                    column.addWidget(label(say(item["fix"]), "caption", wrap=True))
            self.advice_layout.addWidget(block)
        self.advice.setVisible(bool(items))

    def _show_composition(self, record: dict):
        _clear_layout(self.composition_layout)
        data = record.get("composition") or {}
        if not data:
            self.composition_frame.setText(
                tr("后台分析中，构图稍后显示。") if record.get("deferred") else tr("尚未分析构图；重新扫描后显示。"))
            return
        frame = [say(part) for part in (data.get("aspect"), data.get("placement")) if part]
        if data.get("error"):
            frame.append(tr("构图分析失败：") + say(data["error"]))
        self.composition_frame.setText(" · ".join(frame))
        # Accent rather than the teal grid of the quality card's 构图 problems: this is no finding.
        colour = theme.current().accent
        for item in data.get("types", []):
            block = QWidget()
            block.setToolTip(say(COMPOSITION_EXPLAIN.get(item["key"], "")))
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(1)
            title = label(say(item["name"]))
            title.setStyleSheet(f"color: {colour}; font-weight: 600;")
            column.addWidget(title)
            column.addWidget(label(say(item["detail"]), "caption", wrap=True, selectable=True))
            self.composition_layout.addWidget(block)
        if not data.get("types") and not data.get("error"):
            self.composition_layout.addWidget(label(tr("未识别出典型构图类型。"), "caption", wrap=True))

    def _build_state(self, card: Card):
        """Delivery state and suggestion head the advice they are derived from."""
        self.state_block = QWidget()
        column = QVBoxLayout(self.state_block)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        state_row = QHBoxLayout()
        state_row.addWidget(label(tr("交付状态"), "secondary"))
        self.state_box = PopUpButton()
        self.state_box.setToolTip(tr("交付状态。程序只给出未见警告／待复核／修后复核；“通过”和“不符用途”由你确认。"))
        self.state_box.currentIndexChanged.connect(self._judgement_changed)
        state_row.addWidget(self.state_box, 1)
        column.addLayout(state_row)
        self.state_reason = label("", "caption", wrap=True, selectable=True)
        column.addWidget(self.state_reason)
        self.suggestion_block = QWidget()
        inner = QVBoxLayout(self.suggestion_block)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(2)
        row = QHBoxLayout()
        row.addWidget(label(tr("同组建议"), "secondary"))
        row.addStretch()
        self.suggestion = label("", "headline")
        row.addWidget(self.suggestion)
        inner.addLayout(row)
        self.suggestion_reason = label("", "caption", wrap=True, selectable=True)
        inner.addWidget(self.suggestion_reason)
        self.suggestion_block.setToolTip(
            tr("只在同组、同一用途内比较：重要轴都不差且至少一项更好才列为首选，其余并列保留。不设总分，也不会改动标记和星级。")
        )
        column.addWidget(self.suggestion_block)
        card.add(self.state_block)

    def _show_state(self, record: dict, result: dict, many: bool):
        self.state_box.clear()
        self.state_box.addItem(tr("自动：{0}", say(result["state_auto"])), None)
        for state in STATES:
            self.state_box.addItem(say(state), state)
        chosen = result["state"] if result["state_source"] == "人工" else None
        self.state_box.setCurrentIndex(max(0, self.state_box.findData(chosen)) if chosen else 0)
        self.state_box.setEnabled(not many)
        self.state_reason.setText(say(result["state_reason"]))
        colour = role(result)
        self.state_reason.setStyleSheet(f"color: {theme.text_colour(colour)};" if colour in ("orange", "red") else "")
        suggestion, reason = result.get("suggestion"), result.get("suggestion_reason", "")
        self.suggestion.setText(say(suggestion) if suggestion else "—")
        self.suggestion_reason.setText(say(reason))
        self.suggestion_block.setVisible(bool(self.members and len(self.members(record)) > 1 and reason))

    def _build_judging(self) -> Card:
        card = Card(tr("逐项评价"))
        card.title.setToolTip(say(STANDARD))
        task_row = QHBoxLayout()
        task_row.addWidget(label(tr("用途"), "secondary"))
        self.task_box = PopUpButton()
        self.task_box.addItem(tr("自动（按主体）"), "")
        for name in TASKS:
            self.task_box.addItem(say(name), name)
        self.task_box.setToolTip(tr("用途决定哪些轴重要。自动只是按主体猜测，选定用途后才给同组建议。各用途的记录分开保存。"))
        self.task_box.currentIndexChanged.connect(self._task_changed)
        task_row.addWidget(self.task_box, 1)
        card.add_layout(task_row)
        self.task_hint = label("", "caption", wrap=True, selectable=True)
        card.add(self.task_hint)

        self.metrics = card.add(Metrics(3))
        self.axis_rows: dict[str, QWidget] = {}
        self.axis_boxes: dict[str, GradeControl] = {}
        self.axis_names: dict[str, QLabel] = {}
        self.axis_cues: dict[str, QLabel] = {}
        self.axis_measures: dict[str, QLabel] = {}
        self.main_axes, self.other_axes = QWidget(), QWidget()
        for part in (self.main_axes, self.other_axes):
            column = QVBoxLayout(part)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(10)
        card.add(self.main_axes)
        self.axes_toggle = Disclosure()
        self.axes_toggle.clicked.connect(lambda shown: self.set_axes(shown, notify=True))
        card.add(self.axes_toggle)
        card.add(self.other_axes)
        for key, name, _, anchors in AXES:
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            row = QHBoxLayout()
            row.setSpacing(6)
            self.axis_names[key] = label(f"{key} {say(name)}", wrap=True)
            row.addWidget(self.axis_names[key], 1)
            box = GradeControl(f"{key} {say(name)}", UNKNOWN, NOT_APPLICABLE)
            box.tips = [*(f"{say(grade)}\n{text}" for grade, text in zip(GRADES, grade_texts(say(anchors)))),
                        tr("无法判断"), tr("不适用")]
            box.changed.connect(self._judgement_changed)
            row.addWidget(box)
            column.addLayout(row)
            self.axis_cues[key] = label("", "caption", wrap=True, selectable=True)
            self.axis_measures[key] = label("", "caption", wrap=True, selectable=True)
            column.addWidget(self.axis_cues[key])
            column.addWidget(self.axis_measures[key])
            self.axis_boxes[key], self.axis_rows[key] = box, block
        self.set_axes(False)
        card.add(label(tr("由你评 0–4，再点一次取消。? 无法判断，– 不适用。"), "caption", wrap=True))
        self.legacy_levels = label("", "caption", wrap=True, selectable=True)
        card.add(self.legacy_levels)
        self.judging_reset = link_button("")
        self.judging_reset.clicked.connect(self._reset_judgement)
        card.add(self.judging_reset)
        return card

    def _show_judging(self, record: dict, many: bool):
        result = self.scores(record) if self.scores else judge(record, self.task)
        name = self.judged_task = result["task"]
        own = entries(record, name)
        self.state_block.setVisible(not record.get("error"))
        self._show_state(record, result, many)
        self.judging_card.setVisible(self.judging and bool(result["axes"]))
        self.task_box.setCurrentIndex(max(0, self.task_box.findData(self.task)))
        hint = "" if result["declared"] else tr("按主体猜测：{0}", say(name)) + "\n"
        self.task_hint.setText(hint + tr("先看：{0}", say(TASKS[name].look)) + "\n"
                               + tr("别误判：{0}", say(TASKS[name].beware)))
        members = self.members(record) if self.members else []
        self._show_figures(record, members, result)
        measured = measurements(record, members) if self.judging else {}
        important = [axis["key"] for axis in result["axes"] if axis["important"]]
        for key in KEYS if result["axes"] else ():
            part = self.main_axes if key in important else self.other_axes
            part.layout().addWidget(self.axis_rows[key])  # again in order: the purpose decides where it goes
        for axis in result["axes"]:
            key, box = axis["key"], self.axis_boxes[axis["key"]]
            measure = measured.get(key)
            self.axis_names[key].setToolTip("\n".join(filter(None, (
                say(axis["ask"]), say(axis["cue"]) if axis["signal"] != "concern" else "",
                say(measure.note) if measure else ""))))
            box.set_value(own.get(key))
            box.setEnabled(not many)
            self.axis_cues[key].setText(say(axis["cue"]))
            self.axis_cues[key].setStyleSheet(f"color: {theme.text_colour('orange')};")
            self.axis_cues[key].setVisible(axis["signal"] == "concern")
            # Without a figure, an axis that decides says what it asks.
            text = say(measure.text) if measure else say(axis["ask"]) if axis["important"] else ""
            self.axis_measures[key].setText(text)
            self.axis_measures[key].setVisible(bool(text))
        self.main_axes.setVisible(bool(important))
        others = [axis for axis in result["axes"] if not axis["important"]]
        graded = sum(axis["source"] == "人工" for axis in others)
        concerns = sum(axis["signal"] == "concern" for axis in others)
        self.axes_toggle.setText(" · ".join([
            tr("其他 {0} 项", len(others)), *([tr("已评 {0}", graded)] if graded else []),
            *([tr("{0} 处疑点", concerns)] if concerns else [])]))
        old = legacy(record)
        self.legacy_levels.setText(
            tr("旧标准（试行稿）记录：{0}。量尺不同，不换算。", " ".join(f"{k}{v}" for k, v in old.items())) if old else "")
        self.legacy_levels.setVisible(bool(old))
        graded = any(key in own for key in self.axis_boxes)
        self.judging_reset.setText(tr("清除评价") if graded else tr("清除旧记录"))
        self.judging_reset.setToolTip(tr("清除这个用途下的档位，其他用途的不变") if graded else tr("清除旧标准的 A–F 档"))
        self.judging_reset.setVisible((graded or bool(old)) and not many)

    def _show_figures(self, record: dict, members: list[dict], result: dict):
        count, pairs = attained(result), standing(record, members, result)
        figures = []
        if count.asked:
            figures += [
                (f"{count.met if count.graded else '–'}/{count.asked}", tr("重要轴达成"), tr("这个用途的重要轴里，你评为 3 或 4 的有几项。只计数，不加权，也不折算成百分制。")),
                (f"{count.graded}/{count.asked}", tr("已评"), tr("重要轴评完后，才与同组照片比较。")),
            ]
        if pairs and pairs.won + pairs.lost + pairs.tied:
            figures.append((tr("{0} 胜 {1} 负", pairs.won, pairs.lost), tr("同组两两比较"), tr(
                "重要轴都不差且至少一项更好才算胜。持平 {0} 张，各有长短或还不能比较 {1} 张。", pairs.tied, pairs.open)))
        self.metrics.set_values(figures)

    def _task_changed(self):
        if not self._updating:
            self.taskChanged.emit(self.task_box.currentData() or "")

    def _judgement_changed(self):
        if self._updating or self.active is None:
            return
        # Entries are read from the record: the boxes only exist once the photo has been analysed.
        own = {k: v for k, v in entries(self.active, self.judged_task).items() if k != "scale"}
        sender = self.sender()
        for key, box in self.axis_boxes.items():
            if sender is box:
                own.pop(key, None)
                if box.value() is not None:
                    own[key] = box.value()
        if sender is self.state_box:
            own.pop("state", None)
            if self.state_box.currentData():
                own["state"] = self.state_box.currentData()
            elif (self.active.get("judgement") or {}).get("state"):
                own["state"] = ""  # back to automatic, also where an earlier standard had set a state
        self.judgementEdited.emit(with_entries(self.active, self.judged_task, own))

    def _reset_judgement(self):
        """Clears the grades for this task; once there are none, the levels of the earlier standards."""
        if self.active is None:
            return
        own = {k: v for k, v in entries(self.active, self.judged_task).items() if k != "scale"}
        if any(key in own for key in self.axis_boxes):
            state = {k: v for k, v in own.items() if k == "state"}
            self.judgementEdited.emit(with_entries(self.active, self.judged_task, state))
        else:
            old = legacy(self.active)
            self.judgementEdited.emit({k: v for k, v in self.active["judgement"].items() if k not in old})

    def set_roi_text(self, text: str):
        self.roi_result.setText(text)


def advice_text(items: list[dict]) -> str:
    """Findings as plain text: a heading per category, then "• title" and "  fix · suggestion"."""
    lines: list[str] = []
    for category in CATEGORIES:
        chosen = [i for i in items if i["category"] == category]
        if not chosen:
            continue
        lines.append(f"{category}")
        for item in chosen:
            lines.append(("• " if item["level"] == "问题" else "◦ ") + item["title"])
            detail = " · ".join(part for part in (item["fix"], item["suggestion"]) if part)
            if detail:
                lines.append("   " + detail)
    return "\n".join(lines)


def mark_name(mark: str) -> str:
    return MARKS.get(mark, tr("未标记"))
