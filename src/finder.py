# SPDX-License-Identifier: GPL-3.0-or-later
"""Find a troublesome mod by testing the likeliest ones first, then half of the remaining suspects at a time."""

import time
from math import ceil, log2

# What an answer changes, and so what taking it back restores.
STEP = ("suspects", "testing", "step", "phase", "likely", "since")


def closure(names, needs):
    """Add every requirement of the given mods."""
    result = set(names)
    todo = list(names)
    while todo:
        for n in needs.get(todo.pop(), ()):
            if n not in result:
                result.add(n)
                todo.append(n)
    return result


def valid(state):
    """Whether a saved search can continue. A damaged file must not keep Hammer from opening."""
    return (
        isinstance(state, dict)
        and all(isinstance(state.get(k), list) for k in ("original", "suspects", "testing"))
        and bool(state["suspects"])
        and isinstance(state.get("needs"), dict)
        and isinstance(state.get("step"), int)
        and state.get("phase") in ("split", "confirm", "found", "unclear")
        and isinstance(state.get("past", []), list)
        and all(isinstance(old, dict) for old in state.get("past", []))
    )


class Finder:
    """The state is plain data, so a search survives closing Hammer or restarting the computer."""

    def __init__(self, state):
        self.state = state

    @classmethod
    def start(cls, order, enabled, needs, likely=(), target=None):
        """likely names mods to test on their own first. target is the crash to look for in the game's logs."""
        mods = [n for n in order if n in enabled]
        if len(mods) < 2:
            raise ValueError("Enable at least two mods to compare.")
        finder = cls(
            {
                "original": mods,
                "needs": {n: sorted(set(needs.get(n, ())) & set(mods)) for n in mods},
                "suspects": mods,
                "step": 0,
                "phase": "split",
                "likely": [n for n in likely if n in mods][:2],
                "target": target,
            }
        )
        finder.plan()
        return finder

    phase = property(lambda self: self.state["phase"])
    suspects = property(lambda self: self.state["suspects"])
    testing = property(lambda self: self.state["testing"])
    original = property(lambda self: self.state["original"])
    step = property(lambda self: self.state["step"])

    @property
    def steps(self):
        """Tests run so far plus the most that can remain."""
        if self.phase != "split":
            return self.step
        return self.step + len(self.state.get("likely", ())) + ceil(log2(len(self.suspects)))

    def dependents(self, name):
        needs = self.state["needs"]
        return {n for n in self.original if n == name or name in closure([n], needs)}

    def without(self, name):
        """Every mod except one and those that need it."""
        off = self.dependents(name)
        return [n for n in self.original if n not in off]

    def plan(self, gone=()):
        """Choose the mods for the next test. gone holds the last ones when the problem was gone with them."""
        s = self.state
        s["step"] += 1
        while likely := s.get("likely"):
            n = likely.pop(0)
            rest = self.without(n)
            if n in self.suspects and set(rest) & set(self.suspects):
                s["testing"] = rest
                return
        if len(self.suspects) > 1 and (group := self.half()):
            s["testing"] = [n for n in self.original if n in group]
            return
        # One mod left, or a group that cannot be separated. Check the setup without it.
        off = set().union(*(self.dependents(n) for n in self.suspects))
        s["phase"] = "confirm"
        s["testing"] = [n for n in self.original if n not in off]
        if s["testing"] == list(gone):  # The last test was this one.
            s["step"] -= 1
            s["phase"] = "found"

    def half(self):
        needs, suspects = self.state["needs"], set(self.suspects)
        best = None
        group = set()
        # Requirements come first so that each step adds as few suspects as possible.
        for n in sorted(self.suspects, key=lambda n: len(closure([n], needs) & suspects)):
            group = closure([*group, n], needs)
            size = len(group & suspects)
            if size < len(suspects) and (
                best is None or abs(size - len(suspects) / 2) < abs(len(best & suspects) - len(suspects) / 2)
            ):
                best = set(group)
        return best

    def answer(self, broken):
        """Record whether the problem still happens with the current test."""
        s = self.state
        before = {k: list(s[k]) if isinstance(s[k], list) else s[k] for k in STEP if k in s}
        s.setdefault("past", []).append({**before, "until": time.time()})
        s.pop("played", None)
        if self.phase == "confirm":
            s["phase"] = "unclear" if broken else "found"
            return
        tested = set(self.testing)
        s["suspects"] = [n for n in self.suspects if (n in tested) == broken]
        self.plan(() if broken else self.testing)

    def take_back(self):
        """Return to the test before the last answer. played keeps when it ran, so its log still counts."""
        s = self.state
        old = s["past"].pop()
        s["played"] = [old.pop("since", 0), old.pop("until", 0)]
        s.update(old)
