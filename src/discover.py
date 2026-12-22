# SPDX-License-Identifier: GPL-3.0-or-later
"""Browse Nexus Mods and show live details, without needing an account."""

import logging
import time
from contextlib import suppress

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import design as d
import public
from design import box, btn, label, row
from library import NEXUS, nxid

FEEDS = {
    "Trending": ("trending", f"Most endorsed mods released in the last {public.TRENDING_DAYS} days"),
    "Popular": ("trophy", "Most endorsed mods of all time"),
    "New": ("sparkles", "Latest releases"),
    "Updated": ("refresh", "Recently updated mods"),
}
RETRY = 300


class Fetch(QRunnable):
    def __init__(self, owner, mid):
        super().__init__()
        self.owner, self.mid = owner, mid

    def run(self):
        try:
            result = public.details(self.mid)
        except Exception as exc:  # noqa: BLE001 - live details are optional, so failures stay quiet
            logging.getLogger(__name__).debug("Details unavailable: %s", exc)
            result = None
        with suppress(RuntimeError):  # Hammer closed in the meantime.
            self.owner.result.emit(self.mid, result)


class Facts(QObject):
    """Live Nexus details, kept in memory while Hammer runs."""

    result = Signal(int, object)
    ready = Signal(int)

    def __init__(self):
        super().__init__()
        self.data = {}
        self.asked = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.result.connect(self.store)

    def store(self, mid, mod):
        if mod:
            self.data[mid] = mod
            self.ready.emit(mid)

    def get(self, mid, network=True):
        if (
            mid
            and network
            and mid not in self.data
            and time.monotonic() - self.asked.get(mid, -RETRY) >= RETRY
        ):
            self.asked[mid] = time.monotonic()
            self.pool.start(Fetch(self, mid))
        return self.data.get(mid)


class FactsBox(QWidget):
    """Fills itself in when the details for one mod arrive."""

    def __init__(self, ui, n, mid):
        super().__init__()
        self.ui, self.n, self.mid = ui, n, mid
        self.body = box(QVBoxLayout, self, space=9)
        self.hide()
        ui.facts.ready.connect(self.arrived)
        self.arrived(mid, ui.facts.get(mid, ui.lib.pref("thumbnails")))

    def arrived(self, mid, mod=None):
        mod = mod or self.ui.facts.data.get(self.mid)
        if mid != self.mid or not mod or self.body.count():
            return
        ui = self.ui
        self.body.addWidget(d.line())
        stats = row(space=5)
        for key, text, tip in [
            ("thumb", public.short(mod.get("endorsements") or 0), "Endorsements"),
            ("download", public.short(mod.get("downloads") or 0), "Downloads"),
            (
                "clock",
                public.day(mod.get("updatedAt"), ui.lib.pref("date")),
                "Last updated on Nexus",
            ),
        ]:
            if text:
                stats.addWidget(d.glyph(key, "#8e8d94", 14))
                value = label(text, "muted")
                value.setToolTip(tip)
                value.setAccessibleName(f"{tip} {text}")
                stats.addWidget(value)
                stats.addSpacing(9)
        stats.addStretch()
        self.body.addLayout(stats)
        needed = public.requirements(mod)
        if needed:
            self.body.addWidget(label("Requires", "muted"))
            for other, name, note in needed:
                self.requirement(other, name, note)
        shots = public.images(mod)[:3]
        if shots:
            strip = row(space=7)
            for url in shots:
                from panels import Cover

                thumb = Cover(ui, "", {"url": NEXUS + str(self.mid), "nexus_picture_url": url})
                thumb.setFixedHeight(64)
                strip.addWidget(thumb)
            self.body.addLayout(strip)
        self.body.addWidget(
            btn("Screenshots on Nexus", lambda: ui.web(f"{NEXUS}{self.mid}?tab=images"), "photo")
        )
        self.show()

    def requirement(self, mid, name, note):
        ui = self.ui
        folder = ui.by_id(mid)
        have = folder in ui.lib.folders
        on = have and (folder in ui.lib.enabled or folder not in ui.lib.order)
        caption = box(QVBoxLayout, space=2)
        caption.addWidget(label(name, "", True))
        if note:
            caption.addWidget(label(note, "muted", True))
        items = [
            d.glyph("check" if on else "issues", "#73d6a4" if on else d.ACCENT, 16),
            caption,
        ]
        if not have:
            items.append(btn("Get", lambda: ui.get_files(folder, mid), "download"))
        elif not on:
            items.append(btn("Enable", lambda: ui.toggle([folder], True)))
        self.body.addLayout(row(*items))


