"""Settings and keyboard-shortcut windows."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import __version__, theme
from .desktop import MACOS, keys
from .glass import supported as glass_supported
from .i18n import LANGUAGES, SYSTEM, tr
from .widgets import Card, CheckBox, PopUpButton, button, label

APPEARANCES = (("system", "跟随系统"), ("light", "浅色"), ("dark", "深色"))


def apply_appearance(choice: str) -> None:
    theme.theme.force({"light": False, "dark": True}.get(choice))


def fit_height(dialog: QDialog, width: int) -> None:
    """Fixed size with room for wrapped text, which a plain size hint underestimates."""
    dialog.ensurePolished()
    layout = dialog.layout()
    layout.activate()
    dialog.setFixedSize(width, max(layout.totalHeightForWidth(width), layout.totalSizeHint().height()))


class SettingsDialog(QDialog):
    """Changes apply at once, so there is no OK or Cancel (macOS settings convention)."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle(tr("设置"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        self.language = PopUpButton()
        self.language.addItem(tr("跟随系统"), SYSTEM)
        for key, name in LANGUAGES.items():
            self.language.addItem(name, key)
        self._select(self.language, main.store.get_setting("language", SYSTEM))
        self.language.activated.connect(self._language)
        self.appearance = PopUpButton()
        for key, name in APPEARANCES:
            self.appearance.addItem(tr(name), key)
        self._select(self.appearance, main.store.get_setting("appearance", "system"))
        self.appearance.activated.connect(self._appearance)
        general = [(tr("语言"), self.language), (tr("外观"), self.appearance)]
        if glass_supported():
            self.glass = CheckBox(tr("毛玻璃效果"))
            self.glass.setToolTip(tr("边栏和工具栏透出窗口后面的颜色，照片区域保持不透明。系统开启“降低透明度”时显示为纯色。"))
            self.glass.setChecked(bool(main.store.get_setting("glass", True)))
            self.glass.toggled.connect(main.set_glass)
            general.append(("", self.glass))
        layout.addWidget(self._card(tr("通用"), general))

        self.mode = self._from_group(main.mode_group)
        self.sensitivity = self._from_group(main.sensitivity_group)
        rows = [(tr("扫描模式"), self.mode), (tr("质量提示灵敏度"), self.sensitivity)]
        for action in (main.recursive, main.auto_subject, main.hardware):
            if action.isVisible():
                rows.append(("", self._from_action(action)))
        scanning = self._card(tr("扫描"), rows)
        scanning.add(label(tr("更改扫描选项后，重新扫描才会生效。"), "caption", wrap=True))
        layout.addWidget(scanning)
        # Leaving a running scan's language alone keeps its progress and errors readable.
        self.language.setEnabled(not main.busy and not main.converting)
        scanning.setEnabled(not main.busy)

        storage = Card(tr("数据"))
        path = label(str(main.store.directory), "caption", wrap=True, selectable=True)
        storage.add(path)
        row = QHBoxLayout()
        reveal = button(tr("在访达中显示") if MACOS else tr("打开数据目录"))
        reveal.clicked.connect(main.open_data_directory)
        row.addWidget(reveal)
        row.addStretch()
        storage.add_layout(row)
        layout.addWidget(storage)

        updates = Card(tr("更新"))
        self.update_check = CheckBox(tr("启动时检查更新"))
        self.update_check.setChecked(bool(main.store.get_setting("update_check", True)))
        self.update_check.toggled.connect(lambda on: main.store.set_setting("update_check", on))
        check = button(tr("立即检查…"))
        check.clicked.connect(main.check_for_updates)
        row = QHBoxLayout()
        row.addWidget(self.update_check)
        row.addStretch()
        row.addWidget(check)
        updates.add_layout(row)
        updates.add(label(
            tr("当前版本 {0}。检查时只向 GitHub 查询最新版本，不发送照片或个人信息；下载和安装由你确认。", __version__),
            "caption", wrap=True,
        ))
        layout.addWidget(updates)
        fit_height(self, 500)
        # The toolbar's scan options can change while this window is open.
        main.mode_group.triggered.connect(self._sync)
        main.sensitivity_group.triggered.connect(self._sync)

    def _sync(self, _):
        for box in (self.mode, self.sensitivity):
            checked = next((i for i in range(box.count()) if box.itemData(i).isChecked()), 0)
            box.setCurrentIndex(checked)

    @staticmethod
    def _select(box, value):
        box.setCurrentIndex(max(0, box.findData(value)))

    @staticmethod
    def _card(title: str, rows) -> Card:
        card = Card(title)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for name, field in rows:
            form.addRow(label(name), field)
        card.add_layout(form)
        return card

    @staticmethod
    def _from_group(group) -> PopUpButton:
        box = PopUpButton()
        for action in group.actions():
            box.addItem(action.text(), action)
            box.setItemData(box.count() - 1, action.toolTip(), Qt.ItemDataRole.ToolTipRole)
        box.setCurrentIndex(max(0, group.actions().index(group.checkedAction()) if group.checkedAction() else 0))
        box.activated.connect(lambda _: box.currentData().trigger())
        return box

    @staticmethod
    def _from_action(action) -> CheckBox:
        box = CheckBox(action.text())
        box.setChecked(action.isChecked())
        box.toggled.connect(action.setChecked)
        action.toggled.connect(box.setChecked)
        return box

    def _appearance(self, _):
        choice = self.appearance.currentData()
        self.main.store.set_setting("appearance", choice)
        apply_appearance(choice)

    def _language(self, _):
        choice = self.language.currentData()
        self.close()
        self.main.choose_language(choice)


