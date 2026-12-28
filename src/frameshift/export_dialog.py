"""Which photos to export, and what the export will hold, before a place is chosen."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from .i18n import tr
from .rating_export import outline
from .settings import fit_height
from .widgets import Card, PopUpButton, button, label


def photo_choices(main) -> list[tuple[str, str, list[dict]]]:
    """(key, text, photos) for every way to say which photos, leaving out empty ones."""
    selected = main.selected_records()
    shown = [] if main.comparing else [main.by_id[i] for i in main.gallery.order() if i in main.by_id]
    kept = [r for r in main.records if r.get("mark") == "keep"]
    choices = [
        ("selected", tr("所选 {0} 张", len(selected)), selected),
        ("shown", tr("当前显示的 {0} 张", len(shown)), shown),
        ("kept", tr("标为保留的 {0} 张", len(kept)), kept),
        ("all", tr("全部 {0} 张", len(main.records)), main.records),
    ]
    return [(key, text, list(records)) for key, text, records in choices if records]


class ExportDialog(QDialog):
    """``rated``: copies of the photos with their stars. Otherwise a list of marks and results."""

    def __init__(self, main, rated: bool):
        super().__init__(main)
        self.rated = rated
        self.setWindowTitle(tr("导出评分副本") if rated else tr("导出选择清单"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)
        self.photos = PopUpButton()
        choices = photo_choices(main)
        for key, text, records in choices:
            self.photos.addItem(text, records)
            self.photos.setItemData(self.photos.count() - 1, key, Qt.ItemDataRole.UserRole + 1)
        # A single selected photo is usually just the one looked at, not what is to be exported.
        keys = [key for key, _, _ in choices]
        preferred = "selected" if len(main.selected_records()) > 1 else "kept"
        self.photos.setCurrentIndex(keys.index(preferred) if preferred in keys else len(keys) - 1)

        card = Card()
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow(label(tr("导出照片")), self.photos)
        card.add_layout(form)
        self.preview = card.add(label("", wrap=True))
        layout.addWidget(card)
        layout.addWidget(label(
            tr("在新建的文件夹中生成照片副本：RAW 附带写有星级的 XMP，JPEG 的星级写入副本。原图不变。") if rated
            else tr("生成一个 CSV 或 JSON 文件，列出文件名、标记、星级、备注和分析结果。不复制照片，原图不变。"),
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
        # Room for the longest preview, so that choosing other photos does not move the buttons.
        self.preview.setText(max((self._describe(records)[0] for _, _, records in choices), key=len, default=""))
        fit_height(self, 440)
        self.photos.currentIndexChanged.connect(self._show)
        self._show()

    def _describe(self, records: list[dict]) -> tuple[str, bool]:
        """What will be written, and whether there is anything to write."""
        if not self.rated:
            unread = sum(bool(r.get("error")) for r in records)
            text = tr("将写入 {0} 张照片的数据。", len(records))
            return text + (tr("其中 {0} 张无法读取，也会列出原因。", unread) if unread else ""), bool(records)
        plan = outline(records)
        lines = [tr("将复制 {0} 张照片，共 {1} 个文件。", plan["photos"], plan["files"])]
        if plan["unsupported"]:
            lines.append(tr("跳过 {0} 个文件：该格式暂不支持写入星级。", plan["unsupported"]))
        if plan["unreadable"]:
            lines.append(tr("跳过 {0} 张无法读取的照片。", plan["unreadable"]))
        return "\n".join(lines), plan["files"] > 0

    def _show(self, *_):
        text, possible = self._describe(self.records())
        self.preview.setText(text)
        self.export.setEnabled(possible)

    def records(self) -> list[dict]:
        return self.photos.currentData() or []
