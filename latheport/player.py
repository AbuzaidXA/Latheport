"""Latheport's player: video and music in reelport's own window, Latheport's controls laid over it.

The first picture is reelport's. packaging/gui_entry.py calls quickplay.start() on its first lines, so the
window, Direct3D, the file and the sound are up on reelport's threads before this module is even imported.
Here Qt adopts that session and adds the controls: a translucent bar floating over the bottom of the video
(it hides when the mouse rests while a video plays) and, for music, a panel with the cover picture or the
title over the whole window. Both are windows of Qt's own, owned by reelport's window: always just above it,
never in the taskbar, never taking the keyboard. Keys, double-clicks, the wheel and dropped files reach the
player as reelport INPUT events (reelport.h, RP_HOST_INPUT); Space pauses inside reelport itself.

This module never imports gui.py: Convert... and Edit... hand the file to Latheport's main window (the open
one, or a new process: instance.open_in_window), so playing costs only Qt and this file.

Stage 7b: a playlist (several files, a folder or an M3U, with next and previous; drops add to it), resume (resume.py),
chapters, speed with the pitch kept (reelport's stretcher), an A-B loop, frame steps, a screenshot of the frame as a
PNG at the video's own size, a mini player, and a right-click menu that reaches all of it. The keys are in KEYS.

Stage 7d: a song without a cover shows a visualizer (bars: the spectrum; levels: a meter a channel) where the cover
would be, drawn by reelport on the graphics card into a window of the panel's (VisualView) from the sound being
played, in the theme's colours. "player/visualizer" in the settings picks it ("bars", the default, "levels" or
"off": the note). The right-click menu and the main window's menu change it.

Pick a colour (M9): I (or the right-click menu) pauses and turns the pointer into an eyedropper over the picture: the
colour and the pixel of the frame itself under it show in the bar, and a click keeps it in Pick a colour's history
(picker/history.py, shared with the main window), copied as Settings says. Esc or a right click puts it away."""

from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import reelport
from PySide6.QtCore import (
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    QStandardPaths,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QWindow,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import cover, playlist, quickplay, recent, resume, theme

SEEK_STEP = 5.0       # seconds an arrow key moves; with Ctrl, SEEK_BIG
SEEK_BIG = 30.0
VOLUME_STEP = 0.05    # an Up/Down key or a wheel notch
IDLE_MS = 3000        # the bar hides after the mouse rests this long over a playing video
SCRUB_MS = 80         # while the seek bar is dragged, a keyframe seek at most this often
BAR_W, BAR_H = 920, 84  # the bar's widest and its height (logical pixels)
MARGIN = 16
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)  # what [ and ] step through
NOTICE_MS = 2500      # a notice (speed, loop, chapter, screenshot) stays this long in the bar
BURST_S = 2.0         # files handed over this soon after the last (several picked in Explorer) are added, not played
CHAPTER_BACK_S = 1.5  # Page Up this far into a chapter goes to its start; sooner, to the chapter before
LIST_W = 340          # the playlist panel's width (logical pixels)
MINI_W = 400          # the mini player's width (logical pixels)
VISUAL_KEY, VISUALS, VISUAL_DEFAULT = quickplay.VISUAL_KEY, quickplay.VISUALS, quickplay.VISUAL_DEFAULT
VISUAL_W = 1.8        # the visualizer's width, as a share of the cover's side (it is as tall as a cover)

# virtual-key codes (RP_INPUT_KEY's a) and modifier bits (its b)
VK_BACK, VK_RETURN, VK_ESCAPE, VK_END, VK_HOME = 0x08, 0x0D, 0x1B, 0x23, 0x24
VK_PRIOR, VK_NEXT = 0x21, 0x22  # Page Up, Page Down
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x25, 0x26, 0x27, 0x28
VK_C, VK_F, VK_L, VK_M, VK_N, VK_O, VK_P, VK_S = 0x43, 0x46, 0x4C, 0x4D, 0x4E, 0x4F, 0x50, 0x53
VK_I = 0x49
VK_PLAY_PAUSE, VK_MEDIA_NEXT, VK_MEDIA_PREV = 0xB3, 0xB0, 0xB1
VK_EQUALS, VK_COMMA, VK_PERIOD, VK_OPEN, VK_CLOSE = 0xBB, 0xBC, 0xBE, 0xDB, 0xDD  # = , . [ ]
SHIFT, CTRL, ALT = 1, 2, 4

# Every key the player answers, as the README and the right-click menu list them.
KEYS = [
    ("Space", "Play or pause"),
    ("Left, Right", "5 s back or on (Ctrl: 30 s)"),
    ("Up, Down, mouse wheel", "Volume"),
    ("M", "Mute"),
    ("F, Alt+Enter, double-click", "Full screen (Esc leaves it)"),
    ("Home", "Back to the start"),
    ("N, P", "Next or previous file in the playlist"),
    ("Page Down, Page Up", "Next or previous chapter"),
    ("C", "Chapter menu"),
    ("], [", "Faster or slower (0.25x to 4x, pitch kept)"),
    ("=, Backspace", "Normal speed"),
    ("L", "A-B loop: start, end, off"),
    (". ,", "One frame on or back (pauses)"),
    ("S", "Screenshot of the frame (PNG, the video's own size)"),
    ("I", "Pick a colour from the picture (pauses; Esc puts the eyedropper away)"),
    ("Ctrl+L", "Playlist"),
    ("Ctrl+M", "Mini player (small, always on top)"),
    ("Ctrl+O", "Open files"),
    ("Ctrl+Shift+O", "Open a folder"),
    ("Ctrl+S", "Save the playlist (M3U8)"),
]

user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
                                  wintypes.DWORD, wintypes.DWORD) if sys.platform == "win32" else None
EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND, EVENT_OBJECT_LOCATIONCHANGE = 0x0016, 0x0017, 0x800B
GW_HWNDPREV, GWL_EXSTYLE, WS_EX_TOPMOST = 3, -20, 0x0008
HWND_TOP, HWND_TOPMOST = 0, -1
if user32 is not None:
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, wintypes.UINT]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, ctypes.c_void_p,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def clock(seconds: float) -> str:
    """0:05, 12:34, 1:02:03"""
    s = max(0, int(seconds))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def speed_text(s: float) -> str:
    """1×, 0.25×, 1.5×"""
    return f"{s:g}×"


def shot_name(stem: str, seconds: float) -> str:
    """'film 00-01-02.033.png': the file's name and the frame's time (no colons: Windows names can't have them)."""
    ms = round(max(0.0, seconds) * 1000)
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    return f"{stem} {h:02d}-{m:02d}-{rest // 1000:02d}.{rest % 1000:03d}.png"


def visual_choice(settings: QSettings) -> str:
    """The visualizer setting ("bars", "levels" or "off"; anything else is the default)."""
    v = str(settings.value(VISUAL_KEY, VISUAL_DEFAULT) or "")
    return v if v in VISUALS else VISUAL_DEFAULT


def visual_palettes() -> tuple[reelport.VisualColours, reelport.VisualColours, bool]:
    """Latheport's light and dark palettes for reelport's visualizer, and whether the dark one is in use."""
    def of(t: dict) -> reelport.VisualColours:
        return reelport.VisualColours.from_hex(background=t["bg"], surface=t["surface"], border=t["border"],
                                               bar=t["accent"], bar_low=t["accent_soft"], peak=t["text"], hot=t["error"])
    return of(theme.LIGHT), of(theme.DARK), theme.THEME["bg"] == theme.DARK["bg"]


def colour(key: str, alpha: int = 255) -> QColor:
    c = QColor(theme.THEME[key])
    c.setAlpha(alpha)
    return c


# ---------------------------------------------------------------- icons, on a 24 x 24 grid

def icon_paths(name: str) -> tuple[QPainterPath, QPainterPath]:
    """The icon as (what's filled, what's drawn as lines)."""
    fill, line = QPainterPath(), QPainterPath()
    if name == "play":
        fill.moveTo(7, 4.5)
        fill.lineTo(19.5, 12)
        fill.lineTo(7, 19.5)
        fill.closeSubpath()
    elif name == "pause":
        fill.addRoundedRect(QRectF(6, 5, 4, 14), 1, 1)
        fill.addRoundedRect(QRectF(14, 5, 4, 14), 1, 1)
    elif name.startswith("volume") or name == "mute":
        fill.moveTo(3, 9.5)  # the speaker
        for x, y in ((7, 9.5), (12, 5), (12, 19), (7, 14.5), (3, 14.5)):
            fill.lineTo(x, y)
        fill.closeSubpath()
        if name == "mute":
            line.moveTo(16, 9)
            line.lineTo(21, 15)
            line.moveTo(21, 9)
            line.lineTo(16, 15)
        if name in ("volume1", "volume2"):  # sound waves, one or two
            line.moveTo(15.5, 9)
            line.quadTo(17.5, 12, 15.5, 15)
        if name == "volume2":
            line.moveTo(18.5, 6)
            line.quadTo(22.5, 12, 18.5, 18)
    elif name in ("full", "window"):
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            cx, cy = 12 + sx * 8, 12 + sy * 7
            if name == "full":  # corners pointing out
                line.moveTo(cx - sx * 5, cy)
                line.lineTo(cx, cy)
                line.lineTo(cx, cy - sy * 4.5)
            else:  # corners pointing in
                ix, iy = cx - sx * 2, cy - sy * 2
                line.moveTo(ix - sx * 5, iy)
                line.lineTo(ix, iy)
                line.lineTo(ix, iy + sy * 4.5)
    elif name in ("prev", "next"):  # a triangle against a bar
        s = 1 if name == "next" else -1
        fill.moveTo(12 - s * 6, 6)
        fill.lineTo(12 + s * 4, 12)
        fill.lineTo(12 - s * 6, 18)
        fill.closeSubpath()
        fill.addRoundedRect(QRectF(16.5 if s > 0 else 5.3, 6, 2.2, 12), 1, 1)
    elif name == "list":  # three lines, a dot before each
        for y in (7, 12, 17):
            fill.addEllipse(QPointF(5.5, y), 1.4, 1.4)
            line.moveTo(9.5, y)
            line.lineTo(19.5, y)
    elif name == "chapters":  # a bookmark
        line.moveTo(7, 4)
        line.lineTo(17, 4)
        line.lineTo(17, 20)
        line.lineTo(12, 16)
        line.lineTo(7, 20)
        line.closeSubpath()
    elif name in ("mini", "unmini"):  # a screen with a small picture in its corner (or a big one)
        line.addRoundedRect(QRectF(3, 5, 18, 14), 2, 2)
        fill.addRoundedRect(QRectF(12, 11, 7, 6) if name == "mini" else QRectF(5, 7, 14, 10), 1, 1)
    elif name == "note":  # a music note, for a song without a cover
        fill.addEllipse(QPointF(8, 17.5), 3.2, 2.6)
        fill.addEllipse(QPointF(16, 15), 3.2, 2.6)
        line.moveTo(11, 17.5)
        line.lineTo(11, 4)
        line.lineTo(19, 2.5)
        line.lineTo(19, 15)
    return fill, line


