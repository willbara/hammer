# SPDX-License-Identifier: GPL-3.0-or-later
"""Which mods each game session ran with, and how to get back to one of those setups.

The game's logs name the mods that were on. Their order and versions are only known for sessions that started
while Hammer was open, which it writes down itself.
"""

import json
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from journal import names
from library import displaced, dump, load

KEEP = 200  # Different setups to remember.
FILE = "setups.json"
STAMP = "%Y-%m-%d %H.%M.%S"  # How the name of a backup starts.


@dataclass(frozen=True)
class Setup:
    mods: frozenset
    order: tuple = ()  # Every installed mod, or nothing when only the log knows this setup.
    versions: dict = field(default_factory=dict)

    @property
    def complete(self):
        return bool(self.order)


def current(lib):
    """The setup on disk, which is what the game loads."""
    order, enabled = lib.initial
    versions = {n: v for n in lib.folders if (v := lib.version(n))}
    return Setup(frozenset(enabled), tuple(order), versions)


def recorded(root):
    """Saved setups, oldest first."""
    found = load(root / FILE).get("setups")
    return [
        s
        for s in (found if isinstance(found, list) else [])
        if isinstance(s, dict)
        and all(isinstance(s.get(k), list) for k in ("starts", "order", "enabled"))
        and isinstance(s.get("versions"), dict)
        and all(isinstance(t, (int, float)) for t in s["starts"])
    ]


def record(lib, started):
    """Remember what the game was started with."""
    now = current(lib)
    entry = {"order": list(now.order), "enabled": sorted(now.mods), "versions": now.versions}
    saved = recorded(lib.root)
    if saved and all(saved[-1][k] == v for k, v in entry.items()):
        saved[-1]["starts"] = [*saved[-1]["starts"], started][-KEEP:]
    else:
        saved.append({"starts": [started], **entry})
    dump(lib.root / FILE, {"setups": saved[-KEEP:]})


def setups(sessions, saved, known):
    """The setup of each session by its id. sessions come newest first."""
    starts = sorted(((t, s) for s in saved for t in s["starts"]), key=lambda pair: pair[0])
    result = {}
    for i, session in enumerate(sessions):
        mods = frozenset(map(known, session.loaded))
        ended = session.when.timestamp()
        # The game starts a little before its log does, and never before the previous session ended.
        since = ended - session.played - 300
        if i + 1 < len(sessions):
            since = max(since, sessions[i + 1].when.timestamp())
        entry = next((s for t, s in reversed(starts) if since <= t <= ended), None)
        # Someone can edit the files between starting the launcher and the game. The log is right then.
        if entry and frozenset(entry["enabled"]) == mods:
            result[session.id] = Setup(mods, tuple(entry["order"]), entry["versions"])
        else:
            result[session.id] = Setup(mods)
    return result


def version_changes(old, new):
    """Mods in both setups with another version, as {mod: (old, new)}."""
    return {n: (v, new.versions[n]) for n, v in old.versions.items() if new.versions.get(n, v) != v}


def moved(old, new):
    """Enabled mods that load at another point."""
    if not (old.complete and new.complete):
        return []
    both = old.mods & new.mods
    return displaced([n for n in old.order if n in both], [n for n in new.order if n in both])


def differences(old, new, title):
    """What changed from one setup to the next, as short sentences."""
    lines = []
    if on := sorted(map(title, new.mods - old.mods), key=str.casefold):
        lines.append("Turned on " + names(on, 6))
    if off := sorted(map(title, old.mods - new.mods), key=str.casefold):
        lines.append("Turned off " + names(off, 6))
    if versions := version_changes(old, new):
        lines.append("Changed " + names((f"{title(n)} from {a} to {b}" for n, (a, b) in versions.items()), 4))
    if places := moved(old, new):
        lines.append("Moved " + names(map(title, places), 4))
    return lines


# The way back


@dataclass
class Way:
    """What it takes to get back to a setup."""

    order: list
    enabled: set
    on: list
    off: list
    moved: list
    restore: dict  # {mod: (snapshot, version)}
    older: set  # The mods in restore that are installed now, with another version.
    lost: list  # Mods that are neither installed nor in a snapshot.
    kept: dict  # {mod: (version now, version then)} where no snapshot has the version from then.

    @property
    def needed(self):
        return bool(self.on or self.off or self.moved or self.restore)


def snapshots(root, since=None, until=None):
    """Backups with the mod versions inside, newest first. Only those between two moments when given."""
    found = []
    for path in sorted((root / "backups").glob("*.zip"), reverse=True):
        try:
            if since and not since <= datetime.strptime(path.stem[:19], STAMP).astimezone() <= until:
                continue
            with zipfile.ZipFile(path) as z:
                versions = json.loads(z.read("hammer-versions.json"))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            continue
        if isinstance(versions, dict):
            found.append((path, versions))
    return found


def way_back(lib, setup, saved):
    order, enabled = lib.initial
    restore, older, lost, kept = {}, set(), [], {}
    for n in sorted(setup.mods, key=str.casefold):
        then = setup.versions.get(n, "")
        now = lib.version(n) if n in lib.folders else None
        if now is not None and (not then or now == then):
            continue
        exact = next((p for p, versions in saved if then and versions.get(n) == then), None)
        if now is not None:
            if exact:
                restore[n] = exact, then
                older.add(n)
            else:
                kept[n] = now, then
            continue
        found = (exact, then) if exact else next(((p, v[n]) for p, v in saved if n in v), None)
        if found:
            restore[n] = found
        else:
            lost.append(n)
    there = set(order) | set(restore)
    target = [n for n in setup.order if n in there]
    # What came later stays installed, turned off, behind the mods of that time.
    target = [*target, *(n for n in order if n not in target)]
    target += [n for n in restore if n not in target]
    on = {n for n in setup.mods if n in there}
    now = Setup(frozenset(enabled & on), tuple(order))
    places = moved(now, Setup(frozenset(on), tuple(target))) if setup.complete else []
    if setup.complete and not places:
        # Only the mods that are on matter. Moving the others would be a change without an effect.
        rank = {n: i for i, n in enumerate(target)}
        same = [n for n in order if n in on]
        if same == sorted(same, key=rank.get) and set(same) == on:
            target = list(order)
    return Way(
        target,
        on,
        sorted(on - enabled, key=str.casefold),
        sorted(enabled - on, key=str.casefold),
        places,
        restore,
        older,
        lost,
        kept,
    )
