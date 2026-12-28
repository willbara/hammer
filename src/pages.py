# SPDX-License-Identifier: GPL-3.0-or-later
"""Management views. All writes follow explicit user actions."""

import json
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import design as d
import desktop
import history
import storage
from design import box, btn, label, row
from journal import KINDS, names, read_log
from journal import entries as log_entries
from library import (
    CORE,
    NEXUS,
    NO_GAME,
    ORDER,
    PLUGIN_PATHS,
    RULE_KINDS,
    SORT_FILE,
    atomic,
    read,
    rule_items,
    sort_names,
    stamp,
    steam_games,
    valid,
)
from nexus_downloads import downloads_dir

LOG_PAGE = 50


def entries(text, mod=None):
    """Index standalone SJSON scalars without reserializing the config."""
    stack = []
    for i, line in enumerate(text.splitlines(keepends=True)):
        s = line.strip()
        start = re.fullmatch(r"([\w.-]+)\s*=\s*([\[{])", s)
        if start:
            stack.append(start[1])
            continue
        if s in ("[", "{"):
            stack.append("…")
            continue
        if s in ("]", "}"):
            if stack:
                stack.pop()
            continue
        if mod and ([x.casefold() for x in stack[:2]] != ["mods_settings", mod.casefold()]):
            continue
        m = re.fullmatch(
            r'(\s*([\w.-]+)\s*=\s*)(true|false|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|"(?:[^"\\]|\\.)*")(\s*)', line
        )
        if m:
            yield i, " / ".join(stack[2 if mod else 0 :] + [m[2]]), m[1], m[3], m[4]


def value_kind(text):
    return "text" if text.startswith('"') else "switch" if text in ("true", "false") else "number"


def edited(text, changes, mod=None):
    lines = text.splitlines(keepends=True)
    for i, name, prefix, old, suffix in entries(text, mod):
        if i not in changes:
            continue
        new = changes[i].strip()
        if old != new:
            # The game reads whole and decimal values as the same number type.
            if not re.fullmatch(
                r'true|false|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|"(?:[^"\\]|\\.)*"', new
            ) or value_kind(old) != value_kind(new):
                raise ValueError(f"Keep the original value type for {name}. Strings need double quotes.")
            lines[i] = prefix + new + suffix
    return "".join(lines)


RECENT = 3  # Backups shown before the rest folds into one row.


