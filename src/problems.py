# SPDX-License-Identifier: GPL-3.0-or-later
"""See crashes as problems: which ones belong together, what sets their sessions apart, and what came after."""

import re
from dataclasses import dataclass
from math import comb

from journal import names, span

PLAYED = 60  # Seconds a session needs before its normal ending says anything.
CHANCE = 0.02  # How likely a difference between sessions may be by accident before it counts.
CALM = (5, 1800)  # Sessions and seconds without the crash before it counts as over.

SCRIPT = re.compile(r"@?(scripts/[\w/.]+?)(?:\.lua)?[:'\"]")
MODULE = re.compile(r"module '(scripts/[\w/.]+)'")
# Scripts that only run the others are in every trail, and a mod's own scripts are not the game's.
RUNNERS = re.compile(r"^scripts/(foundation|game_states|main|boot|mods/)|/extension_system(_base|_holder)?$")
# The first match names the area, so the narrow ones come first.
AREAS = [
    (r"animation", "animation", "Character animation", "The game lost track of how a character should move."),
    (
        r"weapon|/action|recoil|reload|alternate_fire|spread|sway|ammo",
        "weapon",
        "Weapon handling",
        "The game lost track of a weapon or of what it was doing.",
    ),
    (r"/ui/|hud|view", "ui", "Menus and HUD", "The game failed while drawing a menu or the HUD."),
    (
        r"buff|talent|ability",
        "ability",
        "Abilities and buffs",
        "The game failed while running an ability or a buff.",
    ),
    (
        r"cosmetic|visual_loadout|equipment|inventory|loadout",
        "equipment",
        "Outfits and equipment",
        "The game failed while putting an item on a character.",
    ),
    (r"minion|breed|behavior|horde|spawn", "enemy", "Enemies", "The game failed while running an enemy."),
    (
        r"dialogue|sound|wwise|voice|vo_",
        "sound",
        "Voices and sound",
        "The game failed while playing a sound.",
    ),
    (r"/fx|particle|decal|effect", "effect", "Visual effects", "The game failed while showing an effect."),
    (
        r"network|multiplayer|mechanism|session|connection|matchmaking",
        "online",
        "Online session",
        "The game failed while joining, leaving or syncing a session.",
    ),
    (r"mission|objective|level", "mission", "Mission", "The game failed while running the mission itself."),
    (
        r"character_state|locomotion|player|camera",
        "player",
        "Player character",
        "The game failed while running your character.",
    ),
]
# Online, the server has the last word. When it disagrees, the game replays the last moments of your character.
REPLAY = re.compile(r"server_correction|resimulate")
SYNC = (
    "sync",
    "Server correction",
    "The server disagreed with your game, and the game failed while redoing your last moves.",
)
OTHER = {
    "loader": ("Mod loading", "The mods could not be loaded."),
    "frozen": ("No normal ending", "The game stopped without writing why."),
}


def scripts(crash):
    """The game scripts a crash went through, without those that only run others. The failing one is first."""
    found = MODULE.findall(crash.error)
    for text in (crash.error, *crash.stack):
        found += SCRIPT.findall(text)
    return [path for path in dict.fromkeys(found) if not RUNNERS.search(path)]


def area(crash):
    """The part of the game that failed as (key, name, sentence), or None when the trail does not say."""
    if any(REPLAY.search(line) for line in crash.stack):
        return SYNC
    for path in scripts(crash)[:3]:
        for pattern, *found in AREAS:
            if re.search(pattern, path):
                return tuple(found)
    return None


def key(crash):
    """The same for crashes that belong together. A mod named in the trail counts more than the place."""
    if crash.kind in ("mod", "hint"):
        return crash.kind, crash.suspect
    if crash.kind in OTHER:
        return (crash.kind,)
    if found := area(crash):
        return "area", found[0]
    if path := next(iter(scripts(crash)), ""):
        return "script", path
    system = re.match(r"\w+", crash.context)
    return "engine", system[0] if system else crash.fault[1:] or crash.error


def describe(crash):
    """A name and a sentence for what broke."""
    if crash.kind in OTHER:
        return OTHER[crash.kind]
    if found := area(crash):
        return found[1:]
    if crash.kind == "script" or crash.stack:
        return "Game script", "One of the game's own scripts failed."
    system = re.match(r"\w+", crash.context)
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", system[0]).replace("_", " ").capitalize() if system else ""
    return (
        (name, "This part of the game engine failed.")
        if name
        else ("Game engine", "The game engine stopped.")
    )


def similar(crash, sessions):
    """Sessions that broke in the same place, whether or not a mod is named in their trail."""
    mine = area(crash)
    if mine:
        return [s for s in sessions if s.crash and s.loaded and area(s.crash) == mine]
    return [s for s in sessions if s.crash and s.loaded and key(s.crash) == key(crash)]


# Comparing sessions


