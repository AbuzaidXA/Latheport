"""The Settings window: what used to be spread over the main window's menu, in one place, plus the notification area
and Start with Windows. Every control acts as it changes (no OK button) and shows what is true now each time the
window opens: the settings store for Latheport's own choices, the registry and the Start menu for Windows' side.

Settings it holds:
  tray/keep           Keep Latheport in the notification area when its window is closed (asked the first close)
  Start with Windows  the HKCU Run value (startup.py), starting Latheport in the notification area
  player/visualizer   what a song without a cover shows in the player (quickplay.VISUALS)
  picker/...          Pick a colour: its shortcut anywhere (on or off, and which keys), what a pick copies, the
                      loupe's zoom and how much the screen darkens while picking (picker/__init__.py)
  update/check        Check for updates once a day
and the buttons and switches that change Windows: the right-click menu, the Start menu shortcut, Default apps."""

from __future__ import annotations

import sys
import weakref

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import defaults, startup
from .chrome import Dialog
from .picker import (
    COPY_CHOICES,
    COPY_DEFAULT,
    COPY_KEY,
    DIM_KEY,
    SHORTCUT_PRESETS,
    ZOOM_KEY,
)
from .picker.overlay import ZOOM_DEFAULT, ZOOMS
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

        self.picker_title = self._section("Pick a colour")
        lay.addWidget(self.picker_title)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.shortcut_on = QCheckBox("Pick a colour anywhere with")
        self.shortcut = QComboBox()
        self.shortcut.setEditable(True)
        self.shortcut.addItems(SHORTCUT_PRESETS)
        self.shortcut.setToolTip("Ctrl, Alt, Shift or Win with a key, as Win+Alt+C; or a function key on its own")
        row.addWidget(self.shortcut_on)
        row.addWidget(self.shortcut, 1)
        lay.addLayout(row)
        self.shortcut_note = self._note("")
        lay.addWidget(self.shortcut_note)
        row = QHBoxLayout()
        row.setSpacing(10)
        label = QLabel("A pick copies")
        self.copy_choice = QComboBox()
        for key, text in COPY_CHOICES.items():
            self.copy_choice.addItem(text, key)
        label.setBuddy(self.copy_choice)
        zlabel = QLabel("Loupe")
        self.zoom = QComboBox()
        for z in ZOOMS:
            self.zoom.addItem("Off" if z == 1 else f"{z}x", z)
        zlabel.setBuddy(self.zoom)
        row.addWidget(label)
        row.addWidget(self.copy_choice, 1)
        row.addSpacing(8)
        row.addWidget(zlabel)
        row.addWidget(self.zoom)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(10)
        dlabel = QLabel("Darken the screen while picking")
        self.dim = QSlider(Qt.Horizontal)
        self.dim.setRange(0, 60)
        self.dim.setSingleStep(5)
        self.dim.setPageStep(10)
        self.dim_value = QLabel("0%")
        self.dim_value.setMinimumWidth(36)
        dlabel.setBuddy(self.dim)
        self.picker_btn = QPushButton("Open Pick a colour…")
        row.addWidget(dlabel)
        row.addWidget(self.dim, 1)
        row.addWidget(self.dim_value)
        row.addWidget(self.picker_btn)
        lay.addLayout(row)
        self.picker_widgets = [self.picker_title, self.shortcut_on, self.shortcut, self.shortcut_note, label,
                               self.copy_choice, zlabel, self.zoom, dlabel, self.dim, self.dim_value, self.picker_btn]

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
        for w in (self.autostart, self.windows_title, self.context, self.start_menu, self.player_row,
                  *self.picker_widgets):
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
        self.shortcut_on.toggled.connect(lambda on: self._shortcut(on=on))
        self.shortcut.lineEdit().editingFinished.connect(lambda: self._shortcut(text=self.shortcut.currentText()))
        self.shortcut.activated.connect(lambda _i: self._shortcut(text=self.shortcut.currentText()))
        self.copy_choice.currentIndexChanged.connect(
            lambda _i: self.win.settings.setValue(COPY_KEY, str(self.copy_choice.currentData())))
        self.zoom.currentIndexChanged.connect(lambda _i: self.win.settings.setValue(ZOOM_KEY, str(self.zoom.currentData())))
        self.dim.valueChanged.connect(self._dim_moved)
        self.dim.sliderReleased.connect(self._dim_kept)
        self.picker_btn.clicked.connect(lambda: self.win.colour_picker.show_window())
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
        picker = self.win.colour_picker
        self.shortcut_on.blockSignals(True)
        self.shortcut_on.setChecked(picker.shortcut_on)
        self.shortcut_on.blockSignals(False)
        self.shortcut.blockSignals(True)
        self.shortcut.setCurrentText(picker.shortcut)
        self.shortcut.blockSignals(False)
        self._shortcut_note()
        for box, key, default in ((self.copy_choice, COPY_KEY, COPY_DEFAULT), (self.zoom, ZOOM_KEY, ZOOM_DEFAULT)):
            v = str(s.value(key, default) or default)
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(int(v) if box is self.zoom and v.isdigit() else v)))
            box.blockSignals(False)
        try:
            dim = int(s.value(DIM_KEY, 0) or 0)
        except (TypeError, ValueError):
            dim = 0
        self.dim.blockSignals(True)
        self.dim.setValue(dim)
        self.dim.blockSignals(False)
        self.dim_value.setText(f"{self.dim.value()}%")
        name = str(s.value(VISUAL_KEY, VISUAL_DEFAULT) or "")
        self.visual.blockSignals(True)
        self.visual.setCurrentIndex(max(0, self.visual.findData(name if name in VISUALS else VISUAL_DEFAULT)))
        self.visual.blockSignals(False)
        self.undefault_btn.setVisible(defaults.installed())

    def _shortcut(self, text: str | None = None, on: bool | None = None) -> None:
        picker = self.win.colour_picker
        if text is not None:
            from .picker import hotkey
            try:
                text = hotkey.normal(text)
            except hotkey.ShortcutError as exc:
                self.shortcut_note.setText(f"{exc}. Still {picker.shortcut}.")
                return
            if text == picker.shortcut and on is None:
                self._shortcut_note()
                return
        picker.set_shortcut(text, on)
        self.shortcut.blockSignals(True)
        self.shortcut.setCurrentText(picker.shortcut)
        self.shortcut.blockSignals(False)
        self._shortcut_note()

    def _shortcut_note(self) -> None:
        picker = self.win.colour_picker
        if not picker.shortcut_on:
            text = "Off: pick from the notification area's menu, ☰ → Pick a colour, or F12 in its window."
        elif picker.shortcut_error:
            text = f"Not taken: {picker.shortcut_error}. Choose other keys."
        elif picker.shortcut_id is not None:
            text = f"{picker.shortcut} works in every program while Latheport is open or in the notification area."
        else:
            text = f"{picker.shortcut} works in every program once Latheport is open."
        self.shortcut_note.setText(text)

    def _dim_moved(self, v: int) -> None:
        self.dim_value.setText(f"{v}%")
        if not self.dim.isSliderDown():  # the keys or a click: kept at once; a drag when it's let go
            self._dim_kept()

    def _dim_kept(self) -> None:
        self.win.settings.setValue(DIM_KEY, str(self.dim.value()))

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