def paint_icon(p: QPainter, name: str, r: QRectF, ink: QColor, width: float = 1.8) -> None:
    """The icon drawn into r (a square) in ink."""
    fill, line = icon_paths(name)
    p.save()
    p.translate(r.x(), r.y())
    p.scale(r.width() / 24, r.height() / 24)
    pen = QPen(ink, width * 24 / r.width())
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(ink)
    p.drawPath(fill)
    p.setBrush(Qt.NoBrush)
    p.drawPath(line)
    p.restore()


# ---------------------------------------------------------------- the controls

class Button(QAbstractButton):
    """An icon (play, volume, full screen) or a word (Convert...), in the bar's style; never takes focus."""

    def __init__(self, icon: str = "", text: str = "", tip: str = "", size: int = 36):
        super().__init__()
        self.icon = icon
        self.setText(text)
        self.setToolTip(tip)
        self.setAccessibleName(tip or text)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.measured = False  # set as the bar is first shown: see sizeHint
        if text:
            f = QFont(self.font())
            f.setPointSizeF(9.5)
            f.setWeight(QFont.DemiBold)
            self.setFont(f)
            self.setFixedHeight(30)
        else:
            self.setFixedSize(size, size)

    def sizeHint(self) -> QSize:
        """Measured when the bar is first laid out, not when it's made: the first text measured costs Qt 0.1 to
        0.2 s of font set-up, which a song's cover doesn't wait for (Player.show_controls)."""
        if self.text():
            if not self.measured:  # Qt lays the hidden bar out too: a stand-in width until it is shown
                return QSize(80, 30)
            return QSize(int(QFontMetricsF(self.font()).horizontalAdvance(self.text())) + 28, 30)
        return QSize(self.width(), self.height())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hot = self.underMouse() and self.isEnabled()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.text():
            p.setPen(QPen(colour("accent" if hot else "border"), 1))
            p.setBrush(colour("accent_soft" if self.isDown() else "surface", 0 if not hot else 255))
            p.drawRoundedRect(r, 8, 8)
            p.setPen(colour("text" if self.isEnabled() else "muted"))
            p.drawText(r, Qt.AlignCenter, self.text())
        else:
            if hot or self.isDown():
                p.setPen(Qt.NoPen)
                p.setBrush(colour("accent_soft"))
                p.drawRoundedRect(r, 9, 9)
            ink = colour("accent" if self.isDown() else "text" if self.isEnabled() else "border")
            inset = 6 if self.icon in ("play", "pause") and self.width() >= 40 else 7
            paint_icon(p, self.icon, QRectF(inset, inset, self.width() - 2 * inset, self.height() - 2 * inset), ink)
        p.end()


class SeekBar(QWidget):
    """The file's time line: click anywhere, or drag. Dragging seeks to keyframes as it goes (scrub) and to the
    exact frame where it's let go (seek)."""
    scrub = Signal(float)
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.duration = 0.0
        self.position = 0.0
        self.dragging = False
        self.hover_x: float | None = None
        self.marks: list[float] = []  # chapter starts, drawn as ticks
        self.loop: tuple[float | None, float | None] = (None, None)  # the A-B loop's ends
        self.setFixedHeight(22)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAccessibleName("Position")

    def set_times(self, position: float, duration: float) -> None:
        if duration > 0:
            self.duration = duration
        if not self.dragging:
            self.position = position
        self.update()

    def set_marks(self, marks: list[float]) -> None:
        self.marks = [m for m in marks if m > 0]
        self.update()

    def set_loop(self, a: float | None, b: float | None) -> None:
        self.loop = (a, b)
        self.update()

    def _groove(self) -> QRectF:
        return QRectF(8, self.height() / 2 - 2, max(1.0, self.width() - 16), 4)

    def time_at(self, x: float) -> float:
        g = self._groove()
        return min(max((x - g.x()) / g.width(), 0.0), 1.0) * self.duration

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton or self.duration <= 0:
            return
        self.dragging = True
        self.position = self.time_at(e.position().x())
        self.scrub.emit(self.position)
        self.update()

    def mouseMoveEvent(self, e) -> None:
        self.hover_x = e.position().x()
        if self.dragging:
            self.position = self.time_at(e.position().x())
            self.scrub.emit(self.position)
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self.dragging and e.button() == Qt.LeftButton:
            self.dragging = False
            self.position = self.time_at(e.position().x())
            self.seek.emit(self.position)
            self.update()

    def leaveEvent(self, e) -> None:
        self.hover_x = None
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = self._groove()
        p.setPen(Qt.NoPen)
        p.setBrush(colour("border"))
        p.drawRoundedRect(g, 2, 2)

        def x_of(t: float) -> float:
            return g.x() + g.width() * min(max(t / self.duration, 0.0), 1.0) if self.duration > 0 else g.x()
        a, b = self.loop
        if a is not None:  # the loop: a soft band from A to B (or to the end while B isn't set), a post at each end
            right = x_of(b) if b is not None else x_of(self.duration)
            p.setBrush(colour("accent", 70))
            p.drawRoundedRect(QRectF(x_of(a), g.y() - 5, max(2.0, right - x_of(a)), g.height() + 10), 3, 3)
            p.setBrush(colour("accent"))
            for t in (a, b):
                if t is not None:
                    p.drawRect(QRectF(x_of(t) - 1, g.y() - 6, 2, g.height() + 12))
        share = self.position / self.duration if self.duration > 0 else 0.0
        done = QRectF(g.x(), g.y(), g.width() * min(max(share, 0.0), 1.0), g.height())
        p.setBrush(colour("accent"))
        p.drawRoundedRect(done, 2, 2)
        if self.marks and self.duration > 0:  # chapters: a gap in the line at each start
            p.setBrush(colour("surface"))
            for t in self.marks:
                p.drawRect(QRectF(x_of(t) - 1, g.y() - 1, 2, g.height() + 2))
            p.setBrush(colour("accent"))
        big = self.dragging or self.hover_x is not None
        radius = 7 if big else 5
        p.drawEllipse(QPointF(done.right(), g.center().y()), radius, radius)
        p.end()


class VolumeSlider(QWidget):
    """0 to 100 %: click or drag."""
    moved = Signal(float)

    def __init__(self):
        super().__init__()
        self.value = 1.0
        self.muted = False
        self.setFixedSize(84, 22)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Volume")

    def set_value(self, v: float, muted: bool) -> None:
        self.value, self.muted = v, muted
        self.setToolTip(f"Volume {round(v * 100)}%" + (" (muted)" if muted else ""))
        self.update()

    def _at(self, x: float) -> float:
        return min(max((x - 6) / (self.width() - 12), 0.0), 1.0)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.moved.emit(self._at(e.position().x()))

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.LeftButton:
            self.moved.emit(self._at(e.position().x()))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QRectF(6, self.height() / 2 - 2, self.width() - 12, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(colour("border"))
        p.drawRoundedRect(g, 2, 2)
        v = 0.0 if self.muted else self.value
        p.setBrush(colour("muted" if self.muted else "accent"))
        p.drawRoundedRect(QRectF(g.x(), g.y(), g.width() * v, g.height()), 2, 2)
        p.drawEllipse(QPointF(g.x() + g.width() * self.value, g.center().y()), 5, 5)
        p.end()


class Floating(QWidget):
    """A frameless window of Qt's laid over reelport's video window: it never takes the keyboard or the
    taskbar, and it's owned by the video window so it stays just above it."""

    def __init__(self, translucent: bool):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        if translucent:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.player: Player | None = None

    def own(self, video: int) -> None:
        """Makes reelport's window this one's owner (Qt sets it again each time the window is shown)."""
        if not video or QGuiApplication.platformName() != "windows":
            return
        self.winId()
        foreign = QWindow.fromWinId(video)
        self.windowHandle().setTransientParent(foreign)
        self._foreign = foreign  # kept alive with this window

    # input that lands on these windows is the player's too
    def mousePressEvent(self, e) -> None:
        if self.player:
            self.player.activity()
            self.player.focus_video()

    def mouseDoubleClickEvent(self, e) -> None:
        if self.player and e.button() == Qt.LeftButton:
            self.player.toggle_fullscreen()

    def mouseMoveEvent(self, e) -> None:
        if self.player:
            self.player.activity()

    def wheelEvent(self, e) -> None:
        if self.player:
            self.player.change_volume(VOLUME_STEP * e.angleDelta().y() / 120)

    def contextMenuEvent(self, e) -> None:
        if self.player:
            self.player.show_menu(e.globalPos())

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files and self.player:
            e.acceptProposedAction()
            self.player.open_dropped(files)


class Dropper(Floating):
    """The eyedropper: an all but invisible window over the video while picking a colour from the paused frame.
    It takes the clicks and the pointer's moves; the keys stay with the video window (Esc comes through key())."""

    def __init__(self):
        super().__init__(translucent=True)
        self.setObjectName("playerDropper")
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))  # 1 in 255: still takes the clicks, shows nothing
        p.end()

    def _client(self, e) -> tuple[float, float]:
        dpr = self.devicePixelRatioF()
        return e.position().x() * dpr, e.position().y() * dpr

    def mouseMoveEvent(self, e) -> None:
        if self.player:
            self.player.dropper_at(*self._client(e))

    def mousePressEvent(self, e) -> None:
        if not self.player:
            return
        if e.button() == Qt.LeftButton:
            self.player.dropper_pick(*self._client(e))
        else:
            self.player.stop_dropper()

    def mouseDoubleClickEvent(self, e) -> None:
        pass

    def contextMenuEvent(self, e) -> None:
        pass


