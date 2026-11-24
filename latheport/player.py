"""Latheport's player: video and music in reelport's own window, Latheport's controls laid over it.

The first picture is reelport's. packaging/gui_entry.py calls quickplay.start() on its first lines, so the
window, Direct3D, the file and the sound are up on reelport's threads before this module is even imported.
Here Qt adopts that session and adds the controls: a translucent bar floating over the bottom of the video
(it hides when the mouse rests while a video plays) and, for music, a panel with the cover picture or the
title over the whole window. Both are windows of Qt's own, owned by reelport's window: always just above it,
never in the taskbar, never taking the keyboard. Keys, double-clicks, the wheel and dropped files reach the
player as reelport INPUT events (reelport.h, RP_HOST_INPUT); Space pauses inside reelport itself.

This module never imports gui.py: Convert... and Edit... hand the file to Latheport's main window (the open
one, or a new process: instance.open_in_window), so playing costs only Qt and this file."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

import reelport
from PySide6.QtCore import (
    QObject,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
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
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from . import cover, quickplay, theme

SEEK_STEP = 5.0       # seconds an arrow key moves; with Ctrl, SEEK_BIG
SEEK_BIG = 30.0
VOLUME_STEP = 0.05    # an Up/Down key or a wheel notch
IDLE_MS = 3000        # the bar hides after the mouse rests this long over a playing video
SCRUB_MS = 80         # while the seek bar is dragged, a keyframe seek at most this often
BAR_W, BAR_H = 920, 84  # the bar's widest and its height (logical pixels)
MARGIN = 16

# virtual-key codes (RP_INPUT_KEY's a) and modifier bits (its b)
VK_RETURN, VK_ESCAPE, VK_END, VK_HOME = 0x0D, 0x1B, 0x23, 0x24
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x25, 0x26, 0x27, 0x28
VK_F, VK_M, VK_PLAY_PAUSE = 0x46, 0x4D, 0xB3
SHIFT, CTRL, ALT = 1, 2, 4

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


def clock(seconds: float) -> str:
    """0:05, 12:34, 1:02:03"""
    s = max(0, int(seconds))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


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
            ink = colour("accent" if self.isDown() else "text")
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
        share = self.position / self.duration if self.duration > 0 else 0.0
        done = QRectF(g.x(), g.y(), g.width() * min(max(share, 0.0), 1.0), g.height())
        p.setBrush(colour("accent"))
        p.drawRoundedRect(done, 2, 2)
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

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files and self.player:
            e.acceptProposedAction()
            self.player.open_dropped(files)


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
        self.play = Button("play", tip="Play (Space)", size=40)
        self.time = QWidget()
        self.time.setFixedHeight(30)
        self.time_text = "0:00 / 0:00"
        self.time.paintEvent = self._paint_time
        self.name = QWidget()
        self.name.setFixedHeight(30)
        self.name_text = ""
        self.name.paintEvent = self._paint_name
        self.volume_btn = Button("volume2", tip="Mute (M)")
        self.volume = VolumeSlider()
        self.convert = Button(text="Convert…", tip="Convert this file in Latheport's main window")
        self.edit = Button(text="Edit…", tip="Trim, crop and adjust this file in Latheport's editor")
        self.full = Button("full", tip="Full screen (F, double-click)")
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.seekbar)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.play)
        row.addWidget(self.time)
        row.addSpacing(6)
        row.addWidget(self.name, 1)
        row.addSpacing(6)
        row.addWidget(self.volume_btn)
        row.addWidget(self.volume)
        row.addSpacing(8)
        row.addWidget(self.convert)
        row.addWidget(self.edit)
        row.addWidget(self.full)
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
            for b in (self.convert, self.edit):
                b.measured = True
                b.updateGeometry()
            self._fit_time()
        super().setVisible(visible)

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

    def _paint_name(self, e) -> None:
        p = QPainter(self.name)
        p.setPen(colour("muted"))
        fm = QFontMetricsF(self.name.font())
        p.drawText(QRectF(self.name.rect()), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(self.name_text, Qt.ElideMiddle, self.name.width()))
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


class Panel(Floating):
    """What a song shows (the cover, or a note and the title) and what a file that can't be played shows (why,
    and what else to do with it), over the whole video window.

    The stage 7d hook: when `visual_factory` is set (a callable taking the panel, giving a widget), a song
    without a cover shows that widget (the visualizer) instead of the note."""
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
        self.words = False  # the first paint leaves the words out (they follow at once): see paintEvent
        self.after_first_paint = None

    def show_song(self, title: str, subtitle: str, picture: QImage | None) -> None:
        self.error = ""
        self.title, self.subtitle, self.picture = title, subtitle, picture
        if picture is None and Panel.visual_factory is not None and self.visual is None:
            self.visual = Panel.visual_factory(self)
        if self.visual is not None:
            self.visual.setVisible(picture is None)
        self.update()

    def show_error(self, title: str, text: str) -> None:
        self.title, self.error, self.subtitle, self.picture = title, text, "", None
        if self.visual is not None:
            self.visual.hide()
        self.update()

    def resizeEvent(self, e) -> None:
        if self.visual is not None:
            self.visual.setGeometry(self.rect())

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), colour("bg"))
        w, h = self.width(), self.height()
        room = h - BAR_H - 2 * MARGIN  # what the bar leaves free
        side = max(48.0, min(w * 0.5, room * 0.62, 520.0))
        title_f = QFont(self.font())
        title_f.setPointSizeF(15 if not self.error else 13)
        title_f.setWeight(QFont.DemiBold)
        body_f = QFont(self.font())
        body_f.setPointSizeF(10)
        text_h = 30 + (22 if self.subtitle else 0) + (60 if self.error else 0)
        art = 0.0 if self.error else side
        top = max(MARGIN, (room - art - 20 - text_h) / 2)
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
            elif self.visual is None or not self.visual.isVisible():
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


# ---------------------------------------------------------------- the player

def layout(rect: tuple[int, int, int, int], scale: float) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """(bar, panel) rectangles for the video's client area `rect` at this DPI scale (physical pixels): the bar
    centred at the bottom, at most BAR_W wide, MARGIN in from the edges (less in a small window); the panel all of it."""
    x, y, w, h = rect
    margin = round((MARGIN if w >= 560 else 8) * scale)
    bw = min(w - 2 * margin, round(BAR_W * scale))
    bh = round(BAR_H * scale)
    return (x + (w - bw) // 2, y + h - margin - bh, bw, bh), (x, y, w, h)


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

    def __init__(self, session: reelport.Player, path: str, settings: QSettings | None = None, error: str = ""):
        super().__init__()
        self.session = session
        self.path = Path(path) if path else None
        self.settings = settings if settings is not None else QSettings("Latheport", "Latheport")
        self.video = session.window
        self.native = QGuiApplication.platformName() == "windows" and bool(self.video)
        self.state = reelport.State.OPENING
        self.position = self.duration = 0.0
        self.sound_only = False
        self.fullscreen = False
        self.error = ""
        self.pending: tuple[float, float] | None = None  # (target, when): arrow seeks add up while they run
        self.last_scrub = 0.0
        self.volume, self.muted = 1.0, False
        self.shown_at = None
        self.error_text = ""
        self.done = False
        self._drops: list[str] = []
        self.bar_rect: tuple[int, int, int, int] | None = None  # where place() put the bar (physical pixels)
        self.bar = Bar()
        self.panel = Panel()
        for w in (self.bar, self.panel):
            w.player = self
            w.own(self.video)
        b = self.bar
        b.play.clicked.connect(self.toggle)
        b.seekbar.scrub.connect(self.scrub)
        b.seekbar.seek.connect(lambda s: self.seek_to(s, exact=True))
        b.volume_btn.clicked.connect(self.toggle_mute)
        b.volume.moved.connect(self.set_volume)
        b.convert.clicked.connect(self.convert)
        b.edit.clicked.connect(self.edit)
        b.full.clicked.connect(self.toggle_fullscreen)
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setInterval(IDLE_MS)
        self.idle.timeout.connect(self.maybe_hide)
        self.watch = QTimer(self)  # a safety net under the events: the window closed some other way
        self.watch.setInterval(1000)
        self.watch.timeout.connect(self._check_open)
        self.watch.start()
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self._hooks: list = []
        self._hook_proc = None
        self.read_sound()
        if self.path is not None:
            self.bar.set_name(self.path.name)
        if error:
            self.show_problem(error)
        else:
            self.file_opened()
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

    def place(self) -> None:
        if not self.native:
            return
        rect = self.client_rect()
        if rect is None:
            self.bar.hide()
            self.panel.hide()
            return
        scale = (user32.GetDpiForWindow(self.video) or 96) / 96
        self.bar_rect, (px, py, pw, ph) = layout(rect, scale)
        flags = 0x0010 | 0x0004  # SWP_NOACTIVATE | SWP_NOZORDER
        user32.SetWindowPos(int(self.bar.winId()), None, *self.bar_rect, flags)
        user32.SetWindowPos(int(self.panel.winId()), None, px, py, pw, ph, flags)
        self.show_controls(restart=False)
        self.restack()

    def restack(self) -> None:
        """Keeps the panel, then the bar, just above the video window. Windows can leave an owned window behind
        its owner when the owner is made always-on-top (PowerToys' Always On Top does that), so the order is
        checked on every move and each second."""
        if not self.native:
            return
        below = self.video
        for w in (self.panel, self.bar):
            if not w.isVisible():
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

    def _check_open(self) -> None:
        if not self.session.is_open:
            self.finish()
        else:
            self.restack()

    def finish(self) -> None:
        """The video window was closed: end (the volume was saved when it changed; nothing else is kept)."""
        if self.done:
            return
        self.done = True
        self.watch.stop()
        self.idle.stop()
        self.unhook()
        self.session.on_event(None)
        self.bar.hide()
        self.panel.hide()
        self.closed.emit()

    # ---- the file ----
    def file_opened(self) -> None:
        """A new file in the session: what it is (a song shows the panel), its name and its cover."""
        self.error = ""
        self.position = self.duration = 0.0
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
        self.bar.seekbar.set_times(0.0, self.duration)
        self.update_time()
        if self.path is not None:
            title, sub = describe(info, self.path)
            self.bar.set_name(title if not sub else f"{title}  ·  {sub}")
            if self.sound_only:
                data = cover.find(self.path)
                img = QImage.fromData(data) if data else None
                self.panel.show_song(title, sub, img if img is not None and not img.isNull() else None)
        self.bar.convert.setEnabled(True)
        self.bar.edit.setEnabled(True)
        self.set_title()
        self.show_controls()

    def open_file(self, path: str) -> None:
        """Plays another file in the same window (a drop, or a file another launch handed over)."""
        if not quickplay.playable(path):
            self.path = Path(path)
            self.bar.set_name(self.path.name)
            self.show_problem(f"{self.path.name} isn't a video or music file.", title="Not something to play")
            return
        try:
            self.session.load(path)
        except reelport.ReelportError as exc:
            self.path = Path(path)
            self.show_problem(exc.message)
            return
        self.path = Path(path)
        self.state = reelport.State.OPENING
        self.file_opened()

    def open_dropped(self, files: list[str]) -> None:
        """A drop: the first video or music file plays (the rest wait for playlists); anything else says why."""
        playable = [f for f in files if quickplay.playable(f)]
        self.open_file(playable[0] if playable else files[0])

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

    # ---- reelport's events ----
    def on_event(self, ev: reelport.Event) -> None:
        kind = ev.kind
        if kind == reelport.EventKind.TICK:
            self.position, self.duration = ev.a, ev.b or self.duration
            self.update_time()
        elif kind == reelport.EventKind.STATE:
            st = reelport.State(ev.code)
            self.state = st
            if ev.b:
                self.duration = ev.b
            self.position = ev.a
            if st == reelport.State.CLOSED:
                self.finish()
                return
            self.bar.play.icon = "pause" if st == reelport.State.PLAYING else "play"
            self.bar.play.setToolTip("Pause (Space)" if st == reelport.State.PLAYING else "Play (Space)")
            self.bar.play.update()
            self.update_time()
            if st != reelport.State.PLAYING:
                self.show_controls()
        elif kind == reelport.EventKind.ERROR:
            if ev.text:
                self.error_text = ev.text
        elif kind == reelport.EventKind.TRACKS:
            self.set_title()
        elif kind == reelport.EventKind.HANDOVER:
            self.open_file(ev.text)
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
        """A key pressed in the video window (Space is reelport's own)."""
        self.activity()
        if vk in (VK_LEFT, VK_RIGHT):
            step = SEEK_BIG if mods & CTRL else SEEK_STEP
            self.seek_by(step if vk == VK_RIGHT else -step)
        elif vk in (VK_UP, VK_DOWN):
            self.change_volume(VOLUME_STEP if vk == VK_UP else -VOLUME_STEP)
        elif vk == VK_F or (vk == VK_RETURN and mods & ALT):
            self.toggle_fullscreen()
        elif vk == VK_ESCAPE and self.fullscreen:
            self.set_fullscreen(False)
        elif vk == VK_M:
            self.toggle_mute()
        elif vk == VK_HOME:
            self.seek_to(0.0, exact=True)
        elif vk == VK_PLAY_PAUSE:
            self.toggle()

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
            self.update_time()
            # paused, there's no tick to bring the time: read it once the seek has landed
            QTimer.singleShot(150, self.read_position)

    def seek_by(self, delta: float) -> None:
        now = time.monotonic()
        base = self.pending[0] if self.pending and now - self.pending[1] < 0.6 else self.position
        target = min(max(base + delta, 0.0), self.duration or base + delta)
        self.pending = (target, now)
        self.seek_to(target)

    def scrub(self, seconds: float) -> None:
        now = time.monotonic()
        self.position = seconds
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
        self.update_time()

    def update_time(self) -> None:
        self.bar.seekbar.set_times(self.position, self.duration)
        self.bar.set_time_text(f"{clock(self.position)} / {clock(self.duration)}")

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


def main(start: quickplay.Start | None = None, path: str = "") -> int:
    """The player for one file: started by gui_entry.py (start: reelport is already playing it) or from the
    command line (`latheport play FILE`). Returns the exit code."""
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
    player = Player(session, start.path, error=error)
    player.closed.connect(app.quit)
    code = app.exec()
    player.unhook()
    session.on_event(None)
    session.close()
    return code
