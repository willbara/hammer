# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile codes, and mod settings that follow each profile."""

import time
from contextlib import nullcontext

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QPlainTextEdit

import design as d
import profilecode
import storage
from design import btn, label, row
from library import atomic
from online import GAME, api, choose_file, ordered_files

# A download started from a code finishes the profile only if it ends within this time.
PATIENCE = 3600


class ProfileShare:
    pending_code = None

    # Sharing

    def share_profile(self, path, active):
        if active and not self.clean():
            return
        mods = profilecode.from_library(self.lib) if active else profilecode.from_snapshot(self.lib, path)
        if not mods:
            return self.fail(f"The profile {path.stem} has no mods to share.")
        code = profilecode.encode(path.stem, mods)
        local = [self.lib.title(n) for n, mid, *_ in mods if not mid]
        dlg, l = self.dialog("Share " + path.stem, 600)
        l.addWidget(
            label(
                "Anyone with Hammer can paste this under Profiles → Import → Profile code. It lists the mods, "
                "their order and their Nexus pages, not the files.",
                "muted",
                True,
            )
        )
        if local:
            l.addWidget(
                label(
                    f"Not linked to Nexus, so others need them some other way: {', '.join(local[:8])}"
                    + (f" and {len(local) - 8} more" if len(local) > 8 else ""),
                    "",
                    True,
                )
            )
        box = QPlainTextEdit(code)
        box.setReadOnly(True)
        box.setAccessibleName("Profile code")
        box.setFont(QFont("monospace"))
        box.setMinimumHeight(140)
        l.addWidget(box, 1)

        def copy():
            QApplication.clipboard().setText(code)
            self.log("Backups", f"Copied the code for profile {path.stem}   ·   {len(mods)} mods")
            dlg.accept()

        l.addLayout(
            row(
                label(f"{len(mods)} mods", "muted"),
                None,
                btn("Close", dlg.reject),
                btn("Copy code", copy, "copy", "primary"),
            )
        )
        dlg.exec()

    # Importing

    def import_menu(self):
        self.menu(
            [
                ("Profile code…", self.import_code, "link"),
                ("ZIP file…", self.import_profile, "archive"),
            ]
        )

    def import_code(self, code=None):
        if self.finder_busy():
            return
        if code is None:
            code, ok = self.ask_text("Import profile code", "Paste a Hammer profile code")
            if not ok:
                return
        name, mods = profilecode.decode(code)
        l = self.lib
        name = self.free_profile_name(name)
        missing = [(n, mid, fid) for n, mid, _, _, fid in mods if n not in l.folders and mid]
        unavailable = [n for n, mid, *_ in mods if n not in l.folders and not mid]
        dlg, layout = self.dialog("Profile " + name, 620)
        layout.addWidget(
            label(
                f"Hammer saves your current setup as {l.config.get('profile', 'Default')} first. Then {name} "
                "becomes the active profile, with the order and on/off state from the code. Mods that are "
                "not in the code are turned off, not removed.",
                "muted",
                True,
            )
        )
        if missing:
            layout.addWidget(
                label(
                    (f"{len(missing)} mods are" if len(missing) != 1 else "1 mod is")
                    + " downloaded from Nexus. With a free account, approve each download on the website.",
                    "",
                    True,
                )
            )
        listing = QListWidget()
        d.Columns(listing)
        for n, mid, version, on, _ in mods:
            if n in l.folders:
                mine = l.version(n)
                state = (
                    "Installed"
                    if not version or mine == version
                    else f"Installed {mine or '?'}, code has {version}"
                )
            else:
                state = "Download" if mid else "Not linked to Nexus"
            item = QListWidgetItem(l.title(n) if n in l.folders else n, listing)
            item.setData(d.Columns.ROLE, state + ("" if on else ", off"))
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        layout.addWidget(listing, 1)
        if unavailable:
            layout.addWidget(
                label(
                    "Not linked to Nexus, so Hammer cannot get them: " + ", ".join(unavailable[:8]),
                    "muted",
                    True,
                )
            )
        layout.addLayout(
            row(None, btn("Cancel", dlg.reject), btn("Create profile", dlg.accept, "layers", "primary"))
        )
        dlg.resize(660, 560)
        if not dlg.exec() or not self.clean() or not self.game_closed():
            return
        current = self.profile_path(l.config.get("profile", "Default"))
        self.pack_profile(current)
        self.pending_code = None
        if not self.apply_code(name, mods):
            return
        self.log("Backups", f"Created profile {name} from a code   ·   {len(mods)} mods")
        if missing:
            self.pending_code = (name, mods, time.monotonic(), {n for n, *_ in missing})
            self.download_code(missing)

    def free_profile_name(self, name):
        name = "".join(c for c in name if c.isalnum() or c in " -_.()").strip() or "Shared profile"
        candidate, number = name, 2
        while self.profile_path(candidate).exists() or candidate == self.lib.config.get("profile", "Default"):
            candidate, number = f"{name} {number}", number + 1
        return candidate

    def apply_code(self, name, mods):
        """Order and switch mods as the code says. The ones it does not list go to the end, turned off."""
        l = self.lib
        path = self.profile_path(name)
        listed = [n for n, *_ in mods if n in l.folders and n in l.order]
        l.order = listed + [n for n in l.order if n not in listed]
        l.enabled = {n for n, _, _, on, _ in mods if on and n in listed}
        if l.dirty and not self.confirm_order():
            self.discard()
            return False
        # Keep the displaced order until both the new ZIP and its active name are saved.
        change = l.describe_changes() if l.dirty else None
        try:
            order = storage.transaction(l, {l.orderfile: l.prepare_order()}) if change else nullcontext()
            with order:
                if change:
                    l.scan()
                self.pack_profile(path)
                try:
                    self.config("profile", name)
                except BaseException:
                    path.unlink(missing_ok=True)  # The import always uses a fresh name.
                    raise
        except BaseException:
            l.scan()
            self.redraw()
            raise
        if change:
            self.log("Mods", change)
        self.redraw()
        return True

    def download_code(self, missing):
        def run(progress):
            items, unavailable = [], []
            for n, mid, fid in missing:
                progress("Finding the file for " + n)
                files = api(self.api_key, GAME + f"{int(mid)}/files.json")["files"]
                chosen = next(
                    (f for f in files if f.get("file_id") == fid and f.get("category_id") != 7), None
                )
                if not fid:
                    current = ordered_files([f for f in files if f.get("category_id") != 7])
                    chosen = choose_file(current) or (current[0] if len(current) == 1 else None)
                if chosen:
                    items.append((n, mid, chosen["file_id"], {}, chosen))
                else:
                    unavailable.append(n)
            return items, unavailable

        def done(result):
            items, unavailable = result
            if unavailable:
                self.message(
                    "Choose these files on Nexus",
                    "Hammer cannot tell which file to get for " + ", ".join(unavailable) + ".",
                )
            if items:
                self.batch(items)

        if not self.need_key(lambda: self.download_code(missing), "download the profile's mods"):
            return
        self.work(run, done, lambda error: (setattr(self, "pending_code", None), self.fail(error)))

    def finish_code(self, installed):
        """After the downloads of a code, put them in place too. Installing any other mod changes nothing."""
        if not self.pending_code or not installed & self.pending_code[3]:
            return
        name, mods, began, missing = self.pending_code
        if time.monotonic() - began >= PATIENCE or self.lib.config.get("profile") != name:
            self.pending_code = None
            return
        # A batch can finish in several reviews. Apply the code only to the newly arrived mods.
        arrived = installed & missing
        remaining = missing - arrived
        self.pending_code = (name, mods, began, remaining) if remaining else None
        lib = self.lib
        for n, _, _, on, _ in mods:
            if n in arrived and n in lib.order:
                if on:
                    lib.enabled.add(n)
                else:
                    lib.enabled.discard(n)
        # Keep intervening user edits. Insert arrivals after the preceding profile mod.
        order = [n for n in lib.order if n not in arrived]
        position = 0
        for n, *_ in mods:
            if n in arrived and n in lib.order:
                order.insert(position, n)
                position += 1
            elif n in order:
                position = order.index(n) + 1
        lib.order = order
        if lib.dirty and not self.apply(True):
            return self.discard()
        self.pack_profile(self.profile_path(name))
        self.redraw()

    # Mod settings per profile

    def pack_profile(self, path):
        storage.pack(self.lib, path, mod_settings=self.lib.pref("profile_settings"))

    def adopt(self, path):
        """Take over a profile's mod settings and name, as the last step of restoring it. Both or neither."""
        settings = self.lib.settings
        before = settings.read_bytes() if settings.is_file() else None
        try:
            self.load_mod_settings(path)
            if self.lib.config.get("profile", "Default") != path.stem:
                self.config("profile", path.stem)
        except BaseException:
            if before is not None and settings.read_bytes() != before:
                atomic(settings, before)
            raise

    def load_mod_settings(self, path):
        """Put a profile's saved mod settings into the game's settings file."""
        settings = self.lib.settings
        if not self.lib.pref("profile_settings") or not settings.is_file():
            return
        block = storage.saved_mod_settings(path)
        if block is None:
            return
        raw = settings.read_bytes()
        text = raw.decode("utf-8-sig")
        new = storage.with_mod_settings(text, block)
        if new != text:
            self.back_settings()
            atomic(settings, (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + new.encode())
            self.log("Settings", "Loaded the mod settings saved with profile " + path.stem)
