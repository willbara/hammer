# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

from PySide6.QtCore import QEvent, QFile, QSize, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import design as d
import desktop
import journal
import storage
from arrivals import Arrivals
from commandbar import Commands
from crashpage import CrashPage
from design import box, btn, icon, label, line, row
from discover import Discover
from gamecontrol import GameControl
from groups import Groups
from handoff import BrowserLinks, LinkRouter
from health import Health
from historypage import PAGE as HISTORY_PAGE
from historypage import HistoryPage
from keys import shown
from library import (
    CORE,
    NEXUS,
    ROOT,
    SYSTEM,
    VERSION_FIELDS,
    Library,
    declared_version,
    dump,
    read,
    release_order,
    version_text,
)
from nexus_downloads import downloads_dir
from online import Online
from options import SORTS
from pages import LOG_PAGE, Pages
from panels import Panels
from prefs import TABS, Preferences
from presence import Presence, scaled_application
from profileshare import ProfileShare
from shortcuts import Shortcuts
from thumbs import Thumbnails

NAVIGATION = [
    ("Installed", "box"),
    ("Browse", "compass"),
    ("Load order", "order"),
    ("Updates", "updates"),
    ("Issues", "issues"),
    ("Profiles", "layers"),
    ("Backups", "archive"),
    ("Game tools", "tools"),
]
PAGES = [*NAVIGATION, ("Play history", "clock"), ("Activity", "history"), ("Settings", "gear")]

SEARCHABLE = ("Installed", "Browse", "Load order", "Settings", "Activity")


