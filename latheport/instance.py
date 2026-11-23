"""One Latheport window per user. The first launch takes a lock and opens the window; later
launches (a right-click on more files) hand their files to it and exit. That hand-off needs only
QtCore and QtNetwork, so it runs before the window code and the converters are imported."""

from __future__ import annotations

import getpass
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket

SERVER_NAME = f"Latheport-{getpass.getuser()}"

# A command-line flag, and the first line of a forwarded message, saying what to do with the
# files. Without one they're opened for converting (and one video or music file alone is played:
# packaging/gui_entry.py), so the right-click menu says --convert outright.
CONVERT_MARKER = "--convert"
EXTRACT_MARKER = "--extract"
VIEW_MARKER = "--view"
EDIT_MARKER = "--edit"  # the player's Edit button: the main window with the file, then the editor
MODES = {CONVERT_MARKER: "convert", EXTRACT_MARKER: "extract", VIEW_MARKER: "view", EDIT_MARKER: "edit"}
WAIT_S = 15  # how long a launch waits for the open window to answer


def forward(files: list[str], mode: str = "convert", server: str = SERVER_NAME) -> bool:
    """If Latheport is already open, hand it our files and let it handle them."""
    sock = QLocalSocket()
    sock.connectToServer(server)
    if not sock.waitForConnected(300):
        return False
    marker = [m for m, name in MODES.items() if name == mode and mode != "convert"]
    sock.write("\n".join(marker + files).encode("utf-8"))
    while sock.bytesToWrite() and sock.waitForBytesWritten(1000):
        pass  # a long list goes out in several writes; this process may exit right after
    sock.disconnectFromServer()
    if sock.state() != QLocalSocket.UnconnectedState:
        sock.waitForDisconnected(1000)
    return True


def parse_message(data: str) -> tuple[list[Path], str]:
    """(files, "convert" | "extract" | "view" | "edit")"""
    lines = [ln for ln in data.splitlines() if ln.strip()]
    if lines and lines[0] in MODES:
        return [Path(p) for p in lines[1:]], MODES[lines[0]]
    return [Path(p) for p in lines], "convert"


def open_in_window(files: list[str], mode: str = "convert") -> bool:
    """Hand files to Latheport's main window: the open one, or a new Latheport that opens it (the player's
    Convert and Edit buttons). The player's process never loads the window itself, so a conversion goes on
    when the player is closed. False when no new process could be started."""
    if forward(files, mode):
        return True
    marker = next(m for m, name in MODES.items() if name == mode)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, marker, *files]
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        cmd = [str(pythonw if pythonw.exists() else sys.executable), "-m", "latheport", "--gui", marker, *files]
    import subprocess
    try:
        subprocess.Popen(cmd, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True


def listen(server: QLocalServer, handle) -> None:
    """Call handle(message) for each message another Latheport process sends. A long file list
    can arrive in pieces, so each is handled once its sender hangs up."""
    def on_connection():
        conn = server.nextPendingConnection()
        buf = bytearray()

        def read():
            buf.extend(bytes(conn.readAll()))

        def done():
            if conn.property("handled"):
                return
            conn.setProperty("handled", True)
            read()
            handle(buf.decode("utf-8", "replace"))
            conn.deleteLater()
        conn.readyRead.connect(read)
        conn.disconnected.connect(done)
        if conn.state() == QLocalSocket.UnconnectedState:  # it was over before we got here
            done()
    server.newConnection.connect(on_connection)


def main(argv: list[str] | None = None) -> int:
    """Open the window, or hand the files to the one that's open."""
    from .migrate import at_start
    at_start()  # ConvertAll's presets and downloads, the first time (the installed app only)
    argv = [a for a in (sys.argv[1:] if argv is None else argv) if a != "--gui"]
    argv, after_update = update_flags(argv)
    mode = next((MODES[a] for a in argv if a in MODES), "convert")
    files = [str(Path(a).resolve()) for a in argv if a not in MODES]
    lock = QLockFile(str(Path(tempfile.gettempdir()) / f"{SERVER_NAME}.lock"))
    deadline = time.monotonic() + WAIT_S
    while not lock.tryLock(0):  # QLockFile frees a lock its owner left behind when it crashed
        if forward(files, mode):  # the open one may still be starting, or closing
            return 0
        if time.monotonic() > deadline:
            _busy()
            return 1
        time.sleep(0.1)
    from .gui import run
    return run(files, mode, lock, after_update)


def update_flags(argv: list[str]) -> tuple[list[str], dict]:
    """What the update's last step passes (packaging/launcher/src/update.rs): `--updated MARKER` to the new version,
    `--update-failed VERSION` to the old one when the new one didn't start. Taken out, so they aren't files."""
    rest, flags = [], {}
    it = iter(argv)
    for a in it:
        if a in ("--updated", "--update-failed"):
            flags[a.lstrip("-")] = next(it, "")
        else:
            rest.append(a)
    return rest, flags


def _busy() -> None:
    """The open window holds the lock but isn't answering: say so, rather than open a second."""
    from PySide6.QtWidgets import QApplication

    from . import gui
    app = QApplication.instance() or QApplication(sys.argv[:1])  # a dialog needs one
    gui.apply_theme(app)
    gui.Message(None, "Latheport", "Latheport is already open but isn't answering.",
                "Close it (or end it in Task Manager) and try again.").exec()
