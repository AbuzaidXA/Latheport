"""The Settings window: what used to be spread over the main window's menu, in one place, plus the notification area
and Start with Windows. Every control acts as it changes (no OK button) and shows what is true now each time the
window opens: the settings store for Latheport's own choices, the registry and the Start menu for Windows' side.

Settings it holds:
  tray/keep           Keep Latheport in the notification area when its window is closed (asked the first close)
  Start with Windows  the HKCU Run value (startup.py), starting Latheport in the notification area
  player/visualizer   what a song without a cover shows in the player (quickplay.VISUALS)
  update/check        Check for updates once a day
and the buttons and switches that change Windows: the right-click menu, the Start menu shortcut, Default apps."""

from __future__ import annotations

import sys
import weakref

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import defaults, startup
from .chrome import Dialog
from .quickplay import VISUAL_DEFAULT, VISUAL_KEY, VISUALS
from .theme import THEME

KEEP_KEY = "tray/keep"  # "true", "false", or not there: not asked yet


class SettingsDialog(Dialog):
    """☰ → Settings, or Settings in the notification area's menu. `win` is the main window (gui.Window): the
    switches that change Windows go through its own methods, which also say what happened on its status line."""

    def __init__(self, win):
        super().__init__(win, "Settings", THEME)
        # weakly: Qt keeps this dialog (the window's child) and so its Python side alive, and a strong reference
        # back would keep a closed window from ever being freed (Python then frees it at exit, after Qt: a crash)
        self._win = weakref.ref(win)
        self.setObjectName("settings")
        lay = QVBoxLayout(self.body)
        lay.setContentsMargins(20, 4, 20, 16)
        lay.setSpacing(6)

        lay.addWidget(self._section("Notification area"))
        self.keep = QCheckBox("Keep Latheport in the notification area when its window is closed")
        lay.addWidget(self.keep)
        lay.addWidget(self._note("Watched folders go on converting, and what's playing can be paused or skipped "
                                 "from its icon's menu."))
        self.autostart = QCheckBox("Start with Windows, in the notification area")
        lay.addWidget(self.autostart)

        lay.addWidget(self._section("Player"))
        row = QHBoxLayout()
        row.setSpacing(10)
        label = QLabel("A song without a cover shows")
        self.visual = QComboBox()
        for name, text in VISUALS.items():
            self.visual.addItem(text, name)
        label.setBuddy(self.visual)
        row.addWidget(label)
        row.addWidget(self.visual, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.default_btn = QPushButton("Make Latheport the default player…")
        self.undefault_btn = QPushButton("Remove from Default apps")
        row.addWidget(self.default_btn)
        row.addWidget(self.undefault_btn)
        row.addStretch(1)
        self.player_row = QWidget()
        self.player_row.setLayout(row)
        row.setContentsMargins(0, 4, 0, 0)
        lay.addWidget(self.player_row)

        self.windows_title = self._section("Windows")
        lay.addWidget(self.windows_title)
        self.context = QCheckBox("“Open with Latheport” in the right-click menu of files and folders")
        self.start_menu = QCheckBox("A shortcut in the Start menu")
        lay.addWidget(self.context)
        lay.addWidget(self.start_menu)

        lay.addWidget(self._section("Updates"))
        self.updates = QCheckBox("Check for updates once a day")
        lay.addWidget(self.updates)

        lay.addSpacing(10)
        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.watch_btn = QPushButton("Watch folders…")
        self.engines_btn = QPushButton("Engines…")
        close = QPushButton("Close")
        close.setObjectName("primary")
        close.setDefault(True)
        row.addWidget(self.watch_btn)
        row.addWidget(self.engines_btn)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)

        windows = sys.platform == "win32"
        for w in (self.autostart, self.windows_title, self.context, self.start_menu, self.player_row):
            w.setVisible(windows)
        self.refresh()
        self.keep.toggled.connect(self._keep)
        self.autostart.toggled.connect(self._autostart)
        self.visual.currentIndexChanged.connect(lambda _i: self.win.set_visualizer(str(self.visual.currentData())))
        self.default_btn.clicked.connect(self._default)
        self.undefault_btn.clicked.connect(self._undefault)
        self.context.toggled.connect(self._context)
        self.start_menu.toggled.connect(self._start_menu)
        self.updates.toggled.connect(lambda on: self.win.toggle_updates(on))
        self.watch_btn.clicked.connect(lambda: self.win.show_watch())
        self.engines_btn.clicked.connect(lambda: self.win.show_engines())
        close.clicked.connect(self.accept)
        self.setMinimumWidth(520)

    @property
    def win(self):
        return self._win()

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("section")
        label.setContentsMargins(0, 12, 0, 2)
        return label

    @staticmethod
    def _note(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        label.setContentsMargins(24, 0, 0, 4)  # under its tick box's words
        return label

    def refresh(self) -> None:
        """Every control as things are now (another window, Explorer or the registry may have changed them)."""
        s = self.win.settings
        for box, on in ((self.keep, s.value(KEEP_KEY, "") == "true"),
                        (self.autostart, startup.enabled(self.win.run_key)),
                        (self.updates, s.value("update/check", "true") != "false"),
                        (self.context, self.win.context_menu_installed()),
                        (self.start_menu, self.win.start_menu_installed())):
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)
        name = str(s.value(VISUAL_KEY, VISUAL_DEFAULT) or "")
        self.visual.blockSignals(True)
        self.visual.setCurrentIndex(max(0, self.visual.findData(name if name in VISUALS else VISUAL_DEFAULT)))
        self.visual.blockSignals(False)
        self.undefault_btn.setVisible(defaults.installed())

    def _keep(self, on: bool) -> None:
        self.win.set_keep(on)
        self.refresh()  # turning it off also stops Start with Windows

    def _autostart(self, on: bool) -> None:
        self.win.set_autostart(on)
        self.refresh()  # turning it on also keeps Latheport in the notification area

    def _default(self) -> None:
        self.win.choose_default_player()
        self.refresh()

    def _undefault(self) -> None:
        self.win.remove_default_player()
        self.refresh()

    def _context(self, on: bool) -> None:
        if on != self.win.context_menu_installed():
            self.win.toggle_context_menu()
        self.refresh()

    def _start_menu(self, on: bool) -> None:
        if on != self.win.start_menu_installed():
            self.win.toggle_start_menu()
        self.refresh()

    def showEvent(self, e) -> None:
        self.refresh()
        super().showEvent(e)
        self.adjustSize()

