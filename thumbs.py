"""Load and cache public Nexus thumbnails without blocking the event loop."""

import logging
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QImageReader

from library import NEXUS, VERSION, atomic, nxid


def image_link(url):
    u = urlparse(url)
    return (
        u.hostname in ("staticdelivery.nexusmods.com", "images.nexusmods.com")
        and u.scheme == "https"
        and "/4943/" in u.path
    )


def source(info):
    mid = nxid(info.get("url"))
    if not mid:
        return ""
    url = info.get("nexus_picture_url") or ""
    return url if image_link(url) else NEXUS + str(mid)


class PageImage(HTMLParser):
    url = ""

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        data = dict(attrs)
        if (data.get("property") or data.get("name")) in ("og:image", "twitter:image"):
            url = data.get("content") or ""
            if image_link(url):
                self.url = url


def page_image(url):
    request = Request(url, headers={"User-Agent": "Hammer/" + VERSION, "Accept": "text/html"})
    parser = PageImage()
    with urlopen(request, timeout=10) as response:
        parser.feed(response.read(512 * 1024).decode(errors="replace"))
    if not parser.url:
        raise ValueError("No public Nexus thumbnail found")
    return parser.url


def fetch(url):
    if url.startswith(NEXUS):
        url = page_image(url)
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
        self.result.connect(self.finish)

    def finish(self, url, ok):
        if ok:
            self.ready.emit(url)

    def refresh(self, info):
        url = source(info)
        if url:
            self.seen.discard(url)
            path = self.root / (sha256(url.encode()).hexdigest() + ".jpg")
            self.seen.add(url)
            self.pool.start(Download(self, url, path))

    def get(self, info, network=True):
        url = source(info)
        if not url:
            return None
        path = self.root / (sha256(url.encode()).hexdigest() + ".jpg")
        if path.is_file():
            return path
        if network and url not in self.seen:
            self.seen.add(url)
            self.pool.start(Download(self, url, path))
        return None
