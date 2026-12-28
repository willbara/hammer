# SPDX-License-Identifier: GPL-3.0-or-later
"""Work out why Darktide crashed, from its log, its dump file, the system log and the mods' own code."""

import re
import struct
import subprocess
from dataclasses import dataclass, field

import desktop
import problems
from crashes import CORE, FILE, PROPERTY, log_text, resolve
from journal import names, span

# Libraries that only pass an error on, then the ones that say what was working.
PASSING = re.compile(r"(?i)^(ntdll|kernel32|kernelbase|ucrtbase|msvcrt|vcruntime\w*|msvcp\w*|dbghelp)\.dll$")
PARTS = [
    (r"darktide\.exe", "the game engine", ""),
    (
        r"nvngx|_nvngx|sl\.",
        "NVIDIA DLSS or Reflex",
        "Turn off DLSS and Frame Generation in the game's video settings.",
    ),
    (r"amd_fidelityfx", "AMD FSR", "Turn off FSR and frame generation in the game's video settings."),
    (r"libxess", "Intel XeSS", "Turn off XeSS in the game's video settings."),
    (
        r"d3d1\d|dxgi|winevulkan|vulkan|nvwgf|nvoglv|amdxc|nvapi",
        "the graphics layer",
        "Update the graphics driver, or try another Proton version in Steam.",
    ),
    (r"wwise", "the audio engine", "Check the sound device, and test without mods that add sounds."),
    (r"vivox", "voice chat", "Turn off voice chat in the game's settings."),
    (r"gameoverlayrenderer|steamclient|lsteamclient", "Steam", "Turn off the Steam overlay for Darktide."),
    (r"dstorage", "file streaming", "Verify the game files in Steam."),
    (r"gwnav", "enemy navigation", ""),
    (r"nrd\.dll", "ray tracing", "Turn off ray tracing in the game's video settings."),
]
# NVIDIA's published meaning of the codes that take a game down.
XID = {
    "8": "The graphics card stopped responding",
    "13": "The graphics card hit an invalid instruction",
    "31": "The graphics card read memory it should not",
    "32": "The graphics card received damaged commands",
    "43": "The graphics card stopped a program after an error",
    "62": "The graphics card's own controller stopped",
    "69": "The graphics card hit an invalid instruction",
    "79": "The graphics card dropped off the system, often from power or heat",
    "109": "The graphics card took too long to switch tasks",
    "119": "The graphics card's own controller stopped responding",
}

LAST_MESSAGES = "Last messages from mods"
CHANGED = "Changed since the last good session"

# Missions by the id in the log, with the names the game shows in English.
MISSIONS = {
    "cm_archives": "Archivum Sycorax",
    "cm_habs": "Hab Dreyko",
    "cm_raid": "Warren 6-19",
    "core_research": "Clandestium Gloriana",
    "dm_forge": "Smelter Complex HL-17-36",
    "dm_propaganda": "Relay Station TRS-150",
    "dm_rise": "Ascension Riser 31",
    "dm_stockpile": "Silo Cluster 18-66/a",
    "fm_armoury": "Mercantile HL-70-04",
    "fm_cargo": "Consignment Yard HL-17-36",
    "fm_resurgence": "Enclavum Baross",
    "hm_cartel": "Vigil Station Oblivium",
    "hm_complex": "Comms-Plex 154/2f",
    "hm_strain": "Refinery Delta-17",
    "km_enforcer": "Magistrati Oubliette TM8-707",
    "km_enforcer_twins": "The Orthus Offensive",
    "km_heresy": "Dark Communion",
    "km_station": "Chasm Station HL-16-11",
    "lm_cooling": "Power Matrix HL-17-36",
    "lm_rails": "Chasm Logistratum",
    "lm_scavenge": "Excise Vault Spireside-13",
    "op_no_mans_land": "No Man's Land",
    "op_train": "Rolling Steel",
    "psykhanium": "Mortis Trials",
    "spillway": "Spillway",
}


@dataclass
class Clue:
    icon: str
    title: str
    text: str
    mod: str = ""
    back: tuple = ()  # The mod, the backup and the version to go back to, when an update may be the cause.