class Hammer(
    BrowserLinks,
    Panels,
    QMainWindow,
    Pages,
    Preferences,
    Presence,
    Discover,
    Online,
    Health,
    CrashPage,
    HistoryPage,
    Groups,
    Arrivals,
    Shortcuts,
    Commands,
    GameControl,
    ProfileShare,
):
    def __init__(self, root=ROOT):
        super().__init__()
        self.setWindowTitle("Hammer")
        self.setWindowIcon(QIcon(str(d.ASSETS / "hammer.svg")))
        self.setAcceptDrops(True)
        # A small screen, or a larger scale on it, can be smaller than that. The title bar needs room as well.
        screen = self.screen().availableSize()
        self.setMinimumSize(min(930, screen.width()), min(610, screen.height() - 40))
        self.lib = Library(root)
        self.log_timer = QTimer(self)
        self.log_timer.setSingleShot(True)
        self.log_timer.timeout.connect(self.refresh_log)
        self.log_kind = ""
        self.log_shown = LOG_PAGE
        self.lib.listener = self.logged
        size = self.lib.config.get("window")
        if not (isinstance(size, list) and len(size) == 2 and all(type(v) is int for v in size)):
            size = 1280, 800
        self.resize(min(size[0], screen.width()), min(size[1], screen.height()))
        if self.lib.config.get("maximized"):
            self.setWindowState(Qt.WindowMaximized)
        self.thumbs = Thumbnails(self.lib)
        if "--self-test" not in sys.argv:
            self.lib.remember()
        if "--self-test" in sys.argv:
            self.lib.config.update(thumbnails=False, check="Manual")
        self.page = ("Installed" if self.lib.folders else "Game tools") if self.lib.ready else "Settings"
        if self.page == "Installed":
            first = self.lib.pref("start_page")
            if first == "Last used":
                first = self.lib.config.get("last_page")
            self.page = first if first in dict(PAGES) else "Installed"
        self.queries = {}
        self.steps_back, self.steps_ahead = [], []
        self.tracked = self.base = None
        self.category = ""
        self.filter = ""
        self.sort = self.lib.pref("sort")
        self.collapsed = set()
        self.selecting = False
        self.selection = set()
        self.anchor = None  # Where a range selected with Shift starts.
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.end_notice)
        # Without its names, the sidebar leaves the pages enough room on a small screen.
        self.small = self.lib.pref("collapsed") or self.minimumWidth() < 930
        self.pref_tab = "General"
        self.username = ""
        self.auth_state = "Logged out"
        self.init_stage()
        self.setup_links()
        self.job = None
        self.downloading = False
        self.closing = False
        self.api_key = ""
        self.remote = {}
        self.browse_offset = 0
        self.init_discover()
        self.init_health()
        self.init_arrivals()
        self.shortcuts = []
        self.show_page()
        self.bind_shortcuts()
        if "--self-test" not in sys.argv:
            self.schedule_updates()
            self.start_watching()

    def focus_search(self):
        if self.page in SEARCHABLE:
            self.search.setFocus()
            self.search.selectAll()

    def escape(self):
        if self.actions:
            return self.dismiss_menu()
        if self.inspecting:
            return self.close_inspector()
        if self.selecting:
            self.select_mode()
        elif self.page in SEARCHABLE:
            self.search.clear()

    def log(self, kind, text):
        self.lib.log(kind, text)

    def logged(self):
        """Show new entries while the activity page is open."""
        if self.page == "Activity" and not self.log_timer.isActive():
            self.log_timer.start(150)

    def refresh_log(self):
        if self.page == "Activity":
            position = self.area.verticalScrollBar().value()
            self.refill()
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(position))

    def notify(self, s, kind="Hammer"):
        """Show a notice and keep it in the activity log."""
        self.log(kind, s)
        self.hint(s)

    def hint(self, s, undo=None):
        """Show a notice that is only useful right now, with an Undo button when undo is given."""
        self.status.setText(s)
        self.status.offer(undo)
        self.status.setVisible(True)
        self.notice_timer.start(15000 if undo else 4200)

    def end_notice(self):
        self.status.offer(None)
        if not self.job:
            self.status.hide()

    def fail(self, e, details=""):
        self.log("Problems", e)
        if details:
            journal.record_details(self.lib.root, details)
        self.message("Hammer", str(e))

    def open_path(self, path):
        if not Path(path).exists():
            return self.fail(f"Path not found\n{path}")
        desktop.open_target(self, str(Path(path).absolute()))

    def web(self, url):
        link = QUrl(url.strip())
        if not link.isValid() or link.scheme() != "https" or not link.host():
            return self.fail("A valid HTTPS link is required.")
        desktop.open_target(self, link.toString(QUrl.FullyEncoded))

    def clean(self):
        if not self.lib.dirty:
            return True
        answer = self.decision(
            "Pending changes",
            "Apply changes to the load order first?",
            [(2, "Discard", "danger"), (1, "Apply", "primary")],
        )
        if answer == 1:
            return self.apply()
        if answer == 2:
            self.discard()
            return True
        return False

    def closeEvent(self, event):
        if self.tray and not self.quitting and not QApplication.instance().isSavingSession():
            event.ignore()
            self.hide()
            if not self.lib.config.get("tray_seen"):
                self.config("tray_seen", True)
                self.alert("", "Hammer is still running", "Use its tray icon to open or quit it.")
            return
        if self.steps:
            event.ignore()
            self.steps[-1].reject()
            return

        if not self.clean():
            return event.ignore()
        if self.downloading and not self.confirm("Quit Hammer", "Cancel the active download and quit?"):
            return event.ignore()
        self.thumbs.pool.clear()
        if "--self-test" not in sys.argv:
            self.lib.config["maximized"] = self.isMaximized()
            if not self.isMaximized():
                self.lib.config["window"] = [self.width(), self.height()]
            self.lib.config["last_page"] = self.page
            if self.folder_watch:
                self.lib.config["downloads_seen"] = self.seen_until()
            self.lib.save()
            self.log("Hammer", "Hammer closed")
        if self.job:
            # The worker stops at its next step, then finish() ends the application.
            self.closing = True
            self.job.stopped = True
            self.hide()
            return event.ignore()
        self.leave()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(0, self.refresh_outside)

    def refresh_outside(self):
        """Pick up mods copied or edited by hand when the window regains focus."""
        if self.steps or self.actions or self.commands or self.job or self.selecting or self.lib.dirty:
            return
        if self.lib.changed_outside():
            self.reload()
            self.notify("Refreshed after changes outside Hammer", "Mods")

    def reload(self):
        if not self.clean():
            return
        errors = self.lib.errors
        self.lib = Library(self.lib.root)
        self.lib.errors[:0] = errors  # Shown until dismissed.
        self.lib.listener = self.logged
        self.cases.clear()
        self.overlap_cache = (None, [])
        self.lib.remember()
        self.selection.clear()
        self.redraw()

    def go(self, page):
        self.close_inspector()
        if self.page != page:
            if self.page == "Settings":
                self.pending_action = None
                self.pending_updates = None
                self.queries.pop("Settings", None)
            self.queries.pop("Load order", None)
            if self.page == "Activity":
                self.queries.pop("Activity", None)
                self.log_kind, self.log_shown = "", LOG_PAGE
            self.history_shown = HISTORY_PAGE
            if page != "Browse":
                self.forget_results()
            self.category = ""
            self.filter = ""
            self.selection.clear()
            self.selecting = False
        self.page = page
        self.show_page()
        if page == "Browse" and "--self-test" not in sys.argv:
            QTimer.singleShot(0, self.open_browse)

    def compact_rail(self):
        self.small = not self.small
        self.config("collapsed", self.small)
        self.redraw()

    def rail_item(self, name, key, fn, style="railItem", tip="", extra=None, color="", lines=None):
        """One sidebar button. A collapsed sidebar only shows its icon."""
        b = d.QPushButton()
        b.setObjectName(style)
        b.setAccessibleName(tip or name)
        b.setToolTip(tip or (name if self.small else ""))
        b.setCursor(Qt.PointingHandCursor)

        def clicked(checked=False):
            self.last_button = b
            fn()

        b.clicked.connect(clicked)
        bare = self.small or not name
        content = box(QHBoxLayout, b, 0 if bare else (11, 0, 10, 0), 11)
        plain = style == "railLive" and not bare  # Two buttons need the room. The colour says it runs.
        color = color or {
            "railLaunch": d.INK,
            "railMore": d.INK,
            "railOn": d.ACCENT,
            "railToggle": "#a9a9ad",
        }.get(style, "#b4b3ba")
        symbol = d.glyph(key, color, 20 if name else 18)
        if bare:
            content.addWidget(symbol, 0, Qt.AlignCenter)
        else:
            if plain:
                symbol.deleteLater()
            else:
                content.addWidget(symbol)
            if lines:
                # The button can be taller than its text. Keep each line at its own height and centre them,
                # rather than letting the layout spread the lines apart.
                text = box(QVBoxLayout, space=0)
                for w in lines:
                    w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
                    text.addWidget(w)
                text.setAlignment(Qt.AlignVCenter)
                content.addLayout(text, 1)
            else:
                content.addWidget(label(name), 1)
            if extra:
                content.addWidget(extra)
        for w in b.findChildren(QLabel):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.rail_buttons.append(b)
        return b

    def build_sidebar(self, layout):
        self.sidebar = QWidget()
        self.sidebar.setObjectName("rail")
        self.sidebar.setFixedWidth(68 if self.small else 232)
        self.rail = box(QVBoxLayout, self.sidebar, (12, 14, 11 if self.small else 12, 14), 4)
        layout.addWidget(self.sidebar)
        self.rail_buttons = []
        self.rail_gaps = []
        toggle = self.rail_item(
            "",
            "panelLeft",
            self.compact_rail,
            "railToggle",
            "Expand sidebar" if self.small else "Collapse sidebar",
        )
        self.sidebar_toggle = toggle
        tip = f"Find anything   {shown(self.keys_for('commands'))}".strip()
        find = self.rail_item("", "command", self.command_bar, "railToggle", tip)
        if self.small:
            self.rail.addWidget(toggle)
            self.rail.addWidget(find)
        else:
            logo = label("")
            logo.setPixmap(self.windowIcon().pixmap(30))
            logo.setContentsMargins(7, 0, 2, 0)
            self.rail.addLayout(row(logo, label("Hammer", "brand"), None, find, toggle, space=4))

        counts = {
            "Installed": len(self.lib.order),
            "Issues": len(self.problems) + self.crash_count(),
            "Updates": sum(self.lib.update(n) for n in self.lib.folders),
        }
        for i, (name, key) in enumerate(NAVIGATION):
            if i in (0, 5):
                if self.small:
                    self.rail.addWidget(line())
                else:
                    gap = QWidget()
                    self.rail_gaps.append(gap)
                    self.rail.addWidget(gap)
            on = name == {"Activity": "Game tools", "Play history": "Game tools"}.get(self.page, self.page)
            extra = None
            if counts.get(name):
                extra = label(counts[name])
                # Issues and Updates ask for a look; the Installed count is only a number.
                attention = name != "Installed"
                extra.setStyleSheet(
                    "border-radius:6px;padding:1px 7px;font-size:12px;background:"
                    + ("#24" + d.ACCENT[1:] if on or attention else "#222226")
                    + (";font-weight:600;color:" + d.ACCENT if attention else "")
                )
                extra.setFixedHeight(20)
                extra.setAlignment(Qt.AlignCenter)
            elif name == "Profiles":
                profile = self.lib.config.get("profile", "Default")
                extra = label(profile if len(profile) < 12 else profile[:10] + "…", "muted")
                extra.setStyleSheet("color:#85848c;")
            tip = "Profiles: " + self.lib.config.get("profile", "Default") if name == "Profiles" else ""
            self.rail.addWidget(
                self.rail_item(
                    name, key, lambda n=name: self.go(n), "railOn" if on else "railItem", tip, extra
                )
            )
        self.rail.addStretch()

        self.play = QWidget()
        self.play_row = box(
            QVBoxLayout if self.small else QHBoxLayout, self.play, space=3 if self.small else 1
        )
        self.rail.addWidget(self.play)
        self.show_play()

        green = "#73d6a4"
        person = label(self.username[:16] if self.api_key and self.username else "Nexus Mods")
        person.setStyleSheet("font-weight:600;")
        state = label(self.auth_state, "muted")
        state.setStyleSheet("font-size:11px;color:" + (green if self.api_key else d.MUTED))
        self.account_btn = self.rail_item(
            "Nexus Mods",
            "profile" if self.api_key else "login",
            self.account,
            tip="Nexus Mods: " + self.auth_state,
            color=green if self.api_key else "",
            lines=[person, state],
        )
        gear = self.rail_item(
            "" if not self.small else "Settings",
            "gear",
            lambda: self.go("Settings"),
            "railOn" if self.page == "Settings" else "railItem",
            "Settings",
        )
        if self.small:
            self.rail.addWidget(self.account_btn)
            self.rail.addWidget(gear)
        else:
            self.rail.addSpacing(4)
            self.rail.addLayout(row(self.account_btn, gear, space=4))
        self.gear = gear
        self.size_rail()

    def show_play(self):
        """Launch controls, replaced by a status while the game runs."""
        while self.play_row.count():
            old = self.play_row.takeAt(0).widget()
            if old in self.rail_buttons:
                self.rail_buttons.remove(old)
            old.hide()
            old.deleteLater()
        if self.game_state:
            running = self.game_state == "running"
            text = "Darktide running" if running else "Starting Darktide…"
            self.status_line = label(self.game_detail(), "gameDetail")
            stop = None
            controls = [
                ("Restart Darktide", "refresh", self.restart_game),
                ("Stop Darktide", "stop", self.stop_game),
            ]
            if running and not self.small:
                stop = QWidget()
                pair = box(QHBoxLayout, stop, space=4)
                for name, key, fn in controls:
                    b = d.QPushButton()
                    b.setObjectName("railStop")
                    b.setIcon(icon(key, "#9fd9bd"))
                    b.setIconSize(QSize(16, 16))
                    b.setFixedSize(30, 30)
                    b.setCursor(Qt.PointingHandCursor)
                    b.setToolTip(name)
                    b.setAccessibleName(name)
                    b.clicked.connect(lambda _=False, fn=fn: fn())
                    pair.addWidget(b)
            status = self.rail_item(
                text,
                "gamepad" if running else "rocket",
                lambda: None,
                "railLive" if running else "railWait",
                "Darktide is running. Mod changes load the next time it starts." if running else text,
                color="#73d6a4" if running else d.ACCENT,
                lines=[label(text), self.status_line],
                extra=stop,
            )
            status.setCursor(Qt.ArrowCursor)
            status.setFocusPolicy(Qt.NoFocus)
            self.play_row.addWidget(status, 0 if self.small else 1)
            if running and self.small:
                for name, key, fn in controls:
                    self.play_row.addWidget(self.rail_item("", key, fn, "railPlain", name, color="#9fd9bd"))
        else:
            modes = [
                ("Launch modded", "play", lambda: self.launch(True)),
                ("Launch vanilla", "gamepad", lambda: self.launch(False)),
            ]
            if self.lib.pref("launch") == "vanilla":
                modes.reverse()
            main = self.rail_item(*modes[0], "railLaunch")
            self.play_row.addWidget(main, 0 if self.small else 1)  # Sideways only
            if self.small:
                self.play_row.addWidget(self.rail_item(*modes[1], "railPlain"))
            else:
                main.setProperty("split", True)
                more = self.rail_item("", "down", self.launch_menu, "railMore", "Launch options")
                more.setFixedWidth(38)
                self.play_row.addWidget(more)
        self.size_rail()

    def launch_menu(self):
        """What the main button does not: the other mode, the Steam launch options and a way to check Issues."""
        if self.lib.pref("launch") == "vanilla":
            other = ("Launch modded instead", lambda: self.launch(True), "play")
        else:
            other = ("Launch vanilla instead", lambda: self.launch(False), "gamepad")
        items = [other, None, ("Steam launch options", self.launch_options, "rocket")]
        if self.lib.active_issues():
            items.append(("Review issues first", lambda: self.go("Issues"), "issues"))
        self.menu(items)

    def size_rail(self):
        if not hasattr(self, "gear"):
            return
        h = self.height()
        for w in self.rail_gaps:
            w.setFixedHeight(18 if h >= 690 else 6)
        self.rail.setSpacing(4 if h >= 690 else 2)
        # All of them have to fit a small screen, the launch button included.
        least = max(26, min(34, (h - 64) // len(self.rail_buttons))) if self.small else 34
        for b in self.rail_buttons:
            b.setFixedHeight(40 if h >= (760 if self.small else 690) else least)
            if self.small:
                b.setFixedWidth(44)
        if not self.small:
            for b in self.rail_buttons[:2]:
                b.setFixedSize(34, 34)
            for b in self.play.findChildren(d.QPushButton):
                if b.objectName() != "railStop":
                    b.setFixedHeight(54 if self.game_state else 42)
            self.account_btn.setFixedHeight(48)
            self.gear.setFixedSize(44, 44)

    def show_page(self, scroll=0, focus=False):
        lib = self.lib
        self.dismiss_menu()
        self.empty_labels = ()
        if self.page_layout.count():
            old = self.page_layout.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        accent = lib.pref("accent")
        if getattr(self, "last_theme", None) != (accent, lib.pref("black")):
            self.last_theme = accent, lib.pref("black")
            d.theme(*self.last_theme)
        base = QWidget()
        base.setObjectName("base")
        self.page_layout.addWidget(base)
        layout = box(QHBoxLayout, base, space=0)
        self.problems = lib.active_issues()
        self.problem_names = {i.name for i in self.problems}
        self.build_sidebar(layout)
        body = box(QVBoxLayout, space=0)
        layout.addLayout(body, 1)
        top = QWidget()
        self.head = box(QVBoxLayout, top, (24, 18, 24, 13), 14)
        body.addWidget(top)
        self.title = row(label(self.page, "title"), None)
        self.head.addLayout(self.title)
        self.banners = QWidget()
        self.banner_stack = box(QVBoxLayout, self.banners, (24, 0, 24, 12), 8)
        body.addWidget(self.banners)
        self.show_banner()
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.stack = box(QVBoxLayout, self.content, (24, 3, 24, 24), 12)
        self.area.setWidget(self.content)
        area = self.area
        area.verticalScrollBar().rangeChanged.connect(
            lambda low, high: self.fit_margin() if area is self.area else None
        )
        body.addWidget(self.area, 1)
        progress = self.status.text() if self.job and hasattr(self, "status") else ""
        self.status = d.StatusBar(self.cancel_job)
        self.status.setVisible(False)
        body.addWidget(self.status)
        if self.job:
            self.status.setText(progress or "Working on Nexus request…")
            self.status.cancel.show()
            self.status.show()
        self.bar = QWidget()
        self.bar.setObjectName("bar")
        bottom = box(QHBoxLayout, self.bar, (24, 10, 24, 10))
        bottom.addLayout(
            row(
                label("", "head"),
                None,
                btn("Discard", self.discard),
                btn("Apply changes", self.apply, "check", "primary"),
            )
        )
        self.unsaved = bottom.itemAt(0).layout().itemAt(0).widget()
        body.addWidget(self.bar)
        self.track()  # After it has a parent. Shown before that, the bar is a window of its own for a moment.
        if self.page in ("Installed", "Browse"):
            self.library_page()
        elif self.page == "Load order":
            self.order_page()
        elif self.page == "Issues":
            self.issues_page()
        elif self.page == "Profiles":
            self.profiles_page()
        elif self.page == "Backups":
            self.backups_page()
        elif self.page == "Game tools":
            self.tools_page()
        elif self.page == "Settings":
            self.settings_page()
        elif self.page == "Activity":
            self.activity_page()
        elif self.page == "Updates":
            self.updates_page()
        elif self.page == "Play history":
            self.history_page()
        if self.page != "Load order":
            self.stack.addStretch()
        if self.inspecting:
            n, tab = self.inspecting
            if self.page == "Installed" and n not in lib.folders:
                self.close_inspector()
            else:
                self.inspect(n, tab)
        if scroll:
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(scroll))
        if focus:
            self.focus_search()

    def fit_margin(self):
        """Keep the content aligned with the page header when the scroll bar takes its space."""
        bar = self.area.verticalScrollBar()
        self.stack.setContentsMargins(24, 3, 15 if bar.maximum() else 24, 24)

    def library_page(self):
        lib = self.lib
        installed = self.page == "Installed"
        # The sidebar already counts installed mods. Browse counts its results once there are some.
        count = d.badge(len(self.remote), "badgeQuiet")
        count.setProperty("wanted", not installed and bool(self.remote))
        self.title.insertWidget(1, count, 0, Qt.AlignVCenter)
        self.title.takeAt(self.title.count() - 1)  # The search field takes the free space instead.
        self.search = d.Search(self.queries.get(self.page, ""))
        self.search.textChanged.connect(self.search_changed)
        self.title_gap = d.QSpacerItem(6, 0)
        self.title.addItem(self.title_gap)
        self.title.addWidget(self.search, 1)
        dot = "  •" if self.filter or self.category else ""
        optional = []
        if installed:
            layout = lib.pref("layout")
            optional = [
                d.segment(
                    [
                        ("grid", "Grid view", layout != "list", lambda: self.set_layout("grid")),
                        ("list", "List view", layout == "list", lambda: self.set_layout("list")),
                    ]
                )
            ]
            controls = [
                btn("Filters" + dot, self.filters, "filter"),
                btn(self.sort, self.sorts, "sort"),
            ]
            # The folder and refresh live in the More menu, so the header keeps its labels longer.
            optional.append(
                btn(
                    "",
                    self.select_mode,
                    "select",
                    "selected" if self.selecting else "",
                    "Select mods, or Shift+click a card",
                )
            )
            action = btn("Add mods", self.add_menu, "plus", "primary")
        else:
            self.search.returnPressed.connect(self.search_online)
            controls = [
                btn("Filters" + dot, self.filters, "filter"),
                btn("Category", self.categories, "tag"),
            ]
            optional = [
                btn("", self.collection, "layers", "", "Open a Nexus collection"),
                btn("", lambda: self.web(NEXUS[:-1]), "link", "", "Open Nexus Mods"),
            ]
            action = btn("Search Nexus", self.search_online, "search", "primary")
        overflow = btn("", self.header_menu, "more", "", "More")
        for w in [*controls, *optional, overflow, action]:
            self.title.addWidget(w)
        self.header_text = [(b, b.text()) for b in (*controls, action)]
        self.header_optional, self.header_overflow = optional, overflow
        for b, text in self.header_text:
            b.setToolTip(text.strip())
            b.setAccessibleName(text.strip())
        if not installed:
            self.head.addLayout(self.feed_bar())
        if self.selecting:
            self.selection_buttons = [
                btn("Clear", lambda: self.pick(None)),
                btn("Enable", lambda: self.toggle(self.selection, True)),
                btn("Disable", lambda: self.toggle(self.selection, False)),
                btn("Group", lambda: self.choose_group(self.selection)),
                btn("Remove", lambda: self.remove(self.selection), "trash", "danger"),
            ]
            self.picklabel = label(f"{len(self.selection)} selected", "head")
            self.head.addLayout(
                row(
                    self.picklabel,
                    btn("All shown", self.select_all),
                    self.selection_buttons[0],
                    None,
                    *self.selection_buttons[1:],
                    btn("", self.select_mode, "close", "", "Done"),
                )
            )
        self.fill_library()
        self.fit_library()

    def header_menu(self):
        """Header actions that did not fit, reached through one button."""
        if self.page == "Browse":
            return self.menu(
                [
                    ("Open a collection…", self.collection, "layers"),
                    ("Open Nexus Mods", lambda: self.web(NEXUS[:-1]), "link"),
                ]
            )
        folded = (
            []
            if self.header_optional[0].isVisible()
            else [
                ("Grid view", lambda: self.set_layout("grid"), "grid"),
                ("List view", lambda: self.set_layout("list"), "list"),
                None,
                ("Select mods", self.select_mode, "select"),
            ]
        )
        self.menu(
            [
                *folded,
                ("Copy mod list", self.copy_list, "copy"),
                ("Open mods folder", lambda: self.open_game(self.lib.mods), "folder"),
                ("Refresh library", self.reload, "refresh"),
            ]
        )

    def mod_list(self):
        """The mods in load order as plain text, with their versions."""
        lib = self.lib
        on = [n for n in lib.order if n in lib.enabled]
        off = [n for n in lib.order if n not in lib.enabled]
        parts = [f"{len(on)} Darktide mod{'s' * (len(on) != 1)} in load order:"]
        parts += [f"{i}. {lib.title(n)} {lib.version(n)}".strip() for i, n in enumerate(on, 1)]
        if off:
            parts += ["", "Turned off: " + ", ".join(map(lib.title, off))]
        if core := [
            f"{title} {lib.version(n)}".strip() for n, (title, _) in CORE.items() if n in lib.folders
        ]:
            parts += ["", "With " + " and ".join(core)]
        return "\n".join(parts)

    def copy_list(self):
        QApplication.clipboard().setText(self.mod_list())
        self.hint("Copied the mod list")

    def fit_library(self):
        """Keep the header on one row by shortening the least important parts first."""
        if self.page not in ("Installed", "Browse"):
            return
        available = self.width() - self.sidebar.width() - (self.inspector.width() if self.inspecting else 0)
        name, badge = (self.title.itemAt(i).widget() for i in (0, 1))
        action = self.header_text[-1][0]
        for step in range(5):
            for b, text in self.header_text:
                icons = step >= (2 if b is action else 1)
                b.setText("" if icons else text)
                b.setStyleSheet("QPushButton {padding:0;}" if icons else "")
                b.setMinimumWidth(36 if icons else 0)
                b.setMaximumWidth(36 if icons else 16777215)
            for w in self.header_optional:
                w.setVisible(step < 3)
            self.header_overflow.setVisible(step >= 3 or self.page == "Installed")
            badge.setVisible(step < 3 and bool(badge.property("wanted")))
            name.setVisible(step < 4)
            self.title_gap.changeSize(6 if step < 4 else 0, 0)
            items = [self.title.itemAt(i).widget() for i in range(self.title.count())]
            shown = [w for w in items if w and w is not self.search and not w.isHidden()]
            taken = sum(w.sizeHint().width() if w.maximumWidth() > 9999 else w.maximumWidth() for w in shown)
            space = available - 48 - 6 - taken - self.title.spacing() * (len(shown) + 1)
            if space >= (210 if step < 3 else 110):
                break
        self.title.invalidate()
        if self.page == "Browse":
            self.fit_feeds(available - 48)
        else:
            for _, heading, actions, more in self.group_rows.values():
                # Half of a long name still has to show. The three-dot menu has these actions as well.
                widths = [min(150, heading[0].sizeHint().width())]
                widths += [w.sizeHint().width() + 8 for w in (heading[1], *actions, more)]
                for b in actions:
                    b.setVisible(sum(widths) <= available - 64)
        self.unsaved.setVisible(available > 490)
        if self.page == "Browse":
            for thumb in self.content.findChildren(QWidget, "catalogCover"):
                thumb.setVisible(available > 580)
            for b in self.content.findChildren(d.QPushButton):
                if b.property("rowDetails"):
                    b.setVisible(available > 420)  # The row itself also opens the details.
            for b in self.content.findChildren(QWidget, "catalogAction"):
                b.setVisible(available > 520)
        hints = [
            "Find",
            "Search",
            "Search installed mods" if self.page == "Installed" else "Search mods, authors or Nexus",
        ]
        room = space - 75
        self.search.setPlaceholderText(
            next(
                (h for h in reversed(hints) if self.search.fontMetrics().horizontalAdvance(h) <= room),
                hints[0],
            )
        )

    def search_changed(self, value):
        self.queries[self.page] = value
        self.browse_offset = 0
        if not hasattr(self, "debounce"):
            self.debounce = QTimer(self)
            self.debounce.setSingleShot(True)
            self.debounce.timeout.connect(self.refill)
        self.debounce.start(100)

    def refill(self):
        if self.page not in ("Installed", "Browse", "Settings", "Activity"):
            return
        old = self.area.takeWidget()
        old.deleteLater()
        self.content = QWidget()
        self.stack = box(QVBoxLayout, self.content, (24, 3, 24, 24), 12)
        self.area.setWidget(self.content)
        if self.page == "Settings":
            self.fill_settings()
        elif self.page == "Activity":
            self.fill_activity()
        else:
            self.fill_library()
            self.fit_library()
        self.fit_margin()
        self.stack.addStretch()

    def fill_library(self):
        l = self.lib
        installed = self.page == "Installed"
        names = l.order.copy() if installed else list(self.remote)
        if installed and self.sort == "Name":
            names.sort(key=lambda n: l.title(n).casefold())
        if installed and self.sort == "Recently modified":
            names.sort(key=l.modified, reverse=True)
        if installed and self.sort == "Category":
            names.sort(key=l.category)
        q = self.queries.get(self.page, "").casefold().strip()
        if not installed and self.remote and q == self.searched.casefold():
            q = ""  # Nexus already applied this search.

        def match(n):
            i = self.remote.get(n, {}) if not installed and self.remote else l.info(n)
            cat = i.get("category") or l.category(n)
            if self.category and cat != self.category:
                return False
            if self.filter and not {
                "Enabled": n in l.enabled,
                "Disabled": n not in l.enabled,
                "Issues": n in self.problem_names,
                "Updates": l.update(n),
                "Favourites": i.get("favorite"),
                "Local": not i.get("url"),
                "Installed": n in l.folders,
                "Available": n not in l.folders,
                "Notes": i.get("notes"),
                "AML": n in l.constraints,
            }.get(self.filter):
                return False
            fields = [i.get("name") or l.title(n), n]
            if not l.pref("name_only"):
                fields += [i.get(k, "") for k in ("author", "notes", "url")] + [cat]
            return not q or q in " ".join(str(v) for v in fields if v).casefold()

        names = [n for n in names if match(n)]
        self.visible = names
        if installed:
            self.visible = [n for n in names if self.section_of(n) not in self.collapsed]
            if self.selecting:
                self.selection.intersection_update(self.visible)
        self.cards, self.group_rows = [], {}
        if self.filter or self.category:
            self.stack.addLayout(
                row(
                    label(", ".join(filter(None, [self.filter, self.category])), "head"),
                    btn("Clear filters", self.reset_filters, "close", "flat"),
                    None,
                )
            )
        if not names and not installed and not self.remote:
            self.stack.addSpacing(36)
            head, note = self.browse_empty()
            self.empty_labels = (label(head, "head"), label(note, "muted", True))
            for w in self.empty_labels:
                self.stack.addWidget(w)
        elif not names:
            self.stack.addSpacing(36)
            self.stack.addWidget(
                label("No matching mods" if q or self.filter or self.category else "No mods yet", "head")
            )
            self.stack.addWidget(
                label(
                    "Try another search or clear the filters."
                    if q or self.filter or self.category
                    else "Drop archives or a mod folder here, or use Add mods.",
                    "muted",
                    True,
                )
            )
        elif not installed:
            self.catalog_rows(names)
        else:
            compact = l.pref("layout") == "list"
            positions = {name: i for i, name in enumerate(l.order, 1)}
            sections = [("group", g) for g in self.group_names()]
            members = {}
            for n in names:
                members.setdefault(self.section_of(n), []).append(n)
            for section in [*sections, ("state", "Enabled"), ("state", "Disabled")]:
                kind, title = section
                if not (group := members.get(section)):
                    continue
                collapsed = section in self.collapsed
                on = sum(n in l.enabled for n in group)
                own = kind == "group"
                count = f"{on} of {len(group)} on" if own else str(len(group))
                actions = [btn(text, fn, "", "flat") for text, fn, _ in self.bulk_actions(group)]
                heading = [
                    btn(
                        title,
                        lambda s=section: self.collapse(s),
                        "right" if collapsed else "down",
                        "section",
                    ),
                    label(count, "muted"),
                ]
                if own:
                    more = btn("", lambda g=title: self.group_menu(g), "more", "flat", "Actions for " + title)
                    more.setFixedHeight(28)  # As high as the buttons beside it.
                    self.group_rows[title] = group, heading, actions, more
                    actions = [*actions, more]
                self.stack.addLayout(row(*heading, None, *actions))
                if not collapsed:
                    cards = [d.Card(self, n, positions[n], compact) for n in group]
                    self.cards.extend(cards)
                    self.stack.addWidget(d.Tiles(cards, compact, l.pref("cards")))
                    self.stack.addSpacing(3)

        if installed and self.selecting:
            self.update_selection()

    def bulk_actions(self, group):
        """What a heading offers for all its mods at once."""
        on = sum(n in self.lib.enabled for n in group)
        return [
            (text, lambda s=state: self.toggle(group, s), key)
            for text, state, key, wanted in [
                ("Enable all", True, "check", on < len(group)),
                ("Disable all", False, "power", on),
            ]
            if wanted
        ]

    def section_of(self, n):
        """The heading a mod is listed under on Installed: its own group first, then its state."""
        if group := self.lib.group(n):
            return "group", group
        return "state", "Enabled" if n in self.lib.enabled else "Disabled"

    def collapse(self, section):
        self.collapsed.symmetric_difference_update({section})
        self.redraw()

    def redraw(self):
        self.show_page(self.area.verticalScrollBar().value())

    def set_layout(self, key):
        self.lib.config["layout"] = key
        self.lib.save()
        self.redraw()

    def reset_filters(self):
        self.category = self.filter = ""
        self.browse_offset = 0
        self.show_page()

    def set_filter(self, k, v):
        setattr(self, k, v)
        if k == "sort":
            self.config("sort", v)
        self.browse_offset = 0
        self.show_page()

    def sorts(self):
        self.menu(
            [(k, lambda v=k: self.set_filter("sort", v), "check" if k == self.sort else "") for k in SORTS]
        )

    def categories(self):
        cats = sorted(
            {self.lib.category(n) for n in self.lib.order}
            if self.page == "Installed"
            else {i.get("category") for i in self.remote.values()} - {None, ""}
        )
        self.menu(
            [("All categories", lambda: self.set_filter("category", ""), "" if self.category else "check")]
            + [
                (k, lambda v=k: self.set_filter("category", v), "check" if k == self.category else "")
                for k in cats
            ]
        )

    def filters(self):
        states = (
            ["Enabled", "Disabled", "Issues", "Updates", "Local", "Notes", "AML"]
            if self.page == "Installed"
            else ["Installed", "Available"]
        )
        symbols = {
            "Enabled": "check",
            "Disabled": "close",
            "Issues": "issues",
            "Updates": "updates",
            "Local": "folder",
            "Notes": "edit",
            "AML": "branch",
            "Installed": "box",
            "Available": "download",
            "Favourites": "star",
        }
        self.menu(
            [("All mods", self.reset_filters, "grid"), ("Category…", self.categories, "tag"), None]
            + [(k, lambda v=k: self.set_filter("filter", v), symbols[k]) for k in states + ["Favourites"]]
        )

    def select_mode(self):
        self.close_inspector()
        self.selecting = not self.selecting
        self.selection.clear()
        self.anchor = None
        self.redraw()

    def select_all(self):
        self.selection = set(self.visible)
        self.update_selection()

    def pick(self, n):
        if n:
            self.selection.symmetric_difference_update({n})
            self.anchor = n
        else:
            self.selection.clear()
        self.update_selection()

    def pick_more(self, n, to_here):
        """Ctrl+click adds one mod. Shift+click adds every mod from the last one picked, or the open one."""
        if not self.selecting:
            start = self.inspecting[0] if self.inspecting else None
            self.select_mode()
            self.anchor = start
            if start and not to_here:
                self.selection.add(start)
        shown = [c.n for c in self.cards]
        if not to_here or self.anchor not in shown:
            return self.pick(n)
        first, last = sorted((shown.index(self.anchor), shown.index(n)))
        self.selection.update(shown[first : last + 1])
        self.update_selection()

    def keyPressEvent(self, event):
        """Keys for the mods on Installed. Text fields and open panels use the same ones themselves."""
        if self.page != "Installed" or self.steps or self.actions or self.commands:
            return super().keyPressEvent(event)
        if event.matches(QKeySequence.SelectAll):
            if not self.selecting:
                self.select_mode()
            self.select_all()
        elif event.key() == Qt.Key_Delete and self.selection:
            self.remove(self.selection)
        else:
            super().keyPressEvent(event)

    def update_selection(self):
        for button in self.selection_buttons:
            button.setEnabled(bool(self.selection))
        self.picklabel.setText(f"{len(self.selection)} selected")
        for c in self.cards:
            c.update()

    def toggle(self, names, state):
        if state:
            self.lib.enabled.update(names)
        else:
            self.lib.enabled.difference_update(names)
        self.redraw()

    def move_mod(self, n, target, after):
        """Place a mod dragged on Installed next to another one. Saving works like the Load order page."""
        order = [m for m in self.lib.order if m != n]
        order.insert(order.index(target) + after, n)
        if order == self.lib.order:
            return
        self.lib.order = order
        self.redraw()
        self.hint(f"Moved {self.lib.title(n)} to position {order.index(n) + 1}")

    def track(self):
        """Note each pending change for undo and redo, and say in the bar what is not applied yet."""
        lib = self.lib
        now = lib.order.copy(), lib.enabled.copy()
        if self.base is not lib.initial:  # The files were read again, so earlier steps mean nothing now.
            self.base = lib.initial
            self.tracked = tuple(v.copy() for v in lib.initial)
            self.steps_back, self.steps_ahead = [], []
        if now != self.tracked:
            self.steps_back.append(self.tracked)
            self.steps_ahead.clear()
            self.tracked = now
        self.unsaved.setText(lib.pending())
        self.unsaved.setToolTip(d.split(lib.describe_changes())[1] if lib.dirty else "")
        self.bar.setVisible(lib.dirty)

    def step(self, source, target, nothing):
        if not source:
            return self.hint(nothing)
        target.append(self.tracked)
        self.tracked = source.pop()
        self.lib.order, self.lib.enabled = (v.copy() for v in self.tracked)
        self.redraw()

    def undo(self):
        """Take back the last pending change, or else what the notice on screen offers to undo."""
        if not self.steps_back and not self.status.action.isHidden():
            return self.status.answer()
        self.step(self.steps_back, self.steps_ahead, "No pending change to undo")

    def redo(self):
        self.step(self.steps_ahead, self.steps_back, "Nothing to redo")

    def discard(self):
        """Take back every pending change. Undo brings them back one by one."""
        if self.lib.dirty:
            self.lib.order, self.lib.enabled = (v.copy() for v in self.lib.initial)
            self.redraw()

    def confirm_order(self):
        if self.lib.aml and not self.confirm(
            "Auto Mod Loading", "AML may override this list. Write it anyway?"
        ):
            return False
        return not any(i.kind in ("Missing", "Order") for i in self.lib.problems) or self.confirm(
            "Clean order", "Omit missing and duplicate entries? The original order will be backed up."
        )

    def apply(self, force=False):
        if not (self.lib.dirty or force):
            return True
        if not self.confirm_order():
            return False
        try:
            self.lib.apply()
        except (OSError, ValueError) as e:
            self.fail(e)
            return False
        self.redraw()
        self.hint("Saved load order   ·   " + str(len(self.lib.enabled)) + " enabled")
        return True

    def order_page(self):
        l = self.lib
        self.search = d.Search(self.queries.get("Load order", ""), "Find a mod")
        self.search.setMinimumWidth(130)
        self.search.setMaximumWidth(230)
        self.search.textChanged.connect(self.find_in_order)
        self.search.returnPressed.connect(self.next_in_order)
        self.title.addWidget(self.search, 1)
        self.title.addWidget(btn("Sorting rules", self.rules_editor, "settings"))
        self.title.addWidget(btn("Auto-sort", self.autosort, "order", "primary"))
        self.head.addWidget(
            label(
                "Drag to reorder. Later mods have higher priority.",
                "muted",
                True,
            )
        )
        self.orderlist = QListWidget()
        w = self.orderlist
        w.setSelectionMode(QAbstractItemView.ExtendedSelection)
        w.setDragDropMode(QAbstractItemView.InternalMove)
        w.setDefaultDropAction(Qt.MoveAction)
        d.Columns(w)
        for n in l.order:
            i = QListWidgetItem(w)
            i.setData(Qt.UserRole, n)
            i.setSizeHint(d.QSize(0, 40))
            i.setCheckState(Qt.Checked if n in l.enabled else Qt.Unchecked)
            i.setToolTip(n)
        self.renumber()
        w.itemChanged.connect(self.order_toggle)
        w.model().rowsMoved.connect(self.reordered)
        w.itemDoubleClicked.connect(lambda i: self.details(i.data(Qt.UserRole)))
        self.stack.addWidget(w, 1)
        moves = [
            btn(s, lambda v=s: self.move_selected(v), key)
            for s, key in (
                ("Top", "top"),
                ("Up", "up1"),
                ("Down", "down1"),
                ("Bottom", "bottom"),
                ("Move to…", "order"),
            )
        ]
        states = [
            btn("Enable", lambda: self.order_enable(True)),
            btn("Disable", lambda: self.order_enable(False)),
        ]

        def selected():
            for b in moves + states:
                b.setEnabled(bool(w.selectedItems()))

        w.itemSelectionChanged.connect(selected)
        selected()
        self.stack.addLayout(row(*moves, None, *states))
        if self.queries.get("Load order"):
            QTimer.singleShot(0, self.next_in_order)

    def matches_order(self, n):
        q = self.queries.get("Load order", "").casefold().split()
        text = f"{self.lib.title(n)} {n}".casefold()
        return all(word in text for word in q)

    def find_in_order(self, text):
        """Jump to the first match and dim the rest. Every row stays, so dragging works as always."""
        self.queries["Load order"] = text
        self.renumber()
        if text.strip():
            self.orderlist.setCurrentRow(-1)
            self.next_in_order()
        else:
            self.orderlist.clearSelection()

    def next_in_order(self):
        """Select the next match, starting over after the last one."""
        w = self.orderlist
        found = [i for i in range(w.count()) if self.matches_order(w.item(i).data(Qt.UserRole))]
        if not found or not self.queries.get("Load order", "").strip():
            return w.clearSelection()
        target = next((i for i in found if i > w.currentRow()), found[0])
        w.setCurrentRow(target)
        w.scrollToItem(w.item(target), QAbstractItemView.PositionAtCenter)

    def renumber(self):
        w = self.orderlist
        w.blockSignals(True)
        for j in range(w.count()):
            i = w.item(j)
            n = i.data(Qt.UserRole)
            i.setText(f"{j + 1:02}       {self.lib.title(n)}")
            i.setData(d.Columns.ROLE, n)
            shown = "#f2f2f3" if n in self.lib.enabled else "#87878c"
            i.setForeground(d.QColor(shown if self.matches_order(n) else "#4d4d53"))
        w.blockSignals(False)

    def order_toggle(self, i):
        n = i.data(Qt.UserRole)
        if i.checkState() == Qt.Checked:
            self.lib.enabled.add(n)
        else:
            self.lib.enabled.discard(n)
        self.track()
        self.renumber()

    def order_enable(self, state):
        """Turn the selected mods on or off, as one step for undo."""
        w = self.orderlist
        w.blockSignals(True)
        for i in w.selectedItems():
            i.setCheckState(Qt.Checked if state else Qt.Unchecked)
        w.blockSignals(False)
        names = {i.data(Qt.UserRole) for i in w.selectedItems()}
        self.lib.enabled = self.lib.enabled | names if state else self.lib.enabled - names
        self.track()
        self.renumber()

    def reordered(self, *args):
        w = self.orderlist
        self.lib.order = [w.item(i).data(Qt.UserRole) for i in range(w.count())]
        self.renumber()
        self.track()

    def move_selected(self, v):
        w = self.orderlist
        sel = sorted(w.row(i) for i in w.selectedItems())
        if not sel:
            return
        offset = {
            "Up": max(0, sel[0] - 1),
            "Down": min(w.count() - len(sel), sel[-1] - len(sel) + 2),
            "Top": 0,
            "Bottom": w.count() - len(sel),
        }.get(v)
        if offset is None:
            pos, ok = self.ask_number("Move mods", "First position", 1, 1, w.count() - len(sel) + 1)
            if not ok:
                return
            offset = pos - 1
        items = [w.takeItem(i) for i in reversed(sel)]
        for i in items:
            w.insertItem(offset, i)
            i.setSelected(True)
        self.reordered()
        w.scrollToItem(w.item(offset))

    def autosort(self):
        self.lib.order = self.lib.sorted_order()
        self.go("Load order")
        self.hint("Moved only the mods your rules and .mod files place elsewhere. Review before applying.")

    def fix_dependencies(self):
        enabled = self.lib.enabled.copy()
        while True:
            new = {
                a
                for a, b, url in self.lib.edges()
                if url is not None and b in enabled and a in self.lib.order
            } - enabled
            if not new:
                break
            enabled.update(new)
        order = self.lib.sorted_order()
        self.lib.enabled = enabled
        self.lib.order = order
        self.redraw()
        self.hint(
            "Enabled installed requirements and sorted the order. Review remaining issues before applying."
        )

    def refresh_thumb(self, n):
        self.thumbs.refresh(self.lib.info(n))
        self.hint("Requested Nexus thumbnail for " + self.lib.title(n))

    def reset_cover(self, n):
        (self.lib.root / "covers" / (n + ".jpg")).unlink(missing_ok=True)
        self.log("Mods", "Reset the artwork of " + self.lib.title(n))
        self.redraw()

    def favorite(self, n):
        on = not self.lib.info(n).get("favorite")
        self.lib.meta.setdefault(n, {})["favorite"] = on
        self.log(
            "Mods", f"{'Added' if on else 'Removed'} {self.lib.title(n)} {'to' if on else 'from'} favourites"
        )
        self.write_meta()

    def write_meta(self):
        dump(self.lib.root / "metadata.json", self.lib.meta)
        self.redraw()

    def metadata(self, n):
        dlg, l = self.dialog("Notes & metadata")
        info = self.lib.info(n)
        form = QFormLayout()
        l.addLayout(form)
        fields = {}
        for k in ("name", "version", "author", "category", "url", "source_code_url", "description", "notes"):
            val = self.lib.version(n) if k == "version" else info.get(k, "")
            w = QLineEdit(val) if k not in ("description", "notes") else QPlainTextEdit(val)
            if isinstance(w, QPlainTextEdit):
                w.setFixedHeight(90)
            fields[k] = w
            names = {"url": "Nexus page", "source_code_url": "Source code link"}
            form.addRow(names.get(k, k.capitalize()), w)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Save", dlg.accept, "save", "primary")))
        if dlg.exec():
            if fields["url"].text().strip() != info.get("url", ""):
                self.lib.meta.setdefault(n, {}).pop("nexus_picture_url", None)
                self.lib.meta[n].pop("file_id", None)
                self.lib.latest.pop(n, None)
                dump(self.lib.root / "updates.json", self.lib.latest)
            edits = []
            for k, w in fields.items():
                val = w.text() if isinstance(w, QLineEdit) else w.toPlainText()
                if val != (self.lib.version(n) if k == "version" else info.get(k, "")):
                    entry = self.lib.meta.setdefault(n, {})
                    if k == "version":
                        for field in VERSION_FIELDS:
                            entry.pop(field, None)
                    entry[k] = val.strip()
                    edits.append(k.replace("_", " "))
            if edits:
                self.log("Mods", f"Edited {self.lib.title(n)}   ·   " + journal.names(edits))
            self.write_meta()

    def add_menu(self):
        self.menu(
            [
                ("Install archives…", self.files, "download"),
                ("Install folder or Vortex staging…", self.folder, "folder"),
                ("Paste NXM link…", self.paste_link, "link"),
                ("Browse mods", lambda: self.go("Browse"), "compass"),
            ]
        )

    def files(self):
        if self.no_game():
            return
        paths = self.pick_path(
            "Install mods",
            str(downloads_dir(self.lib)),
            "Archives (*.zip *.7z *.rar *.tar *.tar.gz *.tgz);;All files (*)",
            multiple=True,
        )
        if paths:
            self.install(list(map(Path, paths)))

    def folder(self):
        if not self.no_game() and (path := self.pick_path("Choose a mod or staging folder", folder=True)):
            self.install([Path(path)])

    def dragEnterEvent(self, e):
        if not self.steps and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if len(urls) == 1 and urls[0].scheme() == "nxm":
            self.handle_link(urls[0].toString())
        else:
            self.install([Path(u.toLocalFile()) for u in urls if u.isLocalFile()])

    def review_install(self, plan, versions=None, changes=None, requires=None, failed=()):
        dlg, layout = self.dialog("Review installation", 630)
        layout.addWidget(
            label(
                "Only install files you trust. "
                + (
                    "Hammer backs up your mods first."
                    if storage.wanted(self.lib, "Install")
                    else "Automatic backups before installing are off, so replaced files are gone for good."
                ),
                "muted",
                True,
            )
        )
        if edited := [self.lib.title(n) for n in plan.mods if self.lib.edited(n)]:
            text = (
                f"You changed files in {journal.names(edited, 6)} since installing "
                f"{'it' if len(edited) == 1 else 'them'}. Installing replaces those changes."
            )
            hint = label(text, "", True)
            hint.setStyleSheet("color:" + d.ACCENT)
            layout.addWidget(hint)
        items = QListWidget()
        items.setMinimumHeight(185)
        layout.addWidget(items)
        d.Columns(items)
        for n in plan.files:
            item = QListWidgetItem(icon("tools", d.ACCENT), n, items)
            item.setData(d.Columns.ROLE, "Game file")
        if plan.sorting:
            item = QListWidgetItem(icon("order", d.ACCENT), plan.sorting.name, items)
            item.setData(d.Columns.ROLE, "Sort order file")
        rows = {}
        for n in plan.mods:
            item = QListWidgetItem(self.lib.title(n), items)
            item.setData(d.Columns.ROLE, self.version_change(n, plan.mods[n], versions))
            item.setData(Qt.UserRole, n)
            item.setToolTip(n)
            if n not in SYSTEM:
                item.setCheckState(Qt.Checked)
                rows[n] = item
            else:
                item.setIcon(icon("layers", d.ACCENT))
        if changes:
            caption = label("", "muted")
            notes = QPlainTextEdit()
            notes.setReadOnly(True)
            notes.setMinimumHeight(150)
            layout.addWidget(caption)
            layout.addWidget(notes)

            def show_changes(*_):
                current = items.currentItem()
                n = current.data(Qt.UserRole) if current else None
                caption.setText("What's new in " + self.lib.title(n) if n else "What's new")
                notes.setPlainText(changes.get(n) or "The author has not written release notes for this mod.")

            items.currentItemChanged.connect(show_changes)
            first = next((i for i in range(items.count()) if items.item(i).data(Qt.UserRole) in changes), 0)
            items.setCurrentRow(first)
        if failed:
            lines = [f"{title}: {reason}" for title, reason in failed[:4]]
            if len(failed) > 4:
                lines.append(f"{len(failed) - 4} more are in the activity log.")
            hint = label("Left out, because these failed:\n" + "\n".join(lines), "", True)
            hint.setStyleSheet("color:" + d.BAD)
            layout.addWidget(hint)
        missing = self.missing_requirements(set(plan.mods), requires)
        if missing := [name for folder, (name, *_) in missing.items() if folder not in plan.mods]:
            hint = label("Also needed and not installed: " + ", ".join(missing), "", True)
            hint.setStyleSheet("color:" + d.ACCENT)
            layout.addWidget(hint)
        active = QCheckBox("Enable newly installed mods")
        active.setChecked(self.lib.pref("activate"))
        if set(rows) - set(self.lib.folders):
            layout.addWidget(active)
        layout.addLayout(
            row(None, btn("Cancel", dlg.reject), btn("Install", dlg.accept, "download", "primary"))
        )
        if not dlg.exec():
            return None
        for n, item in rows.items():
            if item.checkState() != Qt.Checked:
                del plan.mods[n]
        if not (plan.mods or plan.files or plan.sorting):
            return None
        return active.isChecked()

    def version_change(self, n, folder, versions):
        """Describe what installing this folder changes."""
        new = version_text((versions or {}).get(n, {}).get("version"))
        if not new:
            new, _ = declared_version(folder, read(folder / (n + ".mod")))
        if n not in self.lib.folders:
            return "New" + ("   " + new if new else "")
        old = self.lib.version(n)
        if not new or not old:
            return f"Replace   {old or 'unknown version'}   →   {new or 'unknown version'}"
        if new == old:
            return f"Reinstall   {new}"
        older = release_order(new) < release_order(old)
        return f"{old}   →   {new}" + ("   (older than yours)" if older else "")

    def read_archive(self, path, dest, source):
        """What one archive, folder or sort order file contains, as (plan, mod folder the source describes)."""
        part = storage.Plan()
        if path.is_file() and path.suffix.lower() == ".txt":
            part.use_sort(path)
            return part, ""
        if path.is_file():
            storage.extract(path, dest)
            path = dest
        part.add(path)
        expected = source["name"] if source else ""
        if part.mods and expected in self.lib.folders and expected not in part.mods:
            raise ValueError(
                f"The archive for {expected} contains a different mod. Review its files on Nexus."
            )
        if len(part.mods) == 1:
            return part, next(iter(part.mods))
        return part, expected if expected in part.mods else ""

    def install(self, paths, sources=None, failed=()):
        """Review and install archives, folders and sort order files.

        sources describes each path that came from Nexus: the mod's name, the record to keep, its changes and
        its requirements. failed lists what could not be downloaded, as (title, reason)."""
        if not paths or self.no_game():
            return
        failed = list(failed)
        with tempfile.TemporaryDirectory() as tmp:
            plan = storage.Plan()
            used, known, changes, requires = [], {}, {}, {}
            for i, (path, source) in enumerate(zip(paths, sources or [None] * len(paths), strict=True)):
                try:
                    part, name = self.read_archive(path, Path(tmp) / str(i), source)
                    plan.merge(part)
                except (OSError, ValueError) as error:
                    if len(paths) == 1 and not failed:
                        raise
                    title = (
                        source["record"].get("name") or self.lib.title(source["name"])
                        if source
                        else path.name
                    )
                    failed.append((title, str(error)))
                    continue
                used.append(path)
                if source and name:
                    known[name] = source["record"]
                    requires[name] = source["requires"]
                    if source["changes"]:
                        changes[name] = source["changes"]
                elif name and path.is_file() and (record := self.lib.archive_version(name, path)):
                    known[name] = record
            for title, reason in failed:
                self.log("Problems", f"Left out {title}   ·   {reason}")
            if not used:
                raise ValueError("\n".join(f"{title}: {reason}" for title, reason in failed))
            offered = set(plan.mods)
            activate = self.review_install(plan, known, changes, requires, failed)
            if activate is None:
                return
            if not self.clean() or not self.game_closed():
                return
            lines = [
                ("Updated " if n in self.lib.folders else "Installed ")
                + f"{self.lib.title(n)}   ·   {self.version_change(n, folder, known)}"
                for n, folder in plan.mods.items()
            ] + ["Installed game file " + n for n in plan.files]
            new = [n for n in plan.mods if n not in self.lib.folders]
            before = {n: dict(self.lib.meta.get(n, {})) for n in plan.mods}
            saved = plan.install(self.lib, activate=activate)
            for message in lines:
                self.log("Mods", message)
            for n in plan.mods:
                if record := known.get(n):
                    entry = self.lib.meta.setdefault(n, {})
                    entry.pop("version_source", None)
                    # The version holds for these files. After an update by hand, the mod's own one counts.
                    entry.update(record, version_digest=entry["installed_digest"])
            if known:
                dump(self.lib.root / "metadata.json", self.lib.meta)
        archives = [p for p in used if p.suffix.lower() != ".txt"]
        cleared = self.clear_archives(archives) if archives and offered == set(plan.mods) else 0
        self.reload()
        self.drop_arrivals([p for p in used if p.parent == downloads_dir(self.lib)])
        self.go("Installed")
        if cleared:
            self.log("Mods", f"Moved {cleared} installed archive{'s' * (cleared > 1)} to the trash")
        what = [self.lib.title(n) for n in plan.mods]
        if plan.files:
            what.append(f"{len(plan.files)} game file{'s' * (len(plan.files) != 1)}")
        if plan.sorting:
            what.append("the sort order " + plan.sorting.name)
        self.hint(
            "Installed "
            + journal.names(what, 4)
            + (f"   ·   Moved {cleared} archive{'s' * (cleared > 1)} to the trash" if cleared else ""),
            # Loader files and sort orders are not part of this, and Hammer never removes a core component.
            (lambda: self.take_back(saved, before, new))
            if saved and before and not (plan.files or plan.sorting or set(new) & set(SYSTEM))
            else None,
        )
        self.offer_requirements(set(plan.mods), requires)
        self.finish_code(set(plan.mods))

    def clear_archives(self, paths):
        """Move installed archives out of the download folder. They can be recovered from the trash."""
        if not self.lib.pref("clear_archives"):
            return 0
        folder = downloads_dir(self.lib).resolve()
        return sum(
            QFile.moveToTrash(str(p))[0]
            for p in paths
            if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(folder)
        )

    def remove(self, names):
        names = set(names)
        if not names or not self.clean():
            return
        needed = [self.lib.title(n) for n in self.dependents(names)]
        warning = (
            f"\n\nStill needed by {', '.join(needed[:8])}. "
            f"{'It' if len(needed) == 1 else 'They'} may stop working."
            if needed
            else ""
        )
        saved = storage.wanted(self.lib, "Removal")
        these = "this folder" if len(names) == 1 else f"these {len(names)} folders"
        question = (
            f"Back up and remove {these}?"
            if saved
            else f"Permanently delete {these}? Automatic backups before removing are off."
        )
        # A broken folder has no mod to name.
        listed = sorted((n if n in self.lib.broken else self.lib.title(n) for n in names), key=str.casefold)
        count = len(listed)
        listed = listed[:25]
        if count > len(listed):
            listed.append(f"and {count - len(listed)} more")
        if (
            self.confirm(
                "Remove mods",
                question + "\n\n" + "\n".join(listed) + warning,
                "Remove",
                "danger",
            )
            and self.game_closed()
        ):
            titles = journal.names((self.lib.title(n) for n in sorted(names)), 40)
            before = {n: dict(self.lib.meta.get(n, {})) for n in names}
            snapshot = storage.Plan().install(self.lib, remove=names, reason="Removal")
            self.log("Mods", "Removed " + titles)
            self.selection.clear()
            self.selecting = False
            self.redraw()
            self.hint(
                f"Removed {titles if len(names) == 1 else f'{len(names)} mods'}."
                + (" The backup is under Backups." if saved else ""),
                (lambda: self.take_back(snapshot, before)) if snapshot else None,
            )

    def take_back(self, snapshot, before, new=()):
        """Undo an installation or removal: bring back the mods and the load order from just before it.

        before holds what Hammer knew about each of those mods. new lists the ones that were not there."""
        if self.finder_busy() or not self.clean() or not self.game_closed():
            return
        if not snapshot.is_file():
            return self.fail("The backup of this change is gone, so it cannot be undone.")
        with tempfile.TemporaryDirectory() as tmp:
            plan = storage.Plan()
            for n in before:
                if n not in new:
                    plan.mods[n] = storage.take(snapshot, n, Path(tmp))
            order = storage.saved_order(snapshot)
            plan.install(self.lib, [n for n in new if n in self.lib.folders], order, "Undo")
        for n, entry in before.items():
            self.lib.meta[n] = entry
            if not entry:
                del self.lib.meta[n]
        dump(self.lib.root / "metadata.json", self.lib.meta)
        self.reload()
        titles = journal.names(map(self.lib.title, before), 6)
        self.notify(("Removed " if set(new) == set(before) else "Brought back ") + titles, "Mods")

    def repair(self, n, t):
        if not self.clean():
            return
        plan = storage.Plan()
        plan.add(self.lib.mods / n)
        if set(plan.mods) != {t}:
            raise ValueError("Multiple mods found. Use Install folder.")
        taken = t in self.lib.folders
        if taken:
            title = self.lib.title(t)
            question = (
                f"{title} is already installed. Replace it with the copy in {n}? Hammer backs up both first."
            )
            if self.lib.edited(t):
                question += f"\n\nYou changed files in {title} since installing it."
            answer = self.confirm("Repair folder", question, "Replace", "danger")
        else:
            action = "Back up" if storage.wanted(self.lib, "Repair") else "Replace"
            answer = self.confirm("Repair folder", f"{action} {n} and reinstall as {t}?")
        if answer and self.game_closed():
            # Replacing a second mod always saves a backup, also when those before a repair are off.
            plan.install(self.lib, remove=[n], reason="Replacement" if taken else "Repair")
            self.redraw()
            self.notify(f"Repaired {n} as {t}", "Mods")


def report(win, typ, value, tb):
    """Log an exception that nothing handled, with where it came from, and show it when there is a window."""
    details = "".join(traceback.format_exception(typ, value, tb))
    print(details, file=sys.stderr)
    # The messages of these are written for people. Others can be as short as the name of a missing key.
    if isinstance(value, (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile)):
        text = str(value)
    else:
        text = f"Unexpected error, {typ.__name__}: {value}. The activity log has the details."
    if win and QThread.currentThread() is win.thread():
        return win.fail(text, details)
    root = win.lib.root if win else ROOT
    journal.record(root, "Problems", text if win else "Hammer could not start. " + text)
    journal.record_details(root, details)


def main():
    win = None

    def handler(typ, value, tb):
        if "--self-test" in sys.argv:
            traceback.print_exception(typ, value, tb)
            return app.exit(1)
        report(win, typ, value, tb)

    app = scaled_application(ROOT, sys.argv)
    sys.excepthook = handler
    app.setStyle("Fusion")
    app.setApplicationName("Hammer")
    app.setDesktopFileName("hammer")
    links = [arg for arg in sys.argv[1:] if arg.lower().startswith("nxm://")]
    router = None
    if "--self-test" not in sys.argv:
        try:
            router = LinkRouter(ROOT)
            if not router.start(links):
                return 0
        except OSError:
            if router:
                router.close()
            router = None
    win = Hammer()
    if router:
        router.listen(win)
        app.aboutToQuit.connect(router.close)

    if "--self-test" in sys.argv:
        win.show()

        def test():
            import shutil

            try:
                env = desktop.host_env()
                if opener := shutil.which("kde-open", path=env.get("PATH")):
                    probe = subprocess.run(
                        [opener, "--version"],
                        env={**env, "QT_QPA_PLATFORM": "offscreen"},
                        timeout=10,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if probe.returncode:
                        raise RuntimeError("KDE desktop integration failed. " + probe.stderr[-400:])
                    print("System opener loaded", probe.stdout.strip(), flush=True)
                for name, _ in PAGES:
                    win.go(name)
                    app.processEvents()
                for tab in TABS:
                    win.switch_preferences(tab)
                    app.processEvents()
                win.small = True
                win.go("Installed")
                if win.lib.order:
                    win.details(win.lib.order[0])
                    app.processEvents()
                    win.mod_menu(win.lib.order[0])
                    app.processEvents()
                    win.close_inspector()
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td)
                    with zipfile.ZipFile(tmp / "check.zip", "w") as z:
                        z.writestr("Demo/Demo.mod", "return {}")
                    storage.extract(tmp / "check.zip", tmp / "dest")
                    plan = storage.Plan()
                    plan.add(tmp / "dest")
                    if "Demo" not in plan.mods:
                        raise RuntimeError("Archive self-test failed")
                print(
                    f"Passed {len(PAGES)} views and archive import. Found {len(win.lib.order)} mods and {len(win.lib.rules)} rule lists.",
                    flush=True,
                )
                app.quit()
            except Exception:  # noqa: BLE001 - the packaged smoke test must always return an exit code
                traceback.print_exc()
                app.exit(1)

        QTimer.singleShot(100, test)
    if "--self-test" not in sys.argv:
        win.begin(bool(links))
        for link in links:
            win.receive_link(link)
    code = app.exec()
    if win.restarting:
        desktop.relaunch()
    return code


if __name__ == "__main__":
    sys.exit(main())
