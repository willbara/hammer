# SPDX-License-Identifier: GPL-3.0-or-later
"""Steam launch options and stopping the game."""

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

import crashes
import design as d
import desktop
import steamlaunch
from design import box, btn, label, row
from library import stamp

# How long Darktide gets to close by itself before Hammer offers to end it.
GRACE = 8000
# A log that is still written after a stop stops being written within this many seconds of it.
STOP_WINDOW = 180
# How long a restart waits for the old game to be gone, which includes the question about ending it.
RESTART_LIMIT = 90


class GameControl:
    start_again = None  # (modded, when it was asked for) while a restart waits for the game to close.
    stopping = None

    # Launch options

    def launch_options_panel(self):
        path = steamlaunch.config_file()
        if not path:
            return self.panel(
                "Steam launch options",
                "Steam's settings were not found. Start Darktide from Steam once.",
                [],
                "rocket",
            )
        try:
            value = steamlaunch.read(path)
        except OSError as error:
            value, failed = "", str(error)
        else:
            failed = ""
        self.panel(
            "Steam launch options",
            failed or value or "None set. Steam starts the game as it is.",
            [btn("Edit", lambda: self.launch_options(path), "edit")],
            "rocket",
        )

    def launch_options(self, path=None):
        path = path or steamlaunch.config_file()
        if not path:
            return self.fail("Steam's settings were not found. Start Darktide from Steam once.")
        original = steamlaunch.read(path)
        dlg, l = self.dialog("Steam launch options", 620)
        l.addWidget(
            label(
                "Close Steam before saving. It overwrites these when it exits.",
                "muted",
                True,
            )
        )
        text = QLineEdit(original)
        text.setAccessibleName("All launch options")
        text.setPlaceholderText("For example: gamemoderun %command%")
        switches = {}
        updating = []

        def option(title, description, control):
            frame = QWidget()
            frame.setObjectName("panel")
            line = box(QHBoxLayout, frame, (16, 11, 14, 11), 13)
            words = box(QVBoxLayout, space=3)
            words.addWidget(label(title, "head", True))
            words.addWidget(label(description, "muted", True))
            line.addLayout(words, 1)
            line.addWidget(control)
            l.addWidget(frame)

        def from_switches():
            if updating:
                return
            value = text.text()
            for program, switch in switches.items():
                value = steamlaunch.wrap(value, program, switch.isChecked())
            value = steamlaunch.set_heap(value, heap.currentData())
            updating.append(True)
            text.setText(value)
            updating.clear()

        def from_text(value):
            if updating:
                return
            updating.append(True)
            for program, switch in switches.items():
                switch.setChecked(steamlaunch.has(value, program))
            size = steamlaunch.heap(value)
            if heap.findData(size) < 0:
                heap.addItem(f"{size} MB", size)
            heap.setCurrentIndex(heap.findData(size))
            updating.clear()

        for program, title, description in steamlaunch.WRAPPERS:
            if steamlaunch.installed(program) or steamlaunch.has(original, program):
                switch = d.Switch(steamlaunch.has(original, program))
                switch.setAccessibleName(title)
                switch.toggled.connect(lambda _: from_switches())
                switches[program] = switch
                option(title, description, switch)
        heap = QComboBox()
        heap.setAccessibleName("Script memory")
        heap.addItem("Game default", 0)
        for size in steamlaunch.HEAPS:
            heap.addItem(f"{size} MB", size)
        current = steamlaunch.heap(original)
        if heap.findData(current) < 0:
            heap.addItem(f"{current} MB", current)
        heap.setCurrentIndex(heap.findData(current))
        heap.currentIndexChanged.connect(lambda _: from_switches())
        option(
            "Script memory",
            "With many mods the game can run out of it and crash.",
            heap,
        )
        l.addWidget(label("All options", "head"))
        l.addWidget(text)
        text.textChanged.connect(from_text)

        def save():
            value = " ".join(text.text().split())
            if value == original:
                return dlg.accept()
            if steamlaunch.steam_running():
                return self.message(
                    "Close Steam first",
                    "Steam is running. Quit it completely, from its tray icon or with Steam → Exit, then "
                    "save again. Otherwise Steam puts the old options back when it closes.",
                )
            if steamlaunch.read(path) != original:
                raise ValueError("Steam changed its settings meanwhile. Open the editor again.")
            steamlaunch.write(path, value, self.lib.root / "steam-backups" / stamp())
            self.log(
                "Settings",
                f"Changed Steam launch options   ·   {original or 'none'}   →   {value or 'none'}",
            )
            dlg.accept()
            self.redraw()

        l.addStretch(1)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Save", save, "save", "primary")))
        dlg.exec()

    # Stopping the game

    def stop_game(self, restart=False):
        if self.game_state != "running":
            return self.hint("Darktide is not running")
        # Pending changes would miss the new start, and loading them is why most people restart.
        if restart and not self.clean():
            return
        if not self.confirm(
            "Restart Darktide" if restart else "Stop Darktide",
            "Close the game now, as its window's close button does"
            + (", and start it again" if restart else "")
            + "? Anything it has not saved yet, such as a mission in progress, is lost.",
            "Restart game" if restart else "Stop game",
            "danger",
        ):
            return
        modded = self.lib.patched
        if not desktop.stop_game():
            return self.hint("Darktide has already closed")
        self.start_again = (modded, time.monotonic()) if restart else None
        if restart:
            QTimer.singleShot(1000, self, self.finish_restart)
        self.stopped_at = time.time()
        request = self.stopping = (self.stopped_at, self.game_since)
        stops = [t for t in self.lib.config.get("stops", []) if isinstance(t, (int, float))][-19:]
        self.config("stops", [*stops, self.stopped_at])
        self.log("Game", "Asked Darktide to close")
        QTimer.singleShot(GRACE, self, lambda: self.stop_follow_up(request))

    def restart_game(self):
        self.stop_game(True)

    def finish_restart(self):
        """Start the game once the old one and Steam's own process for it are gone."""
        if not self.start_again:
            return
        modded, since = self.start_again
        if desktop.game_session()[0]:
            if time.monotonic() - since < RESTART_LIMIT:
                return QTimer.singleShot(1000, self, self.finish_restart)
            self.start_again = None
            return self.notify("Darktide did not close, so Hammer did not start it again.", "Problems")
        self.watch_game()
        if self.game_state:  # The window has not noticed the end yet.
            return QTimer.singleShot(1000, self, self.finish_restart)
        self.start_again = None
        self.stopping = None
        self.launch(modded)

    def stop_follow_up(self, request=None):
        request = request or self.stopping

        def still_running():
            if not request or request != self.stopping:
                return False
            state, since = desktop.game_session()
            # /proc uptime has centisecond resolution.
            return state == "running" and abs(since - request[1]) < 0.05

        if self.steps or not still_running():
            return
        if (
            self.confirm(
                "Darktide is still running",
                "It did not close by itself. Ending it at once is safe for your mods and settings.",
                "End it now",
                "danger",
            )
            and still_running()
            and desktop.stop_game(force=True)
        ):
            self.log("Game", "Ended Darktide at once")

    def stopped_by_hammer(self, crash):
        """Whether a session without an ending is one Hammer was asked to stop.

        Darktide writes its log in blocks and a stopped game never writes the last one, so the log usually ends
        well before the stop. The stop belongs to the session that was running when it was asked for."""
        if crash.kind != "frozen":
            return False
        try:
            ended = crash.log.stat().st_mtime
        except (OSError, AttributeError):
            return False
        start, until = crash.when.timestamp() if crash.when else 0, float("inf")
        if start:
            newer = [p for p in crashes.logs(crash.log.parent.parent) if p.name > crash.log.name]
            if newer and (following := crashes.session(newer[-1])):
                until = following.when.timestamp()
        return any(
            (start <= t < until if start else t <= ended) and ended - t <= STOP_WINDOW
            for t in self.lib.config.get("stops", [])
        )