@dataclass
class Verdict:
    level: str  # Likely cause, Possible cause or No clear cause
    title: str
    text: str
    mod: str = ""
    clues: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    suspects: list = field(default_factory=list)  # Mods with something against them, the likeliest first.


# Plain words


def explain(error):
    """Say what a script error means. Empty when it is not one of the usual ones."""
    if found := re.search(r"attempt to call (?:\w+ )?'([^']+)' \(a nil value\)", error):
        return f"It used a function called {found[1]} that does not exist. Game updates often rename or remove them."
    if "attempt to call a nil value" in error:
        return "It used a function that does not exist. Game updates often rename or remove them."
    if found := re.search(r"attempt to index (?:\w+ )?'([^']+)' \(a nil value\)", error):
        return f"It expected {found[1]} to hold something, but it was empty."
    if "attempt to index" in error and "nil value" in error:
        return "It expected a value that was empty."
    if found := re.search(r"module '([^']+)' not found", error):
        return f"It needs the file {found[1]}, which this version of the game does not have."
    if found := re.search(r"loop or previous error loading module '([^']+)'", error):
        return f"It could not load the game script {found[1]}. A mod that changes that script can cause this."
    if found := re.search(r"attempt to (?:perform arithmetic on|compare|concatenate)", error):
        return "It calculated with a value that was missing or of the wrong kind."
    if found := re.search(r"bad argument #(\d+) to '([^']+)'", error):
        return f"It gave the function {found[2]} something it cannot use."
    if "stack overflow" in error:
        return "Something called itself without end."
    if "not enough memory" in error:
        return "The game's scripts ran out of memory."
    if error.startswith("(localize)"):
        return "A text label is written incorrectly. The label can look odd, but nothing stops working."
    return ""


def explain_cause(crash):
    """What the engine's own error code means."""
    cause = crash.cause.casefold()
    if "c0000005" in cause:
        if crash.fault and crash.fault[0] < 0x10000:
            return "It used something that was not there, such as an object that was already gone."
        return "It reached for memory that does not belong to it."
    if "c00000fd" in cause:
        return "Something called itself without end."
    if "80000003" in cause or "c0000409" in cause:
        return "The game stopped itself after one of its own checks failed."
    if "c000001d" in cause:
        return "The processor was given an invalid instruction. Damaged files or an unstable overclock cause this."
    return ""


def place(session):
    """Where in the game a session ended."""
    if session.state == "StateGameplay":
        if session.mission == "hub_ship":
            return "On the Mourningstar"
        if session.mission.startswith("tg_"):
            return "In the Psykhanium"
        if name := MISSIONS.get(session.mission):
            return "In " + name
        # A mission that is newer than the list above.
        return f"In a mission ({session.mission.replace('_', ' ')})" if session.mission else "In the game"
    return {
        "StateLoading": "On a loading screen",
        "StateMainMenu": "At the character selection",
        "StateTitle": "At the title screen",
        "StateError": "At an error message",
    }.get(session.state, "While starting")


# The dump file


def read_dump(path):
    """Libraries as (base, size, name) from a Windows minidump."""
    try:
        if path.stat().st_size > 64 * 1024 * 1024:
            return []
        data = path.read_bytes()
        signature, _, count, at = struct.unpack_from("<4sIII", data)
        if signature != b"MDMP":
            return []
        for i in range(min(count, 64)):
            kind, _, start = struct.unpack_from("<III", data, at + 12 * i)
            if kind != 4:  # The list of libraries
                continue
            total = min(struct.unpack_from("<I", data, start)[0], 2000)
            found = []
            for j in range(total):
                base, size, _, _, name = struct.unpack_from("<QIIII", data, start + 4 + 108 * j)
                length = min(struct.unpack_from("<I", data, name)[0], 2000)
                text = data[name + 4 : name + 4 + length].decode("utf-16le", "replace")
                found.append((base, size, re.split(r"[\\/]", text)[-1]))
            return found
    except (OSError, struct.error):
        pass
    return []


