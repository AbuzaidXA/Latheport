"""Latheport's look: the light and dark palettes, the stylesheet built from them, and apply_theme, which
follows the Windows setting. Kept apart from gui.py so the player can use it without loading the main window."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication, QWidget

LIGHT = {"bg": "#f7f7f8", "surface": "#ffffff", "text": "#18181b", "muted": "#71717a", "border": "#d4d4d8",
         "accent": "#c2410c", "accent_text": "#ffffff", "accent_soft": "#fff1e8", "error": "#dc2626", "ok": "#16a34a",
         "warn": "#b45309"}
DARK = {"bg": "#18181b", "surface": "#232326", "text": "#f4f4f5", "muted": "#a1a1aa", "border": "#3f3f46",
        "accent": "#f0915a", "accent_text": "#0b0b10", "accent_soft": "#3d2b23", "error": "#f87171", "ok": "#4ade80",
        "warn": "#fbbf24"}

QSS = """
QWidget {{ background: {bg}; color: {text}; font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; font-size: 10pt; }}
QToolTip {{ background: {surface}; color: {text}; border: 1px solid {border}; border-radius: 6px; padding: 6px 8px; }}
#title {{ font-size: 15pt; font-weight: 600; }}
#dialogTitle, #dialogBody {{ background: transparent; }}
#dialogName {{ font-size: 10.5pt; font-weight: 600; background: transparent; }}
#message QLabel {{ background: transparent; }}
#message QLabel#answer {{ font-weight: 600; }}
#version {{ color: {muted}; font-size: 9pt; }}
#header {{ background: transparent; }}
#viewerName {{ font-size: 10.5pt; font-weight: 600; background: transparent; }}
#drop {{ background: {surface}; border: 2px dashed {border}; border-radius: 16px; }}
#drop[active="true"] {{ border-color: {accent}; background: {accent_soft}; }}
#drop:focus {{ border-color: {accent}; }}
#drop QLabel, #drop QWidget#badge {{ background: transparent; }}
#dropMain {{ font-size: 12pt; font-weight: 600; }}
#muted, #dropSub, #note {{ color: {muted}; }}
#status {{ font-weight: 600; }}
#status[state="error"] {{ color: {error}; }}
#status[state="ok"] {{ color: {ok}; }}
#status[state="warn"] {{ color: {warn}; }}
#options {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
#options QLabel, #options QWidget#optionsBody {{ background: transparent; }}
#side {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
#side QLabel, #side QWidget#optionsBody, #side QScrollArea {{ background: transparent; border: none; }}
#side QLabel {{ color: {muted}; }}
#side QLabel#sideTitle {{ color: {text}; font-size: 11pt; font-weight: 600; }}
#side QLabel#section {{ padding-top: 6px; }}
QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {muted}; border-radius: 4px; background: {surface}; }}
QCheckBox::indicator:hover {{ border-color: {accent}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{icon_tick}"); }}
#banner {{ background: {accent_soft}; border-radius: 10px; }}
#banner QLabel {{ background: transparent; font-weight: 600; }}
#banner QWidget#bannerButtons {{ background: transparent; }}
#banner QPushButton#link {{ font-weight: 600; }}
#banner QPushButton#quiet {{ background: transparent; border: none; color: {muted}; padding: 1px 0; min-height: 0; }}
#banner QPushButton#quiet:hover {{ color: {text}; }}
#options QLabel {{ color: {muted}; }}
#options QComboBox {{ background: {bg}; }}
#options QLabel#value {{ color: {text}; font-weight: 600; }}
#options QLabel#value[auto="true"] {{ color: {muted}; font-weight: 400; }}
QPushButton#pill {{ background: {bg}; border: 1px solid {border}; border-radius: 13px; padding: 0 12px; min-height: 24px; max-height: 24px; font-size: 9pt; }}
QPushButton#pill:hover {{ border-color: {accent}; }}
QPushButton#pill:checked {{ background: {accent_soft}; border-color: {accent}; color: {accent}; }}
QPushButton#pill[add="true"] {{ background: transparent; border-style: dashed; color: {muted}; }}
QPushButton#pill[add="true"]:hover {{ color: {accent}; border-color: {accent}; }}
QComboBox QLineEdit {{ background: transparent; border: none; padding: 0; }}
#divider {{ background: {border}; border: none; }}
#details QLabel, #details QWidget#card {{ background: transparent; }}
#details QFrame#card {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
#details QLabel#cardTitle {{ font-weight: 600; }}
#details QLabel#cell {{ padding: 3px 0; }}
#details QLabel#mark {{ border-radius: 9px; padding: 1px 8px; font-size: 8.5pt; font-weight: 600; }}
#details QLabel#mark[state="same"] {{ color: {muted}; background: {bg}; }}
#details QLabel#mark[state="changed"], #details QLabel#mark[state="expected"] {{ color: {accent}; background: {accent_soft}; }}
#details QLabel#mark[state="bad"] {{ color: {bg}; background: {warn}; }}
#checkBad {{ color: {warn}; }}
#ok {{ color: {ok}; }}
QPushButton {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; padding: 0 16px; min-height: 30px; }}
QPushButton#picker[open="true"] {{ border-color: {accent}; }}
QLineEdit {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; padding: 6px 10px; selection-background-color: {accent}; selection-color: {accent_text}; }}
QLineEdit:focus {{ border-color: {accent}; }}
QComboBox {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; padding: 0 10px; min-height: 28px; }}
QComboBox:editable {{ padding-left: 4px; }}
QComboBox:hover, QComboBox:focus, QComboBox:on {{ border-color: {accent}; }}
QComboBox:disabled {{ color: {muted}; }}
QComboBox::drop-down {{ border: none; width: 30px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{icon_chevron}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border}; padding: 4px; outline: none; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; border-radius: 6px; color: {text}; }}
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover {{ background: {accent_soft}; color: {text}; }}
QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {accent}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QMessageBox QPushButton, QDialogButtonBox QPushButton {{ min-width: 64px; }}
#popup {{ background: {surface}; border: 1px solid {border}; border-radius: 12px; }}
#popup QWidget {{ background: transparent; }}
#popup QLineEdit {{ background: {bg}; border: 1px solid {border}; border-radius: 8px; padding: 7px 10px; }}
#popup QLineEdit:focus {{ border-color: {accent}; }}
#section {{ color: {muted}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
#legend, #empty {{ color: {muted}; font-size: 8.5pt; }}
QPushButton#chip {{ background: {bg}; border: 1px solid {border}; border-radius: 7px; padding: 0; min-height: 30px; max-height: 30px; font-size: 9pt; font-weight: 600; }}
QPushButton#chip:hover, QPushButton#chip:focus {{ border-color: {accent}; outline: none; }}
QPushButton#chip[needs="true"] {{ color: {muted}; border-style: dashed; }}
QPushButton#chip[selected="true"] {{ background: {accent}; color: {accent_text}; border-color: {accent}; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {border}; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ height: 0; background: none; }}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:checked {{ border-color: {accent}; color: {accent}; background: {accent_soft}; }}
QPushButton:disabled {{ color: {muted}; }}
QPushButton#primary {{ background: {accent}; color: {accent_text}; border: none; font-weight: 600; }}
QPushButton#primary:disabled {{ background: {border}; color: {muted}; }}
QPushButton#primary[cancel="true"] {{ background: {surface}; color: {text}; border: 1px solid {border}; }}
QPushButton#primary[cancel="true"]:hover {{ border-color: {accent}; }}
QPushButton#primary[cancel="true"]:disabled {{ color: {muted}; }}
QPushButton#link {{ background: transparent; border: none; color: {accent}; padding: 1px 0; min-height: 0; }}
QPushButton#link:hover {{ text-decoration: underline; }}
QToolButton {{ background: transparent; border: none; font-size: 14pt; color: {muted}; padding: 0 6px; }}
QToolButton::menu-indicator {{ image: none; }}
QProgressBar {{ background: {border}; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 2px; }}
QMenu {{ background: {surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
QMenu::item:selected {{ background: {accent_soft}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}
QListWidget#queue {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; padding: 4px; }}
QListWidget#queue::item {{ padding: 3px 6px; border-radius: 5px; }}
QListWidget#queue::item:selected {{ background: {accent_soft}; color: {text}; }}
"""


THEME = dict(DARK)  # the palette in use, for widgets that paint themselves


def restyle(widget: QWidget, **properties) -> None:
    """Set properties the stylesheet selects on, and apply it again."""
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


# Small line icons the stylesheet uses (a dropdown's chevron), drawn in
# the theme's colors. PNG, at 1x and 2x: the app ships without Qt's SVG reader.
ICON_LINES = {
    "chevron": [((4, 6), (8, 10), (12, 6))],
    "check": [((3.5, 8.5), (6.5, 11.5), (12.5, 4.5))],
}


def _theme_icons(color: str) -> dict[str, str]:
    folder = Path(tempfile.gettempdir()) / "Latheport-icons"
    folder.mkdir(exist_ok=True)
    paths = {}
    for name, lines in ICON_LINES.items():
        base = folder / f"{name}-{color.lstrip('#')}"
        for scale, suffix in ((1, ""), (2, "@2x")):
            target = base.with_name(base.name + suffix + ".png")
            if target.exists():
                continue
            img = QImage(16 * scale, 16 * scale, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor(color), 1.6 * scale)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            for line in lines:
                p.drawPolyline([QPointF(x * scale, y * scale) for x, y in line])
            p.end()
            img.save(str(target))
        paths[f"icon_{name}"] = base.with_name(base.name + ".png").as_posix()
    return paths


def apply_theme(app: QApplication) -> None:
    THEME.update(DARK if is_dark() else LIGHT)
    pal = QPalette()
    roles = {"bg": (QPalette.Window, QPalette.AlternateBase), "surface": (QPalette.Base, QPalette.Button, QPalette.ToolTipBase),
             "text": (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.ToolTipText, QPalette.BrightText),
             "accent": (QPalette.Highlight, QPalette.Link, QPalette.LinkVisited), "accent_text": (QPalette.HighlightedText,),
             "muted": (QPalette.PlaceholderText,), "border": (QPalette.Mid, QPalette.Dark, QPalette.Shadow)}
    for key, rs in roles.items():  # dialogs and anything the stylesheet doesn't reach use the same colors
        for r in rs:
            pal.setColor(r, QColor(THEME[key]))
    for r in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, r, QColor(THEME["muted"]))
    app.setPalette(pal)
    icons = _theme_icons(THEME["muted"])
    icons["icon_tick"] = _theme_icons(THEME["accent_text"])["icon_check"]  # on the accent of a ticked box
    app.setStyleSheet(QSS.format(**THEME, **icons))
    viewer = sys.modules.get("latheport.viewer")  # 3D views paint their own background
    if viewer is not None:
        for w in app.allWidgets():
            if isinstance(w, viewer.ModelView):
                w.update()
