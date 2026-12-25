# SPDX-License-Identifier: GPL-3.0-or-later
"""Ctrl+K: jump to any mod, page or action."""

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

import design as d
from design import box, label
from keys import ACTIONS, shown
from prefs import TABS

LIMIT = 9
LOOSE = 100  # Letters in order, such as "sldpl" for Solo Play. Only used when nothing else matches.


def score(query, title, keywords=""):
    """Lower is better. None means no match. Every word has to match."""
    title, text = title.casefold(), (title + " " + keywords).casefold()
    total = 0
    for word in query.casefold().split():
        if title.startswith(word):
            continue
        if any(part.startswith(word) for part in title.replace("_", " ").split()):
            total += 1
        elif word in title:
            total += 2
        elif word in text:
            total += 4
        else:
            letters = iter(title)
            if len(word) < 3 or not all(c in letters for c in word):
                return None
            total += LOOSE
    return total


class CommandBar(QWidget):
    def __init__(self, ui, commands):
        super().__init__(ui.stage)
        self.ui, self.commands = ui, commands
        # Keys replace the hint of the actions that have them. A mod can share its name with an action.
        named = {title: shown(ui.keys_for(a)) for a, (title, _) in ACTIONS.items()}
        self.keys = {(t, h): named.get(t) for t, h, *_ in commands if h in ("Play", "Action", "Page")}
        self.setObjectName("sheet")
        self.setAttribute(Qt.WA_StyledBackground)
        self.panel = QWidget(self)
        self.panel.setObjectName("command")
        self.panel.setAttribute(Qt.WA_StyledBackground)
        layout = box(QVBoxLayout, self.panel, 10, 8)
        self.search = d.Search("", "Find a mod, page or action")
        self.search.setFixedHeight(42)
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self.fill)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("commandList")
        self.list.setStyleSheet(
            "QListWidget {border:none;background:transparent;padding:0;}"
            "QListWidget::item {border:none;border-radius:8px;padding:0;}"
        )
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda _: self.run())
        layout.addWidget(self.list)
        self.resize(ui.stage.size())
        self.fill("")
        self.show()
        self.raise_()
        self.search.setFocus()

    def fill(self, text):
        text = text.strip()
        ranked = []
        for i, command in enumerate(self.commands):
            title, hint, _, _, keywords, first = command
            value = (0 if first else None) if not text else score(text, title, keywords + " " + hint)
            if value is not None:
                # A mod itself comes before its settings page.
                ranked.append((value + (hint == "Settings" and bool(text)), i, command))
        if any(r[0] < LOOSE for r in ranked):
            ranked = [r for r in ranked if r[0] < LOOSE]
        self.shown = [c for _, _, c in sorted(ranked, key=lambda r: r[:2])[:LIMIT]]
        self.list.clear()
        for title, hint, key, *_ in self.shown:
            item = QListWidgetItem(self.list)
            item.setSizeHint(d.QSize(0, 40))
            line = QWidget()
            line.setAttribute(Qt.WA_TransparentForMouseEvents)
            content = box(QHBoxLayout, line, (11, 0, 12, 0), 12)
            content.addWidget(d.glyph(key, "#b4b3ba", 18))
            content.addWidget(label(title), 1)
            content.addWidget(label(self.keys.get((title, hint)) or hint, "muted"))
            self.list.setItemWidget(item, line)
        if not self.shown:
            item = QListWidgetItem("   Nothing matches", self.list)
            item.setFlags(Qt.NoItemFlags)
            item.setSizeHint(d.QSize(0, 40))
        self.list.setFixedHeight(40 * max(1, len(self.shown)))
        self.list.setCurrentRow(0)
        self.place()

    def place(self):
        width = min(620, self.width() - 60)
        height = self.panel.layout().sizeHint().height()
        self.panel.setGeometry((self.width() - width) // 2, min(96, self.height() // 8), width, height)

    def resizeEvent(self, event):
        self.place()

    def run(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self.shown):
            return
        fn = self.shown[row][3]
        self.ui.close_commands()
        QTimer.singleShot(0, fn)

    def eventFilter(self, source, event):
        if event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_Tab) and self.shown:
                move = -1 if key == Qt.Key_Up else 1
                self.list.setCurrentRow((self.list.currentRow() + move) % len(self.shown))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.run()
                return True
            if key == Qt.Key_Escape or (key == Qt.Key_K and event.modifiers() & Qt.ControlModifier):
                self.ui.close_commands()
                return True
        return super().eventFilter(source, event)

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.ui.close_commands()