def native_trail(crash):
    """Each step outside the scripts as (library, offset), starting where it failed."""
    modules = read_dump(crash.log.parent.parent / "crash_dumps" / crash.dump) if crash.dump else []
    modules = modules or [(b, n, "Darktide.exe" if b == 0x140000000 else "") for b, n in crash.modules]

    def locate(address):
        return next(((name, address - b) for b, n, name in modules if name and b <= address < b + n), None)

    # The steps before the failing one belong to the crash reporter.
    steps = [base + offset for base, offset in crash.native]
    if crash.fault:
        steps = steps[steps.index(crash.fault[1]) :] if crash.fault[1] in steps else [crash.fault[1], *steps]
    return [found for address in steps if (found := locate(address))]


def part(trail):
    """The part of the game a native trail points to as (library, description, advice)."""
    for name, _ in trail:
        if PASSING.match(name):
            continue
        for pattern, what, advice in PARTS:
            if re.match(pattern, name, re.IGNORECASE):
                return name, what, advice
        return name, name, ""
    return "", "", ""


# The system log


def system_lines(when):
    """What the kernel and the memory guard reported around a crash."""
    at = when.timestamp()
    try:
        result = subprocess.run(
            [
                "journalctl",
                "-q",
                "--no-pager",
                "-o",
                "cat",
                f"--since=@{int(at - 60)}",
                f"--until=@{int(at + 15)}",
                "_TRANSPORT=kernel",
                "+",
                "SYSLOG_IDENTIFIER=systemd-oomd",
            ],
            env=desktop.host_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=4,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return result.stdout[:2_000_000].decode(errors="replace").splitlines()


def system_clues(lines):
    """Graphics driver failures and programs the system closed to free memory."""
    clues, steps = [], []
    for line in lines:
        if found := re.search(r"NVRM: Xid \([^)]*\): (\d+)", line):
            text = XID.get(found[1], "The graphics driver reported an error")
            clues.append(Clue("scale", f"Graphics driver error {found[1]}", text + "."))
        elif re.search(r"(?i)amdgpu.*(ring \S+ timeout|gpu reset (begin|succeeded))|\bGPU HANG\b", line):
            clues.append(Clue("scale", "The graphics card was reset", "It stopped responding."))
        elif (found := re.search(r"^Out of memory: Killed process \d+ \(([^)]+)\)", line)) or (
            found := re.search(r"^Killed (\S+) due to memory", line)
        ):
            name = found[1].rsplit("/", 1)[-1]
            clues.append(Clue("disk", "The computer ran out of memory", f"Linux closed {name} to free some."))
    unique = list({c.title: c for c in clues}.values())
    if any(c.icon == "scale" for c in unique):
        steps.append("Update the graphics driver, and undo any overclock of the graphics card.")
    if any(c.icon == "disk" for c in unique):
        steps.append("Close other large programs before playing, or add swap space.")
    return unique, steps


# Mod code


def resource_hash(name):
    """The 64-bit MurmurHash that the engine logs in place of a resource name."""
    mask, m = (1 << 64) - 1, 0xC6A4A7935BD1E995
    data = name.encode()
    whole = len(data) // 8 * 8
    h = len(data) * m & mask
    for i in range(0, whole, 8):
        k = int.from_bytes(data[i : i + 8], "little") * m & mask
        h = (h ^ ((k ^ k >> 47) * m & mask)) * m & mask
    if data[whole:]:
        h = (h ^ int.from_bytes(data[whole:], "little")) * m & mask
    h = (h ^ h >> 47) * m & mask
    return h ^ h >> 47


def sources(folder):
    """The scripts of one mod as text."""
    total = 0
    for path in sorted(folder.rglob("*.lua")):
        try:
            size = path.stat().st_size
            total += size
            if size > 1024 * 1024 or total > 12 * 1024 * 1024 or path.is_symlink():
                continue
            yield path.read_text(errors="replace")
        except OSError:
            continue


def script_steps(crash):
    """Game scripts in the trail as (path, class, function), newest first."""
    found = []
    for line in crash.stack:
        if step := re.search(r"@(scripts/\S+?)\.lua:\d+: ?in function '?([\w.]+)", line):
            name = "".join(w.capitalize() for w in step[1].rsplit("/", 1)[-1].split("_"))
            found.append((step[1], name, step[2]))
    return found[:6]


def code_clues(crash, folders):
    """Mods whose scripts touch the part of the game that failed."""
    wanted = {int(x, 16) for x in re.findall(r"#ID\[([0-9a-f]{16})\]", crash.context)}
    steps = [] if crash.mods else script_steps(crash)
    # ParticleSystem and similar names say which kind of engine call was running.
    topic = re.match(r"[A-Z][a-z]{4,}", crash.context)
    calls = re.compile(rf"(?i)\b\w*{topic[0]}\w*\s*\(") if topic else None
    word = topic[0].lower() if topic else ""
    exact, hooks, users = [], [], []
    if not wanted and not steps and not calls:
        return exact, hooks, users
    for n, folder in folders.items():
        used = hooked = resource = None
        for text in sources(folder):
            if wanted and not resource:
                names_used = set(re.findall(r"[\"']([\w./-]+/[\w./-]+)[\"']", text))
                resource = next((x for x in names_used if resource_hash(x) in wanted), None)
            # Most scripts mention none of this, and a plain search says so much sooner than a pattern.
            for path, cls, fn in steps if not hooked else ():
                if cls not in text and path not in text:
                    continue
                target = rf"(?:CLASS\.)?[\"']?{cls}[\"']?\s*,\s*[\"']{re.escape(fn)}[\"']"
                if re.search(rf"hook\w*\(\s*{target}", text):
                    hooked = f"{cls}.{fn}"
                elif re.search(rf"hook_require\(\s*[\"']{re.escape(path)}[\"']", text):
                    hooked = cls
                if hooked:
                    break
            used = used or bool(calls and word in text.lower() and calls.search(text))
        if resource:
            exact.append((n, resource))
        elif hooked:
            hooks.append((n, hooked))
        elif used:
            users.append(n)
    return exact, hooks, users


# Putting it together


def last_good(session, sessions):
    """The newest earlier session with mods that was played and closed normally."""
    return next(
        (s for s in sessions if s.when < session.when and s.closed and s.loaded and s.played >= 60), None
    )


def changes(session, sessions, activity=()):
    """What was different from the last good session as (added mods, text lines)."""
    good = last_good(session, sessions)
    if not good or not session.loaded:
        return set(), []
    added = set(session.loaded - good.loaded)
    lines = []
    if good.version and session.version and good.version != session.version:
        old, new = (v.partition("-")[0] for v in (good.version, session.version))
        lines.append(f"Darktide updated from {old} to {new}" if old != new else "Darktide updated")
    start, end = (s.when.strftime("%Y-%m-%d %H:%M") for s in (good, session))
    for day, clock, kind, text in activity:
        if kind == "Mods" and start <= f"{day} {clock}" <= end and text.startswith(("Updated", "Installed")):
            # The log keeps the parts of an entry apart with dots; a clue reads as one sentence.
            lines.append(re.sub(r" +· +", ", ", text))
    return added, lines[:5]


def verb(difference):
    return "was" if len(difference.mods) == 1 else "were"


def investigate(session, sessions, folders, title, activity=(), system=None):
    """Every clue about the crash of one session, and the best explanation for it.

    folders maps installed mods to their directories, title names a mod for people.
    """
    crash = session.crash
    on = {n: folders[n] for n in folders if n in session.loaded} if session.loaded else folders

    def known(name):
        return resolve(name, folders) or name

    clues, steps = [], []
    likely = possible = None  # (title, text, mod)
    reasons = {}  # What speaks against each mod when the trail names none, as {mod: [(weight, sentence)]}.
    suspect = known(crash.suspect)

    # The script trail
    if crash.kind == "mod":
        text = f"{title(suspect)} is the first mod in the error trail."
        engine = re.search(r"=\[C\]: in function (\w+)", crash.stack[0]) if crash.stack else None
        if crash.cause and engine:
            text += f" It called {engine[1]} in the game engine, and that call failed."
        elif plain := explain(crash.error):
            text += " " + plain
        likely = (title(suspect), text, suspect)
        clues.append(Clue("bug", "Named in the error trail", crash.where or title(suspect), suspect))
        if others := crash.mods[1:]:
            clues.append(Clue("layers", "Also in the trail", names(title(known(n)) for n in others)))
    elif crash.kind == "loader":
        likely = (
            "Mod loader",
            "The mod loader stopped before any mod was loaded. " + (explain(crash.error) or ""),
            "",
        )
        steps.append(
            "Update Darktide Mod Loader and Darktide Mod Framework. They usually follow game updates."
        )
    for n, ago, message in crash.errors[:3]:
        n = known(n)
        if crash.kind == "hint" and not likely:
            likely = (
                title(n),
                f"The crash itself names no mod, but {title(n)} reported an error just before it. "
                + explain(message),
                n,
            )
        when = f"{ago} second{'s' * (ago != 1)} before the crash" if ago else "at the moment of the crash"
        clues.append(Clue("issues", f"{title(n)} reported an error {when}", message[:300], n))

    # Graphics and memory
    found, advice = system_clues(system_lines(session.when) if system is None else system)
    if crash.graphics:
        found.append(Clue("scale", "The game lost the graphics card", crash.graphics))
        advice.append("Update the graphics driver, and undo any overclock of the graphics card.")
    total, free, _ = crash.memory or (0, 0, 0)
    if total and free < max(700, total * 0.04):
        found.append(Clue("disk", "Almost no memory left", f"{free} MB of {total} MB was free."))
        advice.append("Close other large programs before playing.")
    budget, used = crash.video or (0, 0)
    if budget and used > budget * 0.97:
        found.append(
            Clue("scale", "The graphics memory was full", f"{used} MB used of {budget} MB available.")
        )
        advice.append("Lower the texture quality or turn off ray tracing.")
    if crash.starved:
        found.append(Clue("disk", "The game reported running out of memory", crash.starved))
    if found:
        clues += found
        steps += advice
        likely = likely or (found[0].title, found[0].text, "")

    # What the engine was doing
    trail = native_trail(crash) if crash.cause else []
    library, what, advice = part(trail)
    if crash.kind == "engine" and crash.cause:
        plain = explain_cause(crash)
        clues.append(
            Clue("terminal", f"It failed in {what or 'native code'}", f"{crash.cause}. {plain}".strip())
        )
        if advice:
            steps.append(advice)
            possible = (
                what[0].upper() + what[1:],
                f"The crash happened inside {library}. {plain}".strip(),
                "",
            )
    exact, hooks, users = code_clues(crash, on)
    system_name = re.match(r"\w+", crash.context)
    area = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", system_name[0]).casefold() if system_name else crash.context
    if crash.context and crash.kind == "engine":
        by = f" Mods that use it: {names(title(n) for n in users)}." if users and len(users) <= 6 else ""
        clues.append(Clue("layers", f"The {area} was working", crash.context + "." + by))
    for n, resource in exact:
        clues.append(Clue("bug", f"{title(n)} uses the item that failed", resource, n))
        likely = likely or (title(n), f"The engine failed on {resource}, which {title(n)} uses.", n)
    for n, target in hooks[:4]:
        clues.append(Clue("code", f"{title(n)} changes the code that failed", target, n))
        reasons.setdefault(n, []).append((2, f"It changes {target}, where the error is."))

    # What sets the sessions that crashed like this apart from the others
    difference = None
    if crash.kind in ("engine", "script"):
        difference, missing = problems.compare(crash, session, sessions, known)
        if difference:
            who = names((title(n) for n in difference.mods), 3)
            one = difference.mods[0] if len(difference.mods) == 1 else ""
            clues.insert(
                0, Clue("target", f"{who} {verb(difference)} on {difference.short}", difference.text, one)
            )
            for n in difference.mods:
                together = f" So were {names((title(m) for m in difference.mods if m != n), 3)}."
                reasons.setdefault(n, []).insert(
                    0, (3, f"It was {difference.sentence}." + (together if not one else ""))
                )
        if missing:
            who = names((title(n) for n in missing.mods), 3)
            clues.append(Clue("info", f"{who} {verb(missing)} off {missing.short}", missing.text))
        for n, when in problems.named(crash, sessions).items():
            n = known(n)
            clues.append(
                Clue("bug", f"{title(n)} is named in a similar crash", when.strftime("%Y-%m-%d at %H:%M"), n)
            )
            reasons.setdefault(n, []).append((2, "The error trail of a similar crash names it."))

    # What mods did, and what was new
    nearby = crash.nearby if crash.kind in ("engine", "script", "frozen") else ()
    for n in users:
        ago = next((ago for name, ago, _ in nearby if known(name) == n), None)
        if ago is not None:
            text = (
                f"It was active {ago} second{'s' * (ago != 1)} before and also uses the {area} that failed."
            )
            reasons.setdefault(n, []).append((1, text))
        elif len(users) == 1:
            reasons.setdefault(n, []).append((1, f"It is the only mod that uses the {area} that failed."))
    added, lines = changes(session, sessions, activity)
    added = {known(n) for n in added}
    if added:
        clues.append(
            Clue(
                "plus",
                "New since the last good session",
                names(sorted(title(n) for n in added)),
                next(iter(added)) if len(added) == 1 else "",
            )
        )
        if len(added) == 1:
            text = "It was not enabled in the last session that ended normally."
            reasons.setdefault(next(iter(added)), []).append((1, text))
    if lines:
        clues.append(Clue("updates", CHANGED, "\n".join(lines)))
    if nearby:
        # Some mods write to the log all the time, so on its own this says nothing about the cause.
        lines = [
            f"{title(known(n))}, {ago} second{'s' * (ago != 1)} before: {m[:160]}" for n, ago, m in nearby
        ]
        clues.append(Clue("clock", LAST_MESSAGES, "\n".join(lines)))
    ranked = sorted(reasons, key=lambda n: -sum(weight for weight, _ in reasons[n]))
    if reasons and not likely:
        n = ranked[0]
        case = sorted(reasons[n], key=lambda r: -r[0])
        found = (title(n), " ".join(text for _, text in case[:2]), n)
        # Sessions that differ and a second, separate reason to look at the same mod.
        if difference and n in difference.mods and len(difference.mods) == 1 and sum(w for w, _ in case) >= 5:
            likely = found
        elif not possible or case[0][0] >= 3:
            possible = found
            steps.append(
                f"Turn {title(n)} off and play as before. Hammer keeps track of whether the crash returns."
            )
    if suspect and crash.kind in ("mod", "hint"):
        fine = sum(
            s.closed and s.when > session.when and s.played >= 60 and suspect in map(known, s.loaded)
            for s in sessions
        )
        if fine:
            count = f"{fine} session{'s' * (fine != 1)}"
            clues.append(
                Clue("check", "The mod has worked since", f"{count} with it enabled ended normally.")
            )

    ranked = list(dict.fromkeys(n for n in (likely and likely[2], possible and possible[2], *ranked) if n))
    if crash.kind == "frozen" and not likely:
        text = (
            "The log stops without an ending. The game froze and was closed by force, the system closed it, "
            "or the computer lost power."
        )
        if possible:
            return Verdict(
                "Possible cause", possible[0], text + " " + possible[1], possible[2], clues, steps, ranked
            )
        return Verdict("No clear cause", "Darktide stopped without an ending", text, "", clues, steps, ranked)
    if likely:
        return Verdict("Likely cause", likely[0], likely[1].strip(), likely[2], clues, steps, ranked)
    if not possible and crash.kind in ("engine", "script"):
        steps.append("Use the problem finder. It turns mods off in steps until the crash is gone.")
    if possible:
        return Verdict("Possible cause", possible[0], possible[1], possible[2], clues, steps, ranked)
    text = (
        "A game script failed and nothing points to one mod. " + explain(crash.error)
        if crash.kind == "script"
        else "The game engine stopped and nothing points to one mod. " + explain_cause(crash)
    )
    return Verdict(
        "No clear cause",
        "Script error in the game" if crash.kind == "script" else "Engine error",
        text.strip(),
        "",
        clues,
        steps,
        ranked,
    )


# Names from the game's code, such as extension_name, whose text says nothing about the player.
CODE_NAME = re.compile(
    r"(action|anim|callback|circumstance|component|element|error_prefix|event|extension|field|func|level"
    r"|mission|slot|state|system|template|widget)(_\w+)?|\w+_(func|slot|state|(event|field|profiler|state|template)_name)"
)
PLAIN = re.compile(
    r"nil|true|false|-?\d{1,7}(\.\d+)?(e[+-]?\d+)?|table: [0-9A-F]+|\[\w+\]|\[Unit [^\"\s]+\]|Vector\d\([-\d., e]+\)"
)


def shareable(values):
    """The variables of one step without text that could name someone: 'x = nil; who = …'."""
    kept = []
    for item in re.split(r"; (?=\w+ = )", values):
        name, _, value = item.partition(" = ")
        if not name.strip():
            continue
        code = CODE_NAME.fullmatch(name) and re.fullmatch(r'"[\w ./()-]{0,80}"', value)
        kept.append(f"{name} = {value}" if code or PLAIN.fullmatch(value) else f"{name.split()[0]} = …")
    return "; ".join(kept)


def player(log):
    """The player's own name and IDs, as the game wrote them into its log."""
    try:
        found = dict(PROPERTY.findall(log_text(log, log.stat().st_size)))
    except OSError:
        return []
    keys = ("steam_user_name", "steam_id", "account_id", "peer_id", "machine_id")
    return [v for k in keys if len(v := found.get(k, "").strip()) > 2]


def without_player(text, known):
    """The text without the player's own name and IDs, account IDs of others and the names of home folders."""
    for value in known:
        text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", "…", text)
    # A space can be part of the account folder, especially in Windows paths.
    text = re.sub(r'(?i)([\\/](?:home|users|media)[\\/]+)[^\\/\r\n":;,)]+', r"\1…", text)
    return re.sub(r"(?i)\b(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|7656119\d{10})\b", "…", text)


def technical(session, share=False):
    """Everything an author needs. The values of variables can name players, so sharing leaves out such text."""
    crash = session.crash
    parts = []
    if crash.cause:
        parts.append(("Engine error", crash.cause))
    if crash.error and crash.error != crash.context:
        parts.append(("Error", crash.error))
    if crash.context:
        parts.append(("Engine system", crash.context))
    if crash.stack:
        parts.append(("Script trail, newest first", "\n".join(crash.stack)))
    if crash.values:
        # The failing step and the first one inside a mod say the most.
        keep = {crash.values[0][0]}
        for line in crash.stack:
            found = FILE.search(line)
            if found and found[1].casefold() not in CORE and (step := re.match(r"\[(\d+)\]", line)):
                keep.add(int(step[1]))
                break
        shown = []
        for n, text in crash.values:
            if n in keep:
                values = shareable(text) if share else text
                if values:
                    shown.append(f"[{n}] {values[:600]}")
        if shown:
            parts.append(("Values at the time", "\n".join(shown)))
    if trail := native_trail(crash) if crash.cause else []:
        parts.append(("Engine trail, newest first", "\n".join(f"{n} + 0x{o:x}" for n, o in trail[:16])))
    machine = []
    if session.card:
        driver = session.driver
        if "NVIDIA" in session.card and driver.isdigit() and len(driver) == 5:
            driver = f"{driver[:3]}.{driver[3:]}"
        machine.append(session.card + (f", driver {driver}" if driver else ""))
    if crash.memory:
        machine.append(
            f"Memory: {crash.memory[1]} of {crash.memory[0]} MB free, {crash.memory[2]} MB used by the game"
        )
    if crash.video:
        machine.append(f"Graphics memory: {crash.video[1]} of {crash.video[0]} MB used")
    if machine:
        parts.append(("Computer", "\n".join(machine)))
    return parts


def played(session):
    return "After " + span(session.played)
