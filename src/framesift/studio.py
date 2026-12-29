"""Offline culling queues and full-pixel contact sheets."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .decoder import decode_asset
from .desktop import keys
from .i18n import say, tr
from .library import FLAG_NAMES, effective_subject, flagged, observations
from .models import MARKS, from_record
from .review import detail, evidence, faces, heat, likeness, pixels, technical, track
from .viewer import pil_to_qimage
from .widgets import NumberField, PopUpButton, SearchField, button, label


def chronology(record):
    return (record.get("metadata", {}).get("拍摄时间", ""), record["primary"].casefold())


def candidates(records, groups, anchor, mode, limit, threshold, weights):
    def rank(r):
        score = technical(r, weights)
        return (
            r.get("mark") == "ignore",
            observations(r, confirmed=True),
            -(score if score is not None else -1),
            chronology(r),
        )

    available = {r["id"]: r for r in records if not r.get("error")}
    if mode == "best":
        assigned = set()
        for n, ids in enumerate(groups, 1):
            group = [available[i] for i in ids if i in available]
            assigned.update(ids)
            good = [r for r in group if r.get("mark") != "ignore" and technical(r, weights) is not None]
            # Bracketed frames complete each other, so none of them stands for the rest.
            bracketed = any((r.get("_group") or {}).get("bracket") is not None for r in group)
            for r in sorted(good, key=rank)[:None if bracketed else limit]:
                yield r, tr("组 {0} · 共 {1} 张", n, len(group))
        for i, r in available.items():
            if i not in assigned and r.get("mark") != "ignore":
                yield r, tr("单张")
        return
    if mode in ("colour", "pose", "plane"):
        kind = "飞机" if mode == "plane" else "人物"
        pool = [
            r
            for r in available.values()
            if effective_subject(r)["primary"] == kind and evidence(r).get("shape")
        ]
        if anchor:
            distances = [(likeness(anchor, r, mode), r) for r in pool]
            close = [(v, r) for v, r in distances if v is not None and v <= threshold]
            for v, r in sorted(close, key=lambda pair: (pair[0], rank(pair[1]))):
                yield r, tr("差异 {0:.3f}", max(0, v))
        else:
            clusters = []
            for r in sorted(pool, key=chronology):
                for group in clusters:
                    distance = likeness(group[0], r, mode)
                    if distance is not None and distance <= threshold:
                        group.append(r)
                        break
                else:
                    clusters.append([r])
            for n, group in enumerate(clusters, 1):
                for r in sorted(group, key=rank)[:limit]:
                    yield r, tr("簇 {0} · 共 {1} 张", n, len(group))
        return
    if mode == "timeline":
        for r in sorted(available.values(), key=chronology):
            if effective_subject(r)["primary"] == "飞机":
                yield r, r.get("metadata", {}).get("拍摄时间", tr("按文件名"))
        return
    for r in sorted(available.values(), key=rank):
        if mode == "faces" and not (evidence(r).get("faces") or "missing" in flagged(r)):
            continue
        if mode == "issues" and not flagged(r):
            continue
        yield r, say((r.get("subject") or {}).get("action", "") or effective_subject(r)["primary"])


class Studio(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        selected = main.selected_records()
        self.anchor = selected[0] if len(selected) == 1 else None
        self.setWindowTitle(tr("选片工作台 · 本地分析"))
        self.resize(1150, 735)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        # What to show, and search.
        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.mode = PopUpButton()
        for key, text in (
            ("best", tr("每组优选")),
            ("all", tr("全部照片")),
            ("issues", tr("缺陷复核")),
            ("faces", tr("人脸检查")),
            ("colour", tr("跨时段 · 服装外观")),
            ("pose", tr("跨时段 · 外观与动作")),
            ("plane", tr("飞机 · 相近角度")),
            ("timeline", tr("飞机 · 拍摄时间轴")),
        ):
            self.mode.addItem(text, key)
        controls.addWidget(self.mode)
        self.scope = PopUpButton()
        self.scope.addItem(tr("全库分组"))
        if self.anchor:
            self.scope.addItem(tr("相似于 ") + Path(self.anchor["primary"]).name)
            self.scope.setCurrentIndex(1)
        controls.addWidget(self.scope)
        controls.addStretch(1)
        self.query = SearchField(tr("文件名或自定义标签"))
        self.query.setMinimumWidth(240)
        controls.addWidget(self.query)
        layout.addLayout(controls)

        # Narrow it down: warnings on the left, amounts on the right.
        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.first = PopUpButton()
        self.second = PopUpButton()
        self.operator = PopUpButton()
        self.operator.addItems([tr("且"), tr("或"), tr("排除")])
        for box in [self.first, self.second]:
            box.addItem(tr("不限提示"), "")
            for key, name in FLAG_NAMES.items():
                box.addItem(say(name), key)
            box.setSizeAdjustPolicy(PopUpButton.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            box.view().setTextElideMode(Qt.TextElideMode.ElideNone)
        for box in (self.first, self.operator, self.second):
            filters.addWidget(box)
            box.currentIndexChanged.connect(self.refresh)
        filters.addStretch(1)
        filters.addWidget(label(tr("每组前"), "caption"))
        self.limit = NumberField()
        self.limit.setRange(1, 20)
        self.limit.setFixedWidth(60)
        filters.addWidget(self.limit)
        filters.addSpacing(8)
        filters.addWidget(label(tr("容差"), "caption"))
        self.tolerance = QSlider(Qt.Orientation.Horizontal)
        self.tolerance.setRange(1, 90)
        self.tolerance.setValue(24)
        self.tolerance.setFixedWidth(140)
        filters.addWidget(self.tolerance)
        layout.addLayout(filters)

        tuning = QHBoxLayout()
        tuning.setSpacing(8)
        self.status = label("", "secondary", wrap=True)
        tuning.addWidget(self.status, 1)
        tuning.addWidget(label(tr("评分权重"), "caption"))
        self.weights = []
        weights = main.store.get_setting("studio_weights", [50, 30, 20])
        for title, value in zip([tr("局部细节"), tr("全图清晰度"), tr("曝光")], weights):
            tuning.addWidget(label(title, "caption"))
            box = NumberField()
            box.setRange(0, 100)
            box.setFixedWidth(66)
            box.setValue(value)
            box.setToolTip(tr("分数仅供参考，权重只影响此工作台"))
            self.weights.append(box)
            tuning.addWidget(box)
        layout.addLayout(tuning)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            [tr("照片"), tr("分组 / 差异"), tr("初筛分"), tr("人脸"), tr("占比 / 主轴"), tr("星级 / 标记"), tr("复核提示"), tr("自定义标签")]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(68)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setIconSize(QSize(82, 62))
        for i, width in enumerate((215, 150, 65, 55, 110, 105, 190, 130)):
            self.table.setColumnWidth(i, width)
        layout.addWidget(self.table, 1)
        layout.addWidget(
            label(
                keys(tr("按住 Ctrl 或 Shift 多选。"))
                + tr("无参照片时按外观或轮廓分组，差异越小越接近。主轴为二维估计，非实际航向。"),
                "caption",
                wrap=True,
            )
        )
        bar = QHBoxLayout()
        for name, handler in [
            (tr("保留"), lambda: self.mark("keep")),
            (tr("待检查"), lambda: self.mark("review")),
            (tr("忽略"), lambda: self.mark("ignore")),
            (tr("标签…"), self.tag),
        ]:
            btn = button(name)
            btn.clicked.connect(handler)
            bar.addWidget(btn)
        self.stars = PopUpButton()
        self.stars.addItems([tr("清除星级")] + ["★" * n for n in range(1, 6)])
        bar.addWidget(self.stars)
        rate = button(tr("应用评分"))
        rate.clicked.connect(self.rate)
        bar.setSpacing(8)
        bar.addWidget(rate)
        bar.addStretch()
        compare = button(tr("对比所选"), "compare", accent=True)
        compare.clicked.connect(self.compare)
        bar.addWidget(compare)
        layout.addLayout(bar)
        self.table.doubleClicked.connect(self.compare)
        for box in (self.mode, self.scope):
            box.currentIndexChanged.connect(self.refresh)
        self.limit.valueChanged.connect(self.refresh)
        for weight in self.weights:
            weight.valueChanged.connect(self.refresh)
        self.tolerance.valueChanged.connect(self.refresh)
        self.query.textChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        mode = self.mode.currentData()
        match = mode in ("pose", "colour", "plane")
        self.scope.setEnabled(match and self.anchor is not None)
        self.tolerance.setEnabled(match)
        anchor = self.anchor if self.scope.currentIndex() == 1 else None
        self.limit.setEnabled(mode == "best" or (match and not anchor))
        weights = [b.value() for b in self.weights]
        self.main.store.set_setting("studio_weights", weights)
        rows = candidates(
            self.main.records,
            self.main.groups,
            anchor,
            mode,
            self.limit.value(),
            self.tolerance.value() / 100,
            weights,
        )
        query = self.query.text().strip().casefold()
        self.rows = [
            (r, desc) for r, desc in rows if query in (r["primary"] + " " + r.get("tags", "")).casefold()
        ]
        first, second = self.first.currentData(), self.second.currentData()

        def matches(r):
            flags = flagged(r)
            if not second:
                return not first or first in flags
            if self.operator.currentIndex() == 2:
                return (not first or first in flags) and second not in flags
            if not first:
                return second in flags
            if self.operator.currentIndex() == 1:
                return first in flags or second in flags
            return first in flags and second in flags

        self.rows = [(r, desc) for r, desc in self.rows if matches(r)]
        self.table.clearSelection()
        self.table.setRowCount(len(self.rows))
        for i, (r, desc) in enumerate(self.rows):
            info = evidence(r)
            area = f"{info['area']:.1%}" if "area" in info else ""
            if "angle" in info:
                area += f" / {info['angle']:.1f}°"
            score = technical(r, weights)
            values = [
                Path(r["primary"]).name,
                desc,
                str(score) if score is not None else "—",
                str(len(info.get("faces", []))) if info else "—",
                area,
                ("★" * r.get("rating", 0) + " " + say(MARKS.get(r.get("mark") or "", ""))).strip(),
                " · ".join(say(FLAG_NAMES[k]) for k in flagged(r)),
                r.get("tags", ""),
            ]
            for j, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text if j else r["primary"])
                if j == 0 and r.get("thumbnail"):
                    item.setIcon(QIcon(r["thumbnail"]))
                self.table.setItem(i, j, item)
        self.status.setText(
            tr("{0} 张照片", len(self.rows))
            if self.rows
            else tr("无结果。检查参照主体、容差或先在扫描选项中识别主体。")
        )

    def selected(self):
        return [
            self.rows[i.row()][0]
            for i in sorted(self.table.selectionModel().selectedRows(), key=lambda x: x.row())
        ]

    def mark(self, mark):
        if self.selected():
            self.main.mark_selected(mark, self.selected())
            self.refresh()

    def tag(self):
        if self.selected():
            self.main.edit_tags(self.selected())
            self.refresh()

    def rate(self):
        if self.selected():
            self.main.rate_selected(self.stars.currentIndex(), self.selected())
            self.refresh()

    def compare(self, *_):
        values = self.selected()
        if not values:
            self.status.setText(tr("请先选择照片"))
            return
        self.accept()
        self.main._compare_section = None
        self.main.open_compare(values[:4], [r["id"] for r in values], self.mode.currentText())


def find_patch(anchor, box, pool, cancel):
    """Search across capture times using normalized patch correlation in thumbnails."""
    with Image.open(anchor["thumbnail"]) as im:
        source = np.asarray(im.convert("RGB"))
    found = []
    for r in pool:
        if cancel.is_set():
            return []
        if r["id"] == anchor["id"] or r.get("error") or not r.get("thumbnail"):
            continue
        try:
            with Image.open(r["thumbnail"]) as im:
                target = np.asarray(im.convert("RGB"))
            match = track(source, target, box)
            if match:
                a = cv2.resize(pixels(source, box), (48, 48)).astype(float)
                b = cv2.resize(pixels(target, match), (48, 48)).astype(float)
                found.append((float(np.abs(a - b).mean()), r["id"]))
        except (OSError, cv2.error):
            continue
    return [i for _, i in sorted(found)]


def crop_sheet(records, mode, box, cancel):
    output = []
    source = None
    for record in records:
        if cancel.is_set():
            break
        try:
            image = decode_asset(from_record(record), full=True).image
            rgb = np.asarray(image.convert("RGB"))
            info = evidence(record)
            crops = []
            if mode == "track":
                preview = image.convert("RGB")
                preview.thumbnail((1600, 1600))
                preview = np.asarray(preview)
                if source is None:
                    source = preview
                    region = box
                else:
                    region = track(source, preview, box)
                if region is not None:
                    crops.append((region, tr("参照") if record is records[0] else tr("跟踪候选")))
            elif mode == "faces":
                # Repeat detection on a larger image for small faces in group shots.
                larger = image.convert("RGB")
                larger.thumbnail((3200, 3200))
                found = faces(np.asarray(larger))
                if len(found) < len(info.get("faces", [])):
                    found = info["faces"]
                for n, f in enumerate(found, 1):
                    crops.append((f["box"], tr("脸 {0} · {1}", n, say(f['state']))))
            elif mode == "focus":
                for candidate in info.get("bird_candidates", []):
                    crops.append((candidate, tr("鸟眼待查 · 暗圆斑")))
                for n, target in enumerate(info.get("targets", []), 1):
                    title = tr("机身端部") if "angle" in info else tr("眼部候选")
                    crops.append((target, f"{title} {n}"))
                if not crops:
                    for f in info.get("faces", []):
                        crops.extend((eye["box"], tr("眼部候选")) for eye in f["eyes"])
                if not crops and "box" in info:
                    crops.append((info["box"], tr("主体 · 未定位关键点")))
            elif mode == "align":
                crops.append((info.get("box", [0, 0, 1, 1]), tr("主体") if "box" in info else tr("整图")))
            if not crops:
                output.append((record, tr("未可靠匹配，请手动框选"), None, None))
            for bounds, title in crops:
                patch = pixels(rgb, bounds)
                score = detail(patch)
                # Keep a native centre tile for inspection and a bounded overview for alignment.
                ph, pw = patch.shape[:2]
                tile = patch[
                    max(0, ph // 2 - 300) : ph // 2 + 300, max(0, pw // 2 - 400) : pw // 2 + 400
                ].copy()
                scale = min(1, 900 / max(pw, ph))
                small = cv2.resize(
                    patch,
                    (max(1, round(pw * scale)), max(1, round(ph * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                output.append((record, title, score, (small, tile)))
        except Exception as exc:
            output.append((record, tr("读取失败 · {0}", say(str(exc))), None, None))
            if mode == "track" and record is records[0]:
                break
    return output


def align(reference, target):
    h, w = reference.shape[:2]
    resized = cv2.resize(target, (w, h))
    if min(w, h) < 48:
        return resized, tr("仅尺寸对齐")
    orb = cv2.ORB_create(1200, edgeThreshold=10)
    a, da = orb.detectAndCompute(reference, None)
    b, db = orb.detectAndCompute(resized, None)
    if da is not None and db is not None:
        pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(db, da, k=2)
        good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
        if len(good) >= 7:
            origin = np.float32([b[m.queryIdx].pt for m in good])
            dest = np.float32([a[m.trainIdx].pt for m in good])
            matrix, mask = cv2.estimateAffinePartial2D(origin, dest)
            if (
                matrix is not None
                and mask.sum() >= max(6, len(good) * 0.45)
                and 0.65 < np.linalg.norm(matrix[0, :2]) < 1.5
            ):
                return cv2.warpAffine(resized, matrix, (w, h)), tr("特征对齐")
    return resized, tr("仅尺寸对齐")


def pixmap(rgb):
    return QPixmap.fromImage(pil_to_qimage(Image.fromarray(rgb)))


class Sheet(QDialog):
    def __init__(self, parent, data, mode):
        super().__init__(parent)
        self.setWindowTitle(
            tr("原始像素复核 · ")
            + {"track": tr("框选跟踪"), "faces": tr("合照人脸"), "focus": tr("关键区域"), "align": tr("主体对齐")}[mode]
        )
        self.resize(1100, 730)
        self.data = data
        self.reference = next((i for i, row in enumerate(data) if row[3]), 0)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.blink)
        self.finished.connect(lambda _: self.timer.stop())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        bar = QHBoxLayout()
        self.kind = PopUpButton()
        self.kind.addItems([tr("完整区域"), tr("100% 中心裁片"), tr("细节热力图"), tr("对齐闪烁"), tr("对齐差异")])
        self.kind.currentIndexChanged.connect(self.show_current)
        bar.addWidget(self.kind)
        ref = button(tr("设为参照"))
        ref.clicked.connect(self.set_reference)
        bar.addWidget(ref)
        self.status = label("", "secondary", wrap=True)
        bar.addWidget(self.status, 1)
        layout.addLayout(bar)
        split = QSplitter()
        self.list = QListWidget()
        self.list.setMinimumWidth(190)
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setIconSize(QSize(132, 112))
        self.list.setGridSize(QSize(165, 180))
        self.list.setWordWrap(True)
        scores = [score for _, _, score, _ in data if score is not None]
        for r, title, score, images in data:
            name = Path(r["primary"]).name
            metric = tr("细节 {0:.1f}", score) if score is not None else tr("证据不足")
            if score is not None and score == max(scores) and mode == "track":
                metric += " ★"
            item = QListWidgetItem(f"{name[:19]}\n{title}\n{metric}")
            if images:
                item.setIcon(QIcon(pixmap(images[0])))
            item.setToolTip(name + " · " + title)
            self.list.addItem(item)
        split.addWidget(self.list)
        self.canvas = QLabel()
        from PySide6.QtWidgets import QSizePolicy

        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.canvas.setMinimumSize(200, 200)
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setStyleSheet("background:#15171b;color:#eee;border-radius:8px")
        split.addWidget(self.canvas)
        split.setSizes([420, 640])
        layout.addWidget(split, 1)
        layout.addWidget(
            label(
                tr("选择左侧裁片查看。闪烁与差异以参照为基准，亮度和背景也会影响结果。细节分仅在同一内容、相近尺度下可比。"),
                "caption",
                wrap=True,
            )
        )
        self.list.currentRowChanged.connect(self.show_current)
        self.list.setCurrentRow(0)
        QTimer.singleShot(0, self.show_current)

    def set_reference(self):
        i = self.list.currentRow()
        if i >= 0 and self.data[i][3]:
            self.reference = i
            self.show_current()

    def show_current(self, *_):
        self.timer.stop()
        i = self.list.currentRow()
        if i < 0:
            return
        r, title, score, images = self.data[i]
        name = Path(r["primary"]).name
        self.status.setText(name + " · " + title)
        if not images:
            self.canvas.setText(title)
            return
        index = self.kind.currentIndex()
        view, tile = images
        if index == 1:
            self.canvas.setPixmap(pixmap(tile))
            return
        if index == 2:
            view = cv2.addWeighted(view, 0.35, heat(view), 0.65, 0)
        if index >= 3:
            ref = self.data[self.reference]
            original = ref[3][0]
            view, method = align(original, view)
            self.status.setText(tr("参照 {0} · 当前 {1} · {2}", Path(ref[0]['primary']).name, name, method))
            if index == 3:
                self.frames = [self.fit(original), self.fit(view)]
                self.timer.start()
            else:
                diff = cv2.cvtColor(cv2.absdiff(original, view), cv2.COLOR_RGB2GRAY)
                view = cv2.applyColorMap(diff, cv2.COLORMAP_INFERNO)[:, :, ::-1]
        self.canvas.setPixmap(self.fit(view))

    def fit(self, rgb):
        return pixmap(rgb).scaled(
            self.canvas.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )

    def blink(self):
        self.canvas.setPixmap(self.frames[0])
        self.frames.reverse()
