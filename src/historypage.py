# SPDX-License-Identifier: GPL-3.0-or-later
"""The play history: how each session went, what changed before it, and the way back to its setup."""

import tempfile
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QVBoxLayout, QWidget

import design as d
import evidence
import history
import problems
import storage
from crashes import KEEP
from design import box, btn, label, row
from journal import entries, names, read_log, span

PAGE = 25
GOOD = 600  # Seconds a session has to last before it shows that a setup works.


class HistoryPage:
    history_shown = PAGE

    def record_setup(self):
        """Remember the mods the game just started with. Losing this only makes the history less exact."""
        if not self.lib.patched:
            return
        try:
            history.record(self.lib, self.game_since)
        except (OSError, ValueError) as error:
            self.log("Problems", f"Could not save this setup for the play history   ·   {error}")

    def played_sessions(self):
        """Every readable session, newest first, and the setup of each."""
        sessions = self.sessions(KEEP)
        self.updates_made = [
            (f"{day} {clock}", d.split(text)[0].removeprefix("Updated "))
            for day, clock, kind, text in entries(read_log(self.lib.root))
            if kind == "Mods" and text.startswith("Updated ")
        ]
        # Every session names the same mods, and a removed one takes a search through all installed ones.
        return sessions, history.setups(sessions, history.recorded(self.lib.root), cache(self.known))

    def worked(self, session):
        """Whether a session says that its setup is fine."""
        return bool(
            session.closed and session.loaded and session.played >= GOOD and problems.in_mission(session)
        )

    def session_place(self, session):
        """The missions of a session, or where it was spent."""
        if missions := problems.missions(session):
            return names((evidence.MISSIONS.get(m, m.replace("_", " ")) for m in missions), 3)
        if any(m.startswith("tg_") for m in session.visited):
            return "Psykhanium"
        return "Mourningstar" if "hub_ship" in session.visited else "No mission"

    def session_ending(self, session):
        """How a session ended as (sentence, badge, badge style). A normal ending needs neither."""
        crash = session.crash
        if not crash:
            return "", "", ""
        if self.stopped_by_hammer(crash):
            return "You stopped it from Hammer.", "", ""
        if crash.kind == "frozen":
            return "Stopped without an ending.", "No ending", "badgeQuiet"
        name = self.problem_name(crash)
        named = crash.kind in ("mod", "hint")
        return ("" if named else "Crash: ") + name + ".", "Crashed", "badgeBad"

    def session_changes(self, i, sessions, setups):
        """What changed since the session before that also had mods."""
        now = setups[sessions[i].id]
        if not now.mods:
            return ["Played without mods"]
        before = next((s for s in sessions[i + 1 :] if setups[s.id].mods), None)
        lines = history.differences(setups[before.id], now, self.lib.title) if before else []
        if before and not (now.complete and setups[before.id].complete):
            lines += self.logged_updates(before.when, sessions[i])
        if before and before.version and sessions[i].version not in ("", before.version):
            lines.append("Darktide was updated")
        return lines

    def logged_updates(self, since, session):
        """Updates made between two sessions, from the activity log. The game's logs hold no versions."""
        start = session.when - timedelta(seconds=session.played)
        low, high = f"{since:%Y-%m-%d %H:%M}", f"{start:%Y-%m-%d %H:%M}"
        titles = list(dict.fromkeys(t for when, t in reversed(self.updates_made) if low <= when <= high))
        return ["Updated " + names(titles, 4)] if titles else []

    def history_page(self):
        sessions, setups = self.played_sessions()
        if not sessions:
            self.stack.addSpacing(36)
            self.stack.addWidget(label("No sessions yet", "head"))
            self.stack.addWidget(label("Darktide has not written any logs yet.", "muted", True))
            return
        now = history.current(self.lib)
        if good := next((s for s in sessions if self.worked(s)), None):
            lines = history.differences(setups[good.id], now, self.lib.title)
            self.panel(
                "Last session that went well",
                f"{self.session_place(good)}, {self.crash_when_at(good.when)}. "
                + (". ".join(lines) + " since." if lines else "Your mods are the same now."),
                [
                    btn(
                        "Go back to this setup",
                        lambda: self.go_back(good, setups[good.id]),
                        "undo",
                        "primary" if sessions[0].crash and sessions[0].id != good.id else "",
                    )
                ]
                if lines
                else [d.badge("Current setup", "badgeQuiet")],
                "check",
            )
        today = datetime.now().astimezone().date()
        relative = {today: "Today", today - timedelta(days=1): "Yesterday"}
        day = block = None
        for i, session in enumerate(sessions[: self.history_shown]):
            if session.when.date() != day:
                day = session.when.date()
                self.section(relative.get(day) or day.strftime(self.lib.pref("date")))
                frame = QWidget()
                frame.setObjectName("panel")
                block = box(QVBoxLayout, frame, (16, 4, 8, 4), 0)
                self.stack.addWidget(frame)
            else:
                block.addWidget(d.line())
            block.addLayout(self.session_row(session, self.session_changes(i, sessions, setups)))
        if len(sessions) > self.history_shown:
            self.stack.addLayout(row(None, btn("Show older", self.older_sessions, "down"), None))

    def session_row(self, session, changes):
        """One line for a session, and a second one only when something changed or went wrong."""
        ending, mark, style = self.session_ending(session)
        start = session.when - timedelta(seconds=session.played)
        clock = label(f"{start:%H:%M}", "muted")
        clock.setFixedWidth(42)
        text = box(QVBoxLayout, space=2)
        text.addWidget(label(self.session_place(session), "", True))
        if notes := " ".join([ending, *(c + "." for c in changes)]).strip():
            text.addWidget(label(notes, "muted", True))
        line = box(QHBoxLayout, margin=(0, 6, 0, 6), space=13)
        line.addWidget(clock)
        line.addLayout(text, 1)
        if mark:
            line.addWidget(d.badge(mark, style))
        length = label(span(session.played), "muted")
        length.setMinimumWidth(66)
        length.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        line.addWidget(length)
        line.addWidget(btn("Details", lambda: self.session_details(session), "", "flat"))
        return line

    def older_sessions(self):
        self.history_shown += PAGE
        self.redraw()

    def session_details(self, session):
        sessions, setups = self.played_sessions()
        i = next((i for i, s in enumerate(sessions) if s.id == session.id), None)
        if i is None:
            return self.hint("The log of this session is gone")
        setup = setups[session.id]
        dlg, l = self.dialog(self.session_place(session), 560)
        ending = self.session_ending(session)[0]
        l.addWidget(
            d.facts(
                [
                    ("Ended", self.crash_when_at(session.when)),
                    ("Length", span(session.played)),
                    ("Mods on", str(len(setup.mods)) if setup.mods else "None"),
                ]
            )
        )
        if ending:
            l.addWidget(label(ending, "", True))
        actions = [None]
        if session.crash and session.crash.kind != "frozen":
            actions.append(btn("Crash report", lambda: self.crash_report(session.crash), "bug"))
        if changes := self.session_changes(i, sessions, setups):
            l.addWidget(label("Changed since the session before", "label"))
            for line in changes:
                l.addWidget(label(line + ".", "", True))
        if setup.mods:
            l.addWidget(label("Mods that were on", "label"))
            listed = [n for n in setup.order if n in setup.mods] or sorted(setup.mods, key=self.title_key)
            titles = [self.lib.title(n) + (f" {v}" if (v := setup.versions.get(n)) else "") for n in listed]
            l.addWidget(label(", ".join(titles) + ".", "muted", True))
            same = not history.way_back(self.lib, setup, []).needed and not history.version_changes(
                setup, history.current(self.lib)
            )
            if same:
                l.addWidget(label("This is your setup now.", "muted", True))
            else:
                actions.append(
                    btn(
                        "Go back to this setup",
                        lambda: dlg.finish(2),
                        "undo",
                        "primary" if self.worked(session) else "",
                    )
                )
        l.addLayout(row(*actions, btn("Close", dlg.reject)))
        if dlg.exec() == 2:
            self.go_back(session, setup)

    def title_key(self, n):
        return self.lib.title(n).casefold()

    def go_back(self, session, setup):
        """Bring back the mods, order and versions of a session, as far as they are known."""
        if self.finder_busy() or not self.clean():
            return
        way = history.way_back(self.lib, setup, history.snapshots(self.lib.root))
        title = self.lib.title
        dlg, l = self.dialog("Go back to this setup", 560)
        l.addWidget(label(f"From {self.crash_when_at(session.when)}. No mod is removed.", "muted", True))

        def part(heading, lines):
            if lines:
                l.addWidget(label(heading, "label"))
                l.addWidget(label("\n".join(lines), "", True))

        new = [n for n in way.restore if n not in way.older]
        part(
            "Turns on",
            [names(map(title, (n for n in way.on if n not in new)), 40)] * any(n not in new for n in way.on),
        )
        part("Turns off", [names(map(title, way.off), 40)] if way.off else [])
        part("Moves", [names(map(title, way.moved), 40)] if way.moved else [])
        part("Installed again from a backup", [f"{title(n)} {way.restore[n][1]}".strip() for n in new])
        versions = None
        if way.older:
            versions = QCheckBox("Also bring back the versions from then")
            versions.setChecked(True)
            part(
                "Other versions",
                [
                    f"{title(n)}: {self.lib.version(n)} now, {way.restore[n][1]} then"
                    for n in sorted(way.older)
                ],
            )
            l.addWidget(versions)
        part(
            "Stays as it is",
            [
                f"{title(n)}: {a or 'unknown version'} now. No backup has {b}."
                for n, (a, b) in way.kept.items()
            ],
        )
        part("Not available", [f"{title(n)} is not installed and in no backup." for n in way.lost])
        if not setup.complete:
            l.addWidget(
                label(
                    "The load order and versions of this session are not known, so they stay as they are.",
                    "muted",
                    True,
                )
            )
        if not way.needed:
            l.addWidget(label("Nothing else to change.", "", True))
            l.addLayout(row(None, btn("Close", dlg.reject)))
            dlg.exec()
            return
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Go back", dlg.accept, "undo", "primary")))
        if not dlg.exec() or not self.game_closed():
            return
        restore = {n: s for n, s in way.restore.items() if n not in way.older or versions.isChecked()}
        if restore:
            with tempfile.TemporaryDirectory() as tmp:
                plan = storage.Plan()
                for n, (path, _) in restore.items():
                    plan.mods[n] = storage.take(path, n, Path(tmp))
                raw = self.lib.render(way.order, way.enabled).encode()
                plan.install(
                    self.lib, restore=raw, reason="Go back", versions={n: v for n, (_, v) in restore.items()}
                )
        else:
            self.lib.order, self.lib.enabled = way.order, way.enabled
            if not self.apply():
                return self.discard()
        self.redraw()
        self.notify(f"Went back to the setup of {self.crash_when_at(session.when)}", "Mods")
