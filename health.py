"""Crash help, the problem finder, game status and desktop notifications."""

import shutil
import sys
import time

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

import crashes
import design as d
import desktop
import storage
from design import box, btn, label, row
from finder import Finder, valid
from journal import names, span
from library import VERSION, dump, load, nxid

WATCH = 3000
PATIENCE = 90  # Seconds for Steam to open and start the launcher.


class Health:
    def init_health(self):
        self.game_state = ""  # starting, running or empty
        self.game_since = 0
        self.asked = 0  # When Hammer asked Steam to start the game.
        self.played = False
        self.watched = False
        self.mods_lost = False
        self.crash = None
        self.notices = set()
        state = load(self.lib.root / "finder.json")
        self.finder = Finder(state) if valid(state) else None
        self.watcher = QTimer(self)
        self.watcher.setInterval(WATCH)
        self.watcher.timeout.connect(self.watch_game)

    def start_watching(self):
        self.watch_game()
        self.watched = True
        self.find_crash()
        self.show_banner()
        self.watcher.start()

    # Game status

    def watch_game(self):
        if self.lib.pref("tray") and not self.tray:
            self.set_tray()
        self.follow_game(*desktop.game_session())
        lost = self.patch_lost()
        if lost != self.mods_lost:
            self.mods_lost = lost
            self.show_banner()
            if lost:
                self.log("Problems", "Mods are turned off. A Darktide update usually causes this.")
                self.alert(
                    "notify_game",
                    "Mods are turned off",
                    "A Darktide update usually causes this. Open Hammer to turn them on.",
                )

    def follow_game(self, state, since, failed=False):
        now = time.monotonic()
        if state:
            self.asked = 0
        if state == "running":
            self.played = True
            self.game_since = since
        elif not state:
            self.played = False
            if self.asked and now - self.asked < PATIENCE:
                state = "starting"
            elif self.asked:
                self.asked, failed = 0, True
                self.notify("Steam did not start Darktide. Check Steam for a message.", "Problems")
        elif self.played:
            state = ""  # Steam is still cleaning up after the game.
        before, self.game_state = self.game_state, state
        pace = 1000 if state == "starting" else WATCH
        if self.watcher.interval() != pace:
            self.watcher.setInterval(pace)
        if state == before:
            if state:
                self.status_line.setText(self.game_detail())
            return
        self.show_play()
        if self.tray:
            self.tray.setToolTip("Hammer" + ("   ·   Darktide is " + state if state else ""))
        if state == "running":
            # The game was already there when Hammer opened, so its start is not news.
            self.log(
                "Game", "Darktide " + ("started" if self.watched else "is running") + "   ·   " + self.mode()
            )
        elif before == "running":
            self.log("Game", "Darktide closed   ·   Played for " + span(time.time() - self.game_since))
            # The log is finished a moment after the process ends.
            QTimer.singleShot(1500, self.after_game)
        elif before == "starting" and not state and not failed:
            self.log("Game", "The launcher closed without starting Darktide")

    def mode(self):
        if not self.lib.patched:
            return "Vanilla"
        count = len(self.lib.initial[1])
        return f"Modded, {count} mod{'s' * (count != 1)} on"

    def game_detail(self):
        if self.game_state == "starting":
            return "Waiting for Steam" if self.asked else "Launcher is open"
        return ("Modded" if self.lib.patched else "Vanilla") + "   ·   " + span(time.time() - self.game_since)

    def patch_lost(self):
        """True when the mod patch disappeared without Hammer or the person removing it here."""
        if not self.lib.ready:
            return False
        patched = self.lib.patched
        if patched and not self.lib.config.get("modded"):
            self.config("modded", True)
        return not patched and bool(self.lib.config.get("modded"))

    def after_game(self):
        self.find_crash()
        self.show_banner()
        # A session that ended before writing a log leaves an older crash as the newest one.
        if self.crash and self.crash.when.timestamp() >= self.game_since:
            name = self.suspect(self.crash)
            self.log(
                "Problems",
                "Darktide crashed"
                + (
                    f"   ·   The likely cause is {self.lib.title(name)}" if name else "   ·   No mod is named"
                ),
            )
            self.alert(
                "notify_game",
                "Darktide crashed",
                f"The likely cause is {self.lib.title(name)}." if name else "Open Hammer to see the details.",
            )
        if self.page == "Issues" and not self.steps:
            self.redraw()

    # Notices

    def alert(self, kind, title, text):
        """Use a desktop notification when Hammer is not the window in use. The kind names its setting."""
        if (
            self.isActiveWindow()
            or "--self-test" in sys.argv
            or QApplication.platformName() == "offscreen"
            or not self.lib.pref("notify")
            or (kind and not self.lib.pref(kind))
            or not shutil.which("notify-send")
        ):
            return
        process = QProcess(self)
        env = QProcessEnvironment()
        for key, value in desktop.host_env().items():
            env.insert(key, value)
        process.setProcessEnvironment(env)

        def finished(*_):
            if bytes(process.readAllStandardOutput()).strip() == b"default":
                self.receive_link("")
            self.notices.discard(process)
            process.deleteLater()

        process.finished.connect(finished)
        process.errorOccurred.connect(lambda _: self.notices.discard(process))
        self.notices.add(process)
        process.start(
            "notify-send",
            [
                "--app-name=Hammer",
                f"--icon={d.ASSETS / 'hammer.svg'}",
                "--action=default=Open",
                "--",
                title,
                text,
            ],
        )

    def show_banner(self):
        """One strip below the page header for the thing that needs attention first."""
        while self.banner_stack.count():
            old = self.banner_stack.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.banners.hide()
        if self.page == "Issues":
            return
        if self.finder:
            found = self.finder.phase in ("found", "unclear")
            text = "Ready with a result" if found else f"Test {self.finder.step} of about {self.finder.steps}"
            self.banner(
                "target", "Problem finder", text, [btn("Continue", lambda: self.go("Issues"), "", "primary")]
            )
        elif self.crash:
            name = self.suspect(self.crash)
            self.banner(
                "bug",
                "Darktide crashed",
                f"The likely cause is {self.lib.title(name)}" if name else "Hammer could not name a mod",
                [
                    btn("", self.dismiss_crash, "close", "flat", "Dismiss"),
                    btn("See what happened", lambda: self.crash_report(self.crash), "", "primary"),
                ],
            )
        elif self.mods_lost and self.page != "Game tools":
            self.banner(
                "bolt",
                "Mods are turned off",
                "A Darktide update usually causes this",
                [
                    btn("", self.keep_vanilla, "close", "flat", "Keep mods off"),
                    btn("Turn mods on", lambda: self.change_patch(True), "", "primary"),
                ],
            )

    def banner(self, key, title, text, actions):
        frame = QWidget()
        frame.setObjectName("banner")
        frame.setAttribute(Qt.WA_StyledBackground)
        content = box(QHBoxLayout, frame, (14, 9, 10, 9), 11)
        content.addWidget(d.glyph(key, d.ACCENT, 18))
        content.addWidget(label(title, "head"))
        content.addWidget(d.Elided(text), 1)
        for w in actions:
            content.addWidget(w)
        self.banner_stack.addWidget(frame)
        self.banners.show()

    def keep_vanilla(self):
        self.log("Game", "Kept mods off")
        self.config("modded", False)
        self.mods_lost = False
        self.show_banner()

    # Crashes

    def find_crash(self):
        found = crashes.latest(self.lib.settings.parent)
        self.crash = found if found and found.id != self.lib.config.get("crash_seen") else None

    def dismiss_crash(self):
        if self.crash:
            self.config("crash_seen", self.crash.id)
            self.crash = None
            self.show_banner()

    def suspect(self, crash):
        return crashes.resolve(crash.suspect, self.lib.folders) or crash.suspect

    def changed_after(self, n, crash):
        """Whether any file of the mod is newer than the crash."""
        if n not in self.lib.folders:
            return False
        try:
            return any(p.stat().st_mtime > crash.when.timestamp() for p in storage.walk(self.lib.folders[n]))
        except (OSError, ValueError):
            return False

    def crash_title(self, crash):
        return {
            "loader": "Mod loader failed to start",
            "script": "Script error in the game",
            "engine": "Engine error",
        }.get(crash.kind) or self.lib.title(self.suspect(crash))

    def crash_status(self, crash):
        n = self.suspect(crash)
        if crash.kind not in ("mod", "hint"):
            return ""
        if n not in self.lib.folders:
            return "No longer installed"
        if self.changed_after(n, crash):
            return "Changed since the crash, so it may be fixed"
        return "Still enabled" if n in self.lib.enabled else "Disabled"

    def crash_when(self, crash):
        return crash.when.strftime(self.lib.pref("date") + " at %H:%M")

    def crash_section(self):
        self.section("Crashes")
        groups = {}
        for crash in crashes.history(self.lib.settings.parent):
            groups.setdefault((crash.kind, crash.suspect, crash.where or crash.error), []).append(crash)
        if not groups:
            self.panel("No crashes found", "Checked your last 40 game sessions.", [], "check")
        for group in list(groups.values())[:3]:
            crash = group[0]
            n = self.suspect(crash)
            times = f"{len(group)} crashes, last on " if len(group) > 1 else "Crashed on "
            details = [times + self.crash_when(crash), self.crash_status(crash)]
            actions = []
            if n in self.lib.enabled and not self.changed_after(n, crash):
                actions.append(btn("Disable", lambda n=n: self.disable_now(n), "power"))
            actions.append(btn("Details", lambda c=crash: self.crash_report(c)))
            self.panel(self.crash_title(crash), "   ·   ".join(filter(None, details)), actions, "bug")

    def crash_error(self, crash):
        if crash.error or not crash.stack:
            return crash.error
        called = crash.stack[0].rpartition("in function ")[2]
        return f"The game stopped inside {called}, without an error message"

    def crash_report(self, crash):
        n = self.suspect(crash)
        title = self.lib.title(n) if n else ""
        explanation = {
            "mod": f"{title} is the first mod in the error trail, so it is the likely cause. "
            "A game update or another mod can also make it fail.",
            "hint": f"The crash itself names no mod, but {title} reported an error in the seconds before it.",
            "loader": "The mod loader stopped before any mod was loaded. It is usually outdated for the "
            "current game version. Update Darktide Mod Loader and Darktide Mod Framework.",
            "script": "A game script failed and the log names no mod. A mod can still be behind it. "
            "The problem finder can tell you by testing.",
            "engine": "The game engine stopped without any script details. Mods that change visuals, shader "
            "caches, graphics drivers or the game itself can cause this.",
        }[crash.kind]
        dlg, l = self.dialog("Crash details", 640)
        l.addWidget(label(self.crash_title(crash), "sheetTitle", True))
        status = self.crash_status(crash)
        l.addWidget(label("   ·   ".join(filter(None, [self.crash_when(crash), status])), "muted", True))
        l.addWidget(label(explanation, "", True))
        for caption, value in [
            ("Location", crash.where),
            ("Also involved", ", ".join(self.lib.title(x) for x in crash.mods[1:])),
            ("Error", self.crash_error(crash)),
        ]:
            if value:
                l.addWidget(label(caption, "muted"))
                text = label(value, "", True)
                text.setTextInteractionFlags(Qt.TextSelectableByMouse)
                l.addWidget(text)
        if crash.stack:
            l.addWidget(label("Script trail, newest first", "muted"))
            trail = QPlainTextEdit()
            trail.setReadOnly(True)
            trail.setLineWrapMode(QPlainTextEdit.NoWrap)
            trail.setPlainText("\n".join(crash.stack))
            trail.setMinimumHeight(170)
            l.addWidget(trail, 1)
        copy = btn("Copy report", lambda: self.copy_report(crash, copy), "copy")
        extra = row(copy, btn("Open log", lambda: self.open_path(crash.log), "link"), None)
        if n in self.lib.folders and nxid(self.lib.info(n).get("url")):
            extra.addWidget(
                btn("Check for updates", lambda: (dlg.accept(), self.check_updates([n])), "refresh")
            )
        l.addLayout(extra)
        buttons = [btn("Close", dlg.reject)]
        if crash.kind == "loader":
            buttons.append(btn("Open Updates", lambda: dlg.finish(3), "updates", "primary"))
        elif n in self.lib.enabled:
            buttons.append(
                btn(
                    "Disable " + title,
                    lambda: dlg.finish(1),
                    "power",
                    "" if self.changed_after(n, crash) else "primary",
                )
            )
        elif not n:
            buttons.append(btn("Start problem finder", lambda: dlg.finish(2), "target", "primary"))
        l.addLayout(row(None, *buttons))
        result = dlg.exec()
        if self.crash and crash.id == self.crash.id:
            self.dismiss_crash()
        if result == 1:
            self.disable_now(n)
        elif result == 2:
            self.start_finder()
        elif result == 3:
            self.go("Updates")

    def copy_report(self, crash, button):
        lib = self.lib
        mods = [f"{lib.title(n)} {lib.version(n)}".strip() for n in lib.order if n in lib.enabled]
        QApplication.clipboard().setText(
            "\n".join(
                [
                    "Darktide crash report from Hammer " + VERSION,
                    "Time: " + self.crash_when(crash),
                    "Likely cause: " + self.crash_title(crash) + (f" ({crash.where})" if crash.where else ""),
                    "Error: " + (self.crash_error(crash) or "none recorded"),
                    "",
                    *crash.stack,
                    "",
                    f"Enabled mods now ({len(mods)}): " + ", ".join(mods),
                ]
            )
        )
        button.setText("  Copied")

    def dependents(self, names):
        """Enabled mods that need one of the given mods."""
        return sorted(
            {
                b
                for a, b, url in self.lib.edges()
                if a in names and url is not None and b in self.lib.enabled and b not in names
            }
        )

    def disable_now(self, n):
        """Turn off one mod, and anything that cannot work without it, in the saved load order."""
        if not self.clean() or not self.game_closed():
            return
        names = {n}
        while more := set(self.dependents(names)):
            names |= more
        self.lib.enabled -= names
        if self.apply():
            others = len(names) - 1
            self.hint(
                f"Disabled {self.lib.title(n)}"
                + (
                    f" and {others} mod{'s' * (others > 1)} that need{'s' * (others == 1)} it"
                    if others
                    else ""
                )
            )
        else:
            self.undo()

    # Problem finder

    def needs(self):
        result = {}
        for a, b, url in self.lib.edges():
            if url is not None and a in self.lib.order:
                result.setdefault(b, []).append(a)
        return result

    def start_finder(self):
        if self.finder:
            return self.go("Issues")
        if not self.clean():
            return
        count = len(self.lib.enabled)
        if count < 2:
            return self.hint("Enable at least two mods first")
        finder = Finder.start(self.lib.order, self.lib.enabled, self.needs())
        if self.confirm(
            "Problem finder",
            f"Hammer turns off part of your {count} enabled mods, and you check in the game whether the problem is "
            f"still there. About {finder.steps} tests find the mod.\n\nYour current setup is saved and comes back "
            "when you finish or stop.",
            "Start",
        ):
            self.run_test(finder)

    def run_test(self, finder):
        """Write the mods for the current test, then remember the progress."""
        if not self.game_closed():
            return
        self.lib.enabled = set(finder.testing) & set(self.lib.order)
        if not self.apply():
            return self.undo()
        self.finder = finder
        dump(self.lib.root / "finder.json", finder.state)
        suspects = names(self.lib.title(n) for n in finder.suspects)
        self.log(
            "Mods",
            "Problem finder   ·   "
            + {
                "found": "Found " + suspects,
                "unclear": "No single mod explains the problem",
            }.get(finder.phase, f"Test {finder.step} with {len(finder.testing)} mods on"),
        )
        self.go("Issues")

    def finder_answer(self, broken):
        if not self.clean():
            return
        if self.lib.enabled != set(self.finder.testing) & set(self.lib.order):
            self.run_test(self.finder)
            return self.hint(
                "The enabled mods had changed, so Hammer set up this test again. Run it once more."
            )
        import copy

        finder = Finder(copy.deepcopy(self.finder.state))
        finder.answer(broken)
        self.log("Mods", "Problem finder   ·   Answered " + ("still broken" if broken else "problem gone"))
        self.run_test(finder)

    def stop_finder(self, keep_off=()):
        """Bring back the original setup, optionally without the mods that were found."""
        if not self.clean() or not self.game_closed():
            return
        original = set(self.finder.original)
        added = self.lib.enabled - original
        self.lib.enabled = (original | added) & set(self.lib.order) - set(keep_off)
        if not self.apply():
            return self.undo()
        self.finder = None
        (self.lib.root / "finder.json").unlink(missing_ok=True)
        self.redraw()
        self.notify(
            "Problem finder ended. Restored your setup" + (" without the problem mod." if keep_off else "."),
            "Mods",
        )

    def finder_section(self):
        self.section("Problem finder")
        finder = self.finder
        if not finder:
            return self.panel(
                "Find a problem mod",
                "For crashes and bugs that name no mod. Hammer turns mods off in steps while you check the game.",
                [btn("Start", self.start_finder, "target")],
                "target",
            )
        frame = QWidget()
        frame.setObjectName("banner")
        frame.setAttribute(Qt.WA_StyledBackground)
        content = box(QVBoxLayout, frame, 18, 12)
        names = [self.lib.title(n) for n in finder.suspects]
        stop = btn("Stop and restore", self.stop_finder, "undo")
        if finder.phase == "found":
            off = set().union(*(finder.dependents(n) for n in finder.suspects))
            content.addWidget(label("Found   ·   " + ", ".join(names), "sheetTitle", True))
            text = "The problem went away without it."
            if len(off) > len(names):
                text += " Mods that need it will stay off too."
            content.addWidget(label(text, "", True))
            content.addLayout(
                row(
                    btn("Keep it off, restore the rest", lambda: self.stop_finder(off), "check", "primary"),
                    btn("Restore everything", self.stop_finder, "undo"),
                    btn("Details", lambda: self.show_mod(finder.suspects[0])),
                    None,
                )
            )
        elif finder.phase == "unclear":
            content.addWidget(label("No single mod explains it", "sheetTitle", True))
            content.addWidget(
                label(
                    f"The problem stayed with {', '.join(names)} turned off. Several mods can be involved, or the game "
                    "itself. Use Launch vanilla to check without any mods.",
                    "",
                    True,
                )
            )
            content.addLayout(row(btn("Restore my setup", self.stop_finder, "undo", "primary"), None))
        else:
            heading = row(label(f"Test {finder.step} of about {finder.steps}", "sheetTitle"), None, stop)
            content.addLayout(heading)
            content.addWidget(
                label(
                    f"{len(finder.testing)} of {len(finder.original)} mods are on. {len(names)} "
                    f"suspect{'s' * (len(names) != 1)} left."
                    + (
                        f" This last test checks that the problem is gone without {names[0]}."
                        if finder.phase == "confirm"
                        else ""
                    ),
                    "",
                    True,
                )
            )
            content.addWidget(
                label(
                    "Launch the game, do what caused the problem, close the game and answer here.",
                    "muted",
                    True,
                )
            )
            content.addLayout(
                row(
                    btn("Launch test", lambda: self.launch(True), "play", "primary"),
                    None,
                    btn("Still broken", lambda: self.finder_answer(True), "bug"),
                    btn("Problem gone", lambda: self.finder_answer(False), "check"),
                )
            )
        self.stack.addWidget(frame)

    # Requirements

    def missing_requirements(self, names, listed=None):
        """Mods that the given mods need but that are not installed, as {(name, url): wanted by}."""
        lib = self.lib
        missing = {}
        for a, b, url in lib.edges():
            if b in names and url is not None and a not in lib.folders:
                missing.setdefault(a, [lib.title(a), nxid(url), "", []])[3].append(lib.title(b))
        for b, needed in (listed or {}).items():
            for mid, name, note in needed:
                folder = self.by_id(mid)
                if b in names and folder not in lib.folders:
                    entry = missing.setdefault(folder, [name, mid, note, []])
                    if lib.title(b) not in entry[3]:
                        entry[3].append(lib.title(b))
        return missing

    def offer_requirements(self, names, listed=None):
        missing = self.missing_requirements(names, listed)
        if not missing:
            return
        dlg, l = self.dialog("Missing requirements", 560)
        l.addWidget(label("These mods are needed but not installed.", "", True))
        chosen = []
        for folder, (name, mid, note, wanted) in missing.items():
            frame = QWidget()
            frame.setObjectName("panel")
            content = box(QHBoxLayout, frame, (16, 12, 12, 12), 12)
            text = box(QVBoxLayout, space=3)
            text.addWidget(label(name, "head", True))
            text.addWidget(
                label("Needed by " + ", ".join(wanted) + (f"   ·   {note}" if note else ""), "muted", True)
            )
            content.addLayout(text, 1)
            if mid:
                content.addWidget(
                    btn(
                        "Get",
                        lambda f=folder, m=mid: (chosen.append((f, m)), dlg.accept()),
                        "download",
                        "primary",
                    )
                )
            l.addWidget(frame)
        l.addLayout(row(None, btn("Later", dlg.reject)))
        if dlg.exec() and chosen:
            self.get_files(*chosen[0])

    # Page

    def issues_page(self):
        self.title.addWidget(btn("Refresh", self.reload, "refresh"))
        if any(i.kind == "Dependency" and i.target in self.lib.order for i in self.problems):
            self.title.addWidget(btn("Enable requirements", self.fix_dependencies, "layers"))
        self.title.addWidget(btn("Auto-sort", self.autosort, "order", "primary"))
        if self.finder:
            self.finder_section()
        self.section("Setup checks")
        if not self.problems:
            self.panel(
                "No issues detected",
                f"Checked {len(self.lib.order)} mods against local rules. Runtime compatibility still depends on the game build.",
                [],
                key="check",
            )
        for issue in self.problems:
            n, k, t = issue.name, issue.kind, issue.target
            actions = []
            if k == "Folder" and t:
                actions = [btn("Repair", lambda n=n, t=t: self.repair(n, t))]
            elif k in ("Missing", "Order"):
                actions = [btn("Clean order", lambda: self.apply(True))]
            elif k == "Dependency":
                if t in self.lib.order:
                    actions = [btn("Enable", lambda t=t: self.toggle([t], True))]
                elif mid := nxid(issue.url or self.lib.info(t).get("url")):
                    actions = [btn("Get", lambda t=t, m=mid: self.get_files(t, m), "download")]
                elif issue.url:
                    actions = [btn("Website", lambda url=issue.url: self.web(url), "link")]
            elif k == "Core":
                actions = [btn("Game tools", lambda: self.go("Game tools"))]
            if k in ("Obsolete", "Conflict", "Dependency") and n in self.lib.enabled:
                actions.append(btn("Disable", lambda n=n: self.toggle([n], False)))
            if n in self.lib.broken:
                actions.append(btn("Remove", lambda n=n: self.remove([n]), "trash", "danger"))
            if n in self.lib.order:
                actions.append(btn("Details", lambda n=n: self.details(n)))
            self.panel(k + ("   ·   " + self.lib.title(n) if n else ""), issue.message, actions, key="issues")
        self.crash_section()
        if not self.finder:
            self.finder_section()
