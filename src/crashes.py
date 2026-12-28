# SPDX-License-Identifier: GPL-3.0-or-later
"""Read Darktide's console logs: how each session ended, and everything the log says about a crash."""

import json
import re
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from library import VERSION

CORE = ("base", "dmf")
START_LIMIT = 256 * 1024
READ_LIMIT = 3 * 1024 * 1024
RECENT = 30  # Seconds before a crash in which a reported mod error counts.
NEARBY = 15  # Seconds before a crash in which other mod messages count.
KEEP = 150  # Sessions remembered between starts.

FILE = re.compile(r'mods/([^/"\]]+)/([^\s":]+):(\d+)')
CHUNK = re.compile(r'\[string "[./]*mods/([^/"]+)')
MOD_LINE = re.compile(r"(?m)^(\d\d):(\d\d):(\d\d)\.\d+ [^\n]*?\[MOD\]\[([^\]\n]+)\]\[([A-Z]+)\]\s*(.*)$")
CLOCK = re.compile(r"(?m)^(\d\d):(\d\d):(\d\d)\.\d+ ")
PROPERTY = re.compile(r"<<crashify-property>>([^=<\n]+?) = ([^<\n]*)<</crashify-property>>")
STATE = re.compile(r"Entering Game State (\w+)")
MODULE = re.compile(r"(?m)^\{([0-9a-fA-F]{16}), ([0-9a-fA-F]{8}),")
FRAME = re.compile(r"(?m)^0x([0-9a-fA-F]+):0x([0-9a-fA-F]+)")
FAULT = re.compile(r"accessing address ([0-9a-fA-F]+) from ([0-9a-fA-F]+)")
# The framework's own bookkeeping. Neither can stop the game.
ROUTINE = ("(hook", "(localize)")
# The wording comes from the game's own executable.
GRAPHICS = re.compile(r"DXGI_ERROR_DEVICE_\w+(?:: GetDeviceRemovedReason\(\) = [\w ]+)?")
NO_MEMORY = re.compile(r"(?i)\bout of memory\b|\bnot enough memory\b|\bE_OUTOFMEMORY\b")


@dataclass(frozen=True)
class Crash:
    id: str
    log: Path
    when: datetime
    kind: str  # mod, hint, loader, script, engine or frozen
    error: str = ""
    mods: tuple = ()
    where: str = ""
    stack: tuple = field(default=(), repr=False)
    cause: str = ""  # What the engine called it, such as "Access violation (0xc0000005)".
    context: str = ""  # The engine system that was working, such as "ParticleSystem #ID[...]".
    fault: tuple = ()  # The address that was used and the one of the code that used it.
    modules: tuple = field(default=(), repr=False)  # (base, size) of each library in the native trail.
    native: tuple = field(default=(), repr=False)  # (base, offset) of each step in it.
    values: tuple = field(default=(), repr=False)  # (step, variables) from the script trail.
    memory: tuple = ()  # Megabytes as (total, available, used).
    video: tuple = ()  # Megabytes as (available, used).
    graphics: str = ""
    starved: str = ""  # The line that mentions running out of memory.
    errors: tuple = ()  # (mod, seconds before, message) for recent errors, latest first.
    nearby: tuple = ()  # The same for other messages that the mod does not repeat all the time.
    dump: str = ""

    @property
    def suspect(self):
        return self.mods[0] if self.mods else ""


@dataclass(frozen=True)
class Session:
    id: str
    log: Path
    when: datetime
    played: int = 0
    closed: bool = False  # It reached the normal shutdown.
    version: str = ""
    mission: str = ""
    state: str = ""
    card: str = ""
    driver: str = ""
    loaded: frozenset = frozenset()
    errors: tuple = field(default=(), repr=False)  # (mod, times, last message), most frequent first.
    crash: Crash | None = None
    visited: tuple = ()  # Every mission of the session in order, the Mourningstar and Psykhanium included.


def block(text, name):
    found = re.search(rf"<<{name}>>(.*?)<</{name}>>", text, re.DOTALL)
    return found[1].strip() if found else ""


def seconds(parts):
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def mod_lines(text, mark="[MOD]["):
    """The lines mods wrote that contain a mark. Finding the mark first is many times faster than trying the
    pattern on every line of the log."""
    at = text.find(mark)
    while at >= 0:
        if found := MOD_LINE.match(text, text.rfind("\n", 0, at) + 1):
            yield found
        end = found.end() if found else text.find("\n", at)
        at = text.find(mark, end) if end >= 0 else -1


def template(message):
    """A message without its numbers, so a status line that repeats is recognised."""
    return re.sub(r"-?[\d.]+", "#", message)


