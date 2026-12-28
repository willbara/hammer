# SPDX-License-Identifier: GPL-3.0-or-later
"""Darktide's launch options in Steam's own config.

Steam keeps them in userdata/<account>/config/localconfig.vdf and writes that file again when it closes, so
they can only be changed while Steam is closed.
"""

import os
import re
from pathlib import Path

GAME_ID = "1361210"
APPS = ("UserLocalConfigStore", "Software", "Valve", "Steam", "apps", GAME_ID)
TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|\{|\}')


def roots():
    home = Path.home()
    seen, found = set(), []
    for path in (
        home / ".local/share/Steam",
        home / ".steam/steam",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ):
        try:
            real = path.resolve()
        except OSError:
            continue
        if real not in seen and (real / "userdata").is_dir():
            seen.add(real)
            found.append(real)
    return found


def config_file():
    """The most recently written localconfig.vdf, which belongs to the account that last used Steam."""
    files = [p for root in roots() for p in root.glob("userdata/*/config/localconfig.vdf") if p.is_file()]
    return max(files, key=lambda p: p.stat().st_mtime, default=None)


def unescape(text):
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)


def escape(text):
    return text.replace("\\", "\\\\").replace('"', '\\"')


def locate(text):
    """Where Darktide's settings block is, and the span of its LaunchOptions value if there is one."""
    path, pending, block = [], None, None
    for m in TOKEN.finditer(text):
        token = m.group(0)
        if token == "{":
            path.append(pending[1] if pending else "")
            pending = None
            if tuple(x.casefold() for x in path) == tuple(x.casefold() for x in APPS):
                block = m.end()
        elif token == "}":
            if block is not None and len(path) == len(APPS):
                return block, m.start(), None
            if path:
                path.pop()
            pending = None
        elif pending is None:
            pending = m
        else:
            if block is not None and len(path) == len(APPS) and pending[1].casefold() == "launchoptions":
                return block, None, (m.start(1), m.end(1))
            pending = None
    return block, None, None


def read(path):
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    _, _, span = locate(text)
    return unescape(text[span[0] : span[1]]) if span else ""


def write(path, value, backup_dir):
    """Change only the launch options. Everything else in the file stays byte for byte."""
    if "\n" in value or "\r" in value:
        raise ValueError("Launch options fit on one line.")
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="surrogateescape")
    block, end, span = locate(text)
    if block is None:
        raise ValueError("Steam has no entry for Darktide yet. Start it once from Steam first.")
    if span:
        new = text[: span[0]] + escape(value) + text[span[1] :]
    else:
        # The block's own indent is one tab deeper than its closing brace.
        start = text.rfind("\n", 0, end) + 1
        indent = text[start:end]
        new = text[:start] + f'{indent}\t"LaunchOptions"\t\t"{escape(value)}"\n' + text[start:]
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / "localconfig.vdf").write_bytes(raw)
    temp = path.with_name(path.name + ".hammer")
    temp.write_bytes(new.encode("utf-8", errors="surrogateescape"))
    os.replace(temp, path)


def steam_running():
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if Path(f"/proc/{pid}/comm").read_text().strip() == "steam":
                    return True
            except OSError:
                continue
    return False
