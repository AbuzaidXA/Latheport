"""The player's list of files: what a folder holds, in the order Explorer shows it; M3U and M3U8 playlists read
and written; next and previous.

No Qt here (quickplay uses it before Qt is loaded, for a playlist opened with Latheport)."""

from __future__ import annotations

import ctypes
import functools
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import quickplay

LISTS = {"m3u", "m3u8"}
MAX_FILES = 10_000   # a folder or playlist gives at most this many files
MAX_DEPTH = 8        # folders inside folders, and playlists inside playlists, this deep at most
HIDDEN = 0x2 | 0x4   # FILE_ATTRIBUTE_HIDDEN | SYSTEM: Explorer doesn't show these

_logical = None
if sys.platform == "win32":
    try:
        _logical = ctypes.windll.shlwapi.StrCmpLogicalW
        _logical.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        _logical.restype = ctypes.c_int
    except (AttributeError, OSError):
        _logical = None


def _natural(name: str) -> list:
    """A stand-in for StrCmpLogicalW off Windows: digits as numbers, the rest without case."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.casefold()) for part in re.split(r"(\d+)", name) if part]


def explorer_order(names: list[str]) -> list[str]:
    """Names sorted as Explorer sorts them by name (StrCmpLogicalW: "2" before "10", no case)."""
    if _logical is not None:
        return sorted(names, key=functools.cmp_to_key(_logical))
    return sorted(names, key=_natural)


def is_list(path: str | Path) -> bool:
    return os.path.splitext(str(path))[1].lower().lstrip(".") in LISTS


def folder(path: str | Path, depth: int = 0) -> list[Path]:
    """The video and music files in a folder as Explorer lists it: its folders first, each opened in place, then
    its files, both by name in Explorer's order. Hidden and system files are left out, as Explorer leaves them."""
    path = Path(path)
    files: list[str] = []
    dirs: list[str] = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    attrs = getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0)
                    if attrs & HIDDEN:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        dirs.append(e.name)
                    elif e.is_file() and quickplay.playable(e.name):
                        files.append(e.name)
                except OSError:
                    continue
    except OSError:
        return []
    out: list[Path] = []
    if depth < MAX_DEPTH:
        for d in explorer_order(dirs):
            out += folder(path / d, depth + 1)
            if len(out) >= MAX_FILES:
                return out[:MAX_FILES]
    out += [path / f for f in explorer_order(files)]
    return out[:MAX_FILES]


def _decode(data: bytes, utf8: bool) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        if utf8:
            return data.decode("utf-8", "replace")
        return data.decode("mbcs" if sys.platform == "win32" else "latin-1", "replace")


def read_m3u(path: str | Path, depth: int = 0) -> tuple[list[Path], int]:
    """(the files, how many entries were left out) of an M3U or M3U8 playlist. Relative entries are read from the
    playlist's folder; file:// addresses become paths; web addresses, missing files and files the player doesn't
    play are left out (counted). A playlist inside it is opened in place."""
    path = Path(path)
    try:
        data = path.read_bytes()[:16 << 20]
    except OSError:
        return [], 0
    text = _decode(data, path.suffix.lower() == ".m3u8")
    out: list[Path] = []
    skipped = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+://", s):
            u = urlparse(s)
            if u.scheme.lower() != "file":
                skipped += 1  # web addresses: the player doesn't stream yet
                continue
            s = unquote(u.path)
            if u.netloc:
                s = f"//{u.netloc}{s}"  # file://server/share/...
            elif re.match(r"^/[a-zA-Z]:", s):
                s = s[1:]
        p = Path(s)
        if not p.is_absolute():
            p = path.parent / p
        p = Path(os.path.normpath(p))
        if is_list(p) and depth < MAX_DEPTH:
            more, n = read_m3u(p, depth + 1)
            out += more
            skipped += n
        elif quickplay.playable(str(p)) and p.is_file():
            out.append(p)
        else:
            skipped += 1
        if len(out) >= MAX_FILES:
            break
    return out[:MAX_FILES], skipped


def write_m3u(path: str | Path, items: list[Path], titles: dict[Path, str] | None = None) -> None:
    """Writes an extended M3U: .m3u8 in UTF-8; .m3u in the system's code page when every name fits it, else
    UTF-8 too. Files in or under the playlist's folder are written relative to it (the folder can move), the rest
    in full."""
    path = Path(path)
    base = path.parent.resolve()
    lines = ["#EXTM3U"]
    for item in items:
        item = Path(item)
        title = (titles or {}).get(item) or item.stem
        lines.append(f"#EXTINF:-1,{title}")
        try:
            rel = item.resolve().relative_to(base)
            lines.append(str(rel))
        except ValueError:
            lines.append(str(item))
    text = "\r\n".join(lines) + "\r\n"
    data = None
    if path.suffix.lower() == ".m3u" and sys.platform == "win32":
        try:
            data = text.encode("mbcs", "strict")
        except UnicodeEncodeError:
            data = None
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data if data is not None else text.encode("utf-8"))
    os.replace(tmp, path)


def expand(paths: list[str | Path]) -> tuple[list[Path], int]:
    """(the files to play, how many were left out) from what was opened or dropped: files as given, folders as
    Explorer lists them, playlists opened in place."""
    out: list[Path] = []
    skipped = 0
    for p in paths:
        p = Path(p)
        if p.is_dir():
            out += folder(p)
        elif is_list(p):
            more, n = read_m3u(p)
            out += more
            skipped += n
        elif quickplay.playable(str(p)):
            out.append(p)
        else:
            skipped += 1
        if len(out) >= MAX_FILES:
            break
    return out[:MAX_FILES], skipped


class Playlist:
    """The files, and which one plays."""

    def __init__(self, items: list[Path] | None = None, index: int = 0):
        self.items: list[Path] = [Path(p) for p in items or []]
        self.index = index if self.items else -1

    def __len__(self) -> int:
        return len(self.items)

    @property
    def current(self) -> Path | None:
        return self.items[self.index] if 0 <= self.index < len(self.items) else None

    def add(self, items: list[Path]) -> int:
        """Adds to the end; the first file added becomes the current one when there was none. Returns the index of
        the first one added (-1 when nothing was)."""
        if not items:
            return -1
        first = len(self.items)
        self.items += [Path(p) for p in items]
        if self.index < 0:
            self.index = first
        return first

    def replace(self, items: list[Path], index: int = 0) -> None:
        self.items = [Path(p) for p in items]
        self.index = index if self.items else -1

    def next_index(self) -> int | None:
        return self.index + 1 if self.index + 1 < len(self.items) else None

    def prev_index(self) -> int | None:
        return self.index - 1 if self.index > 0 else None

    def remove(self, i: int) -> None:
        if not 0 <= i < len(self.items):
            return
        del self.items[i]
        if i < self.index or self.index >= len(self.items):
            self.index -= 1
        if not self.items:
            self.index = -1
