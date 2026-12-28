# SPDX-License-Identifier: GPL-3.0-or-later
"""Crash help, the problem finder, game status and desktop notifications."""

import shutil
import sys
import time
from datetime import datetime

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

import crashes
import design as d
import desktop
import evidence
import overlap
import problems
from design import box, btn, label, row
from finder import Finder, valid
from journal import names, span
from library import CORE, IGNORABLE, dump, issue_key, load, nxid

WATCH = 3000
PATIENCE = 90  # Seconds for Steam to open and start the launcher.
# The launcher exits a moment before the game appears. Nothing running for this long means it really closed.
HANDOVER = 20
# Darktide starts a second copy of itself and ends the first one. A copy that ends this soon is that.
RESTART = 30


class Health:
    overlap_cache = (None, [])

    def init_health(self):
        self.game_state = ""  # starting, running or empty
        self.game_since = 0
        self.asked = 0  # When Hammer asked Steam to start the game.
        self.handover = 0  # When the launcher disappeared, while the game may still be on its way.
        self.played = False
        self.second_copy = False  # The first copy of the game ended and the second one is on its way.
        self.watched = False
        self.mods_lost = False
        self.init_crashes()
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
        self.watch_downloads()  # Shows the banner as well.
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
            self.asked = self.handover = 0
        if state == "running":
            self.played = True
            self.game_since = since
        elif not state:
            self.played = False
            if self.asked and now - self.asked < PATIENCE:
                state = "starting"
            elif self.asked:
                self.asked, failed = 0, True
                self.notify("Darktide has not started yet. Check Steam for a message.", "Problems")
            elif self.game_state == "starting" and not failed:
                self.handover = self.handover or now
                if now - self.handover < HANDOVER:
                    state = "starting"
        elif self.played:
            if time.time() - self.game_since < RESTART:
                self.second_copy = True
            else:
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
            self.tray.setToolTip("Hammer" + (": Darktide is " + state if state else ""))
        if state == "running":
            # The game was already there when Hammer opened, so its start is not news.
            if not self.second_copy:
                self.log(
                    "Game",
                    "Darktide " + ("started" if self.watched else "is running") + "   ·   " + self.mode(),
                )
                if self.watched:
                    self.record_setup()
            self.second_copy = False
        elif state == "starting" and self.second_copy:
            pass  # The second copy is still starting.
        elif before == "running":
            self.log("Game", "Darktide closed   ·   Played for " + span(time.time() - self.game_since))
            # The log is finished a moment after the process ends.
            QTimer.singleShot(1500, self.after_game)
        elif before == "starting" and not state and not failed:
            self.handover = 0
            if self.second_copy:
                self.second_copy = False
                self.log("Game", "Darktide closed   ·   Played for " + span(time.time() - self.game_since))
                QTimer.singleShot(1500, self.after_game)
            else:
                self.log("Game", "The launcher closed without starting Darktide")

    def mode(self):
        if not self.lib.patched:
            return "Vanilla"
        count = len(self.lib.initial[1])
        return f"Modded, {count} mod{'s' * (count != 1)} on"

    def game_detail(self):
        if self.game_state == "starting":
            return (
                "Waiting for Steam"
                if self.asked
                else "Waiting for the game"
                if self.handover
                else "Launcher is open"
            )
        mode, passed = "Modded" if self.lib.patched else "Vanilla", time.time() - self.game_since
        return f"{mode} for {span(passed)}" if passed >= 60 else mode + ", just started"

    def patch_lost(self):
        """True when the mod patch disappeared without Hammer or the person removing it here."""
        if not self.lib.ready:
            return False
        patched = self.lib.patched
        if patched and not self.lib.config.get("modded"):
            self.config("modded", True)
        return not patched and bool(self.lib.config.get("modded"))

    def left_no_log(self):
        """Whether the session that just ended wrote nothing. Without older logs Hammer may look in the wrong
        place, so that says nothing."""
        found = crashes.logs(self.lib.settings.parent)
        if not found or not self.game_since:
            return False
        try:
            return all(p.stat().st_mtime < self.game_since for p in found[:3])
        except OSError:
            return False

    def after_game(self):
        self.cases.clear()  # The session that just ended can change what older crashes look like.
        self.silent = None
        stopped = any(t >= self.game_since for t in self.lib.config.get("stops", []) if isinstance(t, float))
        if not stopped and self.left_no_log():
            now = datetime.now().astimezone()
            clues, steps = evidence.system_clues(evidence.system_lines(now))
            played = max(0, time.time() - self.game_since)
            self.silent = {"when": now, "played": played, "clues": clues, "steps": steps}
        self.find_crash()
        self.show_banner()
        # A session that ended before writing a log leaves an older crash as the newest one.
        if self.crash and self.crash.when.timestamp() >= self.game_since:
            found = self.crash_line(self.crash)
            self.log("Problems", "Darktide crashed   ·   " + found)
            self.alert("notify_game", "Darktide crashed", found + ". Open Hammer to see why.")
        elif (
            (last := crashes.latest(self.lib.settings.parent))
            and last.kind == "frozen"
            and last.when.timestamp() >= self.game_since
            and not self.stopped_by_hammer(last)
        ):
            self.log("Problems", "Darktide stopped without an ending   ·   Details are in Issues")
        elif self.silent:
            self.log("Problems", "Darktide closed without a log   ·   " + self.silent_line())
            self.alert("notify_game", "Darktide closed without a log", self.silent_line() + ".")
        if self.page in ("Issues", "Play history") and not self.steps:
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
        self.send_notice(["--action=default=Open", "--", title, text])

    def send_notice(self, arguments):
        process = QProcess(self)
        env = QProcessEnvironment()
        for key, value in desktop.host_env().items():
            env.insert(key, value)
        process.setProcessEnvironment(env)

        def finished(code, _):
            if code and arguments[0] != "--":  # Older versions of notify-send know no actions.
                self.send_notice(arguments[1:])
            if bytes(process.readAllStandardOutput()).strip() == b"default":
                self.receive_link("")
            self.notices.discard(process)
            process.deleteLater()

        process.finished.connect(finished)
        process.errorOccurred.connect(lambda _: self.notices.discard(process))
        self.notices.add(process)
        process.start(
            "notify-send",
            ["--app-name=Hammer", f"--icon={d.ASSETS / 'hammer.svg'}", *arguments],
        )

    def end_notices(self):
        """Stop waiting for clicks on notifications. Destroying the window would report each one as finished."""
        for process in self.notices:
            process.blockSignals(True)
            process.kill()
            process.waitForFinished(200)
        self.notices.clear()

    def show_banner(self):
        """One strip below the page header for the thing that needs attention first."""
        while self.banner_stack.count():
            old = self.banner_stack.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.banners.hide()
        if self.page == "Issues":
            return
        if self.lib.errors:
            self.banner(
                "issues",
                "Damaged file",
                self.lib.errors[0],
                [
                    btn("", self.dismiss_errors, "close", "flat", "Dismiss"),
                    btn("Open folder", lambda: self.open_dir(self.lib.root), "", "primary"),
                ],
            )
        elif self.finder:
            found = self.finder.phase in ("found", "unclear")
            text = "Ready with a result" if found else f"Test {self.finder.step} of about {self.finder.steps}"
            if not found and self.test_result()[1]:
                text += ", played and ready for your answer"
            self.banner(
                "target", "Problem finder", text, [btn("Continue", lambda: self.go("Issues"), "", "primary")]
            )
        elif self.crash:
            self.banner(
                "bug",
                "Darktide crashed",
                self.crash_line(self.crash),
                [
                    btn("", self.dismiss_crash, "close", "flat", "Dismiss"),
                    btn("See what happened", lambda: self.crash_report(self.crash), "", "primary"),
                ],
                "bad",
            )
        elif self.silent:
            self.banner(
                "bug",
                "Darktide closed without a log",
                self.silent_line(),
                [
                    btn("", self.dismiss_silent, "close", "flat", "Dismiss"),
                    btn("What to try", lambda: self.go("Issues"), "", "primary"),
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
        elif self.page not in ("Updates", "Game tools") and (missing := self.missing_core()):
            name = CORE[missing][0]
            self.banner(
                "issues",
                name + " is missing",
                "Mods can't load without it",
                [btn("Install", lambda: self.get_files(missing, CORE[missing][1]), "download", "primary")],
            )
        elif self.arrivals:
            self.arrival_banner()

    def dismiss_errors(self):
        self.lib.errors.clear()
        self.show_banner()

    def missing_core(self):
        """The first required component that is not installed, once the game folder is known."""
        if not self.lib.ready:
            return ""
        return next((n for n in CORE if not self.lib.core_installed(n)), "")

    def banner(self, key, title, text, actions, tone="warn"):
        frame = QWidget()
        frame.setObjectName("banner")
        frame.setAttribute(Qt.WA_StyledBackground)
        content = box(QHBoxLayout, frame, (14, 9, 10, 9), 8)
        content.addWidget(d.glyph(key, d.tone(tone), 18))
        content.addWidget(d.Folding(title))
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

    # Turning mods off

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
            self.discard()

    # Problem finder

    def needs(self):
        result = {}
        for a, b, url in self.lib.edges():
            if url is not None and a in self.lib.order:
                result.setdefault(b, []).append(a)
        return result

    def finder_busy(self):
        """Profiles and backups change which mods are on, and a running search has turned some of them off."""
        if self.finder:
            self.fail("Finish or stop the problem finder in Issues first. It has turned some mods off.")
        return bool(self.finder)

    def start_finder(self, crash=None):
        if self.finder:
            return self.go("Issues")
        if not self.clean():
            return
        count = len(self.lib.enabled)
        if count < 2:
            return self.hint("Enable at least two mods first")
        text = (
            f"Hammer turns off part of your {count} mods, and you check whether the problem is still there."
            "{}\n\nYour setup comes back when you finish or stop."
        )
        if not crash and (crash := self.open_crash()):
            answer = self.decision(
                "Problem finder",
                f"Look for the cause of this crash, or of another problem?\n\n{self.problem_name(crash)}, last on "
                f"{self.crash_when(crash)}.",
                [(1, "Another problem", ""), (2, "This crash", "primary")],
            )
            if not answer:
                return
            crash = crash if answer == 2 else None
        likely = self.case(crash)[1].suspects if crash else []
        target = str(problems.key(crash)) if crash else None
        finder = Finder.start(self.lib.order, self.lib.enabled, self.needs(), likely, target)
        more = f" About {finder.steps} tests find the mod."
        if first := next((n for n in likely if n in self.lib.enabled), ""):
            more += f" The first one checks {self.lib.title(first)}, the likeliest."
        if self.confirm("Problem finder", text.format(more), "Start"):
            self.run_test(finder)

    def open_crash(self):
        """The newest crash that is still a problem."""
        sessions = self.sessions()
        groups = self.crash_groups(sessions).values()
        return next((g[0] for g in groups if g[0].kind != "loader" and not self.calm(g, sessions)), None)

    def problem_name(self, crash):
        if crash.kind in ("mod", "hint"):
            return "A crash in " + self.lib.title(self.known(crash.suspect))
        return problems.describe(crash)[0]

    def test_result(self):
        """What the game's log says about the current test, as (answer, sentence). The answer is None when the
        log does not settle it, and the sentence is empty before the game was started."""
        finder = self.finder
        since = finder.state.get("since") or 0
        # When this test ran before, if its answer was taken back.
        start, end = finder.state.get("played") or (0, 0)
        found = next(
            (
                s
                for s in self.sessions()
                if (s.when.timestamp() > since or start < s.when.timestamp() <= end)
                and s.loaded
                and set(map(self.known, s.loaded)) <= set(finder.testing)
            ),
            None,
        )
        if not found:
            return None, ""
        target, crash = finder.state.get("target"), found.crash
        where = evidence.place(found)
        where, played = where[0].lower() + where[1:], span(found.played)
        if crash and self.stopped_by_hammer(crash):
            return None, f"You stopped the game after {played}, so its log does not say how the test went."
        if crash and target and str(problems.key(crash)) == target:
            return True, f"Darktide crashed the same way again, {where} after {played}."
        if crash:
            name = self.problem_name(crash)
            return None, f"Darktide crashed after {played}, {where}. The crash was: {name}."
        ended = f"Darktide closed normally after {played}"
        if not target:
            return None, ended + "."
        # Without the crash, the test only counts when the game got as far as it did before.
        before = [s for s in self.sessions(crashes.KEEP) if s.crash and str(problems.key(s.crash)) == target]
        if any(map(problems.in_mission, before)) and not problems.in_mission(found):
            return None, ended + ", but without a mission. The crash happens in missions."
        times = sorted(s.played for s in before)
        usual = times[len(times) * 3 // 4] if times else 0
        if found.played <= usual:
            return None, f"{ended}. Most of these crashes came within {span(usual)}, so play a little longer."
        return False, f"{ended}, and most of these crashes came within {span(usual)}."

    def run_test(self, finder):
        """Write the mods for the current test, then remember the progress."""
        if not self.game_closed():
            return
        self.lib.enabled = set(finder.testing) & set(self.lib.order)
        if not self.apply():
            return self.discard()
        finder.state["since"] = time.time()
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

    def take_back_answer(self):
        """Set up the test before the last answer again."""
        import copy

        if not self.clean():
            return
        finder = Finder(copy.deepcopy(self.finder.state))
        finder.take_back()
        self.log("Mods", "Problem finder   ·   Took back the last answer")
        self.run_test(finder)

    def stop_finder(self, keep_off=()):
        """Bring back the original setup, optionally without the mods that were found."""
        if not self.clean() or not self.game_closed():
            return
        original = set(self.finder.original)
        added = self.lib.enabled - original
        self.lib.enabled = (original | added) & set(self.lib.order) - set(keep_off)
        if not self.apply():
            return self.discard()
        self.finder = None
        (self.lib.root / "finder.json").unlink(missing_ok=True)
        self.redraw()
        self.notify(
            "Problem finder ended. Restored your setup" + (" without the problem mod." if keep_off else "."),
            "Mods",
        )

    def finder_section(self):
        finder = self.finder
        if not finder:
            return self.panel(
                "Find a problem mod",
                "Hammer turns mods off in steps while you check the game.",
                [btn("Start", self.start_finder, "target")],
                "target",
            )
        self.section("Problem finder")
        frame = QWidget()
        frame.setObjectName("banner")
        frame.setAttribute(Qt.WA_StyledBackground)
        content = box(QVBoxLayout, frame, 18, 12)
        names = [self.lib.title(n) for n in finder.suspects]
        past = finder.state.get("past")
        again = [btn("Take back answer", self.take_back_answer, "undo", "flat")] if past else []
        if finder.phase == "found":
            off = set().union(*(finder.dependents(n) for n in finder.suspects))
            heading = row(label("Found: " + ", ".join(names), "sheetTitle", True), *again)
            heading.setStretch(0, 1)
            content.addLayout(heading)
            text = "The problem went away without it."
            if len(off) > len(names):
                text += " Mods that need it will stay off too."
            content.addWidget(label(text, "", True))
            content.addLayout(
                row(
                    btn("Keep it off, restore the rest", lambda: self.stop_finder(off), "check", "primary"),
                    btn("Restore everything", self.stop_finder, "backup"),
                    btn("Details", lambda: self.show_mod(finder.suspects[0])),
                    None,
                )
            )
        elif finder.phase == "unclear":
            content.addLayout(row(label("No single mod explains it", "sheetTitle"), None, *again))
            content.addWidget(
                label(
                    f"The problem stayed with {', '.join(names)} off. Launch vanilla to check the game without mods.",
                    "",
                    True,
                )
            )
            content.addLayout(row(btn("Restore my setup", self.stop_finder, "backup", "primary"), None))
        else:
            answer, read = self.test_result()
            stop = btn("Stop and restore", self.stop_finder, "backup")
            heading = row(
                label(f"Test {finder.step} of about {finder.steps}", "sheetTitle"), None, *again, stop
            )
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
            if answer is None:
                advice = "Launch the game, do what caused the problem, then answer here."
            else:
                advice = f"Hammer suggests “{'Still broken' if answer else 'Problem gone'}”."
            if read:
                content.addWidget(label(read, "", True))
            content.addWidget(label(advice, "muted", True))

            def style(value):
                return "primary" if answer is value else ""

            content.addLayout(
                row(
                    btn(
                        "Launch again" if read else "Launch test",
                        lambda: self.launch(True),
                        "play",
                        style(None),
                    ),
                    None,
                    btn("Still broken", lambda: self.finder_answer(True), "bug", style(True)),
                    btn("Problem gone", lambda: self.finder_answer(False), "check", style(False)),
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
                label("Needed by " + ", ".join(wanted) + (f"\n{note}" if note else ""), "muted", True)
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
        sessions = self.sessions()
        crashed = bool(self.silent or self.crash_groups(sessions))
        first = bool(self.silent or self.crash_count())  # The checks are usually fine.
        if first:
            self.crash_section()
        ignored = [i for i in self.lib.issues() if self.lib.issue_ignored(i)]
        if self.problems:
            self.section("Setup problems")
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
            if k in IGNORABLE:
                actions.append(
                    btn("", lambda i=issue: self.ignore_issue(i, True), "eyeOff", "", "Ignore this issue")
                )
            if n:
                actions.insert(0, d.badge(k))
            self.panel(self.lib.title(n) if n else k, issue.message, actions, key="issues")
        self.section("Checks")
        if not self.lib.ready:
            self.panel(
                "Game folder not found",
                "Hammer checks your mods once it knows the folder.",
                [btn("Choose", lambda: self.choose_path("game"), "folder")],
                "issues",
            )
        elif not self.problems:
            self.panel("No setup problems", f"Checked {len(self.lib.order)} mods.", [], "check")
        if not crashed:
            self.no_crashes()
        self.overlap_section()
        if not self.finder:
            self.finder_section()
        if crashed and not first:
            self.crash_section()
        self.reported_section(sessions)
        if ignored:
            self.section("Ignored", "Not counted and no warning at launch")
            for issue in ignored:
                self.panel(
                    self.lib.title(issue.name) if issue.name else issue.kind,
                    issue.message,
                    [
                        d.badge(issue.kind),
                        btn("Restore", lambda i=issue: self.ignore_issue(i, False), "undo"),
                    ],
                    "eyeOff",
                )

    def ignore_issue(self, issue, ignore):
        keys = [k for k in self.lib.config.get("ignored_issues", []) if isinstance(k, str)]
        key = issue_key(issue)
        keys = [*keys, key] if ignore and key not in keys else [k for k in keys if k != key or ignore]
        self.config("ignored_issues", keys)
        what = f"{issue.kind}, {self.lib.title(issue.name)}" + (
            f" and {self.lib.title(issue.target)}" if issue.target else ""
        )
        self.log("Mods", ("Ignored issue   ·   " if ignore else "Restored issue   ·   ") + what)
        self.show_page(self.area.verticalScrollBar().value())

    # Mods that change the same game functions

    def overlap_section(self):
        found = self.overlaps()
        shown = [o for o in found if o.level != "Fine"]
        if not found:
            return self.panel("No mod overlap", "No two mods change the same game function.", [], "check")
        conflicts = sum(o.level == "Conflict" for o in found)
        text = f"{len(found)} game function{'s' * (len(found) != 1)} shared by several mods. " + (
            f"{conflicts} may conflict."
            if conflicts
            else f"{len(shown)} worth a look if something misbehaves."
            if shown
            else "This is normally fine."
        )
        actions = [d.badge("May conflict")] if conflicts else []
        actions.append(btn("View", self.overlap_view, "right"))
        self.panel("Mod overlap", text, actions, "layers")

    def overlaps(self):
        # A delayed game-exit refresh can run after a mod was removed on disk.
        folders, times = {}, []
        for n in self.lib.order:
            if n not in self.lib.enabled or n not in self.lib.folders:
                continue
            folder = self.lib.folders[n]
            try:
                times.append((n, folder.stat().st_mtime_ns))
            except OSError:
                continue
            folders[n] = folder
        key = tuple(times)
        if self.overlap_cache[0] != key:
            self.overlap_cache = (key, overlap.overlaps(folders))
        return self.overlap_cache[1]

    def overlap_view(self):
        dlg, l = self.dialog("Mod overlap", 680)
        l.addWidget(
            label(
                "Sharing a game function is usually fine. It matters when one mod replaces it outright.",
                "muted",
                True,
            )
        )
        listing = QListWidget()
        d.Columns(listing, below=True)
        for o in self.overlaps():
            names = ", ".join(f"{self.lib.title(n)} ({overlap.KINDS[k].lower()})" for n, k in o.mods.items())
            level = {"Conflict": "May conflict", "Check": "Both change it", "Fine": "Fine"}[o.level]
            item = QListWidgetItem(o.target, listing)
            item.setData(d.Columns.ROLE, f"{level}: {names}")
            item.setToolTip(o.text)
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        l.addWidget(listing, 1)
        l.addWidget(
            label(
                "Mods that run after only add to a function. The others can change what it does.",
                "muted",
                True,
            )
        )
        l.addLayout(row(None, btn("Close", dlg.accept, "", "primary")))
        dlg.resize(720, 600)
        dlg.exec()
