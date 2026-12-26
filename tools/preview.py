# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture the documentation screenshots from a configured Hammer test copy.

Set HAMMER_HOME to a test copy and run this from the project folder. Images go to docs/screenshots.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import desktop
import steamlaunch
from app import PAGES, Hammer
from nexus_downloads import Approvals

home = os.getenv("HAMMER_HOME")
live = Path(home).resolve() == (Path.home() / ".local/share/Hammer").resolve() if home else True
if live and not os.getenv("HAMMER_SANDBOX"):
    raise SystemExit("Point HAMMER_HOME at a test copy first. Set HAMMER_SANDBOX=1 only in a throwaway home.")
# A Steam config next to the test copy keeps the previews away from the real one.
if (Path(home).parent / "localconfig.vdf").is_file():
    steamlaunch.config_file = lambda: Path(home).parent / "localconfig.vdf"
# A game running on this computer would show in every picture. Only the "running" one shows it.
desktop.game_session = lambda: ("", 0)
app = QApplication([])
app.setStyle("Fusion")
win = Hammer()
win.resize(1280, 800)
win.show()
win.lib.config["thumbnails"] = False
win.small = False
win.lib.config["layout"] = "grid"


def save(name):
    QTest.qWait(50)
    win.grab().save(str(ROOT / "docs/screenshots" / (name + ".png")))


# Browse would start fetching Trending, and its progress bar would show on the next pages. The Trending
# picture below loads it on purpose.
win.open_browse = lambda: None
for page, _ in PAGES:
    if page == "Play history":  # It lists when somebody really played.
        continue
    win.go(page)
    save(page.lower().replace(" ", "-"))
for tab, filename in [
    ("Appearance", "appearance"),
    ("Library", "library-settings"),
    ("Nexus Mods", "nexus"),
    ("Shortcuts", "shortcuts"),
    ("Locations", "locations"),
]:
    win.switch_preferences(tab)
    save(filename)
win.go("Installed")
save("installed")
# This made-up session left no log, and Hammer would warn about that in the later pictures.
win.after_game = lambda: None
win.follow_game("running", time.time() - 1500)
save("running")
win.follow_game("", 0)
win.area.verticalScrollBar().setValue(win.area.verticalScrollBar().maximum())
save("disabled")
win.go("Installed")
win.details("confetti_blood")
save("details")
win.mod_menu("confetti_blood")
save("actions")
win.close_inspector()
win.small = True
win.go("Installed")
save("collapsed")
win.details("funny_hats")
save("collapsed-details")
win.close_inspector()
win.small = False
win.go("Installed")
win.lib.config["layout"] = "list"
win.redraw()
save("list")
win.lib.config["layout"] = "grid"
win.redraw()


def capture(name):
    def grab():
        save(name)
        win.steps[-1].reject()

    QTimer.singleShot(100, grab)


if crash := next((s.crash for s in win.sessions() if s.crash), None):
    win.go("Issues")
    capture("crash")
    win.crash_report(crash)
    win.go("Installed")
capture("mod-settings")
win.mod_settings("funny_hats")
win.go("Updates")
capture("nexus-downloads")
Approvals(
    win,
    [
        (
            "funny_hats",
            1,
            1,
            {"key": "x", "expires": "99999999999"},
            {"version": "1.5.0", "file_name": "Funny Hats 1.5.0.zip"},
        ),
        ("FpsDoctor", 2, 2, {}, {"version": "9", "file_name": "FPS Doctor 9.zip"}),
    ],
).run()
win.go("Game tools")
capture("launch-options")
win.launch_options()
win.go("Issues")
capture("overlap")
win.overlap_view()
win.go("Profiles")
save("profiles")
capture("share-profile")
win.share_profile(win.profile_path(win.lib.config.get("profile", "Default")), True)
win.go("Installed")
capture("setup")
win.setup_guide()
capture("aml")
win.aml_settings("for_the_drip")
capture("files")
win.pick_path("Install mods", str(win.lib.game / "mods"), folder=True)
win.resize(950, 620)
win.go("Installed")
save("small")
win.small = True
win.go("Installed")
save("small-collapsed")
win.mod_menu("confetti_blood")
save("small-actions")
win.close_inspector()
win.resize(1280, 800)
win.small = False
win.go("Browse")
win.load_feed("Trending")


def settle(seconds):
    """Background requests need the interpreter between event loop runs."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


settle(6)
save("trending")
win.go("Installed")
win.command_bar()
win.commands.search.setText("solo")
save("command-bar")
win.close_commands()
