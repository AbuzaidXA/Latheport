"""The player's first moment. packaging/gui_entry.py calls start() on its first lines when Latheport is opened
on one video or music file: reelport.dll opens the window, starts Direct3D, opens the file, shows the first
picture and starts the sound on its own threads while Python goes on to load Qt and the controls (player.py).

Only modules Python has loaded already are used here (os, sys, ctypes, winreg), so the call comes before
anything heavy. A Latheport player that is already open takes the file instead (rp_handover), in a few
milliseconds, and this process ends."""

from __future__ import annotations

import ctypes
import os
import sys

# What reelport plays (by extension; reelport itself says why when a file of these is one it can't play).
VIDEO = {"mp4", "m4v", "mov", "mkv", "webm", "avi", "ts", "mts", "m2ts", "mpg", "mpeg", "vob", "flv", "f4v"}
SOUND = {"mp3", "m4a", "m4b", "aac", "flac", "wav", "ogg", "oga", "opus", "mka", "ac3", "eac3", "ec3", "dts"}
PLAYABLE = VIDEO | SOUND

# reelport.h's flags
ACCEPT_HANDOVER = 32768
HOST_INPUT = 65536
START_MUTED = 16384
HIDDEN = 4096
FLAGS = ACCEPT_HANDOVER | HOST_INPUT

# Where the player keeps its volume and where long files were left: QSettings("Latheport", "Latheport") under
# "player/" (player.py writes them, through Qt; this reads the registry directly so the first sound is at the right
# level and a long film starts where it was left).
SETTINGS_KEY = r"Software\Latheport\Latheport\player"
HANDOVER_MS = 1500

# What a song without a cover shows (the setting "player/visualizer"; the player and the main window's menu share it).
VISUAL_KEY = "player/visualizer"
VISUALS = {"bars": "Bars (the spectrum)", "levels": "Levels (a meter a channel)", "off": "Off (a music note)"}
VISUAL_DEFAULT = "bars"


def playable(path: str) -> bool:
    """Whether Latheport opens this file in the player (by its extension)."""
    return os.path.splitext(path)[1].lower().lstrip(".") in PLAYABLE


class Options(ctypes.Structure):  # rp_options
    _fields_ = [("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("parent", ctypes.c_void_p),
                ("x", ctypes.c_int32), ("y", ctypes.c_int32), ("width", ctypes.c_int32), ("height", ctypes.c_int32),
                ("start", ctypes.c_double), ("video_track", ctypes.c_int64), ("sound_track", ctypes.c_int64),
                ("volume", ctypes.c_double), ("speed", ctypes.c_double)]


class Start:
    """What start() did: a session `handle` playing `path`; or `handed_over` to an open player; or an `error`.
    `items` is the whole list when several files, a folder or a playlist were opened (path is the first);
    `resumed` is where the file was started when it was left there last time (0: the beginning)."""

    def __init__(self, path: str, handle: int = 0, error: str = "", handed_over: bool = False,
                 items: list | None = None, resumed: float = 0.0):
        self.path, self.handle, self.error, self.handed_over = path, handle, error, handed_over
        self.items, self.resumed = items, resumed


def dll_path() -> str:
    """reelport.dll: in the built app, next to the reelport package in the bundle; from source, the package's."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "reelport", "reelport.dll")
    from reelport import dll_path as package_dll
    return str(package_dll())


def saved_sound(key: str = SETTINGS_KEY) -> tuple[float, bool]:
    """(volume 0 to 1, muted) as the player left them; (1.0, False) when there's nothing saved."""
    volume, muted = 1.0, False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            for name in ("volume", "muted"):
                try:
                    value = winreg.QueryValueEx(k, name)[0]
                except OSError:
                    continue
                if name == "volume":
                    volume = min(max(int(value), 0), 100) / 100
                else:
                    muted = str(value).lower() in ("1", "true")
    except (OSError, ValueError, ImportError):
        pass
    return volume, muted


def resume_at(path: str, key: str = SETTINGS_KEY) -> float:
    """Where this file was left last time (resume.py), read from the player's settings; 0 for the beginning."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            text = str(winreg.QueryValueEx(k, "resume")[0])
    except (OSError, ImportError):
        return 0.0
    from .resume import find
    return find(text, path)


def _last_error(dll) -> str:
    buf = ctypes.create_string_buffer(1024)
    dll.rp_last_error(buf, len(buf))
    return buf.value.decode("utf-8", "replace")


def start_list(paths: list[str], extra_flags: int = 0, key: str = SETTINGS_KEY) -> Start | None:
    """Plays several files, folders or playlists as one list (the first file now, the rest next); None when
    there's nothing in them to play."""
    from .playlist import expand
    items, _ = expand(paths)
    if not items:
        return None
    s = start(str(items[0]), extra_flags, key, handover=len(items) == 1)
    if s is not None and not s.handed_over:
        s.items = [str(p) for p in items]
    return s


def start(path: str, extra_flags: int = 0, key: str = SETTINGS_KEY, handover: bool = True) -> Start | None:
    """Plays `path` in reelport's window (None when it isn't a video or music file: the caller goes on as
    before). A session another Latheport player has open takes the file instead (handed_over). A playlist
    (.m3u, .m3u8) plays its files in turn."""
    if os.path.splitext(path)[1].lower() in (".m3u", ".m3u8"):
        return start_list([path], extra_flags, key)
    if not playable(path):
        return None
    path = os.path.abspath(path)
    try:
        dll = ctypes.CDLL(dll_path())
    except OSError as exc:
        return Start(path, error=f"The player's library couldn't be loaded ({exc}).")
    dll.rp_handover.restype = ctypes.c_int32
    dll.rp_handover.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    dll.rp_open.restype = ctypes.c_void_p
    dll.rp_open.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(Options)]
    dll.rp_last_error.restype = ctypes.c_size_t
    dll.rp_last_error.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    if handover and not extra_flags & HIDDEN:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # the open player may come to the front with it
        if dll.rp_handover(path, HANDOVER_MS) == 0:
            return Start(path, handed_over=True)
    volume, muted = saved_sound(key)
    at = resume_at(path, key)
    o = Options(size=ctypes.sizeof(Options), flags=FLAGS | extra_flags | (START_MUTED if muted else 0), volume=volume,
                speed=1.0, start=at)
    handle = dll.rp_open(path, ctypes.byref(o))
    if not handle:
        return Start(path, error=_last_error(dll))
    return Start(path, handle=handle, resumed=at)
