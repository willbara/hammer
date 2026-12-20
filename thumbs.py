# SPDX-License-Identifier: GPL-3.0-or-later
"""Load and cache public Nexus thumbnails without blocking the event loop."""

import logging
from contextlib import suppress
from hashlib import sha256
from urllib.request import Request, urlopen

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QImageReader, QPixmap

import public
from library import NEXUS, VERSION, atomic, nxid
from public import image_link


def source(info):
    mid = nxid(info.get("url"))
    if not mid:
        return ""
    url = info.get("nexus_picture_url") or ""
    return url if image_link(url) else NEXUS + str(mid)


def fetch(url):
    if url.startswith(NEXUS):
        url = public.details(nxid(url)).get("pictureUrl") or ""
        if not image_link(url):
            raise ValueError("No public Nexus thumbnail found")
    req = Request(
        url, headers={"User-Agent": "Hammer/" + VERSION, "Accept": "image/webp,image/jpeg,image/png"}
    )
    with urlopen(req, timeout=12) as response:
        raw = response.read(10 * 1024**2 + 1)
    if len(raw) > 10 * 1024**2:
        raise ValueError("Image exceeds 10 MiB")
    data = QByteArray(raw)
    buf = QBuffer(data)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 30000000:
        raise ValueError("Invalid image size")
    reader.setScaledSize(size.scaled(880, 540, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError("Unsupported image")
    out = QByteArray()
    f = QBuffer(out)
    f.open(QIODevice.WriteOnly)
    if not image.save(f, "JPEG", 90):
        raise ValueError("Cannot encode thumbnail")
    return bytes(out)


class Download(QRunnable):
    def __init__(self, owner, url, path):
        super().__init__()
        self.owner, self.url, self.path = owner, url, path

    def run(self):
        ok = False
        try:
            atomic(self.path, fetch(self.url))
            ok = True
        except Exception as exc:  # noqa: BLE001 - a worker error must never reach the interface thread
            logging.getLogger(__name__).debug("Cover unavailable: %s", exc)
        with suppress(RuntimeError):  # Hammer closed while the cover was loading.
            self.owner.result.emit(self.url, ok)


class Thumbnails(QObject):
    result = Signal(str, bool)
    ready = Signal(str)

    def __init__(self, lib):
        super().__init__()
        self.root = lib.root / "thumbnails"
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self.seen = set()
        self.scaled = {}
        self.ready.connect(self.invalidate)
        self.result.connect(self.finish)

    def card_pixmap(self, path, target):
        """Share only the most recent decode of each cover across page rebuilds."""
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            self.scaled.pop(path, None)
            return QPixmap()
        cached = self.scaled.get(path)
        if cached:
            if cached[:2] == (modified, target):
                return cached[2]
            del self.scaled[path], cached
        reader = QImageReader(str(path))
        size = reader.size()
        if size.isEmpty() or target.isEmpty():
            return QPixmap()
        reader.setScaledSize(size.scaled(target, Qt.KeepAspectRatioByExpanding))
        pixmap = QPixmap.fromImage(reader.read())
        self.scaled[path] = modified, target, pixmap
        return pixmap

    def path(self, url):
        return self.root / (sha256(url.encode()).hexdigest() + ".jpg")

    def invalidate(self, url):
        self.scaled.pop(self.path(url), None)

    def finish(self, url, ok):
        if ok:
            self.ready.emit(url)

    def refresh(self, info):
        url = source(info)
        if url:
            self.invalidate(url)
            self.seen.add(url)
            self.pool.start(Download(self, url, self.path(url)))

    def get(self, info, network=True):
        url = source(info)
        if not url:
            return None
        path = self.path(url)
        if path.is_file():
            return path
        if network and url not in self.seen:
            self.seen.add(url)
            self.pool.start(Download(self, url, path))
        return None
