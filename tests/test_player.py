"""The player (player.py, quickplay.py, cover.py), driven offscreen on reelport's hidden windows, and the paths
that start it (the command line, the right-click menu, the main window's new modes)."""

import ast
import base64
import io
import json
import os
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest

from latheport import cover, instance, quickplay

from .conftest import needs
from .samples import Samples

ROOT = Path(__file__).resolve().parents[1]


def _reelport():
    """reelport with its DLL (interface 3: host input), or None."""
    try:
        import reelport
        reelport.lib()
        return reelport
    except Exception:  # noqa: BLE001 - not installed, or an older DLL: these tests can't run
        return None


rp = _reelport()
needs_reelport = pytest.mark.skipif(rp is None, reason="reelport (interface 3) isn't installed")


@pytest.fixture(scope="module")
def app():
    from latheport.qtdraw import app as qt_app
    return qt_app()


@pytest.fixture
def samples(tmp_path):
    return Samples(tmp_path / "samples")


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)  # never the user's own


def pump(app, until, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(until())


def open_player(app, path: Path, settings, missing_key: str = r"Software\Latheport-test\no-such-key"):
    """A Player on a hidden, muted reelport window, as gui_entry.py makes it (quickplay, then adopt)."""
    from latheport import player
    started = quickplay.start(str(path), extra_flags=quickplay.HIDDEN | quickplay.START_MUTED, key=missing_key)
    assert started is not None and not started.handed_over
    if started.handle:
        session = rp.Player.adopt(started.handle)
    else:
        session = rp.Player(None, hidden=True, host_input=True)
    p = player.Player(session, started.path, settings=settings, error=started.error)
    return p, session


def close_player(app, p, session) -> None:
    p.finish()
    session.on_event(None)
    session.close()
    p.bar.close()
    p.panel.close()
    app.processEvents()


# ---------------------------------------------------------------- what's loaded

def gui_loaded_after(code: str) -> bool:
    """Runs code in a fresh interpreter; whether the main window's module was loaded by the end."""
    out = subprocess.run([sys.executable, "-c", code + "\nimport sys; print('RESULT', 'latheport.gui' in sys.modules)"],
                         capture_output=True, text=True, cwd=str(ROOT), env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                         timeout=120, check=False)
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, out.stderr[-2000:]
    return line[-1] == "RESULT True"


def test_the_player_never_imports_the_main_window():
    # statically: no import of gui anywhere in player.py, quickplay.py or cover.py
    for name in ("player", "quickplay", "cover"):
        tree = ast.parse((ROOT / "latheport" / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert node.module not in ("gui", "latheport.gui") and "gui" not in [a.name for a in node.names], name
            elif isinstance(node, ast.Import):
                assert all(a.name != "latheport.gui" for a in node.names), name
    # at run time: importing the player and starting the window (theme and all) leaves gui.py unloaded
    assert not gui_loaded_after("import latheport.player as p; app = p.start_app()")
    # the control: the same check sees gui.py when something does load it
    assert gui_loaded_after("import latheport.player as p; app = p.start_app(); import latheport.gui")


@needs_reelport
@needs("ffmpeg")
def test_a_whole_session_never_imports_the_main_window(samples):
    video = samples("mp4")
    code = f"""
import os, sys, time
from PySide6.QtCore import QSettings
from latheport import player, quickplay, instance
import reelport
calls = []
instance.open_in_window = lambda files, mode='convert': calls.append(mode) or True
app = player.start_app()
s = quickplay.start({str(video)!r}, extra_flags=quickplay.HIDDEN | quickplay.START_MUTED, key=r'Software\\Latheport-test\\none')
p = player.Player(reelport.Player.adopt(s.handle), s.path, settings=QSettings({str(samples.dir / 'x.ini')!r}, QSettings.IniFormat))
end = time.monotonic() + 5
while time.monotonic() < end and p.state != reelport.State.PLAYING:
    app.processEvents(); time.sleep(0.01)
for vk in (player.VK_RIGHT, player.VK_LEFT, player.VK_UP, player.VK_M, player.VK_F, player.VK_ESCAPE):
    p.key(vk)
p.toggle(); p.convert(); p.edit()
assert calls == ['convert', 'edit'], calls
p.finish(); p.session.close()
"""
    assert not gui_loaded_after(code)


# ---------------------------------------------------------------- quickplay

def test_playable_by_extension():
    for name in ("a.mp4", "B.MKV", "c.webm", "d.avi", "e.ts", "f.m2ts", "g.vob", "h.flv", "i.mp3", "j.FLAC", "k.m4a",
                 "l.opus", "m.ogg", "n.wav", "o.mka", "p.ac3"):
        assert quickplay.playable(name), name
    for name in ("a.txt", "b.png", "c.pdf", "d", "e.mp4.zip", "f.wmv", "g.docx"):  # wmv: not reelport's (yet)
        assert not quickplay.playable(name), name


def test_saved_sound_reads_what_qsettings_wrote():
    import winreg
    org, name = "Latheport-test", f"stage7a-{uuid.uuid4().hex}"
    s = QSettings(org, name)  # the registry, as the player's own settings are, under a test name
    s.setValue("player/volume", 35)
    s.setValue("player/muted", 1)
    s.sync()
    key = rf"Software\{org}\{name}\player"
    try:
        assert quickplay.saved_sound(key) == (0.35, True)
        s.setValue("player/muted", 0)
        s.sync()
        assert quickplay.saved_sound(key) == (0.35, False)
    finally:
        s.clear()
        s.sync()
        for k in (rf"Software\{org}\{name}\player", rf"Software\{org}\{name}", rf"Software\{org}"):  # the last if empty
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass
    # the control: nothing saved gives full volume, not muted
    assert quickplay.saved_sound(key) == (1.0, False)


def test_quickplay_leaves_other_files_to_the_main_window(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("x")
    assert quickplay.start(str(txt)) is None


@needs_reelport
def test_quickplay_on_a_missing_file_says_why(tmp_path):
    s = quickplay.start(str(tmp_path / "gone.mp4"), extra_flags=quickplay.HIDDEN)
    assert s is not None and not s.handle and "gone.mp4" in s.error


# ---------------------------------------------------------------- the controls

@needs_reelport
@needs("ffmpeg")
def test_play_pause_seek_volume_mute_and_full_screen(app, samples, settings):
    from latheport import player
    p, session = open_player(app, samples("mp4"), settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING), p.state
        assert not p.sound_only and not p.panel.isVisible() and p.bar.isVisible()
        assert p.duration == pytest.approx(2.0, abs=0.1)
        assert p.bar.play.icon == "pause"
        p.toggle()
        assert pump(app, lambda: p.state == rp.State.PAUSED)
        assert p.bar.play.icon == "play"
        # a click halfway along the time line lands there
        bar = p.bar.seekbar
        QTest.mouseClick(bar, Qt.LeftButton, pos=QPoint(bar.width() // 2, 11))
        assert pump(app, lambda: abs(session.position - 1.0) < 0.15), session.position
        assert p.bar.time_text == "0:01 / 0:02"
        # arrows: 5 s on (stopped at the end), 5 s back (stopped at the start)
        p.key(player.VK_RIGHT)
        assert pump(app, lambda: session.position > 1.8), session.position
        p.pending = None
        p.key(player.VK_LEFT)
        assert pump(app, lambda: session.position < 0.1), session.position
        # volume: down a step, the wheel up two, mute and back
        p.key(player.VK_DOWN)
        assert session.volume == pytest.approx(0.95)
        p.on_input(rp.Event(rp.EventKind.INPUT, rp.Input.WHEEL, 2.0, 0, ""))
        assert session.volume == pytest.approx(1.0)  # 1.05 is past the top
        p.set_volume(0.4)
        assert session.volume == pytest.approx(0.4) and p.bar.volume_btn.icon == "volume1"
        was_muted = session.muted
        p.key(player.VK_M)
        assert session.muted != was_muted
        p.key(player.VK_M)
        assert session.muted == was_muted
        assert int(settings.value("player/volume")) == 40
        # full screen: F, then Esc; a double-click on the picture does it too
        p.key(player.VK_F)
        assert pump(app, lambda: session.fullscreen and p.fullscreen)
        p.key(player.VK_ESCAPE)
        assert pump(app, lambda: not session.fullscreen and not p.fullscreen)
        p.on_input(rp.Event(rp.EventKind.INPUT, rp.Input.DOUBLE_CLICK, 10, 10, ""))
        assert pump(app, lambda: session.fullscreen)
        p.set_fullscreen(False)
        # Home: back to the start
        p.seek_to(1.5)
        p.key(player.VK_HOME)
        assert pump(app, lambda: session.position < 0.1)
    finally:
        close_player(app, p, session)


@needs_reelport
@needs("ffmpeg")
def test_keys_pressed_in_reelports_window_reach_the_controls(app, samples, settings):
    """The whole way: a key the window gets, reelport's INPUT event, the event thread, Qt's thread, the
    player. The control: a window opened without host input sends nothing, and the player never hears it."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    from latheport import player
    p, session = open_player(app, samples("mp4"), settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING)
        before = session.muted
        user32.PostMessageW(p.video, 0x0100, player.VK_M, 1)  # WM_KEYDOWN M
        assert pump(app, lambda: session.muted != before, 3)
        user32.PostMessageW(p.video, 0x0100, player.VK_F, 1)
        assert pump(app, lambda: session.fullscreen and p.fullscreen, 3)
        user32.PostMessageW(p.video, 0x0100, player.VK_ESCAPE, 1)  # the window leaves full screen by itself
        assert pump(app, lambda: not session.fullscreen and not p.fullscreen, 3)
        assert session.is_open  # and Esc never closed it
    finally:
        close_player(app, p, session)
    # the control
    plain = rp.Player(samples("mp4"), hidden=True, muted=True)
    q = player.Player(plain, str(samples("mp4")), settings=settings)
    try:
        assert pump(app, lambda: q.state == rp.State.PLAYING)
        user32.PostMessageW(q.video, 0x0100, player.VK_M, 1)
        pump(app, lambda: False, 0.5)
        assert plain.muted  # unchanged: started muted, M never arrived
    finally:
        close_player(app, q, plain)


@needs_reelport
@needs("ffmpeg")
def test_the_bar_hides_while_a_video_plays_and_stays_when_paused(app, samples, settings, monkeypatch):
    from latheport import player
    p, session = open_player(app, samples("mp4"), settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING)
        p.seek_to(0.0)
        p.idle.setInterval(200)
        over = [True]
        monkeypatch.setattr(p.bar, "underMouse", lambda: over[0])  # offscreen, Qt puts the pointer at 0, 0: on the bar
        p.activity()
        pump(app, lambda: False, 0.5)
        assert p.bar.isVisible()  # the pointer on the bar keeps it
        over[0] = False
        p.activity()
        assert pump(app, lambda: not p.bar.isVisible(), 3)
        p.on_input(rp.Event(rp.EventKind.INPUT, rp.Input.MOUSE_MOVE, 5, 5, ""))
        assert p.bar.isVisible()
        p.toggle()
        assert pump(app, lambda: p.state == rp.State.PAUSED)
        pump(app, lambda: False, 0.6)
        assert p.bar.isVisible()  # the control: paused, it stays
    finally:
        close_player(app, p, session)
    assert player.clock(5) == "0:05" and player.clock(754) == "12:34" and player.clock(3723) == "1:02:03"


# ---------------------------------------------------------------- songs and their covers

def png_bytes(colour=(200, 120, 30)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), colour).save(buf, "PNG")
    return buf.getvalue()


def id3(frames: list[tuple[bytes, bytes]], major: int = 3) -> bytes:
    """An ID3v2 tag of these (id, body) frames."""
    def size(n: int, safe: bool) -> bytes:
        return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F]) if safe else struct.pack(">I", n)
    body = b"".join(fid + size(len(b), major == 4) + b"\x00\x00" + b for fid, b in frames) + b"\x00" * 16
    return b"ID3" + bytes([major, 0, 0]) + size(len(body), True) + body


def apic(data: bytes, ptype: int = 3, mime: bytes = b"image/png") -> bytes:
    return b"\x00" + mime + b"\x00" + bytes([ptype]) + b"cover\x00" + data


def text_frame(s: str) -> bytes:
    return b"\x03" + s.encode("utf-8")


def flac_picture(data: bytes, ptype: int = 3) -> bytes:
    return (struct.pack(">II", ptype, 9) + b"image/png" + struct.pack(">I", 0) + struct.pack(">IIII", 40, 30, 24, 0)
            + struct.pack(">I", len(data)) + data)


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def ogg_page(serial: int, seq: int, packet: bytes, kind: int = 0) -> bytes:
    lacing, rest = [], len(packet)
    while rest >= 255:
        lacing.append(255)
        rest -= 255
    lacing.append(rest)
    return (b"OggS" + bytes([0, kind]) + struct.pack("<QII", 0, serial, seq) + b"\x00" * 4 + bytes([len(lacing)])
            + bytes(lacing) + packet)


def test_cover_pictures_from_each_kind_of_tag(tmp_path):
    front, back = png_bytes((10, 200, 10)), png_bytes((200, 10, 10))
    files = {
        "v23.mp3": id3([(b"TIT2", text_frame("Song")), (b"APIC", apic(back, 4)), (b"APIC", apic(front, 3))]) + b"\xff\xfb" * 64,
        "v24.mp3": id3([(b"APIC", apic(front))], major=4) + b"\xff\xfb" * 64,
        "v22.mp3": b"ID3\x02\x00\x00" + bytes([0, 0, 0, 0]),  # set below
        "song.flac": b"fLaC" + bytes([0x00, 0, 0, 34]) + b"\x00" * 34 + bytes([0x86]) + len(flac_picture(front)).to_bytes(3, "big") + flac_picture(front),
        "song.m4a": box(b"ftyp", b"M4A \x00\x00\x00\x00") + box(b"moov", box(b"udta", box(b"meta", b"\x00\x00\x00\x00" + box(b"hdlr", b"\x00" * 25) + box(b"ilst", box(b"covr", box(b"data", b"\x00\x00\x00\x0e\x00\x00\x00\x00" + front)))))),
    }
    pic22 = b"\x00PNG\x03cover\x00" + front
    body22 = b"PIC" + len(pic22).to_bytes(3, "big") + pic22 + b"\x00" * 8
    files["v22.mp3"] = b"ID3\x02\x00\x00" + bytes([0, 0, (len(body22) >> 7) & 0x7F, len(body22) & 0x7F]) + body22
    comment = b"\x03vorbis" + struct.pack("<I", 4) + b"test" + struct.pack("<I", 2)
    for entry in (b"TITLE=Song", b"METADATA_BLOCK_PICTURE=" + base64.b64encode(flac_picture(front))):
        comment += struct.pack("<I", len(entry)) + entry
    files["song.ogg"] = ogg_page(7, 0, b"\x01vorbis" + b"\x00" * 23, 2) + ogg_page(7, 1, comment)
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
        assert cover.find(tmp_path / name) == front, name
    assert cover.id3_tags(tmp_path / "v23.mp3") == {"title": "Song"}
    # the controls: no picture, a damaged length, a picture frame that isn't a picture: None, never an error
    (tmp_path / "plain.mp3").write_bytes(id3([(b"TIT2", text_frame("Song"))]) + b"\xff\xfb" * 64)
    broken = bytearray(files["song.flac"])
    broken[-len(front) - 1] = 0xFF  # the picture's length now runs past the end
    (tmp_path / "broken.flac").write_bytes(bytes(broken))
    (tmp_path / "text.mp3").write_bytes(id3([(b"APIC", apic(b"not a picture at all"))]))
    (tmp_path / "cut.m4a").write_bytes(files["song.m4a"][:60])
    sub = tmp_path / "none"
    sub.mkdir()
    for name in ("plain.mp3", "broken.flac", "text.mp3", "cut.m4a"):
        (sub / name).write_bytes((tmp_path / name).read_bytes())
        assert cover.find(sub / name) is None, name
    # a folder picture beside the file, when the file has none
    (sub / "Cover.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    assert cover.find(sub / "plain.mp3")[:3] == b"\xff\xd8\xff"


@needs_reelport
@needs("ffmpeg")
def test_a_song_shows_its_cover_and_title_and_never_a_black_window(app, samples, settings, tmp_path):
    mp3 = samples("mp3").read_bytes()
    if mp3[:3] == b"ID3":  # FFmpeg's own tag out, ours in
        mp3 = mp3[10 + ((mp3[6] & 0x7F) << 21 | (mp3[7] & 0x7F) << 14 | (mp3[8] & 0x7F) << 7 | (mp3[9] & 0x7F)):]
    song = tmp_path / "tagged.mp3"
    song.write_bytes(id3([(b"TIT2", text_frame("Test Title")), (b"TPE1", text_frame("Pure Tech")),
                          (b"APIC", apic(png_bytes()))]) + mp3)
    plain = tmp_path / "songs" / "plain tune.mp3"
    plain.parent.mkdir()
    plain.write_bytes(mp3)
    p, session = open_player(app, song, settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING), p.state
        assert p.sound_only and p.panel.isVisible() and p.bar.isVisible()
        assert p.panel.title == "Test Title" and p.panel.subtitle == "Pure Tech"
        assert p.panel.picture is not None and p.panel.picture.width() == 40
        img = p.panel.grab().toImage()
        centre = img.pixelColor(img.width() // 2, img.height() // 2)
        assert (centre.red(), centre.green(), centre.blue()) != (0, 0, 0)
        p.idle.setInterval(100)
        p.activity()
        pump(app, lambda: False, 0.4)
        assert p.bar.isVisible()  # a song keeps its controls
        # the control: a song with no tag and no picture shows the note and the file's name
        p.open_file(str(plain))
        assert pump(app, lambda: p.panel.title == "plain tune")
        assert p.panel.picture is None and p.panel.subtitle == ""
    finally:
        close_player(app, p, session)


# ---------------------------------------------------------------- what can't be played

@needs_reelport
def test_a_file_reelport_refuses_says_why_in_the_window(app, tmp_path, settings):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"\x00\x00\x00\x18ftypisom" + bytes(range(256)) * 64)
    p, session = open_player(app, bad, settings)
    try:
        assert pump(app, lambda: bool(p.error)), p.state
        assert p.panel.isVisible() and p.panel.title == "Latheport can't play this file"
        assert "Convert" in p.error and p.bar.convert.isEnabled()
    finally:
        close_player(app, p, session)
    # a file that isn't there: the empty window says so
    p, session = open_player(app, tmp_path / "gone.mkv", settings)
    try:
        assert p.panel.isVisible() and p.panel.title == "Latheport can't find this file"
        assert not p.bar.edit.isEnabled()
    finally:
        close_player(app, p, session)


@needs_reelport
@needs("ffmpeg")
def test_drops_play_the_next_file_or_say_why(app, samples, settings, tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("x")
    p, session = open_player(app, samples("mp4"), settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING)
        p.open_dropped([str(txt)])
        assert p.panel.title == "Not something to play" and p.error
        p.on_input(rp.Event(rp.EventKind.INPUT, rp.Input.DROP, 0, 0, str(samples("mp4"))))
        assert pump(app, lambda: p.state == rp.State.PLAYING and not p.error)
        assert not p.panel.isVisible()
    finally:
        close_player(app, p, session)


@needs_reelport
@needs("ffmpeg")
def test_convert_and_edit_hand_the_file_to_the_main_window(app, samples, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(instance, "open_in_window", lambda files, mode="convert": calls.append((files, mode)) or True)
    video = samples("mp4")
    p, session = open_player(app, video, settings)
    try:
        assert pump(app, lambda: p.state == rp.State.PLAYING)
        p.bar.convert.click()
        assert calls == [([str(video)], "convert")]
        assert pump(app, lambda: p.state == rp.State.PLAYING)  # converting doesn't stop the film
        p.bar.edit.click()
        assert calls[-1] == ([str(video)], "edit")
        assert pump(app, lambda: p.state == rp.State.PAUSED)  # editing does
    finally:
        close_player(app, p, session)


def test_open_in_window_forwards_or_starts_latheport_with_the_mode(monkeypatch):
    started = []
    monkeypatch.setattr(instance, "forward", lambda files, mode="convert": False)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    assert instance.open_in_window(["C:\\v.mp4"], "edit")
    assert started[-1][-2:] == ["--edit", "C:\\v.mp4"]
    assert instance.open_in_window(["C:\\v.mp4"])
    assert started[-1][-2:] == ["--convert", "C:\\v.mp4"]
    sent = []
    monkeypatch.setattr(instance, "forward", lambda files, mode="convert": sent.append((files, mode)) or True)
    assert instance.open_in_window(["C:\\v.mp4"], "edit") and len(started) == 2  # the open window took it
    assert sent == [(["C:\\v.mp4"], "edit")]


def test_messages_carry_the_new_modes():
    a = Path("C:/x/a.mp4")
    assert instance.parse_message(f"--convert\n{a}\n") == ([a], "convert")
    assert instance.parse_message(f"--edit\n{a}\n") == ([a], "edit")
    assert instance.parse_message(f"{a}\n") == ([a], "convert")


def test_bar_and_panel_sit_on_the_video(app):
    from latheport import player
    layout = player.layout
    bar, panel = layout((100, 50, 1280, 720), 1.0)
    assert panel == (100, 50, 1280, 720)
    assert bar == (100 + (1280 - 920) // 2, 50 + 720 - 16 - 84, 920, 84)
    bar, _ = layout((0, 0, 1920, 1080), 1.5)  # 150 %: the same bar, larger
    assert bar[2:] == (1380, 126) and bar[1] + bar[3] == 1080 - 24
    bar, _ = layout((0, 0, 400, 300), 1.0)  # a small window: the bar fills its width less a margin
    assert bar[0] == 8 and bar[2] == 384


def test_the_command_line_plays_a_file_or_says_why(tmp_path, capsys):
    from latheport.cli import main
    assert main(["play", str(tmp_path / "gone.mp4")]) == 2
    assert "Not found" in capsys.readouterr().err
    txt = tmp_path / "a.txt"
    txt.write_text("x")
    assert main(["play", str(txt)]) == 2
    assert "isn't a video or music file" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["play", "--help"])
    assert "Space pauses" in capsys.readouterr().out


def test_gui_entry_plays_one_file_and_leaves_the_rest(monkeypatch):
    """packaging/gui_entry.py: one media file goes to the player before anything else; flags or several files
    go to the main window as before."""
    src = (ROOT / "packaging" / "gui_entry.py").read_text(encoding="utf-8")
    first = src.index("quickplay")
    assert first < src.index("--cli") and first < src.index("latheport.instance")
    assert "len(sys.argv) == 2" in src[:first]
    assert json.dumps(sorted(quickplay.PLAYABLE))  # the set the entry relies on is there
