"""Right-hand inspector: rating, marks, quality hints, subject correction, EXIF and notes."""

from __future__ import annotations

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
    GENRES,
    LEVELS,
    MEASURED,
    STANDARD,
    STATES,
    judge,
    technical_label,
    usability_label,
    usability_order,
    usability_role,
)
from .library import FLAG_NAMES, effective_subject, flagged
from .models import MARKS
from .review import evidence as review_evidence
from .review import technical
from .subjects import ACTIONS, SUBJECTS
from .widgets import (
    Card,
    ElidedLabel,
    Histogram,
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
    genreChanged = Signal(str)  # "" for automatic (by subject)
    pickingRequested = Signal()  # overview: start or continue with the similar groups
    viewRequested = Signal(str)  # overview: a sidebar view
    expertToggled = Signal(bool)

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

        # Set by the window: technical score shown (toolbar toggle), the chosen genre ("" = by
        # subject) and the library's cached judge().
        self.judging = False
        self.genre = ""
        self.scores = None

        quality = Card(tr("选片建议"))
        quality.title.setToolTip(tr("由程序自动给出，供挑选时参考，不会改变你的标记和星级。"))
        self._build_usability(quality)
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
        self.dismiss_button = link_button(tr("隐藏本张质量提示"))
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
        self.expert_toggle = link_button("", tr("初筛参考分、直方图、清晰度和曝光测量值，以及判断依据"))
        self.expert_toggle.clicked.connect(lambda: self.set_expert(not self.expert_shown, notify=True))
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
        self.judging_card = self._build_judging()
        layout.addWidget(self.judging_card)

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
        self.subject_reset = link_button(tr("恢复自动识别"))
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
            box.setMinimumWidth(136 if box.property("score") else 90)  # shrink rather than push the cards out of the panel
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
            "keep": tr("查看保留候选 {0} 张", data["keep"]) if data["keep"] else "",
            "review": tr("复核待检查 {0} 张", data["review"]) if data["review"] else "",
            "flagged": tr("查看质量提示 {0} 张", data["flagged"]) if data["flagged"] else "",
            "all": tr("浏览全部照片"),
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
        self.expert_toggle.setText(tr("隐藏专业数据") if shown else tr("显示专业数据"))
        if notify:
            self.expertToggled.emit(shown)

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
                self.usability_row.hide()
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
        self.summary.setToolTip(tr("工作台初筛用的快速参考：局部 50、全图 30、曝光 20，缺项重新分配。评价照片请看可用度和技术评分。"))
        has_flags = bool(messages or record.get("dismissed"))
        self.dismiss_button.setVisible(has_flags and len(self.records) <= 1)
        self.dismiss_button.setText(tr("恢复自动质量提示") if record.get("dismissed") else tr("隐藏本张质量提示"))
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
        if self.scores:
            scored = [(usability_order(result), m) for m in members if (result := self.scores(m))["usability"] is not None]
            own_order = next((order for order, m in scored if m["id"] == record["id"]), None)
            if own_order is not None and len(scored) > 1:
                place = 1 + sum(order < own_order for order, _ in scored)
                text = tr("可用度：本组第 {0}／{1}", place, len(scored))
                if place > 1:
                    best = min(scored, key=lambda item: item[0])[1]
                    text += tr("，最高的是 {0}（{1}）", Path(best["primary"]).name, usability_label(self.scores(best)))
                lines.append(text)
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

    def _build_usability(self, card: Card):
        """The first score heads the advice it is derived from."""
        row = QHBoxLayout()
        title = label(tr("可用度"), "secondary")
        row.addWidget(title)
        row.addStretch()
        self.usability_value = label("", "headline")
        row.addWidget(self.usability_value)
        self.usability_row = QWidget()
        column = QVBoxLayout(self.usability_row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(row)
        self.usability_text = label("", wrap=True, selectable=True)
        column.addWidget(self.usability_text)
        tip = tr("这张照片能不能用、要花多少功夫：从 100 分起，按下面的问题扣分，同类问题主要计最严重的一项。"
                 "带“≈”表示有内容需要你先查证。")
        self.usability_row.setToolTip(tip)
        state_row = QHBoxLayout()
        state_row.addWidget(label(tr("交付状态"), "secondary"))
        self.state_box = PopUpButton()
        self.state_box.setToolTip(tr("交付状态。程序只给出通过／待复核／修后复核；“不符用途”须人工确认。"))
        self.state_box.currentIndexChanged.connect(self._judgement_changed)
        state_row.addWidget(self.state_box, 1)
        column.addLayout(state_row)
        self.state_reason = label("", "caption", wrap=True, selectable=True)
        column.addWidget(self.state_reason)
        card.add(self.usability_row)

    def _show_usability(self, record: dict, result: dict, many: bool):
        score = result["usability"]
        self.usability_value.setText(usability_label(result) + (" / 100" if score is not None else ""))
        role = usability_role(result)
        self.usability_value.setStyleSheet(f"color: {getattr(theme.current(), role)};" if role else "")
        text = say(result["usable"]) if score is not None else ""
        if result["costs"]:
            text += " · " + tr("、").join(f"{say(kind)} −{cost}%" for kind, cost in result["costs"][:3])
        self.usability_text.setText(text)
        self.usability_text.setVisible(bool(text))
        manual = record.get("judgement") or {}
        automatic = result["state"] if result["state_source"] == "自动" else None
        self.state_box.clear()
        self.state_box.addItem(tr("自动：{0}", say(automatic)) if automatic else tr("自动"), None)
        for state in STATES:
            self.state_box.addItem(say(state), state)
        self.state_box.setCurrentIndex(max(0, self.state_box.findData(manual["state"])) if manual.get("state") else 0)
        self.state_box.setEnabled(not many)
        self.state_reason.setText(say(result["state_reason"]))

    def _build_judging(self) -> Card:
        card = Card(tr("技术评分"))
        card.title.setToolTip(say(STANDARD) + tr("：评审项目参照 PSA、PPA 和 Audubon 的公开说明，测量方法参照公开论文。"
                                                 "刻度是本软件的试行设计，不等于任何赛事的得分。"))
        score_row = QHBoxLayout()
        self.score_tier = label("", wrap=True)
        score_row.addWidget(self.score_tier, 1)
        self.score_value = label("", "headline")
        score_row.addWidget(self.score_value)
        card.add_layout(score_row)
        self.score_note = card.add(label("", "caption", wrap=True, selectable=True))
        genre_row = QHBoxLayout()
        genre_row.addWidget(label(tr("用途"), "secondary"))
        self.genre_box = PopUpButton()
        self.genre_box.addItem(tr("自动（按主体）"), "")
        for name in GENRES:
            self.genre_box.addItem(say(name), name)
        self.genre_box.setToolTip(tr("决定各项权重。自动：飞机按航空摄影，动物按鸟类及动物，其余按通用摄影。"))
        self.genre_box.currentIndexChanged.connect(self._genre_changed)
        genre_row.addWidget(self.genre_box, 1)
        card.add_layout(genre_row)
        self.axis_boxes: dict[str, QComboBox] = {}
        self.axis_details: dict[str, QLabel] = {}
        for key, name, hint in AXES:
            if key == "E":
                self.overall_text = card.add(label("", "caption", wrap=True))
            block = QVBoxLayout()
            block.setSpacing(2)
            row = QHBoxLayout()
            text = label(f"{key} {say(name)}", wrap=True)
            text.setToolTip(say(hint))
            row.addWidget(text, 1)
            box = PopUpButton()
            box.setMinimumContentsLength(7)
            box.setProperty("score", True)
            box.currentIndexChanged.connect(self._judgement_changed)
            row.addWidget(box)
            self.axis_boxes[key] = box
            block.addLayout(row)
            self.axis_details[key] = label("", "caption", wrap=True, selectable=True)
            block.addWidget(self.axis_details[key])
            card.add_layout(block)
        self.judging_reset = link_button(tr("清除我的评分"))
        self.judging_reset.clicked.connect(self._clear_axes)
        card.add(self.judging_reset)
        return card

    def _show_judging(self, record: dict, many: bool):
        result = self.scores(record) if self.scores else judge(record, self.genre)
        self.usability_row.setVisible(not record.get("error"))
        self._show_usability(record, result, many)
        self.judging_card.setVisible(self.judging and bool(result["axes"]))
        if not self.judging or not result["axes"]:
            return
        manual = record.get("judgement") or {}
        self.genre_box.setCurrentIndex(max(0, self.genre_box.findData(self.genre)))
        self.score_value.setText(technical_label(result) + " / 100")
        self.score_tier.setText(say(result["tier"]))
        notes = [say(result["genre"])]
        if result["missing"]:
            notes.append(tr("按 {0}／{1} 项计算", len(MEASURED) - len(result["missing"]), len(MEASURED)))
        if result["limited"]:
            notes.append(tr("{0}严重不足，总分最高 59", say(result["limited"])))
        self.score_note.setText(" · ".join(notes))
        self.overall_text.setText(
            tr("加上你评的两项，综合 {0:.1f} / 100", result["overall"]) if result["overall"] is not None
            else tr("以下两项程序无法判断，不计入技术评分。两项都评后显示综合分。"))
        for axis in result["axes"]:
            key, box, automatic = axis["key"], self.axis_boxes[axis["key"]], axis["auto"]
            box.clear()
            box.addItem(tr("自动：{0}", f"{automatic:.0f}") if automatic is not None else
                        tr("待核实") if key in MEASURED else tr("未评"), None)
            for level, text in enumerate(LEVELS):
                box.addItem(say(text), level)
            chosen = manual.get(key)
            box.setCurrentIndex(chosen + 1 if isinstance(chosen, int) else 0)
            box.setToolTip(tr("权重 {0}% · {1}", axis["weight"], say(axis["hint"])))
            box.setEnabled(not many)
            lines = [say(axis["note"])] if axis["note"] and key in MEASURED else []
            lines += [f"{say(part['name'])} {part['value']:.0f} · {say(part['text'])}" for part in axis["parts"]]
            self.axis_details[key].setText("\n".join(lines))
            self.axis_details[key].setVisible(bool(lines))
        self.judging_reset.setVisible(any(key in manual for key in self.axis_boxes) and not many)

    def _clear_axes(self):
        if self.active is not None:
            kept = {k: v for k, v in (self.active.get("judgement") or {}).items() if k not in self.axis_boxes}
            self.judgementEdited.emit(kept)

    def _genre_changed(self):
        if not self._updating:
            self.genreChanged.emit(self.genre_box.currentData() or "")

    def _judgement_changed(self):
        if self._updating or self.active is None:
            return
        value = {k: v for k, v in (self.active.get("judgement") or {}).items() if k == "genre"}
        if self.state_box.currentData():
            value["state"] = self.state_box.currentData()
        for key, box in self.axis_boxes.items():
            if box.currentData() is not None:
                value[key] = box.currentData()
        self.judgementEdited.emit(value)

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
