"""Which RAW files to develop with IEDT, in which look and format."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from . import iedt
from .export_dialog import photo_choices
from .i18n import tr
from .settings import fit_height
from .widgets import Card, PopUpButton, button, label, link_button

CHOOSE = "choose"  # the item that asks for a settings file


class IedtDialog(QDialog):
    def __init__(self, main, selected: bool = False):
        super().__init__(main)
        self.store = main.store
        saved = self.store.get_setting("iedt", {})
        self.program = iedt.find(saved.get("program"))
        self.setWindowTitle(tr("用索尼 Edit 显影 RAW"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        self.photos = PopUpButton()
        choices = photo_choices(main)
        for _, text, records in choices:
            self.photos.addItem(text, records)
        # From the toolbar, a single selected photo is usually just the one looked at.
        keys = [key for key, _, _ in choices]
        preferred = "selected" if selected or len(main.selected_records()) > 1 else "kept"
        self.photos.setCurrentIndex(keys.index(preferred) if preferred in keys else 0)
        self.recipe = PopUpButton()
        self.recipe.addItem(tr("沿用相机设置"), "")
        for look in iedt.LOOKS:
            self.recipe.addItem(tr("创意外观 {0}", look), look)
        self.recipe.addItem(tr("Edit 设置文件（XML）…"), CHOOSE)
        self._use(saved.get("recipe", ""))
        self.recipe.activated.connect(self._choose_recipe)
        self.form = PopUpButton()
        for form, text in zip(iedt.FORMATS, ("JPEG", tr("TIFF（16 位，文件很大）"))):
            self.form.addItem(text, form)
        self.form.setCurrentIndex(max(0, self.form.findData(saved.get("format"))))

        card = Card()
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow(label(tr("导出照片")), self.photos)
        form.addRow(label(tr("显影设置")), self.recipe)
        form.addRow(label(tr("文件格式")), self.form)
        card.add_layout(form)
        self.note = card.add(label("", "caption", wrap=True))
        layout.addWidget(card)
        layout.addWidget(label(
            tr("由索尼 Edit 在后台逐张显影，每张通常要十几秒到几十秒，期间请不要打开 Edit。成片存入新建的文件夹，原片不变。"),
            "caption", wrap=True,
        ))
        row = QHBoxLayout()
        self.locate = link_button(tr("选择 iedt.exe…"))
        self.locate.clicked.connect(self._choose_program)
        row.addWidget(self.locate)
        row.addStretch()
        cancel = button(tr("取消"))
        cancel.clicked.connect(self.reject)
        self.export = button(tr("选择保存位置…"), accent=True)
        self.export.setDefault(True)
        self.export.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.export)
        layout.addLayout(row)
        self.photos.currentIndexChanged.connect(self._show)
        # Room for the longest note, so that choosing other photos does not move the buttons.
        self.note.setText(self._note(len(main.records) + 1, 1) if self.program else self._missing())
        fit_height(self, 460)
        self._show()

    @staticmethod
    def _missing() -> str:
        return tr("没有找到 IEDT（sony-imaging-edge-cli）。请选择 iedt.exe；还需要安装索尼 Imaging Edge Desktop。")

    @staticmethod
    def _note(count: int, raw: int) -> str:
        if not raw:
            return tr("这些照片没有索尼 ARW 文件。")
        text = tr("将显影 {0} 张 ARW。", raw)
        return text + (tr("其中 {0} 张没有 ARW，会跳过。", count - raw) if raw < count else "")

    def _show(self, *_):
        records = self.records()
        raw = sum(iedt.sony_raw(record) is not None for record in records)
        self.note.setText(self._note(len(records), raw) if self.program else self._missing())
        self.locate.setToolTip(str(self.program or ""))
        self.export.setEnabled(bool(raw and self.program))

    def _use(self, recipe: str):
        """Select a look or settings file, adding the file to the list first."""
        if recipe.lower().endswith(".xml") and self.recipe.findData(recipe) < 0 and Path(recipe).is_file():
            self.recipe.insertItem(self.recipe.count() - 1, Path(recipe).name, recipe)
            self.recipe.setItemData(self.recipe.count() - 2, recipe, Qt.ItemDataRole.ToolTipRole)
        self.recipe.setCurrentIndex(max(0, self.recipe.findData(recipe)))
        self._chosen = self.recipe.currentData()

    def _choose_recipe(self, _):
        recipe = self.recipe.currentData()
        if recipe == CHOOSE:
            recipe, _ = QFileDialog.getOpenFileName(self, tr("选择 Edit 保存的设置文件"), "", tr("Edit 设置 (*.xml)"))
        self._use(recipe or self._chosen)

    def _choose_program(self):
        name, _ = QFileDialog.getOpenFileName(self, tr("选择 iedt.exe"), str(self.program or ""), "iedt.exe (iedt.exe)")
        if name:
            self.program = Path(name)
            self._show()

    def records(self) -> list[dict]:
        return self.photos.currentData() or []

    def accept(self):
        self.store.set_setting("iedt", {
            "program": str(self.program), "recipe": self.recipe.currentData(), "format": self.form.currentData(),
        })
        super().accept()
