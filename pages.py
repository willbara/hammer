"""Management views. All writes follow explicit user actions."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import design as d
import desktop
import storage
from design import box, btn, label, row
from library import (
    CORE,
    CUSTOM,
    DB,
    GLOBAL,
    NEXUS,
    ORDER,
    RULES,
    SERVO,
    SNAPSHOT_PATHS,
    VERSION,
    atomic,
    load,
    read,
    stamp,
    valid,
    validate_rules,
    version_text,
)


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


class Pages:
    def panel(self, title, desc, actions, key=""):
        frame = QWidget()
        frame.setObjectName("panel")
        l = box(QHBoxLayout, frame, (16, 13, 14, 13), 13)
        if key:
            l.addWidget(d.glyph(key, d.ACCENT, 20))
        text = box(QVBoxLayout, space=4)
        text.addWidget(label(title, "head", True))
        if desc:
            text.addWidget(label(desc, "muted", True))
        l.addLayout(text, 1)
        for w in actions:
            l.addWidget(w)
        self.stack.addWidget(frame)
        return frame

    def section(self, s):
        w = label(s.upper(), "label")
        w.setContentsMargins(2, 10, 0, 0)
        self.stack.addWidget(w)

    def profile_path(self, name):
        if not valid(name):
            raise ValueError("Choose a simple profile name.")
        return self.lib.root / "profiles" / (name + ".zip")

    def profiles_page(self):
        l = self.lib
        self.title.addWidget(btn("Import", self.import_profile, "download"))
        self.title.addWidget(btn("New profile", self.create_profile, "plus", "primary"))
        active = l.config.get("profile", "Default")
        path = self.profile_path(active)
        self.section("Active profile")
        self.panel(
            active,
            f"{len(l.order)} installed   ·   {len(l.enabled)} enabled   ·   Live game folder",
            [
                btn("Sync", self.sync_profile, "refresh"),
                btn("Export", lambda: self.export_profile(path, True), "save"),
                btn("", lambda: self.profile_menu(path, True), "more", "", "Profile actions"),
            ],
            "layers",
        )
        self.stack.addWidget(
            label(
                "Switching saves the current mod folders and load order first. Game settings are shared and have separate backups.",
                "muted",
                True,
            )
        )
        self.section("Saved profiles")
        files = sorted(path.parent.glob("*.zip"))
        if not [p for p in files if p != path]:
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
            )
        servo = SERVO / "profiles"
        if servo.is_dir():
            self.section("Import from Servo-Modquisitor")
            for p in servo.iterdir():
                if (p / "mods" / ORDER).is_file():
                    self.panel(
                        p.name,
                        "Copy this profile into Hammer. The original stays in place.",
                        [btn("Import copy", lambda p=p: self.import_servo(p), "download")],
                    )

    def date_size(self, path):
        stat = path.stat()
        return (
            datetime.fromtimestamp(stat.st_mtime)
            .astimezone()
            .strftime(self.lib.config.get("date", "%Y-%m-%d") + "   %H:%M")
            + f"     ·     {stat.st_size / 1048576:.2f} MB"
        )

    def profile_menu(self, path, active):
        items = [
            ("Rename", lambda: self.rename(path, active), "edit"),
            ("Export ZIP", lambda: self.export_profile(path, active), "save"),
        ]
        if active and path.exists():
            items.append(("Reset to last sync", lambda: self.restore(path), "backup"))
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
        if self.clean() and (p := self.name_dialog("Save a copy")):
            storage.pack(self.lib, p)
            self.redraw()
            self.notify("Saved " + p.stem)

    def sync_profile(self):
        if not self.clean():
            return
        p = self.profile_path(self.lib.config.get("profile", "Default"))
        if p.exists() and not self.confirm(
            "Sync profile", "Replace the saved copy with the current game folders?"
        ):
            return
        storage.pack(self.lib, p)
        self.redraw()
        self.notify("Synced " + p.stem)

    def switch(self, path):
        if self.job:
            return self.fail("Finish the current download before switching profiles.")
        if not self.clean() or not self.confirm(
            "Switch profile",
            f"Save the active setup and replace managed mods with {path.stem}? Only switch to trusted profiles.",
        ):
            return
        if not self.game_closed():
            return
        storage.pack(self.lib, self.profile_path(self.lib.config.get("profile", "Default")))
        storage.restore(self.lib, path)
        self.lib.config["profile"] = path.stem
        self.lib.save()
        self.show_page()
        self.notify("Switched to " + path.stem)

    def rename(self, p, active):
        if dest := self.name_dialog("Rename profile", p.stem):
            if p.exists():
                p.rename(dest)
            if active:
                self.lib.config["profile"] = dest.stem
                self.lib.save()
            self.redraw()

    def delete_profile(self, path):
        if self.confirm(
            "Delete profile", f"Permanently delete the saved profile {path.stem}?", "Delete", "danger"
        ):
            path.unlink()
            self.redraw()

    def export_profile(self, p, active):
        if active and not self.clean():
            return
        if not self.confirm(
            "Export profile",
            "The ZIP includes all files inside managed mod folders, including hidden files and local edits. Review it before sharing. Continue?",
        ):
            return
        name = self.pick_path("Export ZIP", str(Path.home() / p.name), "ZIP (*.zip)", save=True)
        if name:
            if active:
                storage.pack(self.lib, Path(name))
            else:
                shutil.copyfile(p, name)
            self.notify("Exported " + p.stem)

    def import_servo(self, p):
        if dest := self.name_dialog("Import Servo profile", "Servo " + p.name):
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as td:
                tmp = Path(td) / "import.zip"
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                    for f in storage.walk(p / "mods"):
                        z.write(f, f.relative_to(p))
                    versions = {}
                    for key, item in load(p / "nexus_versions.json").items():
                        if not isinstance(item, dict):
                            continue
                        n = "base" if key == "19:base" else item.get("folder")
                        if isinstance(n, str) and valid(n) and (v := version_text(item.get("version"))):
                            versions[n] = v
                    z.writestr("hammer-versions.json", json.dumps(versions))
                    for rel in SNAPSHOT_PATHS:
                        if (p / rel).is_file():
                            z.write(p / rel, rel)
                tmp.rename(dest)
            self.redraw()

    def import_profile(self):
        src = self.pick_path("Import mod profile", str(Path.home()), "ZIP (*.zip)")
        if src and (dest := self.name_dialog("Import ZIP", Path(src).stem)):
            with tempfile.TemporaryDirectory() as tmp:
                storage.extract(src, Path(tmp))
                if not list(Path(tmp).rglob(ORDER)):
                    raise ValueError("The profile needs a mod_load_order.txt.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            self.redraw()

    def backups_page(self):
        self.title.addWidget(btn("Open folder", lambda: self.open_dir(self.lib.root / "backups"), "folder"))
        self.title.addWidget(btn("Back up now", self.manual_backup, "plus", "primary"))
        self.panel(
            "Game settings",
            "Back up or restore user_settings.config, including DMF preferences.",
            [btn("Back up", self.back_settings, "save"), btn("Restore", self.restore_settings, "backup")],
            "settings",
        )
        self.panel(
            "Load order",
            "Hammer keeps the previous text file whenever you apply changes.",
            [btn("Restore", self.restore_order, "backup")],
            "order",
        )
        self.section("Mod snapshots")
        files = sorted((self.lib.root / "backups").glob("*.zip"), reverse=True)
        if not files:
            self.stack.addWidget(
                label(
                    "Snapshots are created before installations, replacements, removals and profile changes.",
                    "muted",
                    True,
                )
            )
        else:
            self.stack.addWidget(
                label("Automatic snapshots hold your setup from just before the named change.", "muted", True)
            )
        for p in files:
            self.panel(
                p.stem.split(" ", 2)[-1],
                self.date_size(p),
                [
                    btn("Restore mod", lambda p=p: self.restore_one(p)),
                    btn("Restore all", lambda p=p: self.restore(p), "backup"),
                    btn("", lambda p=p: self.delete_backup(p), "trash", "", "Delete snapshot"),
                ],
            )

    def manual_backup(self):
        if self.clean():
            storage.backup(self.lib)
            self.show_page()
            self.notify("Mod snapshot saved")

    def delete_backup(self, path):
        if self.confirm("Delete snapshot", f"Permanently delete {path.stem}?", "Delete", "danger"):
            path.unlink(missing_ok=True)
            self.redraw()
            self.notify("Deleted snapshot " + path.stem)

    def game_closed(self):
        """Changes made while the game runs are ignored until restart, or overwritten when it exits."""
        return not desktop.game_running() or self.confirm(
            "Darktide is running",
            "Close the game first. It can overwrite its settings when it exits, and mod changes only load after a restart. Continue anyway?",
        )

    def restore(self, path, only=None):
        if (
            self.clean()
            and self.confirm(
                "Restore snapshot",
                "Replace "
                + (only or "managed mods and saved loader files")
                + " from "
                + path.name
                + "? A recovery snapshot will be created first.",
            )
            and self.game_closed()
        ):
            storage.restore(self.lib, path, only)
            self.redraw()
            self.notify("Restored " + (only or path.name))

    def restore_one(self, p):
        with zipfile.ZipFile(p) as z:
            mods = sorted([Path(s).stem for s in z.namelist() if s.endswith(".mod") and s.count("/") == 2])
        if not mods:
            raise ValueError("No mods in this snapshot.")
        n, ok = self.ask_item("Restore one mod", "Mod folder", mods)
        if ok:
            self.restore(p, n)

    def single_restore(self, n):
        files = []
        for p in sorted((self.lib.root / "backups").glob("*.zip"), reverse=True):
            with zipfile.ZipFile(p) as z:
                if f"mods/{n}/{n}.mod" in z.namelist():
                    files.append(p.name)
        if not files:
            return self.message("Restore", "No backups contain " + n)
        name, ok = self.ask_item("Restore " + n, "Snapshot", files)
        if ok:
            self.restore(self.lib.root / "backups" / name, n)

    def restore_order(self):
        if not self.clean():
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
        self.notify("Game settings backed up")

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
            self.notify("Restored settings")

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
            dlg.accept()

        search.textChanged.connect(find)
        l.addWidget(table, 1)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Save settings", save, "save", "primary")))
        dlg.resize(740, 610)
        dlg.exec()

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
            if target == self.lib.settings and target.exists():
                self.back_settings()
            elif target.suffix == ".mod":
                storage.backup(self.lib, "Manifest")
            elif target.exists():
                atomic(self.lib.root / "rules-history" / (stamp() + " " + target.name), output_before)
            if before and b"\r\n" in before:
                text = text.replace("\n", "\r\n")
            if before and before.startswith(b"\xef\xbb\xbf"):
                text = "\ufeff" + text
            atomic(target, text)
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
                "Use folder names separated by commas. Hammer reads these rules when sorting. Saving updates this mod’s .mod file and creates a backup.",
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
                storage.backup(self.lib, "Manifest")
                atomic(path, result)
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
            "Advanced Lua manifest editor. Edit AML load_order, load_before, load_after and require fields here. Invalid Lua can prevent loading. A snapshot is saved first.",
        )

    def rules_editor(self):
        if not self.clean():
            return

        def edit(file):
            def validate(s):
                if file != CUSTOM:
                    validate_rules(file, json.loads(s))

            self.editor(
                file,
                self.lib.source(file),
                self.lib.root / "rules" / file,
                "Saves a private copy in Hammer. The original sorting files stay untouched.",
                validate,
            )

        self.menu(
            [
                ("Custom order", lambda: edit(CUSTOM)),
                ("Dependencies & conflicts", lambda: edit(RULES)),
                ("Catalogue JSON", lambda: edit(DB)),
                ("Install rules archive…", self.files),
                ("Nexus sorting files", lambda: self.web(NEXUS + "139?tab=files")),
            ]
        )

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
            self.redraw()

    def launch(self, enable):
        if desktop.game_running():
            return self.notify("Darktide is already running")
        if self.lib.config.get("sort_launch") and enable:
            self.lib.order = self.lib.sorted_order()
            if self.lib.dirty:
                self.go("Load order")
        if not self.clean():
            return
        if (
            enable
            and self.lib.issues()
            and not self.confirm("Issues detected", "Review Issues for potential conflicts. Launch anyway?")
        ):
            return
        if not self.change_patch(enable):
            return
        desktop.open_target(
            self, "steam://rungameid/1361210", lambda: self.notify("Launch request sent to Steam")
        )

    def change_patch(self, enabled):
        l = self.lib
        if not enabled and any((l.game / f).exists() for f in GLOBAL if f.endswith(".dll")):
            raise ValueError("Disable the autopatcher in Game tools before launching vanilla.")
        if l.patched != enabled and not self.game_closed():
            return False
        storage.patch(l, enabled)
        self.config("modded", enabled)
        self.mods_lost = False
        self.redraw()
        return True

    def toggle_plugin(self, p):
        dest = p.with_name(
            p.name.removesuffix(".disabled") if p.name.endswith(".disabled") else p.name + ".disabled"
        )
        storage.safe_parent(self.lib, p)
        if dest.exists():
            raise ValueError("The destination exists already.")
        if self.confirm("Autopatcher", f"Rename {p.name} to {dest.name}? Close the game before continuing."):
            p.rename(dest)
            self.redraw()

    def setup_guide(self):
        l = self.lib
        dlg, layout = self.dialog("Set up Darktide", 625)
        layout.addWidget(
            label(
                "Close the game first. Install the required components in order, then enable mods.",
                "muted",
                True,
            )
        )

        def step(title, desc, ready, action, fn):
            badge = label("Ready" if ready else "Pending", "badge" if ready else "muted")
            badge.setMaximumHeight(23)
            items = [label(title, "head"), badge, None]
            if action:
                items.append(btn(action, lambda: (dlg.accept(), fn())))
            layout.addLayout(row(*items))
            layout.addWidget(label(desc, "muted", True))

        step(
            "1    Game folder",
            str(l.game) if l.ready else "Select the folder containing binaries/Darktide.exe.",
            l.ready,
            "Choose",
            lambda: self.choose_path("game"),
        )
        step(
            "2    Darktide Mod Loader",
            "Download the loader and its Linux patch tool. Install the archive here.",
            "base" in l.folders and (l.game / "binaries/mod_loader").exists(),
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
        )
        step(
            "5    Enable mods",
            "Re-enable after game updates. The autopatcher is optional.",
            l.patched,
            "" if l.patched else "Enable",
            lambda: self.change_patch(True),
        )
        layout.addLayout(
            row(
                btn("Install archive", lambda: (dlg.accept(), self.files()), "plus", "primary"),
                None,
                btn("Done", dlg.accept),
            )
        )
        dlg.exec()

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
            self.notify("Installed Linux patcher")

    def tools_page(self):
        l = self.lib
        self.title.addWidget(btn("Set up", self.setup_guide, "settings"))
        self.title.addWidget(btn("Game folder", lambda: self.open_path(l.game), "folder"))
        self.title.addWidget(btn("Install archive", self.files, "plus", "primary"))
        patched = l.patched
        self.section("Mod loader")
        self.panel(
            "Mods " + ("enabled" if patched else "disabled"),
            "Uses the installed Linux dtkit-patch. Launch buttons set the corresponding mode.",
            [btn("Disable" if patched else "Enable", lambda: self.change_patch(not patched), "bolt")],
            "bolt",
        )
        for n in CORE:
            self.core_panel(n)
        plugin = next(
            (
                l.game / (rel + suffix)
                for rel in GLOBAL
                if rel.endswith(".dll")
                for suffix in ("", ".disabled")
                if (l.game / (rel + suffix)).exists()
            ),
            None,
        )
        actions = []
        if plugin:
            actions.append(
                btn(
                    "Enable" if plugin.suffix == ".disabled" else "Disable",
                    lambda: self.toggle_plugin(plugin),
                )
            )
        actions.extend(
            [
                btn("Files", lambda: self.get_files("autopatch"), "download"),
                btn("", lambda: self.web(NEXUS + "709"), "link", "", "Open Autopatcher on Nexus"),
            ]
        )
        self.panel(
            "Autopatcher",
            ("Disabled" if plugin.suffix == ".disabled" else "Enabled") if plugin else "Optional",
            actions,
            "check" if plugin else "box",
        )
        self.section("Configuration")
        self.panel(
            "Game settings",
            str(l.settings),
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
        )
        self.panel(
            "Sorting rules",
            "Local rules " + str(l.rules.get("version", "—")) + "    ·    Catalogue " + str(l.dbversion),
            [
                btn("Edit rules", self.rules_editor, "edit"),
                btn("Get rules", lambda: self.get_files("Sorting Rules", 139), "download"),
            ],
        )
        self.panel(
            "Clear shader caches",
            "Move generated .pso_lib files to a dated backup with the game closed.",
            [btn("Clear cache", self.clear_cache, "trash")],
        )
        self.section("Diagnostics")
        logs = l.settings.parent
        self.panel(
            "Proton logs",
            str(logs),
            [
                btn(name, lambda p=path: self.open_path(p), key)
                for name, path, key in [
                    ("Settings folder", logs, "folder"),
                    ("Console", logs / "console_logs", ""),
                    ("Crashes", logs / "crash_dumps", ""),
                ]
                if path.exists()
            ],
        )
        self.panel(
            "Hammer activity",
            "Installs, updates, backups and launches made here.",
            [btn("View", lambda: self.go("Activity"), "history")],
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
            self.notify("Caches moved to " + str(dest))

    def activity_page(self):
        self.title.addWidget(btn("Open folder", lambda: self.open_dir(self.lib.root), "folder"))
        self.title.addWidget(btn("Refresh", self.redraw, "refresh"))
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(
            "\n".join(reversed(read(self.lib.root / "activity.log").splitlines()))
            or "No Hammer activity recorded yet."
        )
        self.stack.addWidget(view, 1)

    def config(self, k, v):
        self.lib.config[k] = v
        self.lib.save()

    def choose_path(self, key):
        if self.job:
            return self.fail("Finish the current download before changing installation paths.")
        if not self.clean():
            return
        if key == "settings_path":
            s = self.pick_path("Choose user_settings.config")
        else:
            s = self.pick_path("Select directory", folder=True)
        if not s:
            return
        if key == "game":
            if not (Path(s) / "binaries/Darktide.exe").exists():
                raise ValueError("Select the game root containing binaries/Darktide.exe.")
            self.lib.config.pop("settings_path", None)
        if key == "data" and not (Path(s) / DB).exists():
            raise ValueError("Choose the directory containing mod_database.json.")
        self.config(key, s)
        self.reload()
        if key == "game":
            self.go("Installed" if self.lib.order else "Game tools")

    def change_accent(self, c):
        if not QColor(c).isValid():
            return self.notify("Enter a hex colour such as #FF8138")
        self.config("accent", QColor(c).name())
        self.redraw()

    def switch_preferences(self, name):
        self.pref_tab = name
        self.show_page()

    def pref_toggle(self, key, title, description, default=False):
        toggle = d.Switch(self.lib.config.get(key, default))
        toggle.setAccessibleName(title)
        toggle.toggled.connect(lambda v: self.config(key, v))
        self.panel(title, description, [toggle])

    def pref_choice(self, key, title, description, choices, default, glyph):
        def select(v):
            self.config(key, v)
            if key == "language":
                self.reload()
            else:
                self.redraw()

        def options():
            self.menu(
                [
                    (caption, lambda k=k: select(k), "check" if k == value else "")
                    for k, caption in choices.items()
                ]
            )

        value = self.lib.config.get(key, default)
        control = btn(choices.get(value, default), options, "down")
        control.setMinimumWidth(162)
        control.setLayoutDirection(Qt.RightToLeft)
        control.setText(control.text().strip() + "  ")
        self.panel(title, description, [control], glyph)

    def settings_page(self):
        l = self.lib
        self.title.addWidget(label("Hammer   " + VERSION, "muted"))
        tabs = row(space=6)
        for name, key in (
            ("General", "settings"),
            ("Library", "box"),
            ("Nexus Mods", "profile"),
            ("Locations", "folder"),
        ):
            tabs.addWidget(
                btn(
                    name,
                    lambda n=name: self.switch_preferences(n),
                    key,
                    "selected" if name == self.pref_tab else "flat",
                )
            )
        tabs.addStretch()
        self.head.addLayout(tabs)
        if not l.ready and self.pref_tab != "Locations":
            self.panel(
                "Set up Darktide",
                "Choose your installation and check the loader.",
                [btn("Get started", self.setup_guide, "right", "primary")],
                "box",
            )
        if self.pref_tab == "Nexus Mods":
            self.nexus_controls()
        elif self.pref_tab == "General":
            self.section("Appearance")
            group = QWidget()
            group.setObjectName("panel")
            appearance = box(QVBoxLayout, group, 18, 14)
            appearance.addLayout(
                row(
                    label("Accent colour", "head"),
                    None,
                    btn("Reset", lambda: self.change_accent("#ff8138"), "refresh", "flat"),
                )
            )
            palette = row(space=12)
            for c, name in [
                ("#ff8138", "Ember"),
                ("#f6bf44", "Gold"),
                ("#65c9a4", "Mint"),
                ("#70adff", "Sky"),
                ("#bd94fb", "Lilac"),
                ("#fa7891", "Rose"),
            ]:
                b = btn("✓" if c == d.ACCENT else " ", lambda c=c: self.change_accent(c), tip=name)
                b.setFixedSize(30, 30)
                b.setStyleSheet(
                    f"QPushButton {{background:{c};border:none;border-radius:15px;color:#111;padding:0;font-size:16px;font-weight:700;}} QPushButton:hover {{border:2px solid white;}}"
                )
                palette.addWidget(b)
            palette.addStretch()
            value = QLineEdit(d.ACCENT.upper())
            value.setFixedWidth(105)
            value.setMaxLength(7)
            value.setAccessibleName("Custom hex colour")

            def custom():
                v = "#" + value.text().strip().lstrip("#")
                self.change_accent(v)

            value.returnPressed.connect(custom)
            palette.addWidget(value)
            palette.addWidget(btn("Apply", custom, "check"))
            appearance.addLayout(palette)
            self.stack.addWidget(group)
            self.section("Region")
            self.pref_choice(
                "language",
                "Catalogue language",
                "Mod names, descriptions and compatibility notes.",
                {
                    "en": "English",
                    "de": "Deutsch",
                    "es": "Español",
                    "fr": "Français",
                    "it": "Italiano",
                    "ja": "日本語",
                    "ko": "한국어",
                    "pl": "Polski",
                    "pt-br": "Português (BR)",
                    "ru": "Русский",
                    "zh-hans": "简体中文",
                    "zh-hant": "繁體中文",
                },
                "en",
                "book",
            )
            self.pref_choice(
                "date",
                "Date format",
                "Used in the library, profiles and backup history.",
                {"%Y-%m-%d": "YYYY-MM-DD", "%d-%m-%Y": "DD-MM-YYYY", "%m-%d-%Y": "MM-DD-YYYY"},
                "%Y-%m-%d",
                "clock",
            )
            self.section("Desktop")
            self.pref_toggle(
                "notify",
                "Desktop notifications",
                "Tell you about updates, finished downloads and crashes while Hammer is in the background.",
                True,
            )
            self.panel(
                "Hammer shortcut",
                "Launch Hammer from your desktop.",
                [btn("Create shortcut", self.shortcut, "link")],
                "grid",
            )
        elif self.pref_tab == "Library":
            self.section("Installation and launch")
            self.pref_toggle(
                "activate",
                "Enable new mods",
                "Include newly installed mods in your load order by default.",
                True,
            )
            self.pref_toggle(
                "sort_launch",
                "Sort before launch",
                "Review the recommended order before starting a modded session.",
            )
            self.section("Search")
            self.pref_toggle(
                "name_only",
                "Search names and folders only",
                "Exclude authors, notes, categories and URLs from results.",
            )
            self.section("Recovery")
            limit = d.Number()
            limit.setRange(1, 100)
            limit.setValue(l.config.get("limit", 15))
            limit.setFixedWidth(100)
            limit.valueChanged.connect(lambda v: self.config("limit", v))
            self.panel(
                "Automatic snapshots",
                "How many automatic backups to keep. Manual backups stay until you remove them.",
                [limit],
                "archive",
            )
            self.panel(
                "Sorting files",
                "Edit your custom order, constraints or catalogue.",
                [btn("Edit rules", self.rules_editor, "edit")],
                "order",
            )
        else:
            self.section("Installation")
            for key, name, value in [
                ("game", "Darktide", l.game if l.ready else "Select the game directory to get started"),
                ("data", "Catalogue and sorting files", l.data if l.data.exists() else l.root / "imported"),
                ("settings_path", "Game settings", l.settings),
            ]:
                self.panel(
                    name,
                    str(value).replace("/", "/\u200b"),
                    [btn("Choose", lambda k=key: self.choose_path(k), "folder")],
                    "folder",
                )
            if l.errors:
                self.stack.addWidget(label("\n".join(l.errors), "muted", True))
            self.section("Hammer data")
            self.panel(
                "Profiles, backups and cache",
                str(l.root),
                [btn("Open folder", lambda: self.open_dir(l.root), "folder")],
                "archive",
            )
            self.panel(
                "Game setup",
                "Check required components and the Linux patch tool.",
                [btn("Set up", self.setup_guide, "right")],
                "tools",
            )

    def shortcut(self, nxm=False):
        exe = os.getenv("APPIMAGE")
        command = (
            [exe]
            if exe
            else [sys.executable]
            + ([] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("app.py").absolute())])
        )
        dest = Path.home() / (".local/share/applications" if nxm else "Desktop") / "hammer.desktop"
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
                subprocess.run(["update-desktop-database", str(dest.parent)], env=env, check=True)
            cmd = (
                ["gio", "mime", "x-scheme-handler/nxm", "hammer.desktop"]
                if shutil.which("gio")
                else ["xdg-mime", "default", "hammer.desktop", "x-scheme-handler/nxm"]
            )
            subprocess.run(cmd, check=True, env=env)
        self.notify("Launcher saved")
