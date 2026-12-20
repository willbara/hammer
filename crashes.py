"""Read Darktide's console logs and name the mod behind a crash."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

CORE = ("base", "dmf")
READ_LIMIT = 3 * 1024 * 1024
RECENT = 30

FILE = re.compile(r'mods/([^/"\]]+)/([^\s":]+):(\d+)')
CHUNK = re.compile(r'\[string "[./]*mods/([^/"]+)')
MOD_ERROR = re.compile(r"(?m)^(\d\d):(\d\d):(\d\d)\.\d+ .*?\[MOD\]\[([^\]]+)\]\[ERROR\]\s*(.*)$")
CLOCK = re.compile(r"(?m)^(\d\d):(\d\d):(\d\d)\.\d+ ")


@dataclass(frozen=True)
class Crash:
    id: str
    log: Path
    when: datetime
    kind: str  # mod, hint, loader, script or engine
    error: str = ""
    mods: tuple = ()
    where: str = ""
    stack: tuple = field(default=(), repr=False)

    @property
    def suspect(self):
        return self.mods[0] if self.mods else ""


def block(text, name):
    found = re.search(rf"<<{name}>>(.*?)<</{name}>>", text, re.DOTALL)
    return found[1].strip() if found else ""


def seconds(parts):
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def recent_errors(text):
    """Mods that reported an error just before the crash, latest first."""
    times = CLOCK.findall(text)
    if not times:
        return []
    end = seconds(times[-1])
    found = {}
    for h, m, s, name, message in MOD_ERROR.findall(text):
        if (end - seconds((h, m, s))) % 86400 <= RECENT and name.casefold() not in CORE:
            found.pop(name, None)
            found[name] = message.strip()
    return list(reversed(found.items()))


def read_crash(text, session, log, when):
    """Return the crash recorded in one console log, or None for a session that ended normally."""
    start = text.rfind("<<Crash Dump>>")
    if start < 0:
        return None
    before, after = text[:start], text[start:]
    errors = re.findall(r"<<Lua Error>>(.*?)<</Lua Error>>", before, re.DOTALL)
    error = block(after, "Script Error") or (errors[-1].strip() if errors else "")
    stack = tuple(s.strip() for s in block(after, "Lua Stack").splitlines() if s.strip())
    mods, where = [], ""
    for line in stack:
        found = FILE.search(line)
        name = found[1] if found else (chunk[1] if (chunk := CHUNK.search(line)) else "")
        if not name or name.casefold() in CORE:
            continue
        if not where and found:
            where = f"{found[2].rsplit('/', 1)[-1]}:{found[3]}"
        if name not in mods:
            mods.append(name)
    kind = "mod" if mods else ""
    if not kind and "Error executing file './mod_loader'" in before:
        kind = "loader"
    if not kind and (hints := recent_errors(before)):
        kind = "hint"
        mods = [n for n, _ in hints]
        error = error or hints[0][1]
    if not kind:
        kind = "script" if error or stack else "engine"
        error = error or " ".join(block(after, "Error Context").split())
    return Crash(session, log, when, kind, error, tuple(mods), where, stack)


@lru_cache(256)
def cached(path, modified, size):
    with path.open("rb") as f:
        f.seek(max(0, size - READ_LIMIT))
        text = f.read(READ_LIMIT).decode(errors="replace")
    return read_crash(
        text, path.stem.removeprefix("console-"), path, datetime.fromtimestamp(modified / 1e9).astimezone()
    )


def logs(folder):
    try:
        return sorted((Path(folder) / "console_logs").glob("console-*.log"), reverse=True)
    except OSError:
        return []


def inspect(path):
    try:
        stat = path.stat()
        return cached(path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def latest(folder):
    """The crash that ended the newest session, if it ended in one."""
    newest = logs(folder)[:1]
    return inspect(newest[0]) if newest else None


def history(folder, sessions=40):
    return [c for path in logs(folder)[:sessions] if (c := inspect(path))]


def resolve(name, installed):
    """Match a folder from a log, which can be shortened with dots, to an installed mod."""
    if name in installed:
        return name
    short = name.rstrip(".").casefold()
    found = [n for n in installed if n.casefold() == short]
    if not found and name.endswith("..."):
        found = [n for n in installed if n.casefold().startswith(short)]
    return found[0] if len(found) == 1 else ""