class Bar(Floating):
    """The controls: the time line on top; play, the time, the name, the volume, Convert..., Edit... and full
    screen under it. A rounded card in the theme's surface colour, slightly see-through."""

    def __init__(self):
        super().__init__(translucent=True)
        self.setObjectName("playerBar")
        self.setStyleSheet("QWidget { background: transparent; }")  # the card is painted below, words on it
        self.setWindowTitle("Latheport controls")
        self.setMouseTracking(True)
        self.painted = False
        self.seekbar = SeekBar()
        self.prev = Button("prev", tip="Previous file (P)", size=32)
        self.play = Button("play", tip="Play (Space)", size=40)
        self.next = Button("next", tip="Next file (N)", size=32)
        self.time = QWidget()
        self.time.setFixedHeight(30)
        self.time_text = "0:00 / 0:00"
        self.time.paintEvent = self._paint_time
        self.name = QWidget()
        self.name.setFixedHeight(30)
        self.name_text = ""
        self.notice_text = ""  # shown in the name's place for a moment (Player.notice)
        self.name.paintEvent = self._paint_name
        self.speed = Button(text=speed_text(1.0), tip="Speed (] faster, [ slower, = normal)")
        self.chapters = Button("chapters", tip="Chapters (C; Page Up, Page Down)", size=32)
        self.list = Button("list", tip="Playlist (Ctrl+L)", size=32)
        self.volume_btn = Button("volume2", tip="Mute (M)")
        self.volume = VolumeSlider()
        self.convert = Button(text="Convert…", tip="Convert this file in Latheport's main window")
        self.edit = Button(text="Edit…", tip="Trim, crop and adjust this file in Latheport's editor")
        self.mini = Button("mini", tip="Mini player (Ctrl+M)", size=32)
        self.full = Button("full", tip="Full screen (F, double-click)")
        self.prev.hide()
        self.next.hide()
        self.chapters.hide()
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.seekbar)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.prev)
        row.addWidget(self.play)
        row.addWidget(self.next)
        row.addWidget(self.time)
        row.addSpacing(6)
        row.addWidget(self.name, 1)
        row.addSpacing(6)
        row.addWidget(self.speed)
        row.addWidget(self.chapters)
        row.addWidget(self.list)
        row.addWidget(self.volume_btn)
        row.addWidget(self.volume)
        row.addSpacing(8)
        row.addWidget(self.convert)
        row.addWidget(self.edit)
        row.addWidget(self.mini)
        row.addWidget(self.full)
        self.is_mini = False
        self.full_only = (self.speed, self.list, self.volume, self.convert, self.edit, self.full)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 8)
        lay.setSpacing(2)
        lay.addLayout(top)
        lay.addLayout(row)
        f = QFont(self.font())
        f.setPointSizeF(9.5)
        self.time.setFont(f)
        self.name.setFont(f)
        self.fit_due = True  # measured as the bar is first shown (see Button.sizeHint)

    def setVisible(self, visible: bool) -> None:
        if visible and self.fit_due:
            for b in (self.convert, self.edit, self.speed):
                b.measured = True
                b.updateGeometry()
            self._fit_time()
        super().setVisible(visible)

    def set_mini(self, on: bool, chapters: bool) -> None:
        """The mini player's bar: play, the time and the way back; the rest waits for the full window."""
        self.is_mini = on
        for w in self.full_only:
            w.setVisible(not on)
        self.chapters.setVisible(chapters and not on)
        self.mini.icon = "unmini" if on else "mini"
        self.mini.setToolTip("Back to the full window (Ctrl+M)" if on else "Mini player (Ctrl+M)")
        self.mini.update()

    def _fit_time(self) -> None:
        """Wide enough for any time of this length, so the name beside it doesn't move as the seconds go by."""
        self.fit_due = False
        widest = "".join("0" if ch.isdigit() else ch for ch in self.time_text)
        self.time.setFixedWidth(int(QFontMetricsF(self.time.font()).horizontalAdvance(widest)) + 8)

    def set_time_text(self, text: str) -> None:
        if text != self.time_text:
            if len(text) != len(self.time_text):
                self.time_text = text
                if not self.fit_due:
                    self._fit_time()
            self.time_text = text
            if self.isVisible():
                self.time.update()

    def set_name(self, text: str) -> None:
        self.name_text = text
        self.name.setToolTip(text)
        self.name.update()

    def _paint_time(self, e) -> None:
        p = QPainter(self.time)
        p.setPen(colour("text"))
        p.drawText(QRectF(self.time.rect()), Qt.AlignVCenter | Qt.AlignLeft, self.time_text)
        p.end()

    def set_notice(self, text: str) -> None:
        self.notice_text = text
        self.name.update()

    def _paint_name(self, e) -> None:
        p = QPainter(self.name)
        notice = bool(self.notice_text)
        if notice:
            f = QFont(self.name.font())
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
        p.setPen(colour("accent" if notice else "muted"))
        fm = QFontMetricsF(p.font())
        p.drawText(QRectF(self.name.rect()), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(self.notice_text or self.name_text, Qt.ElideMiddle, self.name.width()))
        p.end()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(colour("border", 200), 1))
        p.setBrush(colour("surface", 235))
        p.drawRoundedRect(r, 12, 12)
        p.end()
        if not self.painted:
            self.painted = True
            if self.player:
                QTimer.singleShot(0, self.player.controls_shown)


class VisualView(QWidget):
    """Where reelport draws the visualizer: a native child window of the song panel, the size of a wide cover.
    reelport makes its own swap chain on it and draws all of it; Qt paints it only until then (the card on the
    panel's background, so it never shows black). Clicks, the wheel and the right-click menu go on to the panel."""

    def __init__(self, panel: QWidget, native: bool):
        super().__init__(panel)
        self.native = native
        if native:
            self.setAttribute(Qt.WA_NativeWindow)
            self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setMouseTracking(True)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), colour("bg"))
        p.setPen(QPen(colour("border"), 1))
        p.setBrush(colour("surface"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        p.end()


class Panel(Floating):
    """What a song shows (the cover, or a note and the title) and what a file that can't be played shows (why,
    and what else to do with it), over the whole video window.

    A song without a cover shows the visualizer (the widget `visual_factory` makes, a callable taking the panel)
    where the cover would be, when `visual_wanted`; else the note."""
    visual_factory = None

    def __init__(self):
        super().__init__(translucent=False)
        self.setObjectName("playerPanel")
        self.setWindowTitle("Latheport")
        self.setMouseTracking(True)
        self.picture: QImage | None = None
        self.title = ""
        self.subtitle = ""
        self.error = ""
        self.visual: QWidget | None = None
        self.visual_wanted = True
        self.song = False
        self.words = False  # the first paint leaves the words out (they follow at once): see paintEvent
        self.after_first_paint = None

    def show_song(self, title: str, subtitle: str, picture: QImage | None) -> None:
        self.error = ""
        self.song = True
        self.title, self.subtitle, self.picture = title, subtitle, picture
        self.show_visual()

    def show_error(self, title: str, text: str) -> None:
        self.title, self.error, self.subtitle, self.picture = title, text, "", None
        self.song = False
        self.show_visual()

    def set_visual_wanted(self, on: bool) -> None:
        self.visual_wanted = on
        self.show_visual()

    def visual_shown(self) -> bool:
        return self.visual is not None and not self.visual.isHidden()

    def show_visual(self) -> None:
        """The visualizer for a song without a cover (when wanted and one can be made), else nothing."""
        want = self.song and not self.error and self.picture is None and self.visual_wanted
        if want and self.visual is None and self.visual_factory is not None:
            self.visual = self.visual_factory(self)
        if self.visual is not None:
            self.visual.setGeometry(self.visual_rect())
            self.visual.setVisible(want)
        self.update()

    def layout_art(self) -> tuple[float, float, float]:
        """(side, top, room): the cover's side, its top, and the height the bar leaves free."""
        w, h = self.width(), self.height()
        room = h - BAR_H - 2 * MARGIN
        side = max(48.0, min(w * 0.5, room * 0.62, 520.0))
        text_h = 30 + (22 if self.subtitle else 0) + (60 if self.error else 0)
        art = 0.0 if self.error else side
        return side, max(MARGIN, (room - art - 20 - text_h) / 2), room

    def visual_rect(self):
        """Where the visualizer goes: as tall as the cover and VISUAL_W times as wide (within the margins)."""
        side, top, _room = self.layout_art()
        vw = max(side, min(self.width() - 4 * MARGIN, side * VISUAL_W))
        return QRect(round((self.width() - vw) / 2), round(top), round(vw), round(side))

    def resizeEvent(self, e) -> None:
        if self.visual is not None:
            self.visual.setGeometry(self.visual_rect())

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), colour("bg"))
        w = self.width()
        side, top, _room = self.layout_art()
        title_f = QFont(self.font())
        title_f.setPointSizeF(15 if not self.error else 13)
        title_f.setWeight(QFont.DemiBold)
        body_f = QFont(self.font())
        body_f.setPointSizeF(10)
        first = not self.words
        if first:
            # The first paint: the cover (or the note) alone, then the words and the bar straight after. Qt's
            # first text costs 0.1 to 0.2 s of font set-up, and the cover needn't wait for it.
            self.words = True
            QTimer.singleShot(0, self.update)
            if self.after_first_paint is not None:
                QTimer.singleShot(0, self.after_first_paint)
                self.after_first_paint = None
        if not self.error:
            box = QRectF((w - side) / 2, top, side, side)
            if self.picture is not None and not self.picture.isNull():
                img = self.picture
                scale = min(side / img.width(), side / img.height())
                tw, th = img.width() * scale, img.height() * scale
                target = QRectF((w - tw) / 2, top + (side - th) / 2, tw, th)
                clip = QPainterPath()
                clip.addRoundedRect(target, 12, 12)
                p.save()
                p.setClipPath(clip)
                p.drawImage(target, img)
                p.restore()
            elif not self.visual_shown():
                p.setPen(QPen(colour("border"), 1))
                p.setBrush(colour("surface"))
                p.drawRoundedRect(box, 16, 16)
                g = side * 0.36
                paint_icon(p, "note", QRectF(box.center().x() - g / 2, box.center().y() - g / 2, g, g), colour("accent"))
            y = top + side + 20
        else:
            y = top
        if first:
            p.end()
            return
        p.setFont(title_f)
        p.setPen(colour("text"))
        fm = QFontMetricsF(title_f)
        p.drawText(QRectF(MARGIN, y, w - 2 * MARGIN, 30), Qt.AlignHCenter | Qt.AlignVCenter,
                   fm.elidedText(self.title, Qt.ElideMiddle, w - 2 * MARGIN))
        y += 30
        p.setFont(body_f)
        p.setPen(colour("muted"))
        if self.subtitle:
            p.drawText(QRectF(MARGIN, y, w - 2 * MARGIN, 22), Qt.AlignHCenter | Qt.AlignVCenter,
                       QFontMetricsF(body_f).elidedText(self.subtitle, Qt.ElideRight, w - 2 * MARGIN))
        if self.error:
            p.drawText(QRectF(MARGIN * 2, y + 4, w - 4 * MARGIN, 80), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                       self.error)
        p.end()


class ListPanel(Floating):
    """The playlist, down the right of the video: the files in order (the one playing in the accent), a
    double-click plays one, and Add, Open and Save under them. Made the first time it's wanted."""

    def __init__(self):
        super().__init__(translucent=False)
        self.setObjectName("playerList")
        self.setWindowTitle("Latheport playlist")
        self.title = QLabel("Playlist")
        f = QFont(self.title.font())
        f.setPointSizeF(11)
        f.setWeight(QFont.DemiBold)
        self.title.setFont(f)
        self.count = QLabel("")
        self.count.setObjectName("legend")
        self.items = QListWidget()
        self.items.setObjectName("queue")
        self.items.setFocusPolicy(Qt.NoFocus)
        self.items.setUniformItemSizes(True)
        self.items.setContextMenuPolicy(Qt.CustomContextMenu)
        self.items.itemDoubleClicked.connect(lambda it: self.player and self.player.play_index(self.items.row(it)))
        self.items.customContextMenuRequested.connect(self._item_menu)
        self.add = QPushButton("Add…")
        self.open = QPushButton("Open…")
        self.save = QPushButton("Save…")
        for b, tip in ((self.add, "Add files to the end"), (self.open, "Open an M3U or M3U8 playlist"),
                       (self.save, "Save this list as an M3U8 playlist (Ctrl+S)")):
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(tip)
        self.add.clicked.connect(lambda: self.player and self.player.open_files_dialog(play=False))
        self.open.clicked.connect(lambda: self.player and self.player.load_playlist())
        self.save.clicked.connect(lambda: self.player and self.player.save_playlist())
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.count)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for b in (self.add, self.open, self.save):
            buttons.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(self.items, 1)
        lay.addLayout(buttons)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), colour("bg"))
        p.setPen(QPen(colour("border"), 1))
        p.drawRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        p.end()

    def show_list(self, items: list[Path], index: int) -> None:
        self.items.clear()
        for i, p in enumerate(items):
            it = QListWidgetItem(f"{i + 1}.  {p.name}")
            it.setToolTip(str(p))
            if i == index:
                f = QFont(self.items.font())
                f.setWeight(QFont.DemiBold)
                it.setFont(f)
                it.setForeground(colour("accent"))
            self.items.addItem(it)
        self.count.setText(f"{len(items)} file{'s' if len(items) != 1 else ''}")
        if 0 <= index < len(items):
            self.items.scrollToItem(self.items.item(index))
        self.save.setEnabled(bool(items))

    def _item_menu(self, pos) -> None:
        it = self.items.itemAt(pos)
        if it is None or not self.player:
            return
        row = self.items.row(it)
        m = QMenu(self)
        m.addAction("Play", lambda: self.player.play_index(row))
        m.addAction("Remove from the playlist", lambda: self.player.remove_index(row))
        m.popup(self.items.viewport().mapToGlobal(pos))