class Discover:
    def init_discover(self):
        self.facts = Facts()
        self.feed = ""
        self.pending_feed = ""  # The list being fetched, shown as chosen until it arrives.
        self.empty_labels = ()
        self.searched = ""
        self.found = 0

    def forget_results(self):
        self.remote = {}
        self.feed = self.searched = ""
        self.found = 0

    def feed_bar(self):
        bar = row(space=7)
        for name, (key, tip) in FEEDS.items():
            on = (self.pending_feed or self.feed) == name
            chip = btn(name, lambda n=name: self.load_feed(n), key, "chipOn" if on else "chip", tip)
            chip.setMinimumHeight(34)
            chip.setIconSize(d.QSize(16, 16))
            chip.setAccessibleName(name)
            bar.addWidget(chip)
        bar.addStretch()
        self.feed_chips = bar
        return bar

    def fit_feeds(self, room):
        """Only the active list keeps its name when the row is too narrow for all of them."""
        chips = [self.feed_chips.itemAt(i).widget() for i in range(self.feed_chips.count() - 1)]
        for short in (False, True):
            for chip in chips:
                named = not short or chip.objectName() == "chipOn"
                chip.setText("  " + chip.accessibleName() if named else "")
                chip.setStyleSheet("" if named else "QPushButton {padding:0;}")
                chip.setMinimumWidth(0 if named else 40)
                chip.setMaximumWidth(16777215 if named else 40)
            if sum(c.sizeHint().width() + 7 for c in chips) <= room:
                break

    def clear_online(self):
        self.forget_results()
        self.reset_filters()

    def search_online(self):
        self.load_feed(self.feed or "Popular")

    def open_browse(self):
        """Browse lists Nexus Mods, so an empty page starts with the first list."""
        if not self.remote and not self.job:
            self.load_feed(next(iter(FEEDS)), follow=False)

    def load_feed(self, feed, more=False, follow=True):
        """Fetch one sorted page. The text in the search field narrows it on Nexus. Without follow, results
        that arrive after leaving Browse are dropped instead of bringing it back."""
        if self.job:
            return self.hint("Wait for the current request to finish.")
        text = self.searched if more else self.queries.get("Browse", "").strip()
        offset = len(self.remote) if more else 0

        def done(result):
            self.pending_feed = ""
            total, nodes = result
            if not follow and self.page != "Browse":
                return
            remote = dict(self.remote) if more else {}
            for i in nodes:
                remote[self.by_id(i["modId"])] = {
                    "url": NEXUS + str(i["modId"]),
                    "name": i["name"],
                    "description": public.plain(i.get("summary")),
                    "author": i.get("author") or "",
                    "category": (i.get("modCategory") or {}).get("name", ""),
                    "version": i.get("version") or "",
                    "nexus_picture_url": i.get("pictureUrl"),
                    "endorsements": i.get("endorsements") or 0,
                    "downloads": i.get("downloads") or 0,
                    "updated": i.get("updatedAt"),
                }
            if not remote:
                return self.hint(f"No results on Nexus for “{text}”" if text else "No results on Nexus")
            if not more:
                self.browse_offset = 0
                self.category = self.filter = ""
            self.remote, self.feed, self.searched = remote, feed, text
            self.found = total if nodes else len(remote)
            if self.page == "Browse":
                self.show_page(self.area.verticalScrollBar().value() if more else 0)
            else:
                self.page = "Browse"
                self.go("Browse")

        def failed(error):
            self.show_loading("")
            self.notify(error, "Problems")

        self.work(lambda progress: public.search(feed, text, offset), done, failed)
        if not more:
            self.show_loading(feed)
        what = f"“{text}”" if text else feed.lower() + " mods"
        self.status.setText(f"Loading more {what}…" if more else f"Loading {what} from Nexus Mods…")

    def browse_empty(self):
        """What an empty Browse page says: the list on its way, or how to get one."""
        if self.pending_feed:
            return f"Loading {self.pending_feed.lower()} mods", "Nexus Mods usually answers in a few seconds."
        return "Nothing loaded yet", "Pick a list above, or type a name and press Enter to search Nexus."

    def show_loading(self, feed):
        """Mark the list being fetched in place, without rebuilding the page under the person using it."""
        self.pending_feed = feed
        if self.page != "Browse":
            return
        try:
            for i in range(self.feed_chips.count() - 1):
                chip = self.feed_chips.itemAt(i).widget()
                name = chip.accessibleName()
                on = (feed or self.feed) == name
                chip.setObjectName("chipOn" if on else "chip")
                chip.setIcon(d.icon(FEEDS[name][0], d.ACCENT if on else "#d3d2d6"))
                chip.style().unpolish(chip)
                chip.style().polish(chip)
            if self.empty_labels:
                for w, text in zip(self.empty_labels, self.browse_empty()):
                    w.setText(text)
        except (AttributeError, RuntimeError):
            pass  # The page was rebuilt in the meantime and draws the state itself.

    def online_stats(self, info):
        """Short popularity line for search results."""
        if "endorsements" not in info:
            return None
        bar = QWidget()
        content = box(QHBoxLayout, bar, space=5)
        for key, value, tip in [
            ("thumb", public.short(info["endorsements"]), "Endorsements"),
            ("download", public.short(info["downloads"]), "Downloads"),
            (
                "clock",
                public.day(info.get("updated"), self.lib.pref("date")),
                "Last updated",
            ),
        ]:
            if value:
                content.addWidget(d.glyph(key, "#8e8d94", 14))
                text = label(value, "muted")
                text.setToolTip(tip)
                content.addWidget(text)
                content.addSpacing(8)
        content.addStretch()
        return bar

    def facts_box(self, n, info):
        mid = nxid(info.get("url"))
        return FactsBox(self, n, mid) if mid else None
