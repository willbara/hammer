# SPDX-License-Identifier: GPL-3.0-or-later
"""Game functions that more than one mod changes, read from each mod's Lua code.

DMF chains hooks, so two mods changing the same function usually both work. It goes wrong when one mod
replaces the function outright (hook_origin), or when two mods both change what it returns.
"""

import re
from dataclasses import dataclass

COMMENTS = re.compile(r"--\[(=*)\[.*?\]\1\]|--[^\n]*", re.DOTALL)
HOOK = re.compile(
    r"\bmod:(hook|hook_safe|hook_origin)\(\s*"
    r"(?:\"([\w.]+)\"|'([\w.]+)'|CLASS\.(\w+)|([A-Z]\w*))\s*,\s*[\"'](\w+)[\"']"
)
REQUIRE = re.compile(r"\bmod:hook_require\(\s*[\"']([\w/.]+)[\"']")
MAX_FILE = 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
# How each kind of hook treats the original function, strongest first.
KINDS = {"hook_origin": "Replaces", "hook": "Changes", "hook_safe": "Runs after", "hook_require": "Edits"}


@dataclass
class Overlap:
    target: str  # Class and function, or the script a mod edits
    mods: dict  # folder: the strongest kind of hook that mod uses
    level: str  # "Conflict", "Check" or "Fine"

    @property
    def text(self):
        if self.level == "Conflict":
            return "One mod replaces this function, so the other mods' changes to it may not run."
        if self.level == "Check":
            return "Several mods change what this function does. They work together unless they disagree."
        return "The mods only add to it. This is normally fine."


def hooks(folder):
    """{target: strongest kind} for one mod."""
    found, total = {}, 0
    for path in sorted(folder.rglob("*.lua")):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE:
                continue
            total += path.stat().st_size
            if total > MAX_TOTAL:
                break
            code = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "mod:hook" not in code:
            continue  # Most scripts. Removing their comments would take nearly all of the time.
        code = COMMENTS.sub("", code)
        for m in HOOK.finditer(code):
            target = f"{m[2] or m[3] or m[4] or m[5]}.{m[6]}"
            found[target] = strongest(found.get(target), m[1])
        for m in REQUIRE.finditer(code):
            found[m[1]] = strongest(found.get(m[1]), "hook_require")
    return found


def strongest(a, b):
    order = list(KINDS)
    return b if a is None or order.index(b) < order.index(a) else a


def overlaps(folders):
    """Functions hooked by two or more of the given mods, the most likely trouble first."""
    by_target = {}
    for n, folder in folders.items():
        for target, kind in hooks(folder).items():
            by_target.setdefault(target, {})[n] = kind
    result = []
    for target, mods in by_target.items():
        if len(mods) < 2:
            continue
        kinds = list(mods.values())
        if "hook_origin" in kinds:
            level = "Conflict"
        elif kinds.count("hook") >= 2:
            level = "Check"
        else:
            level = "Fine"
        result.append(Overlap(target, mods, level))
    rank = {"Conflict": 0, "Check": 1, "Fine": 2}
    return sorted(result, key=lambda o: (rank[o.level], -len(o.mods), o.target.casefold()))