# ---------------------------------------------------------------- the player

def layout(rect: tuple[int, int, int, int], scale: float) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """(bar, panel) rectangles for the video's client area `rect` at this DPI scale (physical pixels): the bar
    centred at the bottom, at most BAR_W wide, MARGIN in from the edges (less in a small window); the panel all of it."""
    x, y, w, h = rect
    margin = round((MARGIN if w >= 560 else 8) * scale)
    bw = min(w - 2 * margin, round(BAR_W * scale))
    bh = round(BAR_H * scale)
    return (x + (w - bw) // 2, y + h - margin - bh, bw, bh), (x, y, w, h)


def picture_rect(cw: int, ch: int, fw: int, fh: int) -> tuple[int, int, int, int]:
    """Where a fw x fh frame shows in a cw x ch client area: as large as fits, its shape kept, centred (bars on two
    sides). (x, y, w, h) in the client's pixels."""
    if fw <= 0 or fh <= 0 or cw <= 0 or ch <= 0:
        return 0, 0, 0, 0
    if cw * fh >= ch * fw:  # the window is wider than the picture: bars left and right
        w, h = round(ch * fw / fh), ch
    else:
        w, h = cw, round(cw * fh / fw)
    return (cw - w) // 2, (ch - h) // 2, w, h


def frame_pixel(px: float, py: float, rect: tuple[int, int, int, int], fw: int, fh: int) -> tuple[int, int] | None:
    """The frame's pixel under client pixel (px, py), or None on the bars."""
    x, y, w, h = rect
    if w <= 0 or h <= 0 or not (x <= px < x + w and y <= py < y + h):
        return None
    return min(fw - 1, int((px - x) * fw / w)), min(fh - 1, int((py - y) * fh / h))


def list_layout(rect: tuple[int, int, int, int], scale: float) -> tuple[int, int, int, int]:
    """The playlist panel's rectangle: down the right of the video, above the bar, LIST_W wide (at most 45% of it)."""
    x, y, w, h = rect
    margin = round((MARGIN if w >= 560 else 8) * scale)
    pw = min(round(LIST_W * scale), int(w * 0.45))
    ph = max(round(120 * scale), h - 3 * margin - round(BAR_H * scale))
    return x + w - margin - pw, y + margin, pw, ph


class Bridge(QObject):
    """reelport's events, from the player's event thread to Qt's."""
    event = Signal(object)


def describe(info: dict, path: Path) -> tuple[str, str]:
    """(title, "artist - album") from reelport's media info; the file name when there's no title tag."""
    tags = {str(k).upper(): str(v) for k, v in info.get("tags") or []}
    id3 = cover.id3_tags(path) if not (info.get("title") or tags) else {}  # reelport doesn't read ID3 tags
    title = info.get("title") or tags.get("TITLE") or id3.get("title") or path.stem
    artist = tags.get("ARTIST") or tags.get("ALBUM_ARTIST") or tags.get("ALBUMARTIST") or id3.get("artist")
    sub = " - ".join(x for x in (artist, tags.get("ALBUM") or id3.get("album")) if x)
    return title, sub


class Player(QObject):
    """One player window: reelport's session (its window, the picture, the sound) and Latheport's controls."""
    closed = Signal()

    def __init__(self, session: reelport.Player, path: str, settings: QSettings | None = None, error: str = "",
                 items: list | None = None, resumed: float = 0.0):
        super().__init__()
        self.session = session
        self.path = Path(path) if path else None
        self.settings = settings if settings is not None else QSettings("Latheport", "Latheport")
        self.video = session.window
        self.native = QGuiApplication.platformName() == "windows" and bool(self.video)
        self.state = reelport.State.OPENING
        self.position = self.duration = 0.0
        self.clock_at = time.monotonic()  # when self.position was read: the label runs on from it while playing
        self.sound_only = False
        self.fullscreen = False
        self.error = ""
        self.pending: tuple[float, float] | None = None  # (target, when): arrow seeks add up while they run
        self.last_scrub = 0.0
        self.volume, self.muted = 1.0, False
        self.speed = 1.0
        self.shown_at = None
        self.error_text = ""
        self.done = False
        self._drops: list[str] = []
        self.bar_rect: tuple[int, int, int, int] | None = None  # where place() put the bar (physical pixels)
        self.chapters: list[reelport.Chapter] = []
        self.loop_a: float | None = None
        self.loop_b: float | None = None
        self.mini = False
        self.normal_rect: tuple[int, int, int, int] | None = None  # the window before the mini player
        self.list_panel: ListPanel | None = None
        self.list_wanted = False
        self.last_open = time.monotonic()  # handovers soon after this are a multi-file open (BURST_S)
        self.resumed = resumed
        self.shot_dir: Path | None = None  # screenshots go here (None: the Pictures folder)
        self.last_shot: Path | None = None
        self.shot_thread: threading.Thread | None = None
        self._menus: list[QMenu] = []  # the menu on screen, kept alive while it is
        self.dropper: Dropper | None = None  # the eyedropper, while picking a colour from the frame
        self.drop_frame: QImage | None = None  # the paused frame it picks from, at the video's own size
        self.last_pick = None  # the eyedropper's last pick (picker.history.Pick)
        self.title = ""
        self.remote_server = None  # answers the notification area's menu (instance.player_server)
        start = [Path(p) for p in items] if items else ([self.path] if self.path is not None else [])
        self.playlist = playlist.Playlist(start, 0)
        self.visual_name = visual_choice(self.settings)
        self.visual_attached = False
        self.bar = Bar()
        self.panel = Panel()
        self.panel.visual_factory = self.make_visual
        self.panel.visual_wanted = self.visual_name != "off"
        for w in (self.bar, self.panel):
            w.player = self
            w.own(self.video)
        b = self.bar
        b.play.clicked.connect(self.toggle)
        b.prev.clicked.connect(self.prev_file)
        b.next.clicked.connect(self.next_file)
        b.seekbar.scrub.connect(self.scrub)
        b.seekbar.seek.connect(lambda s: self.seek_to(s, exact=True))
        b.volume_btn.clicked.connect(self.toggle_mute)
        b.volume.moved.connect(self.set_volume)
        b.speed.clicked.connect(lambda: self.show_speed_menu())
        b.chapters.clicked.connect(lambda: self.show_chapter_menu())
        b.list.clicked.connect(self.toggle_list)
        b.convert.clicked.connect(self.convert)
        b.edit.clicked.connect(self.edit)
        b.mini.clicked.connect(self.toggle_mini)
        b.full.clicked.connect(self.toggle_fullscreen)
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setInterval(IDLE_MS)
        self.idle.timeout.connect(self.maybe_hide)
        self.watch = QTimer(self)  # a safety net under the events: the window closed some other way
        self.watch.setInterval(1000)
        self.watch.timeout.connect(self._check_open)
        self.watch.start()
        self.second = QTimer(self)  # turns the time label at the second itself, between reelport's ticks
        self.second.setSingleShot(True)
        self.second.setTimerType(Qt.PreciseTimer)
        self.second.timeout.connect(self.update_time)
        self.looper = QTimer(self)  # the A-B loop's jump back, set for the moment the clock reaches B
        self.looper.setSingleShot(True)
        self.looper.setTimerType(Qt.PreciseTimer)
        self.looper.timeout.connect(self.check_loop)
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(lambda: self.bar.set_notice(""))
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self._hooks: list = []
        self._hook_proc = None
        self.read_sound()
        try:
            self.speed = session.speed
        except reelport.ReelportError:
            pass
        self.bar.speed.setText(speed_text(self.speed))
        if self.path is not None:
            self.bar.set_name(self.path.name)
        if error:
            self.show_problem(error)
        else:
            self.file_opened()
        self.show_list_buttons()
        if resumed > 0:
            self.notice(f"Started at {clock(resumed)}, where you left it (Home: from the start)")
        session.on_event(self.bridge.event.emit)
        self.follow_window()
        self.place()
        self.show_controls()

    # ---- the window ----
    def follow_window(self) -> None:
        """Keeps the bar and panel on the video window as it moves, sizes, goes full screen or is minimised:
        WinEvent hooks on reelport's window thread, delivered to this thread's message loop (no polling)."""
        if not self.native:
            return
        pid = wintypes.DWORD()
        tid = user32.GetWindowThreadProcessId(self.video, ctypes.byref(pid))

        def on_event(_hook, event, hwnd, obj, _child, _thread, _time):
            if hwnd == self.video and obj == 0:
                self.place()
        self._hook_proc = WINEVENTPROC(on_event)
        for lo, hi in ((EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE),
                       (EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND)):
            h = user32.SetWinEventHook(lo, hi, None, ctypes.cast(self._hook_proc, ctypes.c_void_p), pid.value, tid, 0)
            if h:
                self._hooks.append(h)

    # ---- the visualizer ----
    def make_visual(self, panel: Panel) -> QWidget | None:
        """The visualizer's window, with reelport drawing into it (None when reelport can't: the note instead)."""
        view = VisualView(panel, self.native)
        if not self.native:
            return view
        try:
            self.session.visual_attach(int(view.winId()))
            self.session.visual_style(reelport.Visual[self.visual_name.upper()] if self.visual_name != "off"
                                      else reelport.Visual.OFF)
        except (reelport.ReelportError, AttributeError, OSError):  # an older reelport, or no graphics device
            view.deleteLater()
            panel.visual_factory = None
            return None
        self.visual_attached = True
        self.send_palettes()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.send_palettes)
        return view

    def send_palettes(self, *_args) -> None:
        if not self.visual_attached:
            return
        light, dark, is_dark = visual_palettes()
        self._call(self.session.visual_colours, light, dark, reelport.Theme.DARK if is_dark else reelport.Theme.LIGHT)

    def set_visualizer(self, name: str) -> None:
        """Picks the visualizer ("bars", "levels" or "off") and keeps the choice in the settings."""
        if name not in VISUALS:
            return
        self.visual_name = name
        self.settings.setValue(VISUAL_KEY, name)
        if self.visual_attached:
            self._call(self.session.visual_style, reelport.Visual[name.upper()])
        self.panel.set_visual_wanted(name != "off")
        if self.sound_only:
            self.notice(f"Visualizer: {VISUALS[name].split(' (')[0].lower()}")

    def visual_menu(self, m: QMenu) -> QMenu:
        group = []
        for name, text in VISUALS.items():
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(self.visual_name == name)
            a.triggered.connect(lambda _=False, n=name: self.set_visualizer(n))
            group.append(a)
        return m

    def unhook(self) -> None:
        for h in self._hooks:
            user32.UnhookWinEvent(h)
        self._hooks.clear()

    def client_rect(self) -> tuple[int, int, int, int] | None:
        """The video window's client area on the screen, in physical pixels (None when minimised or gone)."""
        if not self.native or user32.IsIconic(self.video) or not user32.IsWindowVisible(self.video):
            return None
        r, pt = wintypes.RECT(), wintypes.POINT(0, 0)
        if not user32.GetClientRect(self.video, ctypes.byref(r)) or not user32.ClientToScreen(self.video, ctypes.byref(pt)):
            return None
        return pt.x, pt.y, r.right, r.bottom

    def scale(self) -> float:
        return (user32.GetDpiForWindow(self.video) or 96) / 96 if self.native else 1.0

    def place(self) -> None:
        if not self.native:
            return
        rect = self.client_rect()
        if rect is None:
            self.bar.hide()
            self.panel.hide()
            if self.list_panel is not None:
                self.list_panel.hide()
            return
        scale = self.scale()
        self.bar_rect, (px, py, pw, ph) = layout(rect, scale)
        flags = 0x0010 | 0x0004  # SWP_NOACTIVATE | SWP_NOZORDER
        user32.SetWindowPos(int(self.bar.winId()), None, *self.bar_rect, flags)
        user32.SetWindowPos(int(self.panel.winId()), None, px, py, pw, ph, flags)
        if self.list_panel is not None:
            user32.SetWindowPos(int(self.list_panel.winId()), None, *list_layout(rect, scale), flags)
        self.show_controls(restart=False)
        self.restack()

    def restack(self) -> None:
        """Keeps the panel, the playlist, then the bar, just above the video window. Windows can leave an owned
        window behind its owner when the owner is made always-on-top (PowerToys' Always On Top does that, and so
        does the mini player), so the order is checked on every move and each second."""
        if not self.native:
            return
        below = self.video
        for w in (self.panel, getattr(self, "list_panel", None), self.bar):
            if w is None or not w.isVisible():
                continue
            h = int(w.winId())
            above = user32.GetWindow(below, GW_HWNDPREV)
            if above != h:
                if not above:
                    top = user32.GetWindowLongW(self.video, GWL_EXSTYLE) & WS_EX_TOPMOST
                    above = HWND_TOPMOST if top else HWND_TOP
                user32.SetWindowPos(h, above, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # NOSIZE, NOMOVE, NOACTIVATE
            below = h

    def focus_video(self) -> None:
        """A click on the controls leaves the keyboard with the video window (where the keys come from)."""
        if self.native and user32.GetForegroundWindow() != self.video:
            user32.SetForegroundWindow(self.video)

    def show_controls(self, restart: bool = True) -> None:
        """The panel (a song, or a message) and the bar, over the video."""
        if self.native and self.client_rect() is None:
            return
        want_panel = self.sound_only or bool(self.error)
        if want_panel and not self.panel.isVisible():
            self.panel.show()
            self.bar.raise_()
        elif not want_panel and self.panel.isVisible():
            self.panel.hide()
        if want_panel and not self.panel.words:
            # the cover first: laying the bar out measures its words, which costs Qt its font set-up (0.1 to
            # 0.2 s the first time), so the bar follows the panel's first paint
            self.panel.after_first_paint = lambda: self.show_controls(restart)
            QTimer.singleShot(500, self._panel_late)
        elif not self.bar.isVisible():
            self.bar.show()
            if self.native and self.bar_rect:  # Qt shows it at its own idea of its size: put it back in place
                user32.SetWindowPos(int(self.bar.winId()), None, *self.bar_rect, 0x0010 | 0x0004)
            self.bar.raise_()
        if restart:
            self.idle.start()

    def _panel_late(self) -> None:
        """A panel that hasn't painted in 0.5 s (a hidden window, say) doesn't keep the bar away."""
        if not self.panel.words and not self.done:
            self.panel.words = True
            self.panel.after_first_paint = None
            self.show_controls()

    def activity(self) -> None:
        self.show_controls()

    def maybe_hide(self) -> None:
        """After the mouse rests: the bar goes while a video plays (never over a song, a message or a pause)."""
        over = self.bar.isVisible() and self.bar.underMouse()
        if self.state == reelport.State.PLAYING and not self.sound_only and not self.error and not over \
                and not self.bar.seekbar.dragging:
            self.bar.hide()
        elif self.bar.isVisible():
            self.idle.start()

    def controls_shown(self) -> None:
        if self.shown_at is None:
            self.shown_at = time.perf_counter()
            self.mark("controls shown")

    def mark(self, name: str) -> None:
        try:
            self.session.mark(name)
        except reelport.ReelportError:
            pass

    def set_title(self) -> None:
        if self.native and self.path is not None:
            user32.SetWindowTextW(self.video, f"{self.path.name} - Latheport")

    def notice(self, text: str) -> None:
        """A short word in the bar where the file's name is (a speed, a loop, a chapter, a screenshot saved)."""
        self.bar.set_notice(text)
        self.notice_timer.start(NOTICE_MS)
        self.show_controls()

    def _check_open(self) -> None:
        if not self.session.is_open:
            self.finish()
        else:
            self.restack()

    def finish(self) -> None:
        """The video window was closed: end. Where a long file was left is kept (resume.py); the volume was saved
        when it changed; nothing else is kept."""
        if self.done:
            return
        self.remember_place()
        self.done = True
        self.watch.stop()
        self.idle.stop()
        self.second.stop()
        self.looper.stop()
        self.unhook()
        self.stop_dropper()
        self.session.on_event(None)
        if self.visual_attached:  # reelport stops drawing before the window it draws into can go
            self.visual_attached = False
            self._call(self.session.visual_attach, 0)
        self.bar.hide()
        self.panel.hide()
        if self.list_panel is not None:
            self.list_panel.hide()
        self.closed.emit()

    # ---- the file ----
    def file_opened(self) -> None:
        """A new file in the session: what it is (a song shows the panel), its name, its cover, its chapters."""
        self.error = ""
        self.position = self.duration = 0.0
        self.clock_at = time.monotonic()
        self.clear_loop(quiet=True)
        self.bar.seekbar.set_times(0.0, 0.0)
        info: dict = {}
        try:
            info = self.session.media_info()
        except reelport.ReelportError:
            pass
        tracks = info.get("tracks") or []
        has_video = any(t.get("kind") == "video" and t.get("playable", True) for t in tracks)
        self.sound_only = bool(tracks) and not has_video or (not tracks and self.path is not None
                                                             and self.path.suffix.lower().lstrip(".") in quickplay.SOUND)
        self.duration = float(info.get("duration") or 0.0)
        if self.resumed > 0:
            self.position = self.resumed
        self.read_chapters()
        self.bar.seekbar.set_times(self.position, self.duration)
        self.update_time()
        if self.path is not None:
            title, sub = describe(info, self.path)
            self.title = title
            recent.add(self.settings, self.path)
            self.bar.set_name(title if not sub else f"{title}  ·  {sub}")
            if self.sound_only:
                data = cover.find(self.path)
                img = QImage.fromData(data) if data else None
                self.panel.show_song(title, sub, img if img is not None and not img.isNull() else None)
        self.bar.convert.setEnabled(True)
        self.bar.edit.setEnabled(True)
        self.set_title()
        self.show_list()
        self.show_controls()

    def read_chapters(self) -> None:
        try:
            self.chapters = self.session.chapters()
        except reelport.ReelportError:
            self.chapters = []
        self.bar.seekbar.set_marks([c.start for c in self.chapters])
        self.bar.chapters.setVisible(len(self.chapters) > 1 and not self.mini)

    def open_file(self, path: str) -> None:
        """Plays another file in the same window (from the playlist, a drop, or a file another launch handed over);
        a long one starts where it was left."""
        self.remember_place()
        if not quickplay.playable(path):
            self.path = Path(path)
            self.bar.set_name(self.path.name)
            self.show_problem(f"{self.path.name} isn't a video or music file.", title="Not something to play")
            return
        at = resume.find(self.settings.value(resume.KEY, ""), path)
        try:
            self.session.load(path, start=at)
        except reelport.ReelportError as exc:
            self.path = Path(path)
            self.show_problem(exc.message)
            return
        self.path = Path(path)
        self.state = reelport.State.OPENING
        self.resumed = at
        self.last_open = time.monotonic()
        self.file_opened()
        if at > 0:
            self.notice(f"Started at {clock(at)}, where you left it (Home: from the start)")

    def open_dropped(self, files: list[str]) -> None:
        """A drop adds its videos and songs to the playlist (a folder's in Explorer's order, a playlist's in its
        own); the first of them plays when nothing is playing. A drop of nothing playable says why."""
        self.open_paths(files, play=False)

    def open_paths(self, paths: list[str], play: bool = True) -> None:
        """Adds files, folders and playlists to the end of the list; plays the first added when asked to, or when
        nothing plays now (an empty window, a message, the end)."""
        if not paths:
            return
        items, skipped = playlist.expand(paths)
        if not items:
            name = Path(paths[0]).name if paths else ""
            if self.state in (reelport.State.PLAYING, reelport.State.PAUSED) and not self.error:
                self.notice(f"{name} isn't a video or music file")
            else:
                self.open_file(str(paths[0]))
            return
        idle = self.error or self.path is None or self.state in (reelport.State.ENDED, reelport.State.STOPPED,
                                                                   reelport.State.ERROR, reelport.State.IDLE)
        first = self.playlist.add(items)
        if play or idle:
            self.play_index(first)
        else:
            self.notice(f"Added {len(items)} file{'s' if len(items) != 1 else ''} to the playlist"
                        + (f" ({skipped} left out)" if skipped else ""))
        self.show_list()

    def show_problem(self, text: str, title: str = "Latheport can't play this file") -> None:
        there = self.path is not None and self.path.exists()
        if self.path is not None and not there:
            title, text = "Latheport can't find this file", f"{self.path} isn't there any more."
        elif there:
            text += "\n\nConvert… and Edit… open it in Latheport's main window, which reads many more kinds of files."
        self.error = text
        self.panel.show_error(title, text)
        self.bar.convert.setEnabled(there)
        self.bar.edit.setEnabled(there)
        self.show_controls()

    def handed_over(self, path: str) -> None:
        """A file another launch handed over: several picked together in Explorer come as a burst (the first
        launch plays, the rest are added after it); one on its own plays now, added to the end."""
        now = time.monotonic()
        burst = now - self.last_open < BURST_S
        self.last_open = now
        self.open_paths([path], play=not burst)

    # ---- the playlist ----
    def play_index(self, i: int) -> None:
        if not 0 <= i < len(self.playlist):
            return
        self.playlist.index = i
        self.open_file(str(self.playlist.items[i]))
        self.show_list()

    def next_file(self) -> bool:
        i = self.playlist.next_index()
        if i is None:
            self.notice("That was the last file")
            return False
        self.play_index(i)
        return True

    def prev_file(self) -> bool:
        i = self.playlist.prev_index()
        if i is None:
            self.notice("This is the first file")
            return False
        self.play_index(i)
        return True

    def remove_index(self, i: int) -> None:
        playing = i == self.playlist.index
        self.playlist.remove(i)
        if playing and self.playlist.current is not None:
            self.open_file(str(self.playlist.current))
        self.show_list()

    def show_list_buttons(self) -> None:
        many = len(self.playlist) > 1
        self.bar.prev.setVisible(many)
        self.bar.next.setVisible(many)
        self.bar.prev.setEnabled(self.playlist.prev_index() is not None)
        self.bar.next.setEnabled(self.playlist.next_index() is not None)

    def show_list(self) -> None:
        self.show_list_buttons()
        if self.list_panel is not None:
            self.list_panel.show_list(self.playlist.items, self.playlist.index)

    def toggle_list(self) -> None:
        self.set_list(not self.list_wanted)

    def set_list(self, on: bool) -> None:
        self.list_wanted = on and not self.mini
        if self.list_wanted and self.list_panel is None:
            self.list_panel = ListPanel()
            self.list_panel.player = self
            self.list_panel.own(self.video)
            if not self.native:
                self.list_panel.resize(LIST_W, 400)
        if self.list_panel is None:
            return
        if self.list_wanted:
            self.list_panel.show_list(self.playlist.items, self.playlist.index)
            self.list_panel.show()
            self.place()
        else:
            self.list_panel.hide()

    def save_playlist(self, path: str | None = None) -> Path | None:
        if not self.playlist.items:
            return None
        if path is None:
            start = str((self.path.parent if self.path else Path.home()) / "Playlist.m3u8")
            path, _ = QFileDialog.getSaveFileName(None, "Save the playlist", start,
                                                  "Playlist (*.m3u8);;Playlist, older players (*.m3u)")
            if not path:
                return None
        try:
            playlist.write_m3u(path, self.playlist.items)
        except OSError as exc:
            self.notice(f"Couldn't save the playlist: {exc.strerror or exc}")
            return None
        self.notice(f"Saved {Path(path).name}")
        return Path(path)

    def load_playlist(self, path: str | None = None) -> bool:
        if path is None:
            start = str(self.path.parent if self.path else Path.home())
            path, _ = QFileDialog.getOpenFileName(None, "Open a playlist", start, "Playlists (*.m3u8 *.m3u)")
            if not path:
                return False
        items, skipped = playlist.read_m3u(path)
        if not items:
            self.notice(f"{Path(path).name} has nothing Latheport can play")
            return False
        self.remember_place()
        self.playlist.replace(items, 0)
        self.play_index(0)
        if skipped:
            self.notice(f"{skipped} entr{'ies' if skipped != 1 else 'y'} of {Path(path).name} left out "
                        "(missing, or not a video or music file)")
        return True

    def open_files_dialog(self, play: bool = True) -> None:
        start = str(self.path.parent if self.path else Path.home())
        kinds = " ".join(f"*.{e}" for e in sorted(quickplay.PLAYABLE | playlist.LISTS))
        files, _ = QFileDialog.getOpenFileNames(None, "Open videos and music", start, f"Videos and music ({kinds})")
        if files:
            self.open_paths(files, play=play)

    def open_folder_dialog(self) -> None:
        start = str(self.path.parent if self.path else Path.home())
        folder = QFileDialog.getExistingDirectory(None, "Play a folder", start)
        if folder:
            self.open_paths([folder], play=True)

    # ---- where a long file was left ----
    def exact_position(self) -> float:
        """The clock as reelport has it now (the frame on screen when paused); the label's guess if it can't say."""
        try:
            pos, _ = self.session.times()
            return pos
        except reelport.ReelportError:
            return self.now_position()

    def remember_place(self) -> None:
        """Keeps where this file is (or forgets it: short, nearly done) in the settings, only when that changes."""
        if self.path is None or self.error or self.duration <= 0:
            return
        pos = self.duration if self.state == reelport.State.ENDED else self.exact_position()
        old = str(self.settings.value(resume.KEY, "") or "")
        new = resume.remember(old, self.path, pos, self.duration)
        if new != old:
            if new:
                self.settings.setValue(resume.KEY, new)
            else:
                self.settings.remove(resume.KEY)

    # ---- chapters ----
    def chapter_at(self, t: float) -> int:
        """The chapter playing at t (-1 before the first)."""
        i = -1
        for k, c in enumerate(self.chapters):
            if c.start <= t + 1e-6:
                i = k
        return i

    def go_chapter(self, i: int) -> None:
        if not 0 <= i < len(self.chapters):
            return
        c = self.chapters[i]
        self.seek_to(c.start, exact=True)
        self.notice(f"Chapter {i + 1} of {len(self.chapters)}: {c.title}" if c.title else
                    f"Chapter {i + 1} of {len(self.chapters)}")

    def next_chapter(self) -> None:
        if not self.chapters:
            self.notice("This file has no chapters")
            return
        pos = self.exact_position()
        later = [k for k, c in enumerate(self.chapters) if c.start > pos + 0.01]
        if later:
            self.go_chapter(later[0])
        else:
            self.notice("This is the last chapter")

    def prev_chapter(self) -> None:
        if not self.chapters:
            self.notice("This file has no chapters")
            return
        pos = self.exact_position()
        i = self.chapter_at(pos)
        if i >= 0 and pos - self.chapters[i].start > CHAPTER_BACK_S:
            self.go_chapter(i)  # back to the start of this one
        else:
            self.go_chapter(max(0, i - 1))

    def chapter_menu(self, m: QMenu | None = None) -> QMenu:
        """The chapters (the one playing ticked); into `m` when given."""
        m = m if m is not None else QMenu()
        now = self.chapter_at(self.now_position())
        for i, c in enumerate(self.chapters):
            a = m.addAction(f"{clock(c.start)}   {c.title or f'Chapter {i + 1}'}")
            a.setCheckable(True)
            a.setChecked(i == now)
            a.triggered.connect(lambda _=False, k=i: self.go_chapter(k))
        return m

    def show_chapter_menu(self) -> None:
        if not self.chapters:
            self.notice("This file has no chapters")
            return
        self._popup(self.chapter_menu(), self.bar.chapters)

    # ---- speed ----
    def set_speed(self, s: float) -> None:
        s = min(max(round(s * 20) / 20, SPEEDS[0]), SPEEDS[-1])  # reelport's steps of 0.05
        self.position, self.clock_at = self.now_position(), time.monotonic()
        if not self._call(setattr, self.session, "speed", s):
            return
        self.speed = s
        self.bar.speed.setText(speed_text(s))
        self.bar.speed.updateGeometry()
        self.notice(f"Speed {speed_text(s)}" + (" (pitch kept)" if s != 1.0 else ""))
        self.update_time()
        self.schedule_loop()

    def faster(self) -> None:
        self.set_speed(next((s for s in SPEEDS if s > self.speed + 1e-9), SPEEDS[-1]))

    def slower(self) -> None:
        self.set_speed(next((s for s in reversed(SPEEDS) if s < self.speed - 1e-9), SPEEDS[0]))

    def speed_menu(self, m: QMenu | None = None) -> QMenu:
        m = m if m is not None else QMenu()
        for s in SPEEDS:
            a = m.addAction(speed_text(s) + ("  (normal)" if s == 1.0 else ""))
            a.setCheckable(True)
            a.setChecked(abs(s - self.speed) < 1e-9)
            a.triggered.connect(lambda _=False, v=s: self.set_speed(v))
        return m

    def show_speed_menu(self) -> None:
        self._popup(self.speed_menu(), self.bar.speed)

    # ---- the A-B loop ----
    def press_loop(self) -> None:
        """L: the first press sets the loop's start, the second its end (playing goes back to the start each time
        it gets there), the third ends the loop."""
        pos = self.exact_position()
        if self.loop_a is None:
            self.loop_a = pos
            self.notice(f"Loop from {clock(pos)}: L again at its end")
        elif self.loop_b is None:
            if pos <= self.loop_a + 0.04:
                self.notice("The loop's end must come after its start")
                return
            self.loop_b = pos
            self.notice(f"Loop {clock(self.loop_a)} to {clock(pos)}")
            self.seek_to(self.loop_a, exact=True)
        else:
            self.clear_loop()
            return
        self.bar.seekbar.set_loop(self.loop_a, self.loop_b)
        self.schedule_loop()

    def set_loop(self, a: float, b: float) -> None:
        self.loop_a, self.loop_b = a, b
        self.bar.seekbar.set_loop(a, b)
        self.schedule_loop()

    def clear_loop(self, quiet: bool = False) -> None:
        had = self.loop_a is not None
        self.loop_a = self.loop_b = None
        self.looper.stop()
        self.bar.seekbar.set_loop(None, None)
        if had and not quiet:
            self.notice("Loop off")

    def schedule_loop(self) -> None:
        """Sets the jump back for the moment the clock reaches B (reelport's ticks come only every 250 ms)."""
        self.looper.stop()
        if self.loop_b is None or self.state != reelport.State.PLAYING:
            return
        left = (self.loop_b - self.now_position()) / max(self.speed, 0.01)
        self.looper.start(max(0, int(left * 1000)))

    def check_loop(self) -> None:
        if self.loop_a is None or self.loop_b is None or self.state != reelport.State.PLAYING:
            return
        pos = self.exact_position()
        if pos >= self.loop_b - 0.002:
            self.mark("loop back")
            self.seek_to(self.loop_a, exact=True)
        self.schedule_loop()

    # ---- frames ----
    def frame_step(self, n: int) -> None:
        """One frame on (n = 1) or back (-1), paused; videos only."""
        if self.sound_only or self.error:
            self.notice("Frame steps are for videos")
            return
        if self._call(self.session.frame_step, n):
            self.state = reelport.State.PAUSED
            self.looper.stop()
            QTimer.singleShot(120, self.read_position)
            QTimer.singleShot(400, self.read_position)

    def screenshots_folder(self) -> Path:
        if self.shot_dir is not None:
            return self.shot_dir
        saved = self.settings.value("player/screenshots", "")
        if saved:
            return Path(str(saved))
        pictures = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        return Path(pictures) if pictures else Path.home()

    def screenshot(self, wait: bool = False) -> Path | None:
        """The frame on screen as a PNG at the video's own size, in the Pictures folder (written on a thread of its
        own: a 4K PNG takes a moment). Returns where it goes."""
        if self.sound_only or self.error or self.path is None:
            self.notice("Screenshots are for videos")
            return None
        try:
            w, h, data = self.session.snapshot()
            pos = self.exact_position()
        except reelport.ReelportError as exc:
            self.notice(f"No screenshot: {exc.message}")
            return None
        folder = self.screenshots_folder()
        target = folder / shot_name(self.path.stem, pos)
        n = 2
        while target.exists():
            target = folder / f"{target.stem.rsplit(' (', 1)[0]} ({n}).png"
            n += 1
        img = QImage(data, w, h, w * 4, QImage.Format_RGB32).copy()  # BGRA octets: Qt's RGB32 on this machine

        def write() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            img.save(str(target), "PNG")
        self.shot_thread = threading.Thread(target=write, name="screenshot", daemon=True)
        self.shot_thread.start()
        if wait:
            self.shot_thread.join()
        self.last_shot = target
        self.notice(f"Saved {target.name} ({w} x {h}) in {folder.name}")
        return target

    # ---- Pick a colour: the eyedropper ----
    def start_dropper(self) -> bool:
        """Pauses and lays the eyedropper over the picture. The colour comes from the frame itself (reelport's
        snapshot, at the video's own size), not from the screen, so scaling never changes it."""
        if self.sound_only or self.error or self.path is None or not self.native:
            self.notice("The eyedropper is for videos")
            return False
        if self.state == reelport.State.PLAYING:
            self.toggle()
        try:
            w, h, data = self.session.snapshot()
        except reelport.ReelportError as exc:
            self.notice(f"No eyedropper: {exc.message}")
            return False
        self.drop_frame = QImage(data, w, h, w * 4, QImage.Format_RGB32).copy()
        if self.dropper is None:
            self.dropper = Dropper()
            self.dropper.player = self
            self.dropper.own(self.video)
        rect = self.client_rect()
        if rect is not None:
            self.dropper.show()
            user32.SetWindowPos(int(self.dropper.winId()), None, *rect, 0x0010 | 0x0004)
            self.restack()
            user32.SetWindowPos(int(self.dropper.winId()), int(self.bar.winId()), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        self.notice("Click the picture to pick its colour (Esc puts the eyedropper away)")
        return True

    def stop_dropper(self) -> None:
        if self.dropper is not None:
            self.dropper.hide()
            self.dropper.deleteLater()
            self.dropper = None
        self.drop_frame = None

    def dropper_pixel(self, cx: float, cy: float) -> tuple[int, int, tuple[int, int, int]] | None:
        """The frame's pixel (x, y, rgb) under client pixel (cx, cy) of the video window, or None on the bars."""
        img = self.drop_frame
        rect = self.client_rect()
        if img is None or rect is None:
            return None
        at = frame_pixel(cx, cy, picture_rect(rect[2], rect[3], img.width(), img.height()), img.width(), img.height())
        if at is None:
            return None
        c = img.pixelColor(*at)
        return at[0], at[1], (c.red(), c.green(), c.blue())

    def dropper_at(self, cx: float, cy: float) -> None:
        got = self.dropper_pixel(cx, cy)
        if got is None:
            self.bar.set_notice("Over the picture to pick a colour (Esc puts the eyedropper away)")
        else:
            x, y, rgb = got
            self.bar.set_notice("#{:02X}{:02X}{:02X}".format(*rgb) + f" at {x}, {y} of the frame · click to pick it")
        self.notice_timer.start(NOTICE_MS * 4)
        self.show_controls(restart=False)

    def dropper_pick(self, cx: float, cy: float):
        """Keeps the pixel under the eyedropper in the history and copies it; returns the Pick, or None."""
        got = self.dropper_pixel(cx, cy)
        if got is None or self.path is None:
            return None
        x, y, rgb = got
        from .picker import COPY_DEFAULT, COPY_KEY, copy_text
        from .picker.history import VIDEO, History, Pick
        pick = Pick(rgb, VIDEO, x, y, place=f"{self.path.name} at {clock(self.exact_position())}")
        try:
            pick = History().add(pick)
        except Exception as exc:  # noqa: BLE001 - a locked or unwritable history: the pick is still copied
            self.notice(f"Not kept in the history: {exc}")
        self.last_pick = pick
        text = copy_text(pick, str(self.settings.value(COPY_KEY, COPY_DEFAULT) or COPY_DEFAULT))
        if text:
            QGuiApplication.clipboard().setText(text)
        self.stop_dropper()
        self.notice(f"Picked {pick.hex} at {x}, {y} of the frame" + (f", copied {text}" if text else ""))
        return pick

    # ---- the mini player ----
    def toggle_mini(self) -> None:
        self.set_mini(not self.mini)

    def set_mini(self, on: bool) -> None:
        """A small window of the video, always on top, in the corner of its screen; and back as it was."""
        if on == self.mini:
            return
        if on and self.fullscreen:
            self.set_fullscreen(False)
            QTimer.singleShot(150, lambda: self.set_mini(True))
            return
        self.mini = on
        if on:
            self.set_list(False)
        self.bar.set_mini(on, len(self.chapters) > 1)
        if self.native:
            if on:
                r = wintypes.RECT()
                user32.GetWindowRect(self.video, ctypes.byref(r))
                self.normal_rect = (r.left, r.top, r.right - r.left, r.bottom - r.top)
                x, y, w, h = self.mini_rect()
                user32.SetWindowPos(self.video, HWND_TOPMOST, x, y, w, h, 0x0010)  # NOACTIVATE
            else:
                user32.SetWindowPos(self.video, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # HWND_NOTOPMOST
                if self.normal_rect:
                    user32.SetWindowPos(self.video, None, *self.normal_rect, 0x0010 | 0x0004)
            self.place()
        self.notice("")  # no words: "Mini player" was cut to "Min...yer" in the mini bar, and the window says it

    def mini_rect(self) -> tuple[int, int, int, int]:
        """The mini player's outer rectangle: MINI_W wide (at the window's scale) with the video's shape, in the
        bottom right of the work area of its screen."""
        scale = self.scale()
        aspect = 16 / 9
        try:
            for t in self.session.tracks():
                if t.kind == reelport.TrackKind.VIDEO and t.width and t.height:
                    aspect = t.width / t.height
                    break
        except reelport.ReelportError:
            pass
        r, c = wintypes.RECT(), wintypes.RECT()
        user32.GetWindowRect(self.video, ctypes.byref(r))
        user32.GetClientRect(self.video, ctypes.byref(c))
        frame_w = (r.right - r.left) - c.right
        frame_h = (r.bottom - r.top) - c.bottom
        cw = round(MINI_W * scale)
        ch = round(cw / aspect) if not self.sound_only else round(cw * 0.75)
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        mon = user32.MonitorFromWindow(self.video, 2)  # MONITOR_DEFAULTTONEAREST
        user32.GetMonitorInfoW(mon, ctypes.byref(info))
        work = info.rcWork
        gap = round(MARGIN * scale)
        w, h = cw + frame_w, ch + frame_h
        return work.right - gap - w, work.bottom - gap - h, w, h

    # ---- the right-click menu ----
    def menu(self) -> QMenu:
        """Everything the player does, with its key."""
        m = QMenu()

        def add(menu: QMenu, text: str, key: str, f, enabled: bool = True, checked: bool | None = None) -> QAction:
            a = menu.addAction(f"{text}\t{key}" if key else text)
            a.triggered.connect(lambda _=False: f())
            a.setEnabled(enabled)
            if checked is not None:
                a.setCheckable(True)
                a.setChecked(checked)
            return a
        playing = self.state == reelport.State.PLAYING
        video = not self.sound_only and not self.error
        add(m, "Pause" if playing else "Play", "Space", self.toggle)
        add(m, "Next file", "N", self.next_file, self.playlist.next_index() is not None)
        add(m, "Previous file", "P", self.prev_file, self.playlist.prev_index() is not None)
        m.addSeparator()
        ch = m.addMenu("Chapters")
        ch.setEnabled(bool(self.chapters))
        if self.chapters:
            add(ch, "Next chapter", "Page Down", self.next_chapter)
            add(ch, "Previous chapter", "Page Up", self.prev_chapter)
            ch.addSeparator()
            self.chapter_menu(ch)
        self.speed_menu(m.addMenu(f"Speed ({speed_text(self.speed)})"))
        loop = ("A-B loop: set the start" if self.loop_a is None else "A-B loop: set the end" if self.loop_b is None
                else "A-B loop: off")
        add(m, loop, "L", self.press_loop)
        add(m, "One frame on", ".", lambda: self.frame_step(1), video)
        add(m, "One frame back", ",", lambda: self.frame_step(-1), video)
        add(m, "Screenshot", "S", self.screenshot, video)
        add(m, "Pick a colour from the picture", "I", self.start_dropper, video)
        m.addSeparator()
        add(m, "Playlist", "Ctrl+L", self.toggle_list, not self.mini, self.list_wanted)
        add(m, "Mini player", "Ctrl+M", self.toggle_mini, checked=self.mini)
        add(m, "Full screen", "F", self.toggle_fullscreen, checked=self.fullscreen)
        self.visual_menu(m.addMenu("Visualizer for songs without a cover"))
        m.addSeparator()
        add(m, "Open files…", "Ctrl+O", self.open_files_dialog)
        add(m, "Play a folder…", "Ctrl+Shift+O", self.open_folder_dialog)
        add(m, "Open a playlist…", "", self.load_playlist)
        add(m, "Save the playlist…", "Ctrl+S", self.save_playlist, bool(self.playlist.items))
        return m

    def show_menu(self, at: QPoint | None = None) -> None:
        m = self.menu()
        self._menus = [m]
        m.popup(at if at is not None else QCursor.pos())

    def _popup(self, m: QMenu, near: QWidget | None) -> None:
        """A menu above a button of the bar (or at the pointer when the bar is away)."""
        self._menus = [m]
        if near is not None and near.isVisible():
            at = near.mapToGlobal(QPoint(0, 0))
            m.popup(QPoint(at.x(), at.y() - m.sizeHint().height() - 4))
        else:
            m.popup(QCursor.pos())

    # ---- reelport's events ----
    def on_event(self, ev: reelport.Event) -> None:
        kind = ev.kind
        if kind == reelport.EventKind.TICK:
            self.position, self.duration = ev.a, ev.b or self.duration
            self.clock_at = time.monotonic()
            self.update_time()
            self.schedule_loop()
        elif kind == reelport.EventKind.STATE:
            st = reelport.State(ev.code)
            if st == reelport.State.CLOSED:
                self.finish()  # where the file was left is read before anything changes
                self.state = st
                return
            self.state = st
            if ev.b:
                self.duration = ev.b
            self.position = ev.a
            self.clock_at = time.monotonic()
            self.bar.play.icon = "pause" if st == reelport.State.PLAYING else "play"
            self.bar.play.setToolTip("Pause (Space)" if st == reelport.State.PLAYING else "Play (Space)")
            self.bar.play.update()
            self.update_time()
            self.schedule_loop()
            if st == reelport.State.ENDED:
                self.remember_place()
                if self.playlist.next_index() is not None:
                    QTimer.singleShot(0, self.next_file)
            if st != reelport.State.PLAYING:
                self.show_controls()
        elif kind == reelport.EventKind.ERROR:
            if ev.text:
                self.error_text = ev.text
        elif kind == reelport.EventKind.TRACKS:
            self.set_title()
            if not self.chapters:
                self.read_chapters()
        elif kind == reelport.EventKind.HANDOVER:
            self.handed_over(ev.text)
            self.focus_video()
        elif kind == reelport.EventKind.INPUT:
            self.on_input(ev)
        if kind == reelport.EventKind.STATE and ev.code == reelport.State.ERROR:
            self.show_problem(self.error_text or "The player stopped on this file.")

    def on_input(self, ev: reelport.Event) -> None:
        code = ev.code
        if code == reelport.Input.KEY:
            self.key(int(ev.a), int(ev.b))
        elif code == reelport.Input.DOUBLE_CLICK:
            self.toggle_fullscreen()
        elif code == reelport.Input.MOUSE_MOVE:
            self.activity()
        elif code == reelport.Input.WHEEL:
            self.change_volume(VOLUME_STEP * ev.a)
        elif code == reelport.Input.MENU:
            self.show_menu()
        elif code == reelport.Input.DROP:
            self._drops.append(ev.text)
            QTimer.singleShot(0, self._take_drops)  # the files of one drop come as several events
        elif code == reelport.Input.FULLSCREEN:
            self.fullscreen = bool(ev.a)
            self.bar.full.icon = "window" if self.fullscreen else "full"
            self.bar.full.setToolTip("Leave full screen (Esc)" if self.fullscreen else "Full screen (F, double-click)")
            self.bar.full.update()
            self.activity()

    def _take_drops(self) -> None:
        files, self._drops = self._drops, []
        if files:
            self.open_dropped(files)

    def key(self, vk: int, mods: int = 0) -> None:
        """A key pressed in the video window (Space is reelport's own). KEYS lists them."""
        self.activity()
        ctrl = bool(mods & CTRL)
        if self.dropper is not None and vk == VK_ESCAPE:
            self.stop_dropper()
            return
        if vk in (VK_LEFT, VK_RIGHT):
            step = SEEK_BIG if ctrl else SEEK_STEP
            self.seek_by(step if vk == VK_RIGHT else -step)
        elif vk in (VK_UP, VK_DOWN):
            self.change_volume(VOLUME_STEP if vk == VK_UP else -VOLUME_STEP)
        elif vk == VK_F or (vk == VK_RETURN and mods & ALT):
            self.toggle_fullscreen()
        elif vk == VK_ESCAPE and self.fullscreen:
            self.set_fullscreen(False)
        elif vk == VK_ESCAPE and self.mini:
            self.set_mini(False)
        elif vk == VK_M and ctrl:
            self.toggle_mini()
        elif vk == VK_M:
            self.toggle_mute()
        elif vk == VK_L and ctrl:
            self.toggle_list()
        elif vk == VK_L:
            self.press_loop()
        elif vk == VK_O and ctrl and mods & SHIFT:
            self.open_folder_dialog()
        elif vk == VK_O and ctrl:
            self.open_files_dialog()
        elif vk == VK_S and ctrl:
            self.save_playlist()
        elif vk == VK_S:
            self.screenshot()
        elif vk == VK_I and not ctrl:
            self.start_dropper()
        elif vk == VK_HOME:
            self.seek_to(0.0, exact=True)
        elif vk == VK_PLAY_PAUSE:
            self.toggle()
        elif vk in (VK_N, VK_MEDIA_NEXT):
            self.next_file()
        elif vk in (VK_P, VK_MEDIA_PREV):
            self.prev_file()
        elif vk == VK_NEXT:
            self.next_chapter()
        elif vk == VK_PRIOR:
            self.prev_chapter()
        elif vk == VK_C:
            self.show_chapter_menu()
        elif vk == VK_CLOSE:
            self.faster()
        elif vk == VK_OPEN:
            self.slower()
        elif vk in (VK_EQUALS, VK_BACK):
            self.set_speed(1.0)
        elif vk == VK_PERIOD:
            self.frame_step(1)
        elif vk == VK_COMMA:
            self.frame_step(-1)

    # ---- what the controls do ----
    def _call(self, f, *args) -> bool:
        """A session call; a failure (nothing loaded, the window closing) is not an error to show."""
        try:
            f(*args)
            return True
        except reelport.ReelportError:
            return False

    def toggle(self) -> None:
        if self.state == reelport.State.PLAYING:
            self._call(self.session.pause)
        else:
            self._call(self.session.play)

    def seek_to(self, seconds: float, exact: bool = True) -> None:
        if self.duration > 0:
            seconds = min(max(seconds, 0.0), self.duration)
        if self._call(self.session.seek, max(0.0, seconds), exact):
            self.position = seconds
            self.clock_at = time.monotonic()
            self.update_time()
            # paused, there's no tick to bring the time: read it once the seek has landed
            QTimer.singleShot(150, self.read_position)

    def seek_by(self, delta: float) -> None:
        now = time.monotonic()
        base = self.pending[0] if self.pending and now - self.pending[1] < 0.6 else self.now_position()
        target = min(max(base + delta, 0.0), self.duration or base + delta)
        self.pending = (target, now)
        self.seek_to(target)

    def scrub(self, seconds: float) -> None:
        now = time.monotonic()
        self.position = seconds
        self.clock_at = now
        self.update_time()
        if now - self.last_scrub >= SCRUB_MS / 1000:
            self.last_scrub = now
            self._call(self.session.seek, seconds, False)

    def read_position(self) -> None:
        try:
            self.position, d = self.session.times()
            self.duration = d or self.duration
        except reelport.ReelportError:
            return
        self.clock_at = time.monotonic()
        self.update_time()
        self.schedule_loop()

    def now_position(self) -> float:
        """The clock now: the last position reelport gave, run on at the speed while playing (its ticks are 250 ms
        apart), never past the end or more than a second past the last tick."""
        if self.state != reelport.State.PLAYING:
            return self.position
        ran = min(max(time.monotonic() - self.clock_at, 0.0), 1.0) * self.speed
        t = self.position + ran
        return min(t, self.duration) if self.duration > 0 else t

    def update_time(self) -> None:
        """The time line and the time; while playing, the label turns again the moment the next second starts."""
        t = self.now_position()
        self.bar.seekbar.set_times(t, self.duration)
        self.bar.set_time_text(f"{clock(t)} / {clock(self.duration)}")
        self.second.stop()
        if self.state == reelport.State.PLAYING and not self.done:
            left = (math.floor(t) + 1 - t) / max(self.speed, 0.01)
            self.second.start(max(1, int(left * 1000) + 2))

    def read_sound(self) -> None:
        try:
            self.volume, self.muted = self.session.volume, self.session.muted
        except reelport.ReelportError:
            pass
        self._show_sound()

    def _show_sound(self) -> None:
        v = 0.0 if self.muted else self.volume
        self.bar.volume_btn.icon = "mute" if self.muted or v == 0 else "volume0" if v < 0.34 else "volume1" if v < 0.67 else "volume2"
        self.bar.volume_btn.setToolTip("Unmute (M)" if self.muted else "Mute (M)")
        self.bar.volume_btn.update()
        self.bar.volume.set_value(self.volume, self.muted)

    def set_volume(self, v: float) -> None:
        self.volume = round(min(max(v, 0.0), 1.0), 2)
        self._call(setattr, self.session, "volume", self.volume)
        if self.muted:
            self.muted = False
            self._call(setattr, self.session, "muted", False)
        self._show_sound()
        self.save_sound()

    def change_volume(self, delta: float) -> None:
        self.activity()
        self.set_volume(self.volume + delta)

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self._call(setattr, self.session, "muted", self.muted)
        self._show_sound()
        self.save_sound()

    def save_sound(self) -> None:
        """Kept for the next file (quickplay reads it before the first sound)."""
        self.settings.setValue("player/volume", round(self.volume * 100))
        self.settings.setValue("player/muted", int(self.muted))

    def set_fullscreen(self, on: bool) -> None:
        if on and self.mini:
            self.set_mini(False)
        self._call(setattr, self.session, "fullscreen", on)
        if not self.native:  # no window events offscreen: say it ourselves
            self.fullscreen = on

    def toggle_fullscreen(self) -> None:
        self.set_fullscreen(not self.fullscreen)

    def convert(self) -> None:
        from .instance import open_in_window  # QtNetwork, loaded only when it's wanted
        if self.path is not None:
            open_in_window([str(self.path)], "convert")

    def edit(self) -> None:
        from .instance import open_in_window
        if self.path is not None:
            if self.state == reelport.State.PLAYING:
                self._call(self.session.pause)
            open_in_window([str(self.path)], "edit")

    # ---- the notification area's controls (instance.ask from Latheport's main process) ----
    def status(self) -> dict:
        """What the notification area's menu shows while something plays."""
        return {"pid": os.getpid(), "file": str(self.path) if self.path is not None else "",
                "title": self.title or (self.path.stem if self.path is not None else ""),
                "playing": self.state == reelport.State.PLAYING, "paused": self.state == reelport.State.PAUSED,
                "has_next": self.playlist.next_index() is not None, "has_prev": self.playlist.prev_index() is not None}

    def remote(self, command: str) -> str:
        """One command from the notification area: "status" answers a JSON line; "toggle", "next", "prev", "show"
        and "close" act and answer "ok"."""
        if command == "status":
            import json
            return json.dumps(self.status())
        acts = {"toggle": self.toggle, "next": self.next_file, "prev": self.prev_file, "show": self.bring_to_front,
                "close": self.close_window}
        if command not in acts or self.done:
            return "no"
        acts[command]()
        return "ok"

    def bring_to_front(self) -> None:
        """The tray asked (it allowed this process the foreground first): the player's window comes up."""
        if self.native:
            if user32.IsIconic(self.video):
                user32.ShowWindow(wintypes.HWND(self.video), 9)  # SW_RESTORE
            user32.SetForegroundWindow(self.video)

    def close_window(self) -> None:
        """Stop from the tray: the window closes as its own close button would close it (where a long file was left
        is kept)."""
        if self.native:
            user32.PostMessageW(wintypes.HWND(self.video), 0x0010, 0, 0)  # WM_CLOSE
        else:
            self.finish()

    def serve_remote(self) -> None:
        """Start answering the notification area. QtNetwork loads here, after the first picture and the controls."""
        from .instance import player_server
        self.remote_server = player_server(self.remote)


# ---------------------------------------------------------------- the program

def start_app() -> QApplication:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Latheport")
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)  # the windows here are tools over reelport's: quit when it closes
    theme.apply_theme(app)
    app.styleHints().colorSchemeChanged.connect(lambda _: _restyle(app))
    return app


def _restyle(app: QApplication) -> None:
    theme.apply_theme(app)
    for w in app.topLevelWidgets():
        w.update()
        for c in w.findChildren(QWidget):
            c.update()


def main(start: quickplay.Start | None = None, path: str = "", paths: list[str] | None = None) -> int:
    """The player: started by gui_entry.py (start: reelport is already playing the first file) or from the
    command line (`latheport play FILE...`: files, folders and playlists, `paths`). Returns the exit code."""
    if start is None and paths:
        start = quickplay.start_list(paths) or quickplay.Start(os.path.abspath(paths[0]), error="There's no video or "
                                                                "music file in what was opened.")
    if start is None:
        start = quickplay.start(path) or quickplay.Start(os.path.abspath(path), error="Latheport plays video and "
                                                         "music files; this one isn't either.")
    if start.handed_over:
        return 0
    app = start_app()
    session = None
    error = start.error
    if start.handle:
        try:
            session = reelport.Player.adopt(start.handle)
        except reelport.ReelportError as exc:
            error = str(exc)
    if session is None:  # nothing playing: an empty window of reelport's, to say why in
        session = reelport.Player(None, accept_handover=True, host_input=True)
    session.mark("Qt attached")
    player = Player(session, start.path, error=error, items=start.items, resumed=start.resumed)
    player.closed.connect(app.quit)
    QTimer.singleShot(0, player.serve_remote)  # the notification area's controls, once the first frame is up
    code = app.exec()
    player.unhook()
    session.on_event(None)
    session.close()
    return code
