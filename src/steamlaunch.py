# SPDX-License-Identifier: GPL-3.0-or-later
"""Darktide's launch options in Steam's own config, and the common switches people put there.

Steam keeps them in userdata/<account>/config/localconfig.vdf and writes that file again when it closes, so
they can only be changed while Steam is closed.
"""

import os
import re
import shutil
from pathlib import Path

GAME_ID = "1361210"
APPS = ("UserLocalConfigStore", "Software", "Valve", "Steam", "apps", GAME_ID)
TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|\{|\}')
HEAP = re.compile(r"(?:^|\s)--lua-heap-mb-size(?:\s+|=)(\d+)(?=\s|$)")
HEAPS = (1024, 2048, 3072, 4096)
# Programs that run the game: (switch, title, description).
WRAPPERS = (
    ("gamemoderun", "GameMode", "Asks the system for full performance while Darktide runs."),
    ("mangohud", "MangoHud", "Shows frame rate and frame times over the game."),
)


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


def parts(value):
    """The options as (programs before the game, arguments after it)."""
    before, marker, after = value.partition("%command%")
    return (before, after) if marker else ("", before)


def join(before, after):
    before, after = " ".join(before.split()), " ".join(after.split())
    if before:
        return f"{before} %command% {after}".strip()
    return after


def has(value, program):
    return program in parts(value)[0].split()


def wrap(value, program, on):
    before, after = parts(value)
    words = [w for w in before.split() if w != program]
    if on:
        # Environment settings such as PROTON_LOG=1 stay first.
        at = next((i for i, w in enumerate(words) if "=" not in w), len(words))
        words.insert(at, program)
    return join(" ".join(words), after)


def heap(value):
    m = HEAP.search(parts(value)[1])
    return int(m[1]) if m else 0


def set_heap(value, size):
    before, after = parts(value)
    after = HEAP.sub(" ", after)
    if size:
        after += f" --lua-heap-mb-size {int(size)}"
    return join(before, after)


def installed(program):
    return bool(shutil.which(program))
