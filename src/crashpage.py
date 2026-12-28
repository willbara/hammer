# SPDX-License-Identifier: GPL-3.0-or-later
"""Crashes on the Issues page: the list, the report and what mods reported."""

import tempfile
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget

import crashes
import design as d
import evidence
import history
import problems
import storage
from design import box, btn, label, line, row
from journal import entries, read_log, span
from library import NEXUS, VERSION, dump, folder_digest, nxid, release_order

SHOWN = 3
# How long before a crash an update still counts, without a good session to go by.
RECENT = timedelta(days=14)
KEPT = 200  # Dismissed crash ids to remember. Older ones are forgotten, and their logs are old by then.


def released(version):
    """The version, or nothing for a mod without releases. Those say nothing about what came first."""
    return "" if version.startswith("Local ") else version


class CrashPage:
    def init_crashes(self):
        self.crash = None
        self.cases = {}
        crashes.recall(self.lib.root / "sessions.json")
        self.all_crashes = False
        self.silent = None  # The last session, when the game closed without writing a log.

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

    def sessions(self, limit=40):
        found = crashes.sessions(self.lib.settings.parent, limit, live=self.game_state == "running")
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
                    self.sessions(crashes.KEEP),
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

    def known(self, name):
        """The installed mod that a name from a log belongs to."""
        return crashes.resolve(name, self.lib.folders) or name

    def outcome(self, group, sessions):
        """What happened since the newest crash of a group."""
        return problems.outcome(group, sessions, self.suspect(group[0]), self.lib.title, self.known)

    def changed_after(self, n, crash):
        """Whether any file of the mod is newer than the crash."""
        if n not in self.lib.folders:
            return False
        installed = self.lib.meta.get(n, {}).get("installed_at")
        if isinstance(installed, (int, float)) and installed > crash.when.timestamp():
            return True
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
        return self.crash_when_at(crash.when)

    def crash_when_at(self, when):
        return when.strftime(self.lib.pref("date") + " at %H:%M")

    # Back to the version from before an update

    def updated_before(self, crash):
        """Mods that were updated between the last good session and a crash, as clues with a way back."""
        session, verdict = self.case(crash)
        lib = self.lib
        good = evidence.last_good(session, self.sessions(crashes.KEEP))
        since = good.when if good else crash.when - RECENT
        loaded = set(map(self.known, session.loaded)) or lib.enabled
        names = (
            [verdict.mod]
            if verdict.level == "Likely cause" and verdict.mod
            else [*verdict.suspects, *lib.order]
        )
        # A folder installation preserves source mtimes. Only offer to replace a build
        # Hammer actually installed before this session and can still identify.
        started = crash.when.timestamp() - session.played
        names = [
            n
            for n in dict.fromkeys(names)
            if n in loaded
            and n in lib.folders
            and released(lib.version(n))
            and isinstance(at := lib.meta.get(n, {}).get("installed_at"), (int, float))
            and since.timestamp() <= at <= started
        ]
        if not names:
            return []
        found = {}
        # Newest first, so this goes back one update.
        for path, versions in history.snapshots(lib.root, since, crash.when):
            for n in names:
                old, now = released(str(versions.get(n) or "")), lib.version(n)
                if n not in found and old and release_order(old) < release_order(now):
                    found[n] = path, old
        # Files that are newer than the crash are not what crashed.
        return [
            evidence.Clue(
                "updates",
                f"{lib.title(n)} was updated before this crash",
                f"From {found[n][1]} to {lib.version(n)}"
                + (", after the last session that ended normally." if good else "."),
                back=(n, *found[n]),
            )
            for n in names
            if n in found and self.same_install(n) and not self.changed_after(n, crash)
        ][:3]

    def same_install(self, n):
        digest = self.lib.meta.get(n, {}).get("installed_digest")
        return bool(digest and n in self.lib.folders and folder_digest(self.lib.folders[n]) == digest)

    def return_version(self, n, backup, version):
        """Restore an earlier version. Skipping an update is a separate choice."""
        if not self.clean() or not self.game_closed():
            return
        lib, now = self.lib, self.lib.version(n)
        title = lib.title(n)
        choice = self.decision(
            "Restore earlier version",
            f"Replace {title} {now} with {version} from your backups?",
            [(2, f"Restore and skip {now}", ""), (1, "Restore only", "primary")],
        )
        if not choice or not self.game_closed():
            return
        if not self.same_install(n):
            return self.fail("The installed files have changed. Refresh before restoring a version.")
        before = {n: dict(lib.meta.get(n, {}))}
        with tempfile.TemporaryDirectory() as tmp:
            plan = storage.Plan()
            plan.mods[n] = storage.take(backup, n, Path(tmp))
            saved = plan.install(lib, reason="Downgrade", versions={n: version})
        skipped = ""
        if choice == 2:
            lib.meta[n]["skipped"] = now
            dump(lib.root / "metadata.json", lib.meta)
            skipped = f" Updates will skip {now}."
        self.log("Mods", f"Went back to {title} {version}." + skipped)
        self.reload()
        self.hint(f"{title} is back at {version}." + skipped, lambda: self.take_back(saved, before))

    # The page

    def crash_groups(self, sessions):
        """Crashes still listed under Issues, those with the same problem together."""
        groups = {}
        dismissed = self.dismissed()
        for session in sessions:
            # A game stopped from Hammer has no ending in its log, and that is not a crash.
            if (crash := session.crash) and crash.id not in dismissed and not self.stopped_by_hammer(crash):
                groups.setdefault(problems.key(crash), []).append(crash)
        return groups

    def calm(self, group, sessions):
        """Whether a problem stayed away long enough to stop asking for attention."""
        return problems.outcome(group, sessions).state == "over"

    def crash_count(self):
        """For the sidebar: problems that crashed the game and may do so again."""
        try:
            sessions = self.sessions()
            return sum(not self.calm(g, sessions) for g in self.crash_groups(sessions).values())
        except (OSError, AttributeError):
            return 0

    def crash_section(self):
        sessions = self.sessions()
        groups = list(self.crash_groups(sessions).values())
        total = sum(map(len, groups))
        played = f"{len(sessions)} session{'s' * (len(sessions) != 1)}"
        self.section("Crashes", f"{total} in your last {played}")
        heading = self.stack.takeAt(self.stack.count() - 1).widget()
        heading.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        side = [btn("Play history", lambda: self.go("Play history"), "", "flat")]
        if len(groups) > 1:
            ids = [c.id for group in groups for c in group]
            side.append(btn("Dismiss all", lambda: self.dismiss_all(ids), "", "flat"))
        top = row(heading, *side)
        for w in side:
            top.setAlignment(w, Qt.AlignBottom)
        self.stack.addLayout(top)
        if self.silent:
            self.silent_panel()
        groups.sort(key=lambda g: self.calm(g, sessions))  # What may happen again comes first.
        shown = groups[: None if self.all_crashes else SHOWN]
        for group in shown:
            self.crash_panel(group, sessions)
        if hidden := len(groups) - len(shown):
            more = btn(f"Show {hidden} more", self.show_crashes, "down")
            self.stack.addLayout(row(None, more, None))

    def no_crashes(self):
        count = len(self.sessions())
        text = f"Checked your last {count} session{'s' * (count != 1)}." if count else "No game logs yet."
        self.panel("No crashes found", text, [], "check")

    def show_crashes(self):
        self.all_crashes = True
        self.redraw()

    def dismiss_all(self, ids):
        text = "Remove every crash from this list? The game's logs stay, and new crashes still show up."
        if self.confirm("Dismiss all crashes", text, "Dismiss all"):
            self.dismiss(ids)

    def crash_panel(self, group, sessions):
        """One problem in one line. The reasons are in its details."""
        crash = group[0]
        verdict = self.case(crash)[1]
        n = verdict.mod
        named = crash.kind in ("mod", "hint")
        name = verdict.title if named else problems.describe(crash)[0]
        since = self.outcome(group, sessions)
        over = since.state == "over"
        parts = []
        if n and not named:
            sure = "is the likely cause" if verdict.level == "Likely cause" else "may be the cause"
            parts.append(f"{verdict.title} {sure}.")
        day = crash.when.strftime(self.lib.pref("date"))
        parts.append(f"{len(group)} crashes, last on {day}." if len(group) > 1 else f"Once, on {day}.")
        if not over:
            status = self.crash_status(crash)
            parts += [since.short, status[0] + "." if status else ""]
        if over:
            actions = [d.badge("Not seen lately", "badgeQuiet")]
        else:
            actions = [d.badge(verdict.level, self.level_style(verdict.level))]
        likely = verdict.level == "Likely cause" and not over
        if n in self.lib.enabled and likely and not self.changed_after(n, crash):
            actions.append(btn("Disable", lambda: self.disable_now(n), "power"))
        actions.append(btn("Details", lambda: self.crash_report(crash)))
        ids = [c.id for c in group]
        actions.append(btn("", lambda: self.dismiss(ids), "close", "flat", "Dismiss"))
        self.panel(
            name,
            " ".join(filter(None, parts)),
            actions,
            "bug",
            "quiet" if over else "bad" if likely else "warn",
        )

    # The game closed and left no log

    def silent_line(self):
        found = self.silent["clues"]
        if found:
            return found[0].title + ". " + found[0].text
        return f"It ran for {span(self.silent['played'])}, and the cause is not known"

    def silent_panel(self):
        steps = " ".join(dict.fromkeys(self.silent["steps"])) or (
            "If it happens again, launch vanilla once to see whether a mod is involved."
        )
        self.panel(
            "Darktide closed without a log",
            self.silent_line().rstrip(".") + ". " + steps,
            [
                btn("Launch vanilla", lambda: self.launch(False), "gamepad"),
                btn("", self.dismiss_silent, "close", "flat", "Dismiss"),
            ],
            "bug",
            "warn",
        )

    def dismiss_silent(self):
        self.silent = None
        self.show_banner()
        if self.page == "Issues" and not self.steps:
            self.redraw()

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
            if clue.back:
                version = clue.back[2]
                caption = f"Go back to {version}" if len(version) < 12 else "Go back"
                item.addWidget(
                    btn(caption, lambda b=clue.back: choose(b), "undo", tip="Restores it from your backups"),
                    0,
                    Qt.AlignVCenter,
                )
            elif clue.mod in self.lib.enabled and clue.mod != main:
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

        def choose(what):
            """Turn off a mod, or go back to an earlier version of one."""
            chosen.append(what)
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
        # What mods wrote last says little about the cause, so it goes with the technical details.
        clues = [c for c in verdict.clues if c.title != evidence.LAST_MESSAGES]
        if updated := self.updated_before(crash):
            told = tuple(f"Updated {self.lib.title(c.back[0])}," for c in updated)
            for i, clue in enumerate(clues):
                if clue.title == evidence.CHANGED:
                    rest = [s for s in clue.text.splitlines() if not s.startswith(told)]
                    clues[i] = replace(clue, text="\n".join(rest))
            clues = [*updated, *(c for c in clues if c.text)]
        if found := problems.area(crash):
            clues.insert(0, evidence.Clue("gamepad", *found[1:]))
        same = [
            s for s in self.sessions(crashes.KEEP) if s.crash and problems.key(s.crash) == problems.key(crash)
        ]
        since = self.outcome([s.crash for s in same] or [crash], self.sessions(crashes.KEEP))
        if since.text and not any(c.title == "The mod has worked since" for c in clues):
            clues.append(evidence.Clue("clock", "Since then", since.text))
        if status := self.crash_status(crash):
            clues.append(evidence.Clue("info", *status))
        if clues:
            l.addWidget(label("What Hammer found", "head"))
            l.addWidget(self.clue_rows(clues, verdict.mod, choose))
        if verdict.steps:
            l.addWidget(label("What to try", "head"))
            for step in dict.fromkeys(verdict.steps):
                l.addLayout(self.step_row(step))
        tip = "Read it through before you post it"
        copy = btn("Copy report", lambda: self.copy_report(crash, copy), "copy", tip=tip)
        extra = row(copy, btn("Open log", lambda: self.open_path(crash.log), "link"), None)
        l.addLayout(extra)
        parts = [(c.title, c.text) for c in verdict.clues if c.title == evidence.LAST_MESSAGES]
        details = "\n\n".join(f"{name}\n{text}" for name, text in [*parts, *evidence.technical(session)])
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
        if n in self.lib.folders and nxid(self.lib.info(n).get("url")):
            tip = "Copies the report and opens the mod's bug page on Nexus, where you can paste it"
            buttons += [
                btn("Check for updates", lambda: (dlg.accept(), self.check_updates([n])), "refresh"),
                btn("Report to author", lambda: self.report_to_author(crash), "bug", tip=tip),
            ]
        if n in self.lib.enabled:
            main = likely and not self.changed_after(n, crash)
            style = "primary" if main else ""
            buttons.append(btn("Disable", lambda: choose(n), "power", style, "Disable " + title))
        if crash.kind == "loader":
            buttons.append(btn("Open Updates", lambda: dlg.finish(3), "updates", "primary"))
        elif not likely:
            buttons.append(btn("Start problem finder", lambda: dlg.finish(2), "target", "primary"))
        l.addLayout(row(None, *buttons))
        result = dlg.exec()
        if self.crash and crash.id == self.crash.id:
            self.dismiss_crash()
        if chosen and isinstance(chosen[0], tuple):
            self.return_version(*chosen[0])
        elif chosen:
            self.disable_now(chosen[0])
        elif result == 2:
            self.start_finder(crash)
        elif result == 3:
            self.go("Updates")

    def step_row(self, text):
        item = box(QHBoxLayout, space=11)
        item.addWidget(d.glyph("right", d.QUIET, 15), 0, Qt.AlignTop)
        item.addWidget(label(text, "", True), 1)
        return item

    def report_to_author(self, crash):
        """Put the report on the clipboard and open the bug page. Posting it stays with the person."""
        n = self.suspect(crash)
        QApplication.clipboard().setText(self.report_text(crash))
        self.web(NEXUS + f"{nxid(self.lib.info(n).get('url'))}?tab=bugs")
        self.hint(
            f"Copied the report. Read it through, then paste it on the bug page of {self.lib.title(n)}."
        )

    def copy_report(self, crash, button):
        QApplication.clipboard().setText(self.report_text(crash))
        button.setText("  Copied")

    def report_text(self, crash):
        lib = self.lib
        session, verdict = self.case(crash)
        loaded = [n for n in lib.order if (n in session.loaded if session.loaded else n in lib.enabled)]
        missing = sorted(n for n in session.loaded if n not in lib.order)
        mods = [f"{lib.title(n)} {lib.version(n)}".strip() for n in loaded] + missing
        known = evidence.player(crash.log)

        def clean(text):
            return evidence.without_player(text, known)

        parts = [
            "Darktide crash report from Hammer " + VERSION,
            "Time: " + self.crash_when(crash),
            "Where: " + evidence.place(session) + ", " + evidence.played(session).lower(),
            "Game version: " + (session.version or "unknown"),
            f"{verdict.level}: {verdict.title}" + (f" ({crash.where})" if crash.where else ""),
            clean(verdict.text),
            "What broke: " + clean(" ".join(problems.describe(crash))),
        ]
        for clue in verdict.clues:
            if clue.title != evidence.LAST_MESSAGES:  # Any mod can write names there.
                parts.append(f"- {clue.title}: " + clean(clue.text.replace("\n", "; ")))
        for name, text in evidence.technical(session, share=True):
            parts += ["", name + ":", clean(text)]
        when = "loaded in that session" if session.loaded else "enabled now"
        parts += ["", f"Mods {when} with their current versions ({len(mods)}): " + ", ".join(mods)]
        return "\n".join(parts)