def shortcut_sections() -> list[tuple[str, list[tuple[str, str]]]]:
    sections = [
        (tr("挑选"), [
            ("1", tr("保留")), ("2", tr("待检查")), ("3", tr("忽略")), ("0", tr("清除标记")),
            (keys("Ctrl+1–5"), tr("评分")), (keys("Ctrl+0"), tr("清除评分")), (keys("Ctrl+Z"), tr("撤销标记或评分")),
        ]),
        (tr("照片库"), [
            (keys("Ctrl+O"), tr("选择照片文件夹")), (keys("Ctrl+R"), tr("扫描")), (keys("Ctrl+F"), tr("搜索")),
            (keys("Ctrl+A"), tr("全选")), (keys("Alt+←／→"), tr("上一张／下一张")), (tr("空格"), tr("对比所选照片")),
            (keys("Ctrl+") + tr("回车"), tr("开始选片，或对比所选")),
        ]),
        (tr("对比"), [
            ("←／→", tr("切换当前照片")), (tr("回车"), tr("只留这张，再按继续")), ("F／Z", tr("适应窗口／100%")),
            ("fn ↑／↓" if MACOS else "PageUp／PageDown", tr("上一组／下一组")), ("S", tr("同步缩放与位置")),
            ("P／A／O／G", tr("峰值／对焦点／描边／构图线")),
            (tr("Shift 拖动"), tr("框选局部")), ("Esc", tr("返回照片库")),
        ]),
    ]
    if MACOS:
        sections.append((tr("触控板"), [
            (tr("双指开合"), tr("缩放")), (tr("双指滑动"), tr("移动画面")), (tr("双指轻点两下"), tr("切换适应／100%")),
        ]))
    return sections


class HelpDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle(tr("使用说明"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        steps = Card(tr("挑选一组照片"))
        for number, text in enumerate((
            tr("选择或拖入照片文件夹。相似和连拍的照片会自动归为一组，同名的 RAW 与 JPEG 合为一张。"),
            tr("点“开始选片”，逐组并排查看，每轮最多 4 张。中途可以停下，下次从同一组继续。"),
            tr("点最好的一张，按回车只留这张，再按回车继续。留下的照片会与本组剩下的照片比较，直到整组看完。"),
            tr("判断合焦前点“原始像素”。按住 Shift 拖动可框选同一位置，比较局部清晰度。"),
        ), 1):
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(label(str(number), "keycap"), 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(label(text, wrap=True), 1)
            steps.add_layout(row)
        layout.addWidget(steps)
        columns = QHBoxLayout()
        columns.setSpacing(16)
        sections = shortcut_sections()
        for half in (sections[::2], sections[1::2]):
            side = QVBoxLayout()
            side.setSpacing(14)
            for title, rows in half:
                side.addWidget(self._shortcuts(title, rows))
            side.addStretch()
            columns.addLayout(side, 1)
        layout.addLayout(columns)
        layout.addWidget(label(
            tr("主体识别在本机运行，照片不会上传；只有检查和下载更新时会联网。软件不会写入、移动或删除原图，标记和评分保存在独立的数据目录。"),
            "caption", wrap=True,
        ))
        close = button(tr("完成"), accent=True)
        close.setDefault(True)
        close.setMinimumWidth(84)
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        fit_height(self, 720)

    @staticmethod
    def _shortcuts(title: str, rows) -> QWidget:
        card = Card(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        for index, (key, text) in enumerate(rows):
            grid.addWidget(label(text), index, 0)
            cap = label(key, "keycap")
            cap.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            grid.addWidget(cap, index, 1, Qt.AlignmentFlag.AlignRight)
        card.add_layout(grid)
        return card