class Pages:
    section_note = ""

    def panel(self, title, desc, actions, key="", tone=""):
        """A row with a title, a description and its actions. The icon has a colour for a status or to stand out."""
        frame = QWidget()
        frame.setObjectName("panel")
        l = box(QHBoxLayout, frame, (16, 13, 14, 13), 13)
        if key:
            l.addWidget(d.glyph(key, d.tone(tone, key), 20))
        text = box(QVBoxLayout, space=4)
        text.addWidget(label(d.breakable(title), "head", True))
        if desc:
            text.addWidget(label(d.breakable(desc), "muted", True))
        l.addLayout(text, 1)
        for w in actions:
            l.addWidget(w)
        self.stack.addWidget(frame)
        return frame

    def section(self, s, note=""):
        """A heading above a group, with an optional quiet remark after it."""
        w = d.rich(s, note or self.section_note)
        w.setObjectName("label")
        w.setContentsMargins(2, 12, 0, 1)
        self.stack.addWidget(w)

    def no_game(self):
        """Whether the game folder is still missing, which this then says. Nothing about mods works without it."""
        if not self.lib.ready:
            self.fail(NO_GAME)
        return not self.lib.ready

    def with_game(self, button):
        """The button, greyed out until the game folder is chosen."""
        if not self.lib.ready:
            button.setEnabled(False)
            button.setToolTip("Choose the game folder first")
        return button

    def open_game(self, path):
        if not self.no_game():
            self.open_path(path)

    def profile_path(self, name):
        if not valid(name):
            raise ValueError("Choose a simple profile name.")
        return self.lib.root / "profiles" / (name + ".zip")

    def profiles_page(self):
        l = self.lib
        self.title.addWidget(btn("Import", self.import_menu, "download"))
        self.title.addWidget(self.with_game(btn("New profile", self.create_profile, "plus", "primary")))
        active = l.config.get("profile", "Default")
        path = self.profile_path(active)
        self.section("Active profile")
        self.panel(
            active,
            f"{len(l.enabled)} of {len(l.order)} mods enabled",
            [
                self.with_game(btn("Sync", self.sync_profile, "refresh")),
                btn("Share", lambda: self.share_profile(path, True), "link"),
                btn("", lambda: self.profile_menu(path, True), "more", "", "Profile actions"),
            ],
            "layers",
        )
        self.pref_toggle(
            "profile_settings",
            "Mod settings per profile",
            "Graphics and other game settings stay shared.",
            "settings",
        )
        files = sorted(path.parent.glob("*.zip"))
        others = [p for p in files if p != path]
        self.section("Saved profiles", "Switching saves your current setup first" if others else "")
        if not others:
            self.stack.addWidget(label("Use New profile to save a separate copy of this setup.", "muted"))
        for p in files:
            if p == path:
                continue
            self.panel(
                p.stem,
                self.date_size(p),
                [
                    btn("Switch", lambda p=p: self.switch(p), "layers"),
                    btn("", lambda p=p: self.profile_menu(p, False), "more", "", "Profile actions"),
                ],
                "layers",
            )

    def saved_at(self, path):
        when = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        return when.strftime(self.lib.pref("date") + " at %H:%M")

    def date_size(self, path):
        return f"{self.saved_at(path)}, {path.stat().st_size / 1048576:.2f} MB"

    def backup_title(self, path):
        """A backup as a message names it."""
        return f"“{storage.snapshot_name(path, self.lib)}” of {self.saved_at(path)}"

    def profile_menu(self, path, active):
        items = [
            ("Rename", lambda: self.rename(path, active), "edit"),
            ("Share code", lambda: self.share_profile(path, active), "link"),
            ("Export ZIP", lambda: self.export_profile(path, active), "save"),
        ]
        if active and path.exists():
            items.append(("Reset to last sync", lambda: self.reset_profile(path), "backup"))
        if not active:
            items.append(("Delete profile", lambda: self.delete_profile(path), "trash"))
        items.append(("Open profiles folder", lambda: self.open_dir(path.parent), "folder"))
        self.menu(items)

    def open_dir(self, path):
        path.mkdir(parents=True, exist_ok=True)
        self.open_path(path)

    def name_dialog(self, title, default=""):
        name, ok = self.ask_text(title, "Profile name", text=default)
        if ok:
            path = self.profile_path(name.strip())
            if path.exists() or path.stem == self.lib.config.get("profile", "Default"):
                raise ValueError("That profile already exists.")
            return path

    def create_profile(self):
        if self.no_game() or self.finder_busy() or not self.clean():
            return
        if p := self.name_dialog("Save a copy"):
            self.pack_profile(p)
            self.redraw()
            self.notify("Saved profile " + p.stem, "Backups")

    def sync_profile(self):
        if self.no_game() or self.finder_busy() or not self.clean():
            return
        p = self.profile_path(self.lib.config.get("profile", "Default"))
        if p.exists() and not self.confirm(
            "Sync profile", "Replace the saved copy with the current game folders?"
        ):
            return
        self.pack_profile(p)
        self.redraw()
        self.notify("Synced profile " + p.stem, "Backups")

    def reset_profile(self, path):
        """Put the active profile back to its saved copy, mod settings included."""
        if self.finder_busy() or not self.clean():
            return
        if not self.confirm(
            "Reset to last sync",
            f"Put {path.stem} back to its saved copy, {self.date_size(path)}? Hammer backs up your mods first.",
            "Reset",
        ):
            return
        if not self.game_closed():
            return
        storage.restore(self.lib, path, commit=lambda: self.adopt(path))
        self.redraw()
        self.notify(f"Reset profile {path.stem} to its last sync", "Backups")

    def switch(self, path):
        if self.job:
            return self.fail("Finish the current download before switching profiles.")
        if self.finder_busy():
            return
        if not self.clean() or not self.approve_switch(path) or not self.game_closed():
            return
        self.pack_profile(self.profile_path(self.lib.config.get("profile", "Default")))
        # The files and the name change together. Under the old name, the next sync would replace the wrong profile.
        storage.restore(self.lib, path, commit=lambda: self.adopt(path))
        self.pending_code = None
        self.show_page()
        self.notify("Switched to profile " + path.stem, "Backups")

    def profile_changes(self, path):
        """What switching to a profile changes, as (heading, lines)."""
        lib = self.lib
        order = storage.listed_in(path)
        versions = storage.contents(path)
        now = history.current(lib)
        on = {n for n in versions if order.get(n)}
        then = history.Setup(
            frozenset(on), tuple(n for n in order if n in versions), {n: v for n, v in versions.items() if v}
        )
        gone = {n for n in lib.order if n not in versions}

        def title(n):
            return CORE[n][0] if n in CORE else lib.title(n)

        def listing(mods):
            return [names(sorted(map(title, mods), key=str.casefold), 40)] if mods else []

        versions_changed = history.version_changes(now, then)
        changed = [f"{title(n)}: {a} to {b}" for n, (a, b) in versions_changed.items()]
        common = lib.folders.keys() & versions.keys()
        replaced = storage.different_files(lib, path, common - versions_changed.keys())
        return [
            ("Adds, turned off", listing(versions.keys() - lib.folders.keys() - on - CORE.keys())),
            ("Adds", listing((versions.keys() & CORE.keys()) - lib.folders.keys())),
            ("Turns on", listing(on - now.mods)),
            ("Turns off", listing(now.mods - on - gone)),
            ("Not in this profile", listing(gone)),
            ("Other versions", sorted(changed, key=str.casefold)),
            ("Other files", listing(replaced)),
            ("Game files", [names(files, 40)] if (files := storage.different_game_files(lib, path)) else []),
            ("Moves", listing(history.moved(now, then))),
        ]

    def list_changes(self, layout, parts):
        """Headings with what changes below each. Empty ones are left out."""
        for heading, lines in parts:
            if lines:
                part = box(QVBoxLayout, space=4)
                part.addWidget(label(heading, "label"))
                part.addWidget(label("\n".join(lines), "", True))
                layout.addLayout(part)

    def approve_switch(self, path):
        """Show what a profile changes before switching to it."""
        dlg, l = self.dialog("Switch to " + path.stem, 560)
        active = self.lib.config.get("profile", "Default")
        l.addWidget(
            label(f"Saves your setup as {active} first. Only switch to profiles you trust.", "muted", True)
        )
        try:
            parts = self.profile_changes(path)
        except KeyError:  # A ZIP from elsewhere can keep its mods in another place.
            l.addWidget(label("Hammer can't tell what this one changes.", "", True))
        else:
            self.list_changes(l, parts)
            if not any(lines for _, lines in parts):
                l.addWidget(label("It has the same mods as your setup now.", "", True))
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Switch", dlg.accept, "layers", "primary")))
        return bool(dlg.exec())

    def rename(self, p, active):
        if dest := self.name_dialog("Rename profile", p.stem):
            if p.exists():
                p.rename(dest)
            if active:
                self.lib.config["profile"] = dest.stem
                self.lib.save()
            self.log("Backups", f"Renamed profile {p.stem} to {dest.stem}")
            self.redraw()

    def delete_profile(self, path):
        if self.confirm(
            "Delete profile", f"Permanently delete the saved profile {path.stem}?", "Delete", "danger"
        ):
            path.unlink()
            self.redraw()
            self.notify("Deleted profile " + path.stem, "Backups")

    def export_profile(self, p, active):
        if active and not self.clean():
            return
        if active:
            settings = self.lib.pref("profile_settings")
        else:
            with zipfile.ZipFile(p) as z:
                settings = storage.MOD_SETTINGS in storage.entries(z)
        if not self.confirm(
            "Export profile",
            "The ZIP includes all files inside managed mod folders, including hidden files and local edits"
            + (", and your mod settings" if settings else "")
            + ". Review it before sharing. Continue?",
        ):
            return
        name = self.pick_path("Export ZIP", str(Path.home() / p.name), "ZIP (*.zip)", save=True)
        if name:
            if active:
                self.pack_profile(Path(name))
            else:
                shutil.copyfile(p, name)
            self.notify(f"Exported profile {p.stem} to {name}", "Backups")

    def import_profile(self):
        src = self.pick_path("Import mod profile", str(Path.home()), "ZIP (*.zip)")
        if src and (dest := self.name_dialog("Import ZIP", Path(src).stem)):
            with tempfile.TemporaryDirectory() as tmp:
                storage.extract(src, Path(tmp))
            with zipfile.ZipFile(src) as z:
                if "mods/" + ORDER not in storage.entries(z):
                    raise ValueError("The profile needs exactly one mod_load_order.txt.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            self.redraw()
            self.notify("Imported profile " + dest.stem, "Backups")

    def backups_page(self):
        self.title.addWidget(btn("Open folder", lambda: self.open_dir(self.lib.root / "backups"), "folder"))
        self.title.addWidget(self.with_game(btn("Back up mods", self.manual_backup, "plus", "primary")))
        l = self.lib
        self.section("Mod backups")
        files = sorted((self.lib.root / "backups").glob("*.zip"), reverse=True)
        if not files:
            self.stack.addWidget(
                label(
                    "Hammer saves one before it installs, updates or removes a mod."
                    if l.pref("backup_install") and l.pref("backup_remove")
                    else "No backups yet.",
                    "muted",
                    True,
                )
            )
        else:
            self.stack.addWidget(
                label(
                    "Each one holds your mods from just before that change. Name one to keep it.",
                    "muted",
                    True,
                )
            )
        older = files[RECENT:]
        for p in files if self.show_older else files[:RECENT]:
            own = storage.manual(p)
            self.panel(
                storage.snapshot_name(p, self.lib),
                self.date_size(p),
                [
                    *([d.badge("Kept", "badgeQuiet")] if own else []),
                    btn("Mods inside", lambda p=p: self.snapshot_mods(p)),
                    btn("Restore all", lambda p=p: self.restore(p), "backup"),
                    btn("", lambda p=p: self.snapshot_menu(p), "more", "", "Backup actions"),
                ],
                "archive",
                "accent",
            )
        if older:
            self.panel(
                f"{len(older)} older backup{'s' * (len(older) != 1)}",
                "",
                [
                    btn(
                        "Hide" if self.show_older else "Show",
                        self.toggle_older,
                        "up" if self.show_older else "down",
                    )
                ],
                "history",
            )
        self.section("Game files")
        self.panel(
            "Game settings",
            "Graphics, controls and the options of your mods.",
            [btn("Back up", self.back_settings, "save"), btn("Restore", self.restore_settings, "backup")],
            "settings",
        )
        self.panel(
            "Load order",
            "Saved each time you apply changes.",
            [btn("Restore", self.restore_order, "backup")],
            "order",
        )
        self.backup_prefs()

    show_older = False

    def toggle_older(self):
        self.show_older = not self.show_older
        self.redraw()

    def snapshot_menu(self, path):
        self.menu(
            [
                (
                    "Rename" if storage.manual(path) else "Name and keep",
                    lambda: self.name_backup(path),
                    "edit",
                ),
                ("Delete backup", lambda: self.delete_backup(path), "trash"),
            ]
        )

    def name_backup(self, path):
        # A mod's title can have characters that a file name cannot.
        now = " ".join(re.sub(r'[\\/:*?"<>|]', " ", storage.snapshot_name(path, self.lib))[:80].split())
        name, ok = self.ask_text(
            "Name this backup",
            "Named backups are never deleted automatically.",
            text="" if now == "Manual" else now,
        )
        if ok and (name.strip() or not storage.manual(path)):
            old = self.backup_title(path)
            named = storage.rename_snapshot(path, name)
            self.log("Backups", f"Named the backup {old} “{storage.snapshot_name(named, self.lib)}”")
            self.redraw()

    def snapshot_mods(self, path):
        """The mods in a snapshot beside what is installed now, with a way to restore one."""
        mods = {n: v for n, v in storage.contents(path).items() if n not in CORE}
        broken = storage.broken_in(path)
        if not mods and not broken:
            raise ValueError("No mods in this backup.")
        on = storage.enabled_in(path)
        dlg, l = self.dialog(storage.snapshot_name(path, self.lib), 560)
        l.addWidget(
            label(
                f"{len(mods)} mods, {len(on & set(mods))} of them on. {self.date_size(path)}.", "muted", True
            )
        )
        items = QListWidget()
        d.Columns(items)
        for n in sorted(mods, key=lambda n: self.lib.title(n).casefold()):
            item = QListWidgetItem(self.lib.title(n) + ("" if n in on else " (off)"), items)
            item.setData(Qt.UserRole, n)
            item.setToolTip(n)
            now = self.lib.version(n)
            note = mods[n] or "Unknown version"
            if n not in self.lib.folders:
                note += ", not installed now"
            elif now != mods[n]:
                note += f", now {now or 'unknown version'}"
            item.setData(d.Columns.ROLE, note)
        for n in sorted(broken, key=str.casefold):
            item = QListWidgetItem(n, items)
            item.setData(Qt.UserRole, n)
            item.setData(d.Columns.ROLE, "Folder that needs a repair")
        l.addWidget(items, 1)
        one = btn("Restore this mod", dlg.accept, "backup")
        one.setEnabled(False)
        items.itemSelectionChanged.connect(lambda: one.setEnabled(bool(items.selectedItems())))
        l.addLayout(row(None, btn("Close", dlg.reject), one))
        if dlg.exec() and items.currentItem():
            self.restore(path, items.currentItem().data(Qt.UserRole))

    def manual_backup(self):
        if self.no_game() or not self.clean():
            return
        name, ok = self.ask_text("Back up mods", "A name to recognise it by, or leave it empty")
        if not ok:
            return
        path = storage.backup(self.lib, storage.manual_reason(name))
        self.show_page()
        self.hint(
            f"Saved the backup {storage.snapshot_name(path, self.lib)}" if name.strip() else "Mods backed up"
        )

    def delete_backup(self, path):
        title = self.backup_title(path)
        if self.confirm("Delete backup", f"Permanently delete {title}?", "Delete", "danger"):
            path.unlink(missing_ok=True)
            self.redraw()
            self.notify("Deleted the backup " + title, "Backups")

    def game_closed(self):
        """Changes made while the game runs are ignored until restart, or overwritten when it exits."""
        return not desktop.game_running() or self.confirm(
            "Darktide is running",
            "Close the game first. It can overwrite its settings when it exits, and mod changes only load after a restart. Continue anyway?",
        )

    def restore(self, path, only=None):
        if (not only and self.finder_busy()) or not self.clean():
            return
        settings = None if only else storage.saved_settings(path)
        choices = [(1, "Continue", "primary")]
        if settings is not None:
            choices = [(1, "Mods only", ""), (2, "Mods and settings", "primary")]
        title = self.backup_title(path)
        own = path.parent == self.lib.root / "backups"
        empty = own and not only and not (storage.contents(path).keys() - CORE.keys())
        answer = self.decision(
            "Restore backup",
            "Replace "
            + (self.lib.title(only) if only else "managed mods and saved loader files")
            + " with the copy in "
            + title
            + "? Hammer backs up your current mods first."
            + (" This one holds no mods, so yours are removed." if empty else "")
            + (" This one also contains your game settings." if settings is not None else ""),
            choices,
        )
        if answer and self.game_closed():
            with storage.keeping(self.lib):
                storage.restore(self.lib, path, only)
                if answer == 2:
                    if self.lib.settings.exists():
                        self.back_settings()
                    atomic(self.lib.settings, settings)
            self.redraw()
            self.notify(
                f"Restored {self.lib.title(only) if only else 'mods'} from {title}"
                + (" with game settings" if answer == 2 else ""),
                "Backups",
            )

    def single_restore(self, n):
        found = {}
        for p in sorted((self.lib.root / "backups").glob("*.zip"), reverse=True):
            with zipfile.ZipFile(p) as z:
                if f"mods/{n}/{n}.mod" not in z.namelist():
                    continue
            title = f"{self.saved_at(p)}   {storage.snapshot_name(p, self.lib)}"
            if title in found:  # Two in one minute.
                title += f" ({p.stem[17:19]} s)"
            found[title] = p
        if not found:
            return self.message("Restore", "No backups contain " + self.lib.title(n))
        name, ok = self.ask_item("Restore " + self.lib.title(n), "Backup", list(found))
        if ok:
            self.restore(found[name], n)

    def restore_order(self):
        if self.finder_busy() or not self.clean():
            return
        f = self.pick_path("Restore order", str(self.lib.root / "orders"), "Load order (*.txt)")
        if f:
            l = self.lib
            names = []
            enabled = set()
            for s in read(f).splitlines():
                n = s.strip().removeprefix("--").split("--", 1)[0].strip()
                if n in l.order and n not in names:
                    names.append(n)
                    if not s.strip().startswith("--"):
                        enabled.add(n)
            if not names and l.order:
                raise ValueError("No installed mods match that file.")
            l.order = names + [n for n in l.order if n not in names]
            l.enabled = enabled
            self.go("Load order")

    def back_settings(self):
        atomic(self.lib.root / "settings-backups" / (stamp() + ".config"), self.lib.settings.read_bytes())
        self.notify("Backed up the game settings", "Backups")

    def restore_settings(self):
        f = self.pick_path(
            "Restore game settings", str(self.lib.root / "settings-backups"), "Settings (*.config)"
        )
        if (
            f
            and self.confirm("Restore settings", "Back up and replace the current settings?")
            and self.game_closed()
        ):
            if self.lib.settings.exists():
                self.back_settings()
            atomic(self.lib.settings, Path(f).read_bytes())
            self.notify("Restored game settings from " + Path(f).stem, "Backups")

    def mod_settings(self, n=None):
        path = self.lib.settings
        if not path.is_file():
            return self.message(
                "Game settings unavailable",
                "Start Darktide once or choose user_settings.config in Settings → Locations.\n\n" + str(path),
            )
        original = path.read_bytes()
        text = original.decode("utf-8-sig")
        data = list(entries(text, n))
        if not data:
            return self.message(
                "Mod settings",
                "No saved scalar settings found for this mod. Run it once in Darktide or use the full settings editor in Game tools.",
            )
        dlg, l = self.dialog((self.lib.title(n) if n else "Game") + " settings", 700)
        l.addWidget(
            label(
                "Close Darktide first. Double-click a value to edit it. Hammer backs up your settings before saving.",
                "muted",
                True,
            )
        )
        search = d.Search("", "Filter settings")
        l.addWidget(search)
        table = QTableWidget(len(data), 2)
        table.setHorizontalHeaderLabels(["Setting", "Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.setColumnWidth(1, 190)
        table.verticalHeader().hide()
        table.setMinimumHeight(350)
        table.setShowGrid(False)
        table.verticalHeader().setDefaultSectionSize(36)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.setAlternatingRowColors(True)
        table.setStyleSheet("QTableWidget {alternate-background-color:#1c1c20;}")
        strings = {}
        for j, (_, name, _, value, _) in enumerate(data):
            caption = "   /   ".join(part.replace("_", " ").capitalize() for part in name.split(" / "))
            item = QTableWidgetItem(caption)
            item.setToolTip(name)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            table.setItem(j, 0, item)
            if value in ("true", "false"):
                w = QCheckBox()
                w.setChecked(value == "true")
                w.setText("On" if w.isChecked() else "Off")
                w.toggled.connect(lambda on, w=w: w.setText("On" if on else "Off"))
                table.setCellWidget(j, 1, w)
            elif value.startswith('"'):
                try:
                    strings[j] = json.loads(value)
                except ValueError:
                    strings[j] = value[1:-1]
                table.setItem(j, 1, QTableWidgetItem(strings[j]))
            else:
                table.setItem(j, 1, QTableWidgetItem(value))

        def find(q):
            for j, entry in enumerate(data):
                table.setRowHidden(j, q.lower().replace("_", " ") not in entry[1].lower().replace("_", " "))

        def save():
            changes = {}
            for j, entry in enumerate(data):
                w = table.cellWidget(j, 1)
                val = str(w.isChecked()).lower() if w else table.item(j, 1).text()
                if j in strings:
                    val = entry[3] if val == strings[j] else json.dumps(val, ensure_ascii=False)
                elif w is None and "." in entry[3] and val.lstrip("-").isdigit():
                    val += ".0"
                changes[entry[0]] = val
            result = edited(text, changes, n)
            if result != text:
                if not self.game_closed():
                    return
                if path.read_bytes() != original:
                    raise ValueError("Settings changed outside Hammer. Reopen the editor.")
                self.back_settings()
                atomic(
                    path, (b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b"") + result.encode()
                )
                edits = [e[1].split(" / ")[-1] for e in data if changes[e[0]].strip() != e[3]]
                self.log(
                    "Settings", f"Changed {self.lib.title(n) if n else 'game'} settings   ·   " + names(edits)
                )
            dlg.accept()

        search.textChanged.connect(find)
        l.addWidget(table, 1)
        reset = [btn("Reset to defaults", lambda: dlg.finish(2), "undo", "danger")] if n else []
        l.addLayout(
            row(*reset, None, btn("Cancel", dlg.reject), btn("Save settings", save, "save", "primary"))
        )
        dlg.resize(740, 610)
        if dlg.exec() == 2:
            self.reset_mod_settings(n)

    def reset_mod_settings(self, n):
        """Remove what a mod saved, so it starts with its defaults."""
        path, title = self.lib.settings, self.lib.title(n)
        if not self.confirm(
            "Reset mod settings",
            f"Return {title} to its defaults? Anything else it saved, such as positions or presets, is reset too.",
            "Reset",
            "danger",
        ):
            return
        if not self.game_closed():
            return
        original = path.read_bytes()
        changed = storage.without_mod(original.decode("utf-8"), n).encode()
        if changed == original:
            return self.hint(title + " has no saved settings")
        self.back_settings()
        atomic(path, changed)
        self.log("Settings", f"Reset the settings of {title}")

        def put_back():
            if not self.game_closed():
                return
            if path.read_bytes() != changed:
                raise ValueError("The game settings changed since. Restore them under Backups instead.")
            atomic(path, original)
            self.notify(f"Brought back the settings of {title}", "Settings")

        self.hint(f"{title} starts with its defaults next time", put_back)

    def editor(self, title, source, target, help_text, validator=None):
        before = source.read_bytes() if source.exists() else None
        output_before = target.read_bytes() if target.exists() else None
        dlg, l = self.dialog(title, 770)
        l.addWidget(label(help_text, "muted", True))
        find = d.Search("", "Find text and press Enter")
        l.addWidget(find)
        w = QPlainTextEdit()
        w.setPlainText((before or b"").decode("utf-8-sig"))
        w.setMinimumHeight(360)
        w.setLineWrapMode(QPlainTextEdit.NoWrap)

        def search():
            if not w.find(find.text()):
                cursor = w.textCursor()
                cursor.setPosition(0)
                w.setTextCursor(cursor)
                w.find(find.text())

        find.returnPressed.connect(search)

        def save():
            text = w.toPlainText()
            if validator:
                validator(text)
            if target == self.lib.settings and not self.game_closed():
                return
            if (source.read_bytes() if source.exists() else None) != before or (
                target.read_bytes() if target.exists() else None
            ) != output_before:
                raise ValueError("File changed outside Hammer.")
            if before and b"\r\n" in before:
                text = text.replace("\n", "\r\n")
            if before and before.startswith(b"\xef\xbb\xbf"):
                text = "\ufeff" + text
            with storage.keeping(self.lib):
                if target == self.lib.settings and target.exists():
                    self.back_settings()
                elif target.suffix == ".mod":
                    storage.automatic(self.lib, "Manifest")
                elif target.exists():
                    atomic(self.lib.root / "rules-history" / (stamp() + " " + target.name), output_before)
                atomic(target, text)
            self.log("Mods" if target.suffix == ".mod" else "Settings", "Edited " + target.name)
            if target.suffix == ".mod":
                self.lib.keep_version(target.stem)
            dlg.accept()

        l.addWidget(w)
        w.ensurePolished()
        w.setTabStopDistance(w.fontMetrics().horizontalAdvance(" " * 4))
        buttons = [btn("Cancel", dlg.reject), btn("Save", save, "save", "primary")]
        for b in buttons:
            b.setAutoDefault(False)
        l.addLayout(row(None, *buttons))
        if dlg.exec():
            self.reload()

    def aml_settings(self, n):
        from manifest import FIELDS, parse, update

        if not self.clean():
            return
        path = self.lib.folders[n] / (n + ".mod")
        old = path.read_bytes()
        text = old.decode("utf-8")
        current = parse(text)
        dlg, l = self.dialog("Dependencies & AML", 550)
        l.addWidget(label(self.lib.title(n), "head"))
        l.addWidget(
            label(
                "Folder names, separated by commas. Saving changes this mod's .mod file"
                + (" and makes a backup." if storage.wanted(self.lib, "Manifest") else "."),
                "muted",
                True,
            )
        )
        fields = {}
        for key, title in zip(FIELDS, ["Requires", "Load after", "Load before"]):
            l.addWidget(label(title, "head"))
            w = QLineEdit(", ".join(current.get(key, [])))

            def add(w=w):
                options = [x for x in self.lib.order if x != n]
                if not options:
                    return
                choice, ok = self.ask_item("Add mod", "Installed folder", options)
                if ok:
                    w.setText(", ".join(filter(None, [w.text(), choice])))

            l.addLayout(row(w, btn("", add, "plus", "", "Add folder")))
            fields[key] = w

        def save():
            values = {
                key: list(dict.fromkeys(s.strip() for s in w.text().split(",") if s.strip()))
                for key, w in fields.items()
            }
            if any(n in ns for ns in values.values()):
                raise ValueError("A mod cannot depend on itself.")
            result = update(text, values)
            if result != text:
                self.lib.check()
                if path.read_bytes() != old:
                    raise ValueError("Manifest changed. Reopen the editor.")
                with storage.keeping(self.lib):
                    storage.automatic(self.lib, "Manifest")
                    atomic(path, result)
                self.log("Mods", "Changed the dependency rules of " + self.lib.title(n))
                self.lib.keep_version(n)
            dlg.accept()

        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Save rules", save, "save", "primary")))
        if dlg.exec():
            self.reload()

    def edit_manifest(self, n):
        if not self.clean():
            return
        path = self.lib.folders[n] / (n + ".mod")
        self.editor(
            n + ".mod",
            path,
            path,
            "The mod's own Lua file, with its AML load order fields. A mistake here can stop the mod from loading."
            + (" Hammer makes a backup first." if storage.wanted(self.lib, "Manifest") else ""),
        )

    def rules_editor(self, focus=""):
        """Hammer's own rules, one sentence each. With focus, only the rules about that mod."""
        names = sorted(self.lib.folders, key=lambda n: self.lib.title(n).casefold())
        dlg, l = self.dialog("Mod rules" if not focus else "Rules for " + self.lib.title(focus), 640)
        l.addWidget(
            label(
                "Issues and Auto-sort follow these rules, and those in each mod's own .mod file.",
                "muted",
                True,
            )
        )
        if not focus:
            self.sort_section(l)
            l.addWidget(label("Rules", "head"))
        holder = QWidget()
        listing = box(QVBoxLayout, holder, space=6)
        area = d.QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(holder)
        l.addWidget(area, 1)

        def sentence(kind, a, b):
            return f"{self.lib.title(a)} {RULE_KINDS[kind]}" + (f" {self.lib.title(b)}" if b else "")

        def store(items, text):
            previous = self.lib.rules
            self.lib.save_rules(items)
            try:
                self.lib.sorted_order()
            except ValueError:
                self.lib.save_rules(rule_items(previous))
                raise ValueError("That rule would make the load order go in a circle.") from None
            self.log("Mods", text)
            fill()

        def remove(item):
            store([i for i in rule_items(self.lib.rules) if i != item], "Removed rule: " + sentence(*item))

        def fill():
            while listing.count():
                if w := listing.takeAt(0).widget():
                    w.hide()
                    w.deleteLater()
            order = list(RULE_KINDS)
            shown = sorted(
                (i for i in rule_items(self.lib.rules) if not focus or focus in i[1:]),
                key=lambda i: (order.index(i[0]), self.lib.title(i[1]).casefold()),
            )
            for item in shown:
                line_ = QWidget()
                line_.setObjectName("panel")
                inside = box(QHBoxLayout, line_, (14, 6, 8, 6))
                inside.addWidget(label(sentence(*item), "", True), 1)
                inside.addWidget(btn("", lambda i=item: remove(i), "trash", "flat", "Remove rule"))
                listing.addWidget(line_)
            if not shown:
                listing.addWidget(label("No rules yet. Add one below.", "muted"))
            listing.addStretch()

        def chooser(initial):
            c = QComboBox()
            c.setEditable(True)
            c.setInsertPolicy(QComboBox.NoInsert)
            for n in names:
                c.addItem(self.lib.title(n), n)
            c.setCurrentIndex(names.index(initial) if initial in names else -1)
            c.setMinimumWidth(150)
            return c

        def chosen(c):
            """An installed mod by its name, or any valid folder name typed in."""
            text = c.currentText().strip()
            i = c.findText(text, Qt.MatchFixedString)
            return c.itemData(i) if i >= 0 else text

        first, other = chooser(focus), chooser("")
        kind = QComboBox()
        for key, text in RULE_KINDS.items():
            kind.addItem(text, key)
        kind.currentIndexChanged.connect(lambda: other.setVisible(kind.currentData() != "obsolete"))

        def add():
            item = (
                kind.currentData(),
                chosen(first),
                "" if kind.currentData() == "obsolete" else chosen(other),
            )
            if not valid(item[1]) or item[2] and not valid(item[2]) or item[0] != "obsolete" and not item[2]:
                raise ValueError("Choose two mods, or type their folder names.")
            if item[1] == item[2]:
                raise ValueError("A rule needs two different mods.")
            items = rule_items(self.lib.rules)
            if item in items:
                return self.hint("That rule already exists.")
            store([*items, item], "Added rule: " + sentence(*item))
            other.setCurrentIndex(-1)

        def clear():
            if self.confirm("Remove all rules", "Remove every rule in this list?", "Remove all", "danger"):
                store([], "Removed all rules")

        fill()
        l.addWidget(label("Add a rule", "head"))
        l.addLayout(row(first, kind, other, btn("Add", add, "plus", "primary"), space=6))
        l.addLayout(
            row(btn("Remove all", clear, "trash") if not focus else None, None, btn("Done", dlg.accept))
        )
        dlg.exec()
        self.redraw()

    def sort_section(self, l):
        """The sort order file: a ranked list of mod folders, like english_sort_order.txt."""
        path = self.lib.root / SORT_FILE
        l.addWidget(label("Sort order file", "head"))
        status = label("", "muted", True)
        l.addWidget(status)

        def check(text):
            if not sort_names(text):
                raise ValueError("List at least one mod folder.")

        def choose():
            f = self.pick_path(
                "Choose a sort order file", str(Path.home()), "Text files (*.txt);;All files (*)"
            )
            if f:
                self.lib.set_sort_file(read(Path(f)), Path(f).name)
                self.log("Mods", "Set the sort order file to " + Path(f).name)
                refresh()

        def edit():
            help_text = "One mod folder per line, in load order. Lines starting with # are comments."
            self.editor("Sort order file", path, path, help_text, check)
            self.lib.sort_list = sort_names(read(path))
            refresh()

        def remove():
            if self.confirm(
                "Remove sort order file", "Auto-sort will keep your order except where rules apply."
            ):
                self.lib.clear_sort_file()
                self.log("Mods", "Removed the sort order file")
                refresh()

        edit_btn, remove_btn = btn("Edit", edit, "edit"), btn("Remove", remove, "trash")

        def refresh():
            names = self.lib.sort_list
            here = sum(n in self.lib.folders for n in names)
            status.setText(
                f"{self.lib.config.get('sort_name') or SORT_FILE}: {len(names)} mods listed, {here} installed. "
                "Auto-sort puts them first, in this order."
                if names
                else "None. Auto-sort keeps your order except where rules apply."
            )
            edit_btn.setEnabled(bool(names))
            remove_btn.setEnabled(bool(names))

        refresh()
        l.addLayout(row(btn("Import…", choose, "download"), edit_btn, remove_btn, None))

    def artwork(self, n):
        f = self.pick_path("Choose cover", str(Path.home()), "Images (*.png *.jpg *.webp *.jpeg)")
        if f:
            path = self.lib.root / "covers" / (n + ".jpg")
            path.parent.mkdir(parents=True, exist_ok=True)
            if (
                not QPixmap(f)
                .scaled(840, 520, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                .save(str(path), "JPEG", 94)
            ):
                raise ValueError("Cannot save cover.")
            self.log("Mods", "Changed the artwork of " + self.lib.title(n))
            self.redraw()

    def launch(self, enable):
        self.watch_game()
        if self.game_state:
            return self.hint("Darktide is already " + self.game_state)
        if self.no_game():
            return
        if self.lib.pref("sort_launch") and enable:
            self.lib.order = self.lib.sorted_order()
            if self.lib.dirty:
                self.go("Load order")
        if not self.clean():
            return
        if (
            enable
            and self.lib.pref("launch_warn")
            and self.lib.active_issues()
            and not self.confirm("Issues detected", "Review Issues for potential conflicts. Launch anyway?")
        ):
            return
        if not self.change_patch(enable):
            return
        if enable:
            try:
                storage.before_launch(self.lib)
            except (OSError, ValueError) as error:
                self.notify(f"Launching without a backup   ·   {error}", "Problems")
        self.log("Game", "Asked Steam to launch Darktide   ·   " + self.mode())
        self.asked = time.monotonic()
        self.follow_game("", 0)
        desktop.open_target(
            self, f"steam://rungameid/{desktop.GAME_ID}", self.after_launch, self.launch_failed
        )

    def launch_failed(self):
        self.asked = 0
        self.follow_game("", 0, True)

    def change_patch(self, enabled):
        l = self.lib
        if not enabled and any((l.game / f).exists() for f in PLUGIN_PATHS):
            raise ValueError("Disable the autopatcher in Game tools before launching vanilla.")
        if l.patched != enabled and not self.game_closed():
            return False
        storage.patch(l, enabled)
        self.config("modded", enabled)
        self.mods_lost = False
        self.redraw()
        return True

    def toggle_plugin(self, paths):
        """Turn the autopatcher on or off. An older version can have left a second copy, so all of them go along."""
        moves = {
            p: p.with_name(
                p.name.removesuffix(".disabled") if p.name.endswith(".disabled") else p.name + ".disabled"
            )
            for p in paths
        }
        for p, dest in moves.items():
            storage.safe_parent(self.lib, p)
            if dest.exists():
                raise ValueError(f"The destination exists already.\n{dest}")
        p, dest = next(iter(moves.items()))
        if self.confirm("Autopatcher", f"Rename {p.name} to {dest.name}? Close the game before continuing."):
            for p, dest in moves.items():
                p.rename(dest)
            self.redraw()
            self.notify("Autopatcher " + ("off" if dest.suffix == ".disabled" else "on"), "Game")

    def setup_guide(self):
        l = self.lib
        dlg, layout = self.dialog("Set up Darktide", 625)
        layout.addWidget(
            label(
                "Close the game, install the components in order, then turn mods on.",
                "muted",
                True,
            )
        )

        chosen = []

        def step(title, desc, ready, action, fn, game=False):
            badge = label("Ready" if ready else "Pending", "badgeQuiet" if ready else "muted")
            badge.setMaximumHeight(23)
            items = [label(title, "head"), badge, None]
            if action:
                # Nexus opens in the browser, so the steps stay in view.
                button = btn(
                    action, fn if action == "Nexus files" else lambda: (chosen.append(fn), dlg.accept())
                )
                items.append(self.with_game(button) if game else button)
            text = box(QVBoxLayout, space=0)
            text.addLayout(row(*items))
            text.addWidget(label(desc, "muted", True))
            layout.addLayout(text)

        step(
            "1    Game folder",
            str(l.game) if l.ready else "Select the folder containing binaries/Darktide.exe.",
            l.ready,
            "Choose",
            lambda: self.choose_path("game"),
        )
        incomplete = "base" in l.folders and l.missing_loader_files()
        step(
            "2    Darktide Mod Loader",
            f"Install the archive again. Missing: {', '.join(incomplete)}."
            if incomplete
            else "Download the loader and its Linux patch tool. Install the archive here.",
            l.core_installed("base"),
            "Nexus files",
            lambda: self.web(NEXUS + "19?tab=files"),
        )
        step(
            "3    Darktide Mod Framework",
            "DMF is required by normal gameplay mods.",
            "dmf" in l.folders,
            "Nexus files",
            lambda: self.web(NEXUS + "8?tab=files"),
        )
        step(
            "4    Linux patch tool",
            "Hammer runs tools/dtkit-patch on a staged copy of the bundle database.",
            (l.game / "tools/dtkit-patch").is_file(),
            "Choose tool",
            self.install_patcher,
            True,
        )
        step(
            "5    Enable mods",
            "Re-enable after game updates. The autopatcher is optional.",
            l.patched,
            "" if l.patched else "Enable",
            lambda: self.change_patch(True),
            True,
        )
        layout.addLayout(
            row(
                self.with_game(
                    btn("Install archive", lambda: (dlg.accept(), self.files()), "plus", "primary")
                ),
                None,
                btn("Done", dlg.accept),
            )
        )
        dlg.exec()
        if chosen:
            chosen[0]()
            self.setup_guide()  # Back to the steps, with the new state.

    def install_patcher(self):
        if not self.clean():
            return
        path = self.pick_path("Select trusted Linux dtkit-patch executable", str(Path.home() / "Downloads"))
        if not path:
            return
        with open(path, "rb") as f:
            if f.read(4) != b"\x7fELF":
                raise ValueError("Choose the extracted Linux executable.")
        if self.confirm(
            "Install Linux patcher",
            f"Hammer will execute this tool when changing modes. Only continue if you trust it.\n{path}",
        ):
            plan = storage.Plan()
            plan.files["tools/dtkit-patch"] = Path(path)
            plan.install(self.lib, reason="Patcher")
            self.redraw()
            self.notify("Installed the Linux patch tool", "Game")

    def tools_page(self):
        l = self.lib
        self.title.addWidget(btn("Set up", self.setup_guide, "settings"))
        self.title.addWidget(self.with_game(btn("Game folder", lambda: self.open_path(l.game), "folder")))
        self.title.addWidget(self.with_game(btn("Install archive", self.files, "plus", "primary")))
        patched = l.patched
        self.section("Mod loader")
        self.panel(
            "Mods " + ("enabled" if patched else "disabled"),
            "",
            [
                self.with_game(
                    btn("Disable" if patched else "Enable", lambda: self.change_patch(not patched), "bolt")
                )
            ],
            "bolt",
        )
        for n in CORE:
            self.core_panel(n)
        on = [l.game / rel for rel in PLUGIN_PATHS if (l.game / rel).exists()]
        off = [
            l.game / (rel + ".disabled") for rel in PLUGIN_PATHS if (l.game / (rel + ".disabled")).exists()
        ]
        actions = []
        if on or off:
            actions.append(btn("Disable" if on else "Enable", lambda: self.toggle_plugin(on or off)))
        actions.extend(
            [
                self.with_game(btn("Files", lambda: self.get_files("autopatch"), "download")),
                btn("", lambda: self.web(NEXUS + "709"), "link", "", "Open Autopatcher on Nexus"),
            ]
        )
        self.panel(
            "Autopatcher",
            "Enabled" if on else "Disabled" if off else "Optional",
            actions,
            "check" if on or off else "box",
        )
        self.section("Configuration")
        self.launch_options_panel()
        place = self.panel(
            "Game settings",
            "",
            [
                btn("Edit", self.mod_settings, "settings"),
                btn(
                    "Raw",
                    lambda: self.editor(
                        "Game settings",
                        l.settings,
                        l.settings,
                        "Close Darktide first. A settings backup is saved before writing.",
                    ),
                    "edit",
                ),
            ],
            "settings",
        )
        place.setToolTip(str(l.settings))
        self.panel(
            "Clear shader caches",
            "Moves the game's shader files to a backup.",
            [btn("Clear cache", self.clear_cache, "trash")],
            "disk",
        )
        self.section("Diagnostics")
        logs = l.settings.parent
        place = self.panel(
            "Game logs",
            "",
            [
                btn(name, lambda p=path: self.open_path(p), key)
                for name, path, key in [
                    ("Settings folder", logs, "folder"),
                    ("Console", logs / "console_logs", ""),
                    ("Crashes", logs / "crash_dumps", ""),
                ]
                if path.exists()
            ],
            "terminal",
        )
        place.setToolTip(str(logs))
        self.panel(
            "Play history",
            "Past sessions, and the way back to a setup that worked.",
            [btn("View", lambda: self.go("Play history"), "right")],
            "clock",
        )
        self.panel(
            "Hammer activity",
            "Installs, updates, launches and errors.",
            [btn("View", lambda: self.go("Activity"), "right")],
            "history",
        )

    def clear_cache(self):
        paths = list(self.lib.settings.parent.glob("*.pso_lib"))
        if not paths:
            return self.message("Shader caches", "No cache files found.")
        if self.confirm(
            "Clear shader caches",
            "Move the following files to a backup?\n" + "\n".join(p.name for p in paths),
        ):
            dest = self.lib.root / "cache-backups" / stamp()
            dest.mkdir(parents=True)
            for p in paths:
                shutil.move(p, dest / p.name)
            self.notify(f"Moved {len(paths)} shader cache files to {dest}", "Game")

    def activity_page(self):
        self.search = d.Search(self.queries.get("Activity", ""), "Search activity")
        self.search.setFixedWidth(230)
        self.search.textChanged.connect(self.search_changed)
        self.title.addWidget(self.search)
        self.title.addWidget(btn("", lambda: self.open_dir(self.lib.root), "folder", "", "Open log folder"))
        chips = row(space=7)
        for kind in ("", *(k for k in KINDS if k != "Hammer")):
            chip = btn(
                kind or "All",
                lambda k=kind: self.filter_activity(k),
                "",
                "chipOn" if kind == self.log_kind else "chip",
            )
            chip.setMinimumHeight(34)
            chips.addWidget(chip)
        chips.addStretch()
        self.head.addLayout(chips)
        self.fill_activity()
        bar = self.area.verticalScrollBar()
        bar.valueChanged.connect(
            lambda value: self.older_activity() if self.log_rest and value > bar.maximum() - 500 else None
        )

    def filter_activity(self, kind):
        self.log_kind, self.log_shown = kind, LOG_PAGE
        self.show_page()

    def fill_activity(self):
        """One block per day, newest first. Older entries follow while scrolling."""
        words = self.queries.get("Activity", "").casefold().split()
        found = [
            e
            for e in log_entries(read_log(self.lib.root))
            if (not self.log_kind or e[2] == self.log_kind)
            and all(w in f"{e[2]} {e[3]}".casefold() for w in words)
        ]
        if not found:
            self.stack.addSpacing(36)
            narrowed = words or self.log_kind
            self.stack.addWidget(label("No matching activity" if narrowed else "No activity yet", "head"))
        self.log_day = self.log_block = None
        self.add_activity(found[: self.log_shown], found[self.log_shown :])

    def add_activity(self, entries, rest):
        today = datetime.now().astimezone().date()
        relative = {str(today): "Today", str(today - timedelta(days=1)): "Yesterday"}
        for date, clock, kind, text in entries:
            if date != self.log_day:
                self.log_day = date
                shown = datetime.fromisoformat(date).strftime(self.lib.pref("date"))
                self.section(relative.get(date, shown))
                frame = QWidget()
                frame.setObjectName("panel")
                self.log_block = box(QVBoxLayout, frame, (16, 5, 16, 5), 0)
                self.stack.addWidget(frame)
            else:
                self.log_block.addWidget(d.line())
            mark = d.glyph(KINDS[kind], d.BAD if kind == "Problems" else d.QUIET, 17)
            mark.setToolTip(kind)
            message = d.rich(*d.split(text.replace("/", "/\u200b")))
            message.setTextInteractionFlags(Qt.TextSelectableByMouse)
            line = box(QHBoxLayout, margin=(0, 9, 0, 9), space=13)
            line.addWidget(mark, 0, Qt.AlignTop)
            line.addWidget(message, 1)
            line.addWidget(label(clock, "muted"), 0, Qt.AlignTop)
            self.log_block.addLayout(line)
        self.log_rest = rest
        self.log_older = btn("Show older", self.older_activity, "down")
        self.stack.addWidget(self.log_older, 0, Qt.AlignHCenter)
        self.log_older.setVisible(bool(rest))

    def older_activity(self):
        self.log_shown += LOG_PAGE
        self.stack.takeAt(self.stack.count() - 1)  # The space that fills the page moves below the new rows.
        self.stack.removeWidget(self.log_older)
        self.log_older.deleteLater()
        self.add_activity(self.log_rest[:LOG_PAGE], self.log_rest[LOG_PAGE:])
        self.stack.addStretch()

    def choose_path(self, key):
        if self.job:
            return self.fail("Finish the current download before changing installation paths.")
        if not self.clean():
            return
        if key == "settings_path":
            near = next((p for p in self.lib.settings.parents if p.is_dir()), Path.home())
            s = self.pick_path("Choose user_settings.config", str(near))
        else:
            near = str(self.lib.game.parent) if self.lib.ready else steam_games()
            s = self.pick_path("Choose the Darktide folder", near, folder=True)
        if not s:
            return
        if key == "game":
            if not (Path(s) / "binaries/Darktide.exe").exists():
                raise ValueError("Select the game root containing binaries/Darktide.exe.")
            self.lib.config.pop("settings_path", None)
        self.config(key, s)
        title = {"game": "Darktide folder", "settings_path": "Game settings file"}
        self.log("Settings", f"{title[key]}: {s}")
        self.reload()
        if key == "game":
            self.go("Installed" if self.lib.order else "Game tools")

    def choose_downloads(self, reset=False):
        path = (
            ""
            if reset
            else self.pick_path("Choose the download folder", str(downloads_dir(self.lib)), folder=True)
        )
        if path or reset:
            self.config("download_dir", path)
            self.log("Settings", f"Download folder: {path or 'Default'}")
            self.watch_downloads()
            self.redraw()

    def shortcut(self, nxm=False):
        command = desktop.command()
        # The desktop folder has a translated name on many systems.
        folder = (
            Path.home() / ".local/share/applications"
            if nxm
            else Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        )
        dest = folder / "hammer.desktop"
        if not self.confirm(
            "Desktop integration",
            (
                "Set Hammer as the default handler for nxm links? This affects all games."
                if nxm
                else "Write a launcher to " + str(dest) + "?"
            ),
        ):
            return
        iconpath = self.lib.root / "hammer.svg"
        atomic(iconpath, (d.ASSETS / "hammer.svg").read_bytes())
        cmd = " ".join(
            s if re.fullmatch(r"[A-Za-z0-9_./+-]+", s) else '"' + s.replace('"', r"\"") + '"' for s in command
        )
        atomic(
            dest,
            f"[Desktop Entry]\nType=Application\nName=Hammer\nIcon={iconpath}\nExec={cmd} %u\nCategories=Game;\nMimeType=x-scheme-handler/nxm;\n",
        )
        dest.chmod(0o755)
        if nxm:
            env = desktop.host_env()
            if shutil.which("update-desktop-database"):
                # Only a cache. Desktops also find the file without it.
                subprocess.run(["update-desktop-database", str(dest.parent)], env=env, check=False)
            cmd = (
                ["gio", "mime", "x-scheme-handler/nxm", "hammer.desktop"]
                if shutil.which("gio")
                else ["xdg-mime", "default", "hammer.desktop", "x-scheme-handler/nxm"]
            )
            try:
                subprocess.run(cmd, check=True, env=env)
            except (OSError, subprocess.CalledProcessError) as error:
                raise ValueError(
                    "Your desktop did not accept Hammer for Nexus links. "
                    "Choose Hammer for nxm links in the default apps of your desktop."
                ) from error
        self.notify("Registered Hammer for Nexus links" if nxm else "Saved a desktop shortcut", "Settings")
