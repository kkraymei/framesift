"""Which photos to export as HEIC, and how large."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from .heic import SIZES, raw_only
from .i18n import tr
from .settings import fit_height
from .widgets import Card, PopUpButton, button, label


class HeicDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle(tr("导出 HEIC 副本"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        shown = [main.by_id[i] for i in main.gallery.order() if i in main.by_id]
        self.photos = PopUpButton()
        for text, records in (
            (tr("所选 {0} 张", len(main.selected_records())), main.selected_records()),
            (tr("当前显示的 {0} 张", len(shown)), [] if main.comparing else shown),
            (tr("标为保留的 {0} 张", len(kept := [r for r in main.records if r.get("mark") == "keep"])), kept),
            (tr("全部 {0} 张", len(main.records)), main.records),
        ):
            if records:
                self.photos.addItem(text, list(records))
        self.size = PopUpButton()
        for key, text in zip(SIZES, (tr("实际大小"), tr("大（长边 1280）"), tr("中（长边 640）"), tr("小（长边 320）"))):
            self.size.addItem(text, key)

        card = Card()
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow(label(tr("导出照片")), self.photos)
        form.addRow(label(tr("图像大小")), self.size)
        card.add_layout(form)
        self.raw_note = card.add(label("", "caption", wrap=True))
        layout.addWidget(card)
        layout.addWidget(label(
            tr("画质对齐苹果自带的转换，保留 EXIF、XMP 和色彩配置，文件时间设为拍摄时间。副本存入新建的文件夹，原图不变。"),
            "caption", wrap=True,
        ))
        row = QHBoxLayout()
        row.addStretch()
        cancel = button(tr("取消"))
        cancel.clicked.connect(self.reject)
        self.export = button(tr("选择保存位置…"), accent=True)
        self.export.setDefault(True)
        self.export.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.export)
        layout.addLayout(row)
        self.photos.currentIndexChanged.connect(self._count_raw)
        self._count_raw()
        # Room for the longest note, so that choosing other photos does not move the buttons.
        text = self.raw_note.text()
        self.raw_note.setText(self._note(len(main.records) + 1, 1))
        fit_height(self, 440)
        self.raw_note.setText(text)

    @staticmethod
    def _note(count: int, raw: int) -> str:
        if not raw:
            return tr("RAW＋JPEG 使用其中的 JPEG。")
        if raw == count:
            return tr("这些照片只有 RAW，没有可转换的 JPEG。请先用 RAW 软件显影。")
        return tr("其中 {0} 张只有 RAW，会跳过；RAW＋JPEG 使用其中的 JPEG。", raw)

    def _count_raw(self, *_):
        records = self.records()
        raw = sum(map(raw_only, records))
        self.raw_note.setText(self._note(len(records), raw))
        self.export.setEnabled(raw < len(records))

    def records(self) -> list[dict]:
        return self.photos.currentData() or []
