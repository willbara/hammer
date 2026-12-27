# SPDX-License-Identifier: GPL-3.0-or-later
"""Mod archives that appear in the download folder, offered for installation."""

import os
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QTimer

import storage
from design import btn
from journal import names
from library import CORE
from nexus_downloads import downloads_dir

KINDS = (".zip", ".7z", ".rar")
SETTLE = 1500  # An archive counts as complete when it stayed the same this long.


def mods_in(path):
    """The mods in an archive. Other games use .mod files too, but not in a folder with the same name."""
    parts = (n.split("/") for n in storage.names_in(path) if n.endswith(".mod"))
    return sorted({p[-2] for p in parts if len(p) > 1 and p[-1] == p[-2] + ".mod"})


def archives_in(folder, since):
    """Complete archives that came after a moment, as {path: state}. The state changes when the file does."""
    found = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(KINDS) or not entry.is_file(follow_symlinks=False):
                    continue
                stat = entry.stat(follow_symlinks=False)
                # Firefox reserves the name with an empty file and downloads beside it.
                if stat.st_ctime > since and stat.st_size and not os.path.exists(entry.path + ".part"):
                    found[Path(entry.path)] = stat.st_size, stat.st_ctime
    except OSError:
        return None  # An incomplete scan must not advance the saved time.
    return found


class Arrivals:
    def init_arrivals(self):
        self.arrivals = {}  # {archive: (its mods, when it came)}
        self.archives_seen = {}  # Every archive with its state at the last look, and whether it was read.
        self.folder_watch = None
        self.arrival_timer = QTimer(self)
        self.arrival_timer.setSingleShot(True)
        self.arrival_timer.setInterval(SETTLE)
        self.arrival_timer.timeout.connect(self.look_for_downloads)

    def watch_downloads(self):
        """Follow the download folder as it is set now, or stop following it."""
        if self.folder_watch:
            self.folder_watch.deleteLater()
            self.folder_watch = None
        self.arrival_timer.stop()
        self.arrivals.clear()
        self.archives_seen.clear()
        folder = downloads_dir(self.lib)
        if self.lib.pref("watch_downloads") and folder.is_dir():
            if not self.downloads_since():
                self.config("downloads_seen", time.time())
            self.last_scan = self.downloads_since()
            self.folder_watch = QFileSystemWatcher([str(folder)], self)
            self.folder_watch.directoryChanged.connect(self.folder_changed)
            self.look_for_downloads()
        self.show_banner()

    def downloads_since(self):
        value = self.lib.config.get("downloads_seen")
        return value if isinstance(value, float) else 0

    def folder_changed(self):
        if self.folder_watch and not self.arrival_timer.isActive():
            self.arrival_timer.start()

    def look_for_downloads(self):
        # An open panel or a running request may be about to install these files itself.
        if self.steps or self.job:
            return self.arrival_timer.start()
        started = time.time()
        found = archives_in(downloads_dir(self.lib), self.downloads_since())
        if found is None:
            return
        self.last_scan = started
        before = dict(self.arrivals)
        self.archives_seen = {p: v for p, v in self.archives_seen.items() if p in found}
        self.arrivals = {p: v for p, v in self.arrivals.items() if p in found}
        new = []
        for path, state in found.items():
            last, done = self.archives_seen.get(path, (None, False))
            if last != state:
                self.archives_seen[path] = state, False
                self.folder_changed()  # Look again once it had time to grow.
            elif not done:
                self.archives_seen[path] = state, True
                try:
                    mods = mods_in(path)
                except (OSError, ValueError):
                    continue  # Damaged, or not an archive.
                if mods:
                    self.arrivals[path] = mods, state[1]
                    new.append(path)
        if new:
            text = names(map(self.archive_title, new), 3)
            self.alert("notify_downloads", "New mod download", text + ". Open Hammer to install it.")
        if self.arrivals != before:
            self.show_banner()

    def archive_title(self, path):
        mods = self.arrivals[path][0]
        if len(mods) == 1:
            return CORE[mods[0]][0] if mods[0] in CORE else self.lib.title(mods[0])
        return path.stem

    def install_arrivals(self):
        """Review everything that came in, the newest first: of two versions of a mod, that one is used."""
        self.install(sorted(self.arrivals, key=lambda p: self.arrivals[p][1], reverse=True))

    def drop_arrivals(self, paths=None):
        """Stop offering some archives, or all of them, also after a restart."""
        for path in list(self.arrivals) if paths is None else paths:
            self.arrivals.pop(path, None)
            self.archives_seen.pop(path, None)
            if path.is_file():  # Installed before it was ever looked at, so it must not be offered later.
                stat = path.stat()
                self.archives_seen[path] = (stat.st_size, stat.st_ctime), True
        if self.folder_watch:
            # Record files installed manually before the watcher's first scan, without
            # overlooking any other downloads that arrived at the same time.
            if any(state[1] > self.last_scan and done for state, done in self.archives_seen.values()):
                self.look_for_downloads()
            self.config("downloads_seen", self.seen_until())
        self.show_banner()

    def seen_until(self):
        """The moment before the oldest archive that is still offered or was not read yet."""
        waiting = [came for _, came in self.arrivals.values()]
        waiting += [state[1] for state, done in self.archives_seen.values() if not done]
        # The watcher can still be waiting for the first scan when the window closes.
        return min([self.last_scan, *(t - 0.001 for t in waiting)])

    def arrival_banner(self):
        count = len(self.arrivals)
        self.banner(
            "download",
            "New mod download" if count == 1 else f"{count} new mod downloads",
            names(map(self.archive_title, self.arrivals), 4),
            [
                btn("", self.drop_arrivals, "close", "flat", "Dismiss"),
                btn("Install", self.install_arrivals, "", "primary"),
            ],
        )
