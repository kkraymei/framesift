"""Apple Human Interface Guidelines inspired appearance: system colours, light/dark mode.

Colours follow Apple's documented system palette (label, secondary label, separator,
grouped backgrounds, accent blue, yellow star, green/orange/red status). The scheme
follows the operating system and updates live when the user switches appearance.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette


@dataclass(frozen=True)
class Palette:
    dark: bool
    window: str  # content background
    sidebar: str
    toolbar: str
    card: str  # grouped section / inset card
    tile: str  # photo cell background
    tile_hover: str
    label: str
    secondary: str
    tertiary: str
    separator: str
    control: str  # button / field fill
    control_hover: str
    control_pressed: str
    accent: str
    accent_hover: str
    accent_text: str
    selection: str  # translucent accent for rows
    yellow: str
    green: str
    orange: str
    red: str
    purple: str
    pink: str
    teal: str
    photo_bg: str  # compare canvas

    def q(self, name: str, alpha: float | None = None) -> QColor:
        color = QColor(getattr(self, name))
        if alpha is not None:
            color.setAlphaF(alpha)
        return color


LIGHT = Palette(
    dark=False,
    window="#FFFFFF",
    sidebar="#F2F2F7",
    toolbar="#F7F7F9",
    card="#F2F2F7",
    tile="#F2F2F7",
    tile_hover="#E9E9EE",
    label="#1D1D1F",
    secondary="#6E6E73",
    tertiary="#AEAEB2",
    separator="#E0E0E5",
    control="#E9E9EB",
    control_hover="#DEDEE2",
    control_pressed="#D1D1D6",
    accent="#007AFF",
    accent_hover="#0A6CE0",
    accent_text="#FFFFFF",
    selection="#D6E7FF",
    yellow="#FFB800",
    green="#34C759",
    orange="#FF9500",
    red="#FF3B30",
    purple="#AF52DE",
    pink="#FF2D55",
    teal="#30B0C7",
    photo_bg="#EDEDF0",
)

DARK = Palette(
    dark=True,
    window="#1C1C1E",
    sidebar="#252527",
    toolbar="#2A2A2C",
    card="#2C2C2E",
    tile="#2C2C2E",
    tile_hover="#363638",
    label="#F5F5F7",
    secondary="#A1A1A6",
    tertiary="#636366",
    separator="#3A3A3C",
    control="#3A3A3C",
    control_hover="#48484A",
    control_pressed="#545456",
    accent="#0A84FF",
    accent_hover="#409CFF",
    accent_text="#FFFFFF",
    selection="#1F3A5F",
    yellow="#FFD60A",
    green="#30D158",
    orange="#FF9F0A",
    red="#FF453A",
    purple="#BF5AF2",
    pink="#FF375F",
    teal="#40C8E0",
    photo_bg="#111113",
)


def text_colour(role: str) -> str:
    """Status colours for words: Apple's accessible variants. The plain ones are for shapes and
    too pale to read at caption size."""
    p = current()
    variants = {"orange": ("#C93400", "#FFB340"), "red": ("#D70015", "#FF6961")}
    return variants[role][p.dark] if role in variants else getattr(p, role)


def _mix(first: str, second: str, share: float) -> str:
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x * share + y * (1 - share)) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name()


def with_accent(palette: Palette, accent: str) -> Palette:
    """The palette with the user's accent colour from System Settings instead of blue."""
    r, g, b, _ = QColor(accent).getRgbF()
    bright = 0.299 * r + 0.587 * g + 0.114 * b > 0.68  # yellow needs dark text
    return replace(
        palette,
        accent=accent,
        accent_hover=_mix(accent, "#FFFFFF" if palette.dark else "#000000", 0.88),
        accent_text="#1D1D1F" if bright else "#FFFFFF",
        selection=_mix(accent, palette.window, 0.30 if palette.dark else 0.16),
    )


# Apple's type ramp (macOS points ≈ logical pixels).
FONT_BODY = 13
FONT_CAPTION = 11
FONT_HEADLINE = 15
FONT_TITLE = 22


