"""Recently opened files, newest first, for the notification area's Recent menu: what was played in the player and
what was opened in the main window. Kept in the settings as "recent/files" (a JSON list of paths, at most KEEP);
files that are gone are left out when the list is read, never deleted from disk or looked for elsewhere."""

from __future__ import annotations

import json
from pathlib import Path

KEY = "recent/files"
KEEP = 10


def _read(settings) -> list[str]:
    try:
        got = json.loads(settings.value(KEY, "[]") or "[]")
    except (TypeError, ValueError):
        return []
    return [p for p in got if isinstance(p, str) and p] if isinstance(got, list) else []


def add(settings, *paths) -> None:
    """Put these paths first (the first given ends up on top), without repeats, keeping KEEP."""
    have = _read(settings)
    new = [str(Path(p)) for p in paths if p]
    keys = {p.lower() for p in new}
    kept = new[:KEEP] + [p for p in have if p.lower() not in keys]
    settings.setValue(KEY, json.dumps(kept[:KEEP]))


def items(settings) -> list[Path]:
    """The recent files that are still there, newest first."""
    out = []
    for p in _read(settings):
        try:
            if Path(p).is_file():
                out.append(Path(p))
        except OSError:
            continue
    return out


def clear(settings) -> None:
    settings.remove(KEY)
