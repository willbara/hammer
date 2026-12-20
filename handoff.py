"""Pass browser requests to the signed-in Hammer process in the same desktop session."""

import os
import socket
import stat
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QLockFile, QSocketNotifier, QStandardPaths, QTimer


class LinkRouter:
    def __init__(self, root, runtime=None):
        directory = Path(runtime or QStandardPaths.writableLocation(QStandardPaths.RuntimeLocation))
        info = directory.lstat()
        if (
            not directory.is_absolute()
            or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise OSError("A private desktop runtime directory is required.")
        tag = sha256(os.fsencode(root.resolve())).hexdigest()[:16]
        self.address = str(directory / ("hammer-" + tag + ".sock"))
        self.lock = QLockFile(self.address + ".lock")
        self.lock.setStaleLockTime(0)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.notifier = None

    def start(self, links):
        if not self.lock.tryLock(0):
            # Never send the API key or write signed browser links to disk.
            for link in links or [""]:
                self.sock.sendto(link.encode(), self.address)
            self.sock.close()
            return False
        Path(self.address).unlink(missing_ok=True)
        self.sock.bind(self.address)
        return True

    def listen(self, window):
        def receive():
            try:
                raw = self.sock.recv(16385)
            except BlockingIOError:
                return
            if len(raw) <= 16384:
                window.receive_link(raw.decode(errors="replace"))

        self.notifier = QSocketNotifier(self.sock.fileno(), QSocketNotifier.Read, window)
        self.notifier.activated.connect(receive)

    def close(self):
        if self.notifier:
            self.notifier.setEnabled(False)
        self.sock.close()
        if self.lock.isLocked():
            Path(self.address).unlink(missing_ok=True)
            self.lock.unlock()


class BrowserLinks:
    def setup_links(self):
        self.incoming = []
        self.download_panel = None
        self.link_timer = QTimer(self)
        self.link_timer.setInterval(250)
        self.link_timer.timeout.connect(self.process_links)

    def receive_link(self, url):
        if self.closing:
            self.closing = False
            self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if not url:
            return
        if self.download_panel and self.download_panel.accept_link(url):
            return
        if url not in self.incoming:
            self.incoming.append(url)
        self.link_timer.start()

    def process_links(self):
        if not self.incoming:
            self.link_timer.stop()
            return
        if self.steps or self.job or self.socket or getattr(self, "pending_link", None):
            return
        self.handle_link(self.incoming.pop(0))