def recent_messages(text):
    """What mods reported just before the end as (errors, other messages), each latest first."""
    times = CLOCK.findall(text[-20000:]) or CLOCK.findall(text)
    if not times:
        return (), ()
    end = seconds(times[-1])
    lines = [m.groups() for m in mod_lines(text)]
    recent = [(x, ago) for x in lines if (ago := (end - seconds(x[:3])) % 86400) <= RECENT]
    # Only messages near the end are compared, so the rest of a long log needs no templates.
    near = {x[3] for x, ago in recent if ago <= NEARBY and x[4] != "ERROR"}
    repeats = Counter((x[3], template(x[5])) for x in lines if x[3] in near)
    errors, nearby = {}, {}
    for (_, _, _, name, level, message), ago in recent:
        if name.casefold() in CORE or message.startswith(ROUTINE):
            continue
        if level == "ERROR":
            errors.pop(name, None)
            errors[name] = (name, ago, message.strip())
        elif ago <= NEARBY and repeats[name, template(message)] <= 3:
            nearby.pop(name, None)
            nearby[name] = (name, ago, message.strip())
    # While the game starts, every mod reports something and none of it stands out.
    others = tuple(reversed(nearby.values())) if len(nearby) <= 3 else ()
    return tuple(reversed(errors.values())), others


def megabytes(text, *names):
    """Values from the first table in a memory block."""
    found = [re.search(rf"(?m)^\s*{n}:\s*(\d+) MB", text) for n in names]
    return tuple(int(x[1]) for x in found) if all(found) else ()


def read_crash(text, session, log, when):
    """Return the crash recorded in one console log, or None for a session without one."""
    dump = text.rfind("<<Crash Dump>>")
    if dump < 0:
        return None
    # The report opens with the engine's or the script's own error, above the dump's name.
    start = max(text.rfind("<<Crash>>", 0, dump), text.rfind("<<Lua Error>>", 0, dump))
    if start < 0 or start < dump - 60000:  # Missing, or from an earlier error.
        start = dump
    before, after = text[:start], text[start:]
    error = (
        block(after, "Script Error")
        or block(after, "Lua Error")
        or block(before[max(0, before.rfind("<<Lua Error>>")) :], "Lua Error")
    )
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
    errors, nearby = recent_messages(before)
    context = " ".join(block(after, "Error Context").split())
    kind = "mod" if mods else ""
    if not kind and "Error executing file './mod_loader'" in before:
        kind = "loader"
        # The line after it names the reason. The final error only says that nothing was loaded.
        reason = re.search(r"Error executing file './mod_loader'\.\s*\n[^\n]*?\]: ?\d*:? ?([^\n]+)", before)
        error = (reason[1].rstrip(": ") if reason else "") or error
    if not kind and errors:
        kind = "hint"
        mods = [e[0] for e in errors]
        error = error or errors[0][2]
    if not kind:
        kind = "script" if error or stack else "engine"
        error = error or context
    cause = block(after, "Crash")
    fault = FAULT.search(cause)
    trail = block(after, "Callstack")
    closing = before[-40000:] + after
    starved = NO_MEMORY.search(closing)
    if starved:
        left = closing.rfind("\n", 0, starved.start()) + 1
        starved = closing[left:].split("\n", 1)[0].strip()[:200]
    graphics = GRAPHICS.findall(closing)
    values = re.findall(r"(?m)^\s*\[(\d+)\] (.+)$", block(after, "Lua Locals"))
    return Crash(
        session,
        log,
        when,
        kind,
        error,
        tuple(mods),
        where,
        stack,
        cause=cause.splitlines()[0].partition(" in build ")[0].strip() if cause else "",
        context=context,
        fault=tuple(int(x, 16) for x in fault.groups()) if fault else (),
        modules=tuple((int(b, 16), int(n, 16)) for b, n in MODULE.findall(trail)),
        native=tuple((int(b, 16), int(o, 16)) for b, o in FRAME.findall(trail)),
        values=tuple((int(n), v.strip()) for n, v in values),
        memory=megabytes(block(after, "Memory Status"), "Total", "Available", "Used"),
        video=megabytes(block(after, "Video Memory Status"), "Available", "Used"),
        graphics=graphics[-1] if graphics else "",
        starved=starved or "",
        errors=errors,
        nearby=nearby,
        dump=re.split(r"[\\/]", block(after, "Crash Dump"))[-1],
    )