class _Theme(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.palette = LIGHT
        self.schemes = (LIGHT, DARK)
        self._override: bool | None = None
        self.glass = False  # sidebar and toolbars see-through (see glass.py)

    def system_dark(self) -> bool:
        app = QGuiApplication.instance()
        if app is None:
            return False
        try:
            return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except AttributeError:  # Qt < 6.5
            return app.palette().window().color().lightness() < 128

    def refresh(self):
        dark = self.system_dark() if self._override is None else self._override
        palette = self.schemes[bool(dark)]
        if palette is not self.palette or not getattr(self, "_applied", False):
            self.palette = palette
            self._applied = True
            _apply(palette)
            self.changed.emit()

    def set_glass(self, enabled: bool):
        if enabled != self.glass:
            self.glass = enabled
            _apply(self.palette)
            self.changed.emit()

    def force(self, dark: bool | None):
        self._override = dark
        app = QGuiApplication.instance()
        if sys.platform == "darwin" and app is not None:
            # Title bar and native dialogs are drawn by macOS and need to be told as well.
            scheme = {None: Qt.ColorScheme.Unknown, True: Qt.ColorScheme.Dark, False: Qt.ColorScheme.Light}
            app.styleHints().setColorScheme(scheme[dark])
        self.refresh()


theme = _Theme()


def current() -> Palette:
    return theme.palette


def install(app) -> None:
    """Fusion base style + palette + stylesheet; follows OS appearance changes."""
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        # Must be read before the style and palette are replaced below.
        accent = app.palette().color(QPalette.ColorRole.Accent).name()
        theme.schemes = (with_accent(LIGHT, accent), with_accent(DARK, accent))
    app.setStyle("Fusion")
    _install_font(app)
    try:
        app.styleHints().colorSchemeChanged.connect(lambda *_: theme.refresh())
    except AttributeError:
        pass
    theme.refresh()


def _install_font(app):
    if sys.platform == "darwin":
        font = QFont(".AppleSystemUIFont")
        font.setFamilies([".AppleSystemUIFont", "PingFang SC"])
    else:
        families = []
        bundled = Path(__file__).parent / "resources" / "NotoSansCJKsc-Regular.otf"
        if bundled.is_file():
            font_id = QFontDatabase.addApplicationFont(str(bundled))
            families = list(QFontDatabase.applicationFontFamilies(font_id))
        system = "Segoe UI" if sys.platform == "win32" else "Inter"
        font = QFont()
        font.setFamilies([system, *families, "Microsoft YaHei UI", "PingFang SC"])
    font.setPixelSize(FONT_BODY)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)


def font(size: int = FONT_BODY, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    app = QGuiApplication.instance()
    result = QFont(app.font()) if app else QFont()
    result.setPixelSize(size)
    result.setWeight(weight)
    return result


def _apply(p: Palette):
    app = QGuiApplication.instance()
    if app is None:
        return
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: p.window,
        QPalette.ColorRole.WindowText: p.label,
        QPalette.ColorRole.Base: p.window,
        QPalette.ColorRole.AlternateBase: p.card,
        QPalette.ColorRole.Text: p.label,
        QPalette.ColorRole.Button: p.control,
        QPalette.ColorRole.ButtonText: p.label,
        QPalette.ColorRole.Highlight: p.accent,
        QPalette.ColorRole.HighlightedText: p.accent_text,
        QPalette.ColorRole.ToolTipBase: p.card,
        QPalette.ColorRole.ToolTipText: p.label,
        QPalette.ColorRole.PlaceholderText: p.tertiary,
        QPalette.ColorRole.Link: p.accent,
        QPalette.ColorRole.Mid: p.separator,
    }
    for role, value in roles.items():
        palette.setColor(role, QColor(value))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.tertiary))
    app.setPalette(palette)
    if hasattr(app, "setStyleSheet"):
        app.setStyleSheet(stylesheet(p) + (GLASS_STYLE.format(**_glass_colours(p)) if theme.glass else ""))


GLASS_STYLE = """
QMainWindow, QWidget#content {{ background: transparent; }}
QWidget#sidebar, QTreeWidget#sidebarTree {{ background: transparent; }}
QWidget#content > QWidget#toolbar {{ background: {bar}; }}
QStatusBar {{ background: {bar}; }}
"""


def _glass_colours(p: Palette) -> dict[str, str]:
    # A light tint keeps text readable over any desktop picture.
    bar = QColor(p.toolbar)
    return {"bar": f"rgba({bar.red()}, {bar.green()}, {bar.blue()}, {0.45 if p.dark else 0.55})"}


