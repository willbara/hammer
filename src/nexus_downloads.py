# SPDX-License-Identifier: GPL-3.0-or-later
"""An in-window list of file approvals from Nexus, or completed browser downloads."""

import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QStandardPaths, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget

from design import box, btn, label, row
from library import NEXUS

DOMAIN = "warhammer40kdarktide"


def parse_link(url):
    u = urlparse(url.strip())
    match = re.fullmatch(r"/mods/([0-9]{1,12})/files/([0-9]{1,12})/?", u.path)
    if u.scheme != "nxm" or u.netloc.lower() != DOMAIN or not match:
        raise ValueError("Expected a Darktide nxm:// file link.")
    query = parse_qs(u.query.replace("+", "%2B"))
    return int(match[1]), int(match[2]), {k: query[k][0] for k in ("key", "expires") if k in query}


def signed(params):
    expires = params.get("expires", "")
    return bool(
        params.get("key")
        and expires.isascii()
        and expires.isdigit()
        and len(expires) <= 12
        and int(expires) > time.time()
    )


def downloads_dir(lib):
    """The chosen download folder, or the desktop's own when none is set or its drive is missing."""
    chosen = lib.config.get("download_dir")
    if isinstance(chosen, str) and chosen and Path(chosen).is_dir():
        return Path(chosen)
    location = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
    return Path(location) if location else Path.home() / "Downloads"


# Long enough to see that everything was approved.
PAUSE = 900


class Approvals:
    def __init__(self, ui, items, reason="", archives=None, tmp=None):
        self.ui = ui
        self.items = list(items)
        self.folder = downloads_dir(ui.lib)
        self.tmp = tmp  # Holds the files that an earlier try finished.
        self.paths = {i: archives[item[2]] for i, item in enumerate(items) if item[2] in (archives or {})}
        self.status = []
        self.sheet, layout = ui.dialog("Nexus downloads", 600)
        if reason:
            layout.addWidget(label(reason, "muted", True))
        layout.addWidget(label("Choose a download for each file", "head"))
        layout.addWidget(
            label(
                "Open Nexus and approve the mod manager download in your browser. Hammer receives the link here and continues once every file is ready. For a manual download, save the archive in "
                + self.folder.name
                + " or choose it with the folder button.",
                "muted",
                True,
            )
        )
        for index, (name, mid, fid, params, info) in enumerate(self.items):
            card = QWidget()
            card.setObjectName("panel")
            group = box(QVBoxLayout, card, 15, 9)
            title = ui.lib.title(name) if name in ui.lib.folders else info.get("name") or name
            group.addWidget(label(f"{title} {info.get('version') or ''}".strip(), "head", True))
            if info.get("file_name"):
                group.addWidget(label(info["file_name"], "muted", True))
            status = label("Waiting", "muted", True)
            self.status.append(status)
            url = f"{NEXUS}{int(mid)}?tab=files&file_id={int(fid)}"
            group.addLayout(
                row(
                    status,
                    None,
                    btn("Open Nexus", lambda url=url: ui.web(url + "&nmm=1"), "link"),
                    btn("Manual", lambda url=url: ui.web(url), "download"),
                    btn("", lambda i=index: self.choose(i), "folder", "", "Choose downloaded archive"),
                )
            )
            layout.addWidget(card)
        self.warning = label("", "muted", True)
        layout.addWidget(self.warning)
        self.counter = label("", "muted")
        self.review = btn("Review ready files", self.sheet.accept, "check", "primary")
        layout.addLayout(row(self.counter, None, btn("Cancel", self.sheet.reject), self.review))
        self.running = self.leaving = False
        self.timer = QTimer(self.sheet)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def choose(self, index):
        path = self.ui.pick_path(
            "Choose downloaded archive",
            str(self.folder),
            "Archives (*.zip *.7z *.rar *.tar *.tar.gz *.tgz);;All files (*)",
        )
        if not path:
            return
        path = Path(path)
        info = self.items[index][4]
        size = info.get("size_in_bytes")
        if size and path.stat().st_size != int(size):
            self.warning.setText(
                "That file has a different size than Nexus reported. Check the file and wait for it to finish downloading."
            )
            return
        if (
            not size
            and info.get("file_name") != path.name
            and not self.ui.confirm(
                "Confirm archive",
                "Use "
                + path.name
                + " for "
                + self.items[index][0]
                + "? Hammer could not match the filename.",
            )
        ):
            return
        self.paths[index] = path
        self.warning.clear()
        self.refresh()

    def accept_link(self, url):
        try:
            mid, fid, params = parse_link(url)
        except ValueError:
            self.warning.setText("Hammer only accepts Darktide file links.")
            return True
        for i, (n, m, f, _, info) in enumerate(self.items):
            if (int(m), int(f)) == (mid, fid):
                self.items[i] = (n, m, f, params, info)
                self.warning.setText(
                    ""
                    if signed(params)
                    else "This link is unsigned or expired. Request a new download on Nexus."
                )
                self.refresh()
                return True
        self.warning.setText(
            "This link is for a different file. Hammer will process it after you close this list."
        )
        return False

    def complete(self, path, size):
        try:
            return not path.is_symlink() and path.is_file() and (not size or path.stat().st_size == int(size))
        except OSError:
            return False

    def find(self, filename, size):
        """Browsers number repeated downloads, such as file(1).zip."""
        if not filename or Path(filename).name != filename or not size:
            return None
        path = self.folder / filename
        copies = re.compile(re.escape(path.stem) + r" ?\(\d+\)" + re.escape(path.suffix))
        try:
            numbered = [p for p in self.folder.iterdir() if copies.fullmatch(p.name)]
        except OSError:
            numbered = []
        return next((p for p in [path, *sorted(numbered)] if self.complete(p, size)), None)

    def refresh(self):
        self.ready = []
        for i, (_, _, _, params, info) in enumerate(self.items):
            size = info.get("size_in_bytes")
            path = self.paths.get(i) or self.find(info.get("file_name"), size)
            complete = path and self.complete(path, size)
            if complete:
                self.ready.append((i, path))
                text = "Archive ready"
            elif signed(params):
                self.ready.append((i, None))
                text = "Approved"
            else:
                text = "Renew link" if params else "Waiting"
            self.status[i].setText(text)
            self.status[i].setStyleSheet("color:#73d6a4" if complete or signed(params) else "")
        self.review.setEnabled(bool(self.ready))
        complete = bool(self.items) and len(self.ready) == len(self.items)
        self.counter.setText(
            "All files ready. Continuing…" if complete else f"{len(self.ready)} of {len(self.items)} ready"
        )
        if complete and self.running and not self.leaving:
            self.leaving = True
            QTimer.singleShot(PAUSE, self.sheet, self.proceed)

    def proceed(self):
        """Move on once every file is ready, unless another panel is open on top."""
        self.leaving = False
        if self.running and len(self.ready) == len(self.items) and self.ui.steps[-1:] == [self.sheet]:
            self.sheet.accept()

    def run(self):
        self.ui.download_panel = self
        self.timer.start(1000)
        self.running = True
        self.refresh()
        try:
            if not self.sheet.exec():
                self.ui.pending_code = None
                if self.tmp:
                    self.tmp.cleanup()
                return
        finally:
            self.timer.stop()
            self.running = False
            self.ui.download_panel = None
        selection = [self.items[i] for i, _ in self.ready]
        archives = {self.items[i][2]: path for i, path in self.ready if path}
        self.ui.batch(selection, archives, self.tmp)