class Commands:
    commands = None

    def command_bar(self):
        if self.steps or self.commands:
            return
        self.dismiss_menu()
        for shortcut in self.shortcuts:
            shortcut.setEnabled(False)
        self.workspace.setEnabled(False)
        self.commands = CommandBar(self, self.command_list())

    def close_commands(self):
        if not self.commands:
            return
        self.commands.hide()
        self.commands.deleteLater()
        self.commands = None
        self.workspace.setEnabled(True)
        for shortcut in self.shortcuts:
            shortcut.setEnabled(True)

    def command_list(self):
        """Entries are (title, hint, icon, action, extra search words, shown before typing)."""
        from app import PAGES

        lib = self.lib

        def settings(tab):
            self.pref_tab = tab
            self.go("Settings")

        items = [
            ("Launch modded", "Play", "play", lambda: self.launch(True), "start game darktide", True),
            ("Launch vanilla", "Play", "gamepad", lambda: self.launch(False), "start game unmodded", True),
            ("Check for updates", "Action", "refresh", self.check_updates, "nexus", True),
            ("Install archives…", "Action", "download", self.files, "add mods zip", True),
            ("Back up mods now", "Action", "archive", self.manual_backup, "snapshot", True),
            ("Auto-sort load order", "Action", "order", self.autosort, "", True),
            ("Find a problem mod", "Action", "target", self.start_finder, "crash broken bisect half", True),
        ]
        if self.game_state == "running":
            items[:0] = [
                ("Restart Darktide", "Play", "refresh", self.restart_game, "reload mods start again", True),
                ("Stop Darktide", "Play", "stop", self.stop_game, "close quit end frozen kill", True),
            ]
        items += [
            (name, "Page", key, lambda n=name: self.go(n), "open go", name in ("Browse", "Issues"))
            for name, key in PAGES
        ]
        items += [
            (f"{tab} settings", "Page", "gear", lambda t=tab: settings(t), "preferences", False)
            for tab in TABS
        ]
        items += [
            (title, "Action", key, fn, words, False)
            for title, key, fn, words in [
                ("Install folder…", "folder", self.folder, "add mods vortex"),
                ("Paste NXM link…", "link", self.paste_link, "download"),
                ("Open a Nexus collection…", "layers", self.collection, "modlist"),
                ("Trending mods on Nexus", "trending", lambda: self.load_feed("Trending"), "discover"),
                ("New mods on Nexus", "sparkles", lambda: self.load_feed("New"), "discover latest"),
                ("Select several mods", "select", self.select_mods, "bulk"),
                ("Copy mod list", "copy", self.copy_list, "text share discord names versions"),
                ("Open mods folder", "folder", lambda: self.open_path(lib.mods), "files"),
                ("Open game folder", "folder", lambda: self.open_path(lib.game), "files"),
                ("Edit game settings", "settings", self.mod_settings, "user_settings config"),
                ("New profile", "layers", lambda: (self.go("Profiles"), self.create_profile()), "copy"),
                ("Import profile code…", "link", self.import_code, "share paste"),
                ("Steam launch options", "rocket", self.launch_options, "gamemode mangohud arguments memory"),
                ("Undo the last change", "undo", self.undo, "pending"),
                ("Redo", "refresh", self.redo, "pending change again"),
                ("Discard all changes", "close", self.discard, "pending undo"),
                ("Mod overlap", "layers", self.overlap_view, "hooks conflicts shared functions"),
                (
                    "Go back to an earlier setup",
                    "clock",
                    lambda: self.go("Play history"),
                    "history sessions undo",
                ),
                ("Refresh library", "refresh", self.reload, "reload rescan"),
                ("Collapse or expand sidebar", "panelLeft", self.compact_rail, "menu"),
            ]
        ]
        for g in self.group_names():
            for verb, state in (("Enable", True), ("Disable", False)):
                fn = lambda g=g, s=state: self.toggle(self.group_members(g), s)
                items.append((f"{verb} the group {g}", "Group", "layers", fn, "turn on off switch", False))
        for n in [*lib.order, *(n for n in lib.folders if n not in lib.order)]:
            title, info = lib.title(n), lib.info(n)
            on = n in lib.enabled
            words = f"{n} {info.get('author') or ''}"
            state = ("On" if on else "Off") if n in lib.order else "Core"
            items.append((title, "Mod, " + state.lower(), "box", lambda n=n: self.show_mod(n), words, False))
            if n in lib.order:
                verb = "Disable " if on else "Enable "
                items.append(
                    (verb + title, "Action", "power", lambda n=n, v=on: self.toggle([n], not v), n, False)
                )
                items.append(
                    (title + " settings", "Settings", "settings", lambda n=n: self.mod_settings(n), n, False)
                )
        return items

    def show_mod(self, n):
        if n not in self.lib.order:
            return self.go("Game tools")
        self.queries["Installed"] = ""
        self.category = self.filter = ""
        self.collapsed.discard(self.section_of(n))
        self.go("Installed")
        self.details(n)