def stylesheet(p: Palette) -> str:
    return f"""
* {{ outline: none; }}
QMainWindow, QWidget#content, QStackedWidget#pages {{ background: {p.window}; }}
QToolTip {{ background: {p.card}; color: {p.label}; border: 1px solid {p.separator};
  border-radius: 6px; padding: 4px 8px; }}
QWidget#toolbar {{ background: {p.toolbar}; border-bottom: 1px solid {p.separator}; }}
QWidget#sidebar, QTreeWidget#sidebarTree {{ background: {p.sidebar}; border: none; }}
QWidget#sidebar {{ border-right: 1px solid {p.separator}; }}
QWidget#inspector {{ background: {p.window}; border-left: 1px solid {p.separator}; }}
QScrollArea#inspectorScroll, QScrollArea#inspectorScroll > QWidget > QWidget {{ background: {p.window}; }}
QLabel {{ color: {p.label}; background: transparent; }}
QLabel[role="title"] {{ font-size: {FONT_TITLE}px; font-weight: 700; }}
QLabel[role="headline"] {{ font-size: {FONT_HEADLINE}px; font-weight: 600; }}
QLabel[role="secondary"] {{ color: {p.secondary}; }}
QLabel[role="figure"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="caption"] {{ color: {p.secondary}; font-size: {FONT_CAPTION}px; }}
QLabel[role="sectionHeader"] {{ color: {p.secondary}; font-size: {FONT_CAPTION}px; font-weight: 600; }}
QLabel[role="warning"] {{ color: {p.orange}; }}
QLabel[role="windowTitle"] {{ font-size: {FONT_BODY}px; font-weight: 600; }}
QFrame#card {{ background: {p.card}; border-radius: 10px; }}
QFrame#separator {{ background: {p.separator}; max-height: 1px; min-height: 1px; border: none; }}

QPushButton, QToolButton {{ background: {p.control}; color: {p.label}; border: none;
  border-radius: 6px; padding: 5px 12px; min-height: 18px; }}
QPushButton:hover, QToolButton:hover {{ background: {p.control_hover}; }}
QPushButton:pressed, QToolButton:pressed, QToolButton:checked {{ background: {p.control_pressed}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {p.tertiary}; }}
QPushButton[accent="true"] {{ background: {p.accent}; color: {p.accent_text}; font-weight: 600; }}
QPushButton[accent="true"]:hover {{ background: {p.accent_hover}; }}
QPushButton[accent="true"]:disabled {{ background: {p.control}; color: {p.tertiary}; }}
QPushButton[flat="true"], QToolButton[flat="true"] {{ background: transparent; }}
QPushButton[flat="true"]:hover, QToolButton[flat="true"]:hover {{ background: {p.control}; }}
QToolButton[flat="true"]:checked, QPushButton:checked {{ background: {p.selection}; }}
QToolButton[quiet="true"]:checked {{ background: transparent; }}
QToolButton[quiet="true"]:checked:hover {{ background: {p.control}; }}
QPushButton[link="true"] {{ background: transparent; color: {p.accent}; padding: 2px 4px; }}
QPushButton[link="true"]:hover {{ text-decoration: underline; }}
QPushButton[disclosure="true"], QPushButton[disclosure="true"]:checked {{ background: transparent;
  color: {p.secondary}; padding: 3px 0; text-align: left; }}
QPushButton[disclosure="true"]:hover {{ color: {p.label}; }}
QToolButton {{ padding: 5px 8px; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton[popupMode="1"] {{ padding-right: 18px; }}
QToolButton::menu-button {{ border: none; background: transparent; width: 16px; }}

QLineEdit, QPlainTextEdit {{ background: {p.control}; color: {p.label}; border: 1px solid transparent;
  border-radius: 7px; padding: 5px 8px; selection-background-color: {p.accent};
  selection-color: {p.accent_text}; }}
QLineEdit:focus, QPlainTextEdit:focus {{ border: 2px solid {p.accent}; padding: 4px 7px; }}
QComboBox {{ background: {p.control}; color: {p.label}; border: none; border-radius: 6px;
  padding: 4px 24px 4px 10px; min-height: 20px; }}
QComboBox:disabled {{ color: {p.tertiary}; }}
QComboBox:hover {{ background: {p.control_hover}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
QSpinBox {{ background: {p.control}; color: {p.label}; border: 1px solid transparent; border-radius: 6px;
  padding: 3px 18px 3px 8px; min-height: 20px; selection-background-color: {p.accent};
  selection-color: {p.accent_text}; }}
QSpinBox:focus {{ border: 1px solid {p.accent}; }}
QSpinBox:disabled {{ color: {p.tertiary}; }}
QSpinBox::up-button, QSpinBox::down-button {{ background: transparent; border: none; width: 18px; }}
QSpinBox::up-arrow, QSpinBox::down-arrow {{ image: none; width: 0; height: 0; }}
QTableView {{ background: {p.window}; alternate-background-color: {p.card}; color: {p.label};
  border: 1px solid {p.separator}; border-radius: 8px; selection-background-color: {p.selection};
  selection-color: {p.label}; }}
QTableView::item {{ padding: 4px 6px; border: none; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {p.window}; color: {p.secondary}; border: none;
  border-bottom: 1px solid {p.separator}; padding: 6px 8px; font-size: {FONT_CAPTION}px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p.window}; border: none; }}
QListWidget {{ background: {p.window}; color: {p.label}; border: 1px solid {p.separator}; border-radius: 8px;
  selection-background-color: {p.selection}; selection-color: {p.label}; }}
QComboBox QAbstractItemView {{ background: {p.card}; color: {p.label}; border: 1px solid {p.separator};
  border-radius: 8px; padding: 4px; selection-background-color: {p.accent};
  selection-color: {p.accent_text}; }}
QMenu {{ background: {p.card}; color: {p.label}; border: 1px solid {p.separator}; border-radius: 8px;
  padding: 5px; }}
QMenu::item {{ padding: 5px 22px 5px 22px; border-radius: 5px; }}
QMenu::item:selected {{ background: {p.accent}; color: {p.accent_text}; }}
QMenu::item:disabled {{ color: {p.tertiary}; }}
QMenu::separator {{ height: 1px; background: {p.separator}; margin: 4px 8px; }}
QMenu::section {{ color: {p.secondary}; font-size: {FONT_CAPTION}px; font-weight: 600;
  padding: 6px 10px 2px 10px; background: transparent; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 5px; }}
QCheckBox {{ color: {p.label}; spacing: 7px; background: transparent; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid {p.tertiary};
  background: {p.window}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; }}

QTreeWidget#sidebarTree::item {{ height: 28px; border-radius: 6px; padding-left: 2px; color: {p.label}; }}
QTreeWidget#sidebarTree::item:hover {{ background: {p.control}; }}
QTreeWidget#sidebarTree::item:selected {{ background: {p.selection}; color: {p.label}; }}
QTreeWidget#sidebarTree {{ show-decoration-selected: 0; selection-background-color: transparent; }}
QTreeWidget#sidebarTree::branch, QTreeWidget#sidebarTree::branch:selected,
QTreeWidget#sidebarTree::branch:hover {{ background: transparent; border: none; image: none; }}

QSlider::groove:horizontal {{ height: 4px; background: {p.control_pressed}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #FFFFFF; border: 1px solid {p.separator}; width: 16px;
  height: 16px; margin: -7px 0; border-radius: 8px; }}
QProgressBar {{ border: none; background: {p.control}; border-radius: 2px; max-height: 4px;
  min-height: 4px; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 2px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.tertiary}; min-height: 30px; border-radius: 3px;
  margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {p.secondary}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.tertiary}; min-width: 30px; border-radius: 3px;
  margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
  background: none; border: none; width: 0; height: 0; }}
QSplitter::handle {{ background: {p.separator}; }}
QStatusBar {{ background: {p.window}; color: {p.secondary}; border-top: 1px solid {p.separator};
  font-size: {FONT_CAPTION}px; }}
QStatusBar QLabel {{ color: {p.secondary}; font-size: {FONT_CAPTION}px; }}
QStatusBar::item {{ border: none; }}
QMessageBox {{ background: {p.window}; }}
QMessageBox QLabel#qt_msgbox_label {{ font-weight: 600; min-width: 280px; }}
QLabel[role="keycap"] {{ background: {p.control}; color: {p.label}; border: 1px solid {p.separator};
  border-radius: 5px; padding: 2px 7px; font-size: 12px; }}
QDialog {{ background: {p.window}; }}
"""
