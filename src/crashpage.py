# SPDX-License-Identifier: GPL-3.0-or-later
"""Crashes on the Issues page: the list, the report and what mods reported."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

import crashes
import design as d
import evidence
import storage
from design import box, btn, label, line, row
from journal import entries, read_log, span
from library import VERSION, nxid

SHOWN = 3
KEPT = 200  # Dismissed crash ids to remember. Older ones are forgotten, and their logs are old by then.


class CrashPage:
    def init_crashes(self):
        self.crash = None
        self.cases = {}
        crashes.recall(self.lib.root / "sessions.json")
        self.all_crashes = False

    def dismissed(self):
        """Crashes removed from the Issues list with its dismiss button."""
        return set(self.lib.config.get("dismissed_crashes", []))

    def find_crash(self):
        found = crashes.latest(self.lib.settings.parent)
        # The banner stays away once it was dismissed, or once the crash was removed from the list.
        # Closing a frozen game by force is a decision, so it is listed under Issues without an alert.
        seen = self.dismissed() | {self.lib.config.get("crash_seen")}
        new = found and found.kind != "frozen" and found.id not in seen
        self.crash = found if new else None

    def dismiss(self, ids):
        """Remove crashes from the Issues list, and from the banner when it shows one of them."""
        kept = list(dict.fromkeys([*self.lib.config.get("dismissed_crashes", []), *ids]))
        self.config("dismissed_crashes", kept[-KEPT:])
        if self.crash and self.crash.id in ids:
            self.crash = None
            self.show_banner()
        if self.page == "Issues" and not self.steps:
            self.redraw()

    def dismiss_crash(self):
        """Clear the banner. The crash stays in the Issues list."""
        if self.crash:
            self.config("crash_seen", self.crash.id)
            self.crash = None
            self.show_banner()

    def sessions(self):
        found = crashes.sessions(self.lib.settings.parent, live=self.game_state == "running")
        crashes.remember(self.lib.root / "sessions.json")
        return found

    def case(self, crash):
        """The session of a crash and what Hammer makes of it."""
        if crash.id not in self.cases:
            session = crashes.session(crash.log) or crashes.Session(
                crash.id, crash.log, crash.when, crash=crash
            )
            if not session.crash:
                session = crashes.Session(crash.id, crash.log, crash.when, crash=crash)
            self.cases[crash.id] = (
                session,
                evidence.investigate(
                    session,
                    self.sessions(),
                    {n: p for n, p in self.lib.folders.items() if n.casefold() not in crashes.CORE},
                    self.lib.title,
                    entries(read_log(self.lib.root)),
                ),
            )
        return self.cases[crash.id]

    def suspect(self, crash):
        return self.case(crash)[1].mod

    def crash_line(self, crash):
        """One sentence for the strip, the notification and the activity log."""
        verdict = self.case(crash)[1]
        if verdict.level == "Likely cause":
            return "The likely cause is " + verdict.title
        if verdict.level == "Possible cause":
            return "A possible cause is " + verdict.title
        return "Hammer could not name a cause"

    def changed_after(self, n, crash):
        """Whether any file of the mod is newer than the crash."""
        if n not in self.lib.folders:
            return False
        try:
            return any(p.stat().st_mtime > crash.when.timestamp() for p in storage.walk(self.lib.folders[n]))
        except (OSError, ValueError):
            return False

    def crash_status(self, crash):
        """What happened to the suspected mod since, as (short, longer), when it is worth knowing."""
        n = self.suspect(crash)
        if not n:
            return None
        if n not in self.lib.folders:
            return "The mod is no longer installed", self.lib.title(n) + " is not in your library now."
        if self.changed_after(n, crash):
            return (
                "The mod has changed since",
                "Its files are newer than this crash, so it may be fixed already.",
            )
        return None if n in self.lib.enabled else ("The mod is turned off now", "Enable it again to test it.")

    def crash_when(self, crash):
        return crash.when.strftime(self.lib.pref("date") + " at %H:%M")

    # The page

    def crash_groups(self, sessions):
        """Crashes still listed under Issues, the same crash together."""
        groups = {}
        dismissed = self.dismissed()
        for session in sessions:
            # A game stopped from Hammer has no ending in its log, and that is not a crash.
            if (crash := session.crash) and crash.id not in dismissed and not self.stopped_by_hammer(crash):
                place = crash.where or crash.fault[1:] or crash.error or crash.context
                groups.setdefault((crash.kind, crash.suspect, place), []).append(crash)
        return groups

    def crash_count(self):
        """For the sidebar: listed crashes, counted once per kind of crash."""
        try:
            return len(self.crash_groups(self.sessions()))
        except (OSError, AttributeError):
            return 0

    def crash_section(self):
        sessions = self.sessions()
        groups = self.crash_groups(sessions)
        total = sum(map(len, groups.values()))
        played = f"{len(sessions)} session{'s' * (len(sessions) != 1)}"
        self.section("Crashes", f"{total} in your last {played}" if total else "")
        if not groups:
            text = f"Checked your last {played}." if sessions else "Darktide has not written any logs yet."
            self.panel("No crashes found", text, [], "check")
        shown = list(groups.values())[: None if self.all_crashes else SHOWN]
        for group in shown:
            self.crash_panel(group)
        if hidden := len(groups) - len(shown):
            more = btn(f"Show {hidden} older", self.show_crashes, "down")
            self.stack.addLayout(row(None, more, None))
        self.reported_section(sessions)

    def show_crashes(self):
        self.all_crashes = True
        self.redraw()

    def crash_panel(self, group):
        crash = group[0]
        verdict = self.case(crash)[1]
        n = verdict.mod
        times = f"{len(group)} crashes, last on " if len(group) > 1 else "On "
        line = times + self.crash_when(crash) + "."
        if status := self.crash_status(crash):
            line += f" {status[0]}."
        actions = [d.badge(verdict.level, self.level_style(verdict.level))]
        if n in self.lib.enabled and verdict.level == "Likely cause" and not self.changed_after(n, crash):
            actions.append(btn("Disable", lambda: self.disable_now(n), "power"))
        actions.append(btn("Details", lambda: self.crash_report(crash)))
        ids = [c.id for c in group]
        actions.append(btn("", lambda: self.dismiss(ids), "close", "flat", "Dismiss"))
        self.panel(
            verdict.title,
            verdict.text + "\n" + line,
            actions,
            "bug",
            "bad" if verdict.level == "Likely cause" else "warn",
        )

    def reported_section(self, sessions):
        """Errors that mods wrote to the log without stopping the game."""
        if not sessions or not sessions[0].errors:
            return
        self.section("Reported by mods", "Last session")
        for name, count, message in sessions[0].errors[:6]:
            n = crashes.resolve(name, self.lib.folders)
            text = message if len(message) <= 220 else message[:220].rstrip() + "…"
            plain = evidence.explain(message)
            copy = btn("", None, "copy", "", "Copy error")
            copy.clicked.connect(lambda _=False, m=message: QApplication.clipboard().setText(m))
            times = f"{count} errors" if count > 1 else "1 error"
            actions = [d.badge(times), copy]
            if n:
                actions.append(btn("Details", lambda n=n: self.details(n)))
            self.panel(self.lib.title(n or name), "\n".join(filter(None, [plain, text])), actions, "info")

    # The report

    def clue_rows(self, clues, main, choose):
        frame = QWidget()
        frame.setObjectName("panel")
        block = box(QVBoxLayout, frame, (16, 5, 12, 5), 0)
        for i, clue in enumerate(clues):
            if i:
                block.addWidget(line())
            text = box(QVBoxLayout, space=3)
            text.addWidget(label(clue.title, "", True))
            # Long paths and errors may break anywhere useful.
            detail = label(clue.text.replace("/", "/\u200b").replace("_", "_\u200b"), "muted", True)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            text.addWidget(detail)
            item = box(QHBoxLayout, margin=(0, 10, 0, 10), space=13)
            item.addWidget(d.glyph(clue.icon, d.tone("", clue.icon), 17), 0, Qt.AlignTop)
            item.addLayout(text, 1)
            if clue.mod in self.lib.enabled and clue.mod != main:
                off = btn("Disable", lambda n=clue.mod: choose(n), tip="Disable " + self.lib.title(clue.mod))
                item.addWidget(off, 0, Qt.AlignVCenter)
            block.addLayout(item)
        return frame

    @staticmethod
    def level_style(level):
        return {"Likely cause": "badgeBad", "Possible cause": "badge"}.get(level, "badgeQuiet")

    def crash_report(self, crash):
        session, verdict = self.case(crash)
        n = verdict.mod
        title = self.lib.title(n) if n else ""
        chosen = []
        dlg, l = self.dialog("Crash details", 700)

        def choose(name):
            chosen.append(name)
            dlg.finish(1)

        heading = box(QHBoxLayout, space=12)
        heading.addWidget(label(verdict.title, "sheetTitle", True), 1)
        heading.addWidget(d.badge(verdict.level, self.level_style(verdict.level)), 0, Qt.AlignVCenter)
        l.addLayout(heading)
        l.addWidget(label(verdict.text, "", True))
        l.addWidget(
            d.facts(
                [
                    ("When", self.crash_when(crash)),
                    ("Where", evidence.place(session)),
                    ("Played", span(session.played).capitalize()),
                    ("Game version", session.version.partition("-")[0]),
                ]
            )
        )
        l.addSpacing(4)
        clues = list(verdict.clues)
        if status := self.crash_status(crash):
            clues.append(evidence.Clue("info", *status))
        if clues:
            l.addWidget(label("What Hammer found", "head"))
            l.addWidget(self.clue_rows(clues, verdict.mod, choose))
        if verdict.steps:
            l.addWidget(label("What to try", "head"))
            for step in dict.fromkeys(verdict.steps):
                l.addLayout(self.step_row(step))
        copy = btn("Copy report", lambda: self.copy_report(crash, copy), "copy")
        extra = row(copy, btn("Open log", lambda: self.open_path(crash.log), "link"), None)
        if n in self.lib.folders and nxid(self.lib.info(n).get("url")):
            extra.insertWidget(
                2, btn("Check for updates", lambda: (dlg.accept(), self.check_updates([n])), "refresh")
            )
        l.addLayout(extra)
        details = "\n\n".join(f"{name}\n{text}" for name, text in evidence.technical(session))
        if details:
            trail = QPlainTextEdit()
            trail.setReadOnly(True)
            trail.setLineWrapMode(QPlainTextEdit.NoWrap)
            trail.setPlainText(details)
            trail.setMinimumHeight(260)
            trail.hide()
            toggle = btn("Show details", None, "terminal", tip="Error trail, engine state and computer")

            def switch():
                hidden = trail.isHidden()
                trail.setVisible(hidden)
                toggle.setText("  Hide details" if hidden else "  Show details")

            toggle.clicked.connect(switch)
            extra.insertWidget(0, toggle)
            l.addWidget(trail)
        likely = verdict.level == "Likely cause"
        buttons = []
        if n in self.lib.enabled:
            main = likely and not self.changed_after(n, crash)
            buttons.append(btn("Disable " + title, lambda: choose(n), "power", "primary" if main else ""))
        if crash.kind == "loader":
            buttons.append(btn("Open Updates", lambda: dlg.finish(3), "updates", "primary"))
        elif not likely:
            buttons.append(btn("Start problem finder", lambda: dlg.finish(2), "target", "primary"))
        l.addLayout(row(None, *buttons))
        result = dlg.exec()
        if self.crash and crash.id == self.crash.id:
            self.dismiss_crash()
        if chosen:
            self.disable_now(chosen[0])
        elif result == 2:
            self.start_finder()
        elif result == 3:
            self.go("Updates")

    def step_row(self, text):
        item = box(QHBoxLayout, space=11)
        item.addWidget(d.glyph("right", d.QUIET, 15), 0, Qt.AlignTop)
        item.addWidget(label(text, "", True), 1)
        return item

    def copy_report(self, crash, button):
        lib = self.lib
        session, verdict = self.case(crash)
        loaded = [n for n in lib.order if (n in session.loaded if session.loaded else n in lib.enabled)]
        missing = sorted(n for n in session.loaded if n not in lib.order)
        mods = [f"{lib.title(n)} {lib.version(n)}".strip() for n in loaded] + missing
        parts = [
            "Darktide crash report from Hammer " + VERSION,
            "Time: " + self.crash_when(crash),
            "Where: " + evidence.place(session) + ", " + evidence.played(session).lower(),
            "Game version: " + (session.version or "unknown"),
            f"{verdict.level}: {verdict.title}" + (f" ({crash.where})" if crash.where else ""),
            verdict.text,
        ]
        for clue in verdict.clues:
            parts.append(f"- {clue.title}: " + clue.text.replace("\n", "; "))
        for name, text in evidence.technical(session):
            parts += ["", name + ":", text]
        when = "loaded in that session" if session.loaded else "enabled now"
        parts += ["", f"Mods {when} with their current versions ({len(mods)}): " + ", ".join(mods)]
        QApplication.clipboard().setText("\n".join(parts))
        button.setText("  Copied")