@dataclass(frozen=True)
class Difference:
    """Mods that were always on together, and how often that was in crashed and in normal sessions."""

    mods: tuple
    crashed: int
    crashes: int
    normal: int
    normals: int
    mission: bool = False  # Only sessions that reached a mission were compared.

    @property
    def share(self):
        return f"all {self.crashes}" if self.crashed == self.crashes else f"{self.crashed} of {self.crashes}"

    @property
    def short(self):
        return f"in {self.share} similar crashes"

    @property
    def usual(self):
        return f"{self.normal} of {self.normals} normal sessions" + (
            " with a mission" if self.mission else ""
        )

    @property
    def text(self):
        return f"But only in {self.usual}, all on the same game version."

    @property
    def sentence(self):
        return f"on {self.short}, but in only {self.usual}"


def chance(a, m, b, n):
    """How likely it is that at least a of m crashes and at most b of n normal sessions have a mod that has
    nothing to do with it (Fisher's exact test, one-sided)."""
    k, total = a + b, m + n
    return sum(comb(m, i) * comb(n, k - i) for i in range(a, min(k, m) + 1) if k - i <= n) / comb(total, k)


def missions(session):
    """The real missions of a session, without the Mourningstar, the Psykhanium and the prologue."""
    return [m for m in session.visited if m != "hub_ship" and not m.startswith(("tg_", "om_", "prologue"))]


def in_mission(session):
    """Whether it reached a real mission. Most of the game's code only runs there."""
    return bool(missions(session))


def comparable(crash, session, sessions):
    """Similar crashes, normal sessions to hold against them, and whether both are about missions.

    Only sessions with the same game version count, and only those that reached a mission when the crashes happen
    in missions. Otherwise a mod would look guilty for being newer than the last update, or for being used more."""
    alike = [s for s in similar(crash, sessions) if s.version == session.version]
    normal = [
        s for s in sessions if s.closed and s.loaded and s.played >= PLAYED and s.version == session.version
    ]
    mission = sum(map(in_mission, alike)) > len(alike) / 2
    return alike, [s for s in normal if in_mission(s)] if mission else normal, mission


def compare(crash, session, sessions, known=lambda n: n):
    """What sets the crashed sessions apart from the ones that ended normally, as (mods that were on, mods that
    were off). Each is a Difference or None."""
    alike, normal, mission = comparable(crash, session, sessions)
    if len(alike) < 3 or len(normal) < 3:
        return None, None
    crashed, fine = ([set(map(known, s.loaded)) for s in group] for group in (alike, normal))
    on, off = {}, {}
    for n in set().union(*crashed, *fine):
        a, b = sum(n in mods for mods in crashed), sum(n in mods for mods in fine)
        x, y = len(crashed) - a, len(fine) - b
        for best, i, j in ((on, a, b), (off, x, y)):
            # A mod that was off in a good part of the crashes cannot explain them.
            if i < 0.8 * len(crashed) or i / len(crashed) - j / len(fine) < 0.25:
                continue
            if (p := chance(i, len(crashed), j, len(fine))) <= CHANCE:
                best.setdefault((p, i, j), []).append(n)

    def result(best):
        if not best:
            return None
        (_, i, j), mods = min(best.items())
        return Difference(tuple(sorted(mods)), i, len(crashed), j, len(fine), mission)

    return result(on), result(off)


def named(crash, sessions):
    """Mods that the trail of a similar crash names outright, as {mod: when}."""
    found = {}
    for s in similar(crash, sessions):
        if s.crash.kind == "mod" and s.crash.id != crash.id:
            found.setdefault(s.crash.suspect, s.when)
    return found


# What came after


@dataclass(frozen=True)
class Outcome:
    state: str  # back, waiting, quiet or over
    text: str
    short: str = ""  # What the list says. Its badge covers the rest.


def outcome(group, sessions, mod="", title=str, known=lambda n: n):
    """What happened since the newest of these crashes. The group and the sessions start with the newest."""
    last = group[0]
    by_id = {s.id: s for s in sessions}
    later = [s for s in sessions if s.when > last.when and s.closed and s.played >= PLAYED]
    # Time on the Mourningstar says nothing about a crash that happens in missions.
    mission = last.id in by_id and in_mission(by_id[last.id])
    if mission:
        later = [s for s in later if in_mission(s)]
    if later:
        count = f"{len(later)} session{'s' * (len(later) != 1)}"
        time = sum(s.played for s in later)
        absent = mod and not any(mod in map(known, s.loaded) for s in later)
        count += " with a mission" * mission
        text = f"No crash like this in {count} since, {span(time)} in total"
        text += f", all without {title(mod)}." if absent else "."
        over = len(later) >= CALM[0] and time >= CALM[1]
        return Outcome("over" if over else "quiet", text, f"None in {count} since.")
    if len(group) < 2:
        return Outcome("waiting", "")
    now, before = by_id.get(last.id), by_id.get(group[1].id)
    gone = set(map(known, before.loaded)) - set(map(known, now.loaded)) if now and before else ()
    if gone and now.loaded:
        text = f"It happened again without {names(sorted(map(title, gone)), 3)}."
        return Outcome("back", text, text)
    return Outcome("back", "It is still happening.")
