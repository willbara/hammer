"""The Settings page."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

import design as d
import presence
from design import box, btn, label, line, row
from library import VERSION, dump, load
from options import CHECKS, DATES, LANGUAGES, PAGES, PREFS, SCALES, SIZES, accepts, colour, portable

TABS = {
    "General": "settings",
    "Appearance": "palette",
    "Library": "box",
    "Nexus Mods": "profile",
    "Locations": "folder",
}
PALETTE = {
    "#ff8138": "Ember",
    "#f6bf44": "Gold",
    "#65c9a4": "Mint",
    "#70adff": "Sky",
    "#bd94fb": "Lilac",
    "#fa7891": "Rose",
}
FORMAT = "hammer_settings"


class Preferences:
    limit_timer = None

    def config(self, k, v):
        self.lib.config[k] = v
        self.lib.save()

    def set_pref(self, key, value, title, caption):
        """A change made by the person, which belongs in the activity log."""
        self.config(key, value)
        self.log("Settings", f"{title}: {caption}")

    def settings_page(self):
        self.search = d.Search(self.queries.get("Settings", ""), "Search settings")
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(self.search_changed)
        self.title.addWidget(label("Hammer   " + VERSION, "muted"))
        self.title.addSpacing(6)
        self.title.addWidget(self.search)
        self.tab_row = row(space=6)
        self.head.addLayout(self.tab_row)
        self.fill_settings()

    def fill_tabs(self, active):
        while self.tab_row.count():
            if old := self.tab_row.takeAt(0).widget():
                old.hide()
                old.deleteLater()
        for name, key in TABS.items():
            style = "selected" if name == active else "flat"
            self.tab_row.addWidget(btn(name, lambda n=name: self.switch_preferences(n), key, style))
        self.tab_row.addStretch()

    def fill_settings(self):
        """One tab, or every matching setting while searching."""
        words = self.queries.get("Settings", "").casefold().split()
        self.fill_tabs("" if words else self.pref_tab)  # A search covers every tab.
        if not self.lib.ready and self.pref_tab != "Locations" and not words:
            self.panel(
                "Set up Darktide",
                "Choose your installation and check the loader.",
                [btn("Get started", self.setup_guide, "right", "primary")],
                "box",
            )
        build = {
            "General": self.general_prefs,
            "Appearance": self.appearance_prefs,
            "Library": self.library_prefs,
            "Nexus Mods": self.nexus_controls,
            "Locations": self.location_prefs,
        }
        self.section_prefix = ""
        if not words:
            return build[self.pref_tab]()
        for name, fill in build.items():
            self.section_prefix = name + "   ·   "
            fill()
        self.section_prefix = ""
        self.narrow_settings(words)

    def narrow_settings(self, words):
        heading, caption, found = None, "", False
        for i in range(self.stack.count()):
            w = self.stack.itemAt(i).widget()
            if w is None:
                continue
            if w.objectName() == "label":
                heading, caption = w, w.text()
                w.hide()
                continue
            texts = [caption]
            for part in [w, *w.findChildren(QWidget)]:
                if isinstance(part, (QLabel, QPushButton)):
                    texts += [part.text(), part.toolTip(), part.accessibleName()]
            text = " ".join(texts).replace("\u200b", "").casefold()
            match = w.objectName() == "panel" and all(word in text for word in words)
            w.setVisible(match)
            if match:
                found = True
                if heading:
                    heading.show()
        if not found:
            self.stack.addSpacing(36)
            self.stack.addWidget(label("No matching settings", "head"))

    def switch_preferences(self, name):
        self.pref_tab = name
        self.queries.pop("Settings", None)
        self.show_page()

    # Rows

    def pref_toggle(self, key, title, description, glyph, changed=None, enabled=True):
        toggle = self.pref_switch(key, title, changed)
        toggle.setEnabled(enabled)
        self.panel(title, description, [toggle], glyph)

    def pref_switch(self, key, title, changed=None):
        toggle = d.Switch(self.lib.pref(key))
        toggle.setAccessibleName(title)

        def set_value(on):
            self.set_pref(key, on, title, "On" if on else "Off")
            if changed:
                changed()

        toggle.toggled.connect(set_value)
        return toggle

    def pref_choice(self, key, title, description, choices, glyph, changed=None, extra=()):
        def select(v):
            if v != value:
                self.set_pref(key, v, title, choices[v])
            (changed or self.redraw)()

        def options():
            self.menu(
                [
                    (caption, lambda k=k: select(k), "check" if k == value else "")
                    for k, caption in choices.items()
                ]
            )

        value = self.lib.pref(key)
        control = btn(choices[value], options, "down")
        control.setMinimumWidth(162)
        control.setLayoutDirection(Qt.RightToLeft)
        control.setText(control.text().strip() + "  ")
        control.setAccessibleName(f"{title}: {choices[value]}")
        self.panel(title, description, [*extra, control], glyph)

    def pref_group(self, title, description, glyph, rows, main=None):
        """Several switches that belong together, with an optional one that controls them all."""
        frame = QWidget()
        frame.setObjectName("panel")
        outer = box(QVBoxLayout, frame, (16, 13, 14, 8), 0)
        text = box(QVBoxLayout, space=4)
        text.addWidget(label(title, "head", True))
        text.addWidget(label(description, "muted", True))
        head = box(QHBoxLayout, space=13)
        head.addWidget(d.glyph(glyph, d.ACCENT, 20))
        head.addLayout(text, 1)
        if main:
            head.addWidget(self.pref_switch(main, title, self.redraw))
        outer.addLayout(head)
        outer.addSpacing(10)
        active = not main or self.lib.pref(main)
        for key, name, note in rows:
            outer.addWidget(line())
            caption = box(QVBoxLayout, space=1)
            caption.addWidget(label(name, "" if active else "muted", True))
            if note:
                caption.addWidget(label(note, "muted", True))
            toggle = self.pref_switch(key, name)
            toggle.setEnabled(active)
            item = box(QHBoxLayout, margin=(35, 7, 0, 7), space=13)
            item.addLayout(caption, 1)
            item.addWidget(toggle)
            outer.addLayout(item)
        self.stack.addWidget(frame)

    # Tabs

    def general_prefs(self):
        self.section("Startup")
        self.pref_choice(
            "start_page",
            "Opening page",
            "The page shown when Hammer starts.",
            {p: p for p in PAGES},
            "window",
        )
        self.pref_toggle(
            "start_small",
            "Start minimised",
            "Open in the background. With the tray icon on, only the icon appears.",
            "minimise",
        )
        available = presence.tray_available()
        self.pref_toggle(
            "tray",
            "Keep in the system tray",
            "Closing the window leaves Hammer running, so update checks and crash alerts continue. "
            "Quit from the tray icon."
            if available
            else "Your desktop does not offer a system tray.",
            "bell",
            self.set_tray,
            available or self.lib.pref("tray"),
        )
        self.section("Launching")
        self.pref_choice(
            "launch",
            "Main launch button",
            "The other mode stays in the menu beside it.",
            {"modded": "Modded", "vanilla": "Vanilla"},
            "play",
        )
        self.pref_choice(
            "after_launch",
            "After launch",
            "Crash alerts need Hammer to keep running.",
            {"stay": "Keep Hammer open", "minimise": "Minimise Hammer", "quit": "Quit Hammer"},
            "rocket",
        )
        self.pref_toggle(
            "launch_warn",
            "Warn about issues",
            "Ask before a modded launch when Issues has something to review.",
            "issues",
        )
        self.pref_toggle(
            "sort_launch",
            "Sort before launch",
            "Review the recommended order before starting a modded session.",
            "order",
        )
        self.section("Notifications")
        self.pref_group(
            "Desktop notifications",
            "Only shown while Hammer is in the background.",
            "bell",
            [
                ("notify_updates", "Mod updates", "When an automatic check finds some."),
                ("notify_downloads", "Finished downloads", "When an installation is ready to review."),
                ("notify_game", "Game problems", "Crashes, and mods turned off by a game update."),
            ],
            "notify",
        )
        self.section("Region")
        self.pref_choice(
            "language",
            "Catalogue language",
            "Mod names, descriptions and compatibility notes.",
            LANGUAGES,
            "globe",
            self.reload,
        )
        self.pref_choice(
            "date", "Date format", "Used in the library, profiles and backup history.", DATES, "calendar"
        )
        self.section("Hammer")
        self.panel(
            "Desktop shortcut",
            "Launch Hammer from your desktop.",
            [btn("Create shortcut", self.shortcut, "link")],
            "grid",
        )
        self.panel(
            "Your settings",
            "Save your preferences to a file or load them on another computer. Folder locations and your Nexus "
            "login are never included.",
            [
                btn("Export", self.export_prefs, "upload"),
                btn("Import", self.import_prefs, "download"),
                btn("Reset", self.reset_prefs, "undo", "danger"),
            ],
            "settings",
        )

    def appearance_prefs(self):
        self.section("Theme")
        group = QWidget()
        group.setObjectName("panel")
        body = box(QVBoxLayout, group, (16, 13, 14, 16), 14)
        body.addLayout(
            row(
                d.glyph("palette", d.ACCENT, 20),
                label("Accent colour", "head"),
                None,
                btn("Reset", lambda: self.change_accent("#ff8138"), "undo", "flat"),
                space=13,
            )
        )
        swatches = box(QHBoxLayout, margin=(35, 0, 0, 0), space=12)
        for c, name in PALETTE.items():
            b = btn("✓" if c == d.ACCENT else " ", lambda c=c: self.change_accent(c), tip=name)
            b.setFixedSize(30, 30)
            b.setStyleSheet(
                f"QPushButton {{background:{c};border:none;border-radius:15px;color:#111;padding:0;font-size:16px;font-weight:700;}} QPushButton:hover,QPushButton:focus {{border:2px solid white;}}"
            )
            swatches.addWidget(b)
        swatches.addStretch()
        value = QLineEdit(d.ACCENT.upper())
        value.setFixedWidth(105)
        value.setMaxLength(7)
        value.setAccessibleName("Custom hex colour")

        def custom():
            self.change_accent("#" + value.text().strip().lstrip("#"))

        value.returnPressed.connect(custom)
        swatches.addWidget(value)
        swatches.addWidget(btn("Apply", custom, "check"))
        body.addLayout(swatches)
        self.stack.addWidget(group)
        self.pref_toggle(
            "black",
            "True black",
            "Pure black backgrounds, which suit OLED screens.",
            "moon",
            self.redraw,
        )
        self.section("Display")
        self.pref_choice(
            "cards",
            "Card size",
            "Thumbnails in the grid view of Installed.",
            {s: s for s in ("Small", "Medium", "Large")},
            "grid",
        )
        pending = self.lib.pref("scale") != presence.active_scale
        note = "Text, icons and spacing, on top of your desktop's own scale."
        if pending:
            note = "Restart Hammer to use the new scale."
            if self.api_key and not self.lib.config.get("remember_key"):
                note += " You will need to log in to Nexus again."
        self.pref_choice(
            "scale",
            "Interface scale",
            note,
            {s: f"{s}%" for s in SCALES},
            "scale",
            extra=[btn("Restart now", self.restart, "refresh", "primary")] if pending else [],
        )
        self.pref_toggle("calm", "Reduce motion", "Open side panels without sliding them in.", "calm")

    def backup_limit(self):
        """The row on the Backups page that chooses how many automatic backups to keep."""
        title = "Limit automatic backups"
        field = d.Number()
        field.setRange(1, 100)
        field.setValue(self.lib.pref("limit"))
        field.setFixedWidth(100)
        field.setAccessibleName("Automatic backups to keep")
        field.setEnabled(self.lib.pref("limit_backups"))
        field.valueChanged.connect(lambda v: self.config("limit", v))
        # Holding an arrow passes many values. Only the one it stops at is worth a line in the log.
        if not self.limit_timer:
            self.limit_timer = QTimer(self)
            self.limit_timer.setSingleShot(True)
            self.limit_timer.timeout.connect(
                lambda: self.log("Settings", f"Automatic backups to keep: {self.lib.pref('limit')}")
            )
        field.valueChanged.connect(lambda _: self.limit_timer.start(900))
        size = self.lib.pref("backup_size")
        if self.lib.pref("limit_backups"):
            note = "The oldest are deleted at the next automatic backup. Manual backups stay."
        elif size:
            note = f"Off. Only the {SIZES[size]} space limit in Settings deletes old ones."
        else:
            note = "Off. Every automatic backup is kept."
        switch = self.pref_switch("limit_backups", title, self.redraw)
        self.panel(title, note, [field, switch], "history")

    def library_prefs(self):
        self.section("Installed mods")
        self.pref_toggle(
            "activate",
            "Enable new mods",
            "Include newly installed mods in your load order by default.",
            "power",
        )
        self.pref_toggle(
            "name_only",
            "Search names and folders only",
            "Exclude authors, notes, categories and URLs from results.",
            "search",
        )
        self.section("Backups")
        self.pref_group(
            "Automatic backups",
            "Restoring a backup and switching profiles always save one first.",
            "archive",
            [
                ("backup_install", "Before installing or updating", ""),
                (
                    "backup_remove",
                    "Before removing or repairing",
                    "Without it, removed mods cannot be restored.",
                ),
                ("backup_edit", "Before editing a mod's .mod file", ""),
                ("backup_launch", "Before a modded launch", "Only when mods changed since the last launch."),
            ],
        )
        self.pref_choice(
            "backup_size",
            "Space for automatic backups",
            "Deletes the oldest beyond this size. The newest always stays.",
            SIZES,
            "disk",
        )
        self.pref_toggle(
            "backup_settings",
            "Include game settings",
            "Add user_settings.config to new backups. Restoring asks whether to use it.",
            "gamepad",
        )
        self.section("Sorting")
        self.panel(
            "Sorting files",
            "Edit your custom order, constraints or catalogue.",
            [btn("Edit rules", self.rules_editor, "edit")],
            "order",
        )

    def location_prefs(self):
        l = self.lib
        self.section("Installation")
        for key, name, value, glyph in [
            (
                "game",
                "Darktide",
                l.game if l.ready else "Select the game directory to get started",
                "gamepad",
            ),
            (
                "data",
                "Catalogue and sorting files",
                l.data if l.data.exists() else l.root / "imported",
                "library",
            ),
            ("settings_path", "Game settings", l.settings, "settings"),
        ]:
            self.panel(
                name,
                str(value).replace("/", "/\u200b"),
                [btn("Choose", lambda k=key: self.choose_path(k), "folder")],
                glyph,
            )
        if l.errors:
            self.stack.addWidget(label("\n".join(l.errors), "muted", True))
        self.section("Hammer data")
        self.panel(
            "Profiles, backups and cache",
            str(l.root).replace("/", "/\u200b"),
            [btn("Open folder", lambda: self.open_dir(l.root), "folder")],
            "archive",
        )
        self.panel(
            "Game setup",
            "Check required components and the Linux patch tool.",
            [btn("Set up", self.setup_guide, "right")],
            "tools",
        )

    def update_prefs(self):
        """Nexus settings that are not about the account."""
        self.section("Updates and images")
        self.pref_choice(
            "check",
            "Check for updates",
            "Automatic checks run after a saved login is verified.",
            {s: s for s in CHECKS},
            "clock",
        )
        self.pref_toggle(
            "thumbnails",
            "Nexus images and details",
            "Load public covers, popularity and requirements. Covers are cached on this computer.",
            "photo",
        )

    # Values

    def change_accent(self, c):
        if not colour(c):
            return self.hint("Enter a hex colour such as #FF8138")
        if c.lower() != self.lib.pref("accent"):
            self.set_pref("accent", c.lower(), "Accent colour", PALETTE.get(c.lower(), c.upper()))
        self.redraw()

    def export_prefs(self):
        name = self.pick_path(
            "Export settings", str(Path.home() / "hammer-settings.json"), "Settings (*.json)", save=True
        )
        if name:
            dump(Path(name), {FORMAT: portable(self.lib.config), "version": VERSION})
            self.notify("Exported Hammer settings to " + name, "Settings")

    def import_prefs(self):
        name = self.pick_path("Import settings", str(Path.home()), "Settings (*.json)")
        if not name:
            return
        values = load(Path(name)).get(FORMAT)
        if not isinstance(values, dict):
            raise ValueError(  # noqa: TRY004 - shown to the person as is
                "This file does not contain exported Hammer settings."
            )
        usable = portable(values)
        if self.clean() and self.confirm(
            "Import settings",
            f"Replace your current preferences with the {len(usable)} in this file? Anything it leaves out "
            "returns to its default.",
            "Import",
        ):
            self.replace_prefs(usable)
            ignored = len(values) - len(usable)
            self.notify(
                f"Imported {len(usable)} setting{'s' * (len(usable) != 1)}"
                + (f"   ·   {ignored} not recognised" if ignored else ""),
                "Settings",
            )

    def reset_prefs(self):
        if self.clean() and self.confirm(
            "Reset settings",
            "Return every preference to its default? Your mods, profiles, backups, folder locations and Nexus "
            "login stay as they are.",
            "Reset",
            "danger",
        ):
            self.replace_prefs({})
            self.notify("Reset Hammer settings to their defaults", "Settings")

    def replace_prefs(self, values):
        config = self.lib.config
        for key in PREFS:
            config.pop(key, None)
        config.update({k: v for k, v in values.items() if accepts(k, v)})
        self.lib.save()
        self.sort = self.lib.pref("sort")
        self.small = self.lib.pref("collapsed")
        self.set_tray()
        self.reload()