def read_session(text, name, log, when):
    properties = PROPERTY.findall(text)
    values = dict(properties)
    times = CLOCK.findall(text[:20000])[:1] + CLOCK.findall(text[-60000:])[-1:]
    state = STATE.match(text, max(0, text.rfind("Entering Game State ")))
    crash = read_crash(text, name, log, when)
    closed = values.get("shutdown") == "true" or "[Log end]" in text[-400:]
    if not crash and not closed and times:
        errors, nearby = recent_messages(text)
        crash = Crash(name, log, when, "frozen", errors=errors, nearby=nearby)
    found, last = Counter(), {}
    for m in mod_lines(text, "][ERROR]"):
        if m[5] == "ERROR" and m[6].strip() not in ("", "nil") and m[4].casefold() not in CORE:
            found[m[4]] += 1
            last[m[4]] = m[6].strip()
    return Session(
        name,
        log,
        when,
        played=(seconds(times[-1]) - seconds(times[0])) % 86400 if times else 0,
        closed=closed and not crash,
        version=values.get("game_version", ""),
        mission=values.get("mission", ""),
        state=state[1] if state else "",
        card=values.get("GPU", ""),
        driver=values.get("GPU Driver", ""),
        loaded=frozenset(k[4:] for k, v in values.items() if k.startswith("Mod:") and v == "true")
        - set(CORE),
        errors=tuple((n, count, last[n]) for n, count in found.most_common()),
        crash=crash,
        visited=tuple(dict.fromkeys(v for k, v in properties if k == "mission" and v)),
    )


# Sessions as plain values, by log file, time and size. A finished log never changes, so it is read only once.
stored = {}
on_disk = []


def pack(item):
    values = {**vars(item), "log": str(item.log), "when": item.when.isoformat()}
    if isinstance(item, Session):
        values.update(loaded=sorted(item.loaded), crash=item.crash and pack(item.crash))
    return values


def unpack(kind, values):
    def tuples(value):
        return tuple(map(tuples, value)) if isinstance(value, list) else value

    values = {name: tuples(value) for name, value in values.items()}
    values.update(log=Path(values["log"]), when=datetime.fromisoformat(values["when"]))
    if kind is Session:
        values.update(
            loaded=frozenset(values["loaded"]), crash=values["crash"] and unpack(Crash, values["crash"])
        )
    return kind(**values)


def recall(file):
    """Load the sessions an earlier start read. Another version may read logs differently, so it starts over."""
    with suppress(OSError, ValueError, TypeError, KeyError):
        saved = json.loads(file.read_text("utf-8"))
        if saved["version"] == VERSION:
            stored.update(saved["sessions"])
            on_disk[:] = sorted(saved["sessions"], reverse=True)


def remember(file):
    """Save newly read sessions, newest first. Losing this file only costs the time to read the logs again."""
    keys = sorted(stored, reverse=True)[:KEEP]
    if keys != on_disk:
        on_disk[:] = keys
        with suppress(OSError):
            file.write_text(
                json.dumps({"version": VERSION, "sessions": {k: stored[k] for k in keys}}), "utf-8"
            )


@lru_cache(256)
def cached(path, modified, size):
    key = f"{path} {modified} {size}"
    with suppress(TypeError, ValueError, KeyError, AttributeError):
        if key in stored:
            return unpack(Session, stored[key])
    found = read_log(path, modified, size)
    stored[key] = pack(found)
    return found


def log_text(path, size):
    """The start and the end of a log, which is all of it unless it is very long."""
    with path.open("rb") as f:
        text = f.read(START_LIMIT) if size > READ_LIMIT + START_LIMIT else b""
        if text:
            text = text[: text.rfind(b"\n") + 1]
            f.seek(size - READ_LIMIT)
        return (text + f.read(READ_LIMIT + START_LIMIT)).decode(errors="replace").replace("\r\n", "\n")


def read_log(path, modified, size):
    text = log_text(path, size)
    return read_session(
        text, path.stem.removeprefix("console-"), path, datetime.fromtimestamp(modified / 1e9).astimezone()
    )


def logs(folder):
    try:
        return sorted((Path(folder) / "console_logs").glob("console-*.log"), reverse=True)
    except OSError:
        return []


def session(path):
    try:
        stat = path.stat()
        return cached(path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def inspect(path):
    found = session(path)
    return found and found.crash


def sessions(folder, limit=40, live=False):
    """The newest sessions first. The log of a game that is still running has no ending yet."""
    return [s for path in logs(folder)[live : limit + live] if (s := session(path))]


def latest(folder):
    """The crash that ended the newest session, if it ended in one."""
    newest = logs(folder)[:1]
    return inspect(newest[0]) if newest else None


def resolve(name, installed):
    """Match a folder from a log, which can be shortened with dots, to an installed mod."""
    if name in installed:
        return name
    short = name.rstrip(".").casefold()
    found = [n for n in installed if n.casefold() == short]
    if not found and name.endswith("..."):
        found = [n for n in installed if n.casefold().startswith(short)]
    return found[0] if len(found) == 1 else ""
