# SPDX-License-Identifier: GPL-3.0-or-later
"""Nexus API integration and Nexus listings. Credentials never go to download mirrors."""

import json
import re
import tempfile
import time
from datetime import datetime
from html import unescape
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

import design as d
import public
from account import Account
from design import box, btn, label, row
from journal import names
from library import CORE, NEXUS, VERSION, dump, nxid, release_order
from nexus_downloads import DOMAIN, Approvals, parse_link, signed
from thumbs import source

BASE = "https://api.nexusmods.com"
GAME = f"/v1/games/{DOMAIN}/mods/"


FILE_KINDS = {"MAIN": "Main", "UPDATE": "Update", "OPTIONAL": "Optional", "MISCELLANEOUS": "Misc"}


class Cancelled(Exception):
    """The person stopped a running request."""


class ApprovalRequired(ValueError):
    """A Nexus file needs a fresh approval in the browser."""


def api(key, path, body=None):
    req = Request(
        BASE + path,
        data=json.dumps(body).encode() if body else None,
        headers={
            "User-Agent": "Hammer/" + VERSION,
            "Application-Name": "Hammer",
            "Application-Version": VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    req.add_unredirected_header("apikey", key)
    try:
        with urlopen(req, timeout=20) as r:
            obj = json.loads(r.read(16 * 1024**2))
    except HTTPError as e:
        e.close()
        if "/download_link.json" in path and (e.code == 403 or (e.code == 400 and "key=" in path)):
            raise ApprovalRequired(
                "Nexus declined the download. Request a fresh link using the same account in Hammer and your browser, or choose Manual."
            ) from None
        raise ValueError(
            {
                401: "Invalid or expired Nexus API key.",
                403: "Nexus denied access to this resource. Check your account and the mod page.",
                429: "Nexus rate limit reached. Try again later.",
            }.get(e.code, f"Nexus error {e.code}")
        ) from None
    if isinstance(obj, dict) and obj.get("errors"):
        raise ValueError(obj["errors"][0]["message"])
    return obj


def graph(key, query, variables):
    return api(key, "/v2/graphql", {"query": query, "variables": variables})["data"]


def download(key, mid, fid, params, path, progress):
    query = "?" + urlencode(params) if params else ""
    links = api(key, GAME + f"{int(mid)}/files/{int(fid)}/download_link.json" + query)
    if not links:
        raise ValueError("Nexus returned no mirrors.")
    url = links[0]["URI"]
    if urlparse(url).scheme != "https":
        raise ValueError("Expected an HTTPS Nexus mirror.")
    # Mirrors can return raw spaces from the uploaded filename.
    url = quote(url, safe="%/:=&?~#+!$,;'@()*[]")
    with (
        urlopen(Request(url, headers={"User-Agent": "Hammer/" + VERSION}), timeout=30) as stream,
        path.open("xb") as out,
    ):
        size = getattr(stream, "length", None)
        suffix = f" of {size / 1048576:.1f} MB" if size else " MB"
        total = 0
        while buf := stream.read(256 * 1024):
            total += len(buf)
            if total > 2 * 1024**3:
                raise ValueError("Download exceeds 2 GiB")
            out.write(buf)
            progress(f"{total / 1048576:.1f}{suffix}")


def choose_file(files):
    """The page's only main file, or None when there are several to choose from."""
    main = [i for i in files if i.get("category_name") == "MAIN" or i.get("category_id") == 1]
    return main[0] if len(main) == 1 else None


def ordered_files(files):
    """Current files first, newest first. Nexus lists the oldest upload first."""
    kinds = list(FILE_KINDS)

    def rank(f):
        kind = f.get("category_name")
        return kinds.index(kind) if kind in kinds else len(kinds), -(f.get("uploaded_timestamp") or 0)

    return sorted((f for f in files if f.get("category_name") not in ("ARCHIVED", "REMOVED")), key=rank)


def explain(exc):
    """What went wrong with a request, for people."""
    if isinstance(exc, HTTPError):
        return f"The download server returned error {exc.code}. Try again later."
    if isinstance(exc, (URLError, TimeoutError)):
        return "Could not reach Nexus Mods. Check your connection and try again."
    return str(exc) or type(exc).__name__


class Job(QThread):
    progress = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.error = None
        self.stopped = self.cancelled = False

    def report(self, text):
        if self.stopped:
            raise Cancelled
        self.progress.emit(text)

    def run(self):
        try:
            self.result = self.fn(self.report)
        except Cancelled:
            self.cancelled = True
        except Exception as exc:  # noqa: BLE001 - forward worker errors to the main window
            self.error = explain(exc)


class Thumb(QLabel):
    def __init__(self, ui, n, info):
        super().__init__()
        self.setObjectName("catalogCover")
        self.ui = ui
        self.n = n
        self.info = info
        self.setFixedSize(108, 62)
        self.setAlignment(Qt.AlignCenter)
        self.refresh(source(info))
        ui.thumbs.ready.connect(self.refresh)

    def refresh(self, url):
        if source(self.info) == url:
            ratio = self.devicePixelRatioF()
            pic = d.artwork(self.ui, self.n, self.info).scaled(
                int(108 * ratio), int(62 * ratio), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
            pic.setDevicePixelRatio(ratio)
            self.setPixmap(pic)


class Online(Account):
    def work(self, fn, done, failed=None, cleanup=None):
        if self.job:
            return self.fail("A Nexus request is already running.")
        self.job = Job(fn)
        self.status.show()
        self.status.cancel.show()
        self.status.setText("Contacting Nexus Mods…")
        self.job.progress.connect(self.progress)

        def finish():
            job = self.job
            self.job = None
            self.downloading = False
            self.status.hide()
            self.status.cancel.hide()
            job.deleteLater()
            # Not every request reports progress, so a late answer can still arrive after Cancel.
            job.cancelled = job.cancelled or job.stopped
            if cleanup and (self.closing or job.cancelled or job.error):
                cleanup()
            if self.closing:
                self.end_notices()
                return QApplication.quit()
            if job.cancelled:
                self.pending_code = None
                if getattr(self, "pending_feed", ""):
                    self.show_loading("")
                self.notify("Cancelled the Nexus request", "Nexus")
            elif job.error:
                if failed:
                    failed(job.error)
                elif "Invalid or expired Nexus" in job.error:
                    self.session_error(job.error)
                    self.account()
                else:
                    self.fail(job.error)
            else:
                done(job.result)

        self.job.finished.connect(finish)
        self.job.start()

    def cancel_job(self):
        if self.job:
            self.job.stopped = True
            self.status.setText("Cancelling…")

    def progress(self, s):
        if self.job and self.job.stopped:
            return
        self.status.setText(s)
        self.status.show()

    def catalog_rows(self, names):
        offset = self.browse_offset
        if offset >= len(names):
            offset = self.browse_offset = 0

        def page(n):
            self.browse_offset = n
            self.show_page()

        def pager(end=False):
            bar = row(label(f"{offset + 1}–{min(offset + 24, len(names))} of {len(names)}", "muted"), None)
            if self.remote and not end and self.found != len(names):
                bar.insertWidget(1, label(f"{self.found} on Nexus", "muted"))
                bar.insertSpacing(1, 14)
            if offset:
                bar.addWidget(btn("Previous", lambda: page(offset - 24)))
            if offset + 24 < len(names):
                bar.addWidget(btn("Next", lambda: page(offset + 24)))
            elif self.remote and len(self.remote) < self.found:
                bar.addWidget(btn("Load more", lambda: self.load_feed(self.feed, True), "plus"))
            self.stack.addLayout(bar)

        pager()
        for n in names[offset : offset + 24]:
            info = self.remote.get(n) or self.lib.info(n)
            frame = d.Row(lambda n=n: self.details(n))
            l = box(QHBoxLayout, frame, (10, 9, 12, 9), 14)
            l.addWidget(Thumb(self, n, info))
            text = box(QVBoxLayout, space=4)
            text.addWidget(label(info.get("name") or self.lib.title(n), "head", True))
            text.addWidget(
                label(
                    ", by ".join(filter(None, [info.get("category") or "Mod", info.get("author")])),
                    "muted",
                    True,
                )
            )
            if info.get("description"):
                text.addWidget(d.Elided(info["description"]))
            if stats := self.online_stats(info):
                text.addWidget(stats)
            l.addLayout(text, 1)
            if n in self.lib.folders:
                l.addWidget(d.badge("Installed"))
            open_details = btn("Details", lambda n=n: self.details(n))
            open_details.setProperty("rowDetails", True)
            l.addWidget(open_details)
            if info.get("url"):
                for action in [
                    btn("", lambda url=info["url"]: self.web(url), "link", "", "Open Nexus"),
                    btn("", lambda n=n: self.get_files(n), "download", "", "Download files"),
                ]:
                    action.setObjectName("catalogAction")
                    l.addWidget(action)
            self.stack.addWidget(frame)
        if len(names) > 24 or len(self.remote) < self.found:
            pager(True)

    def by_id(self, mid):
        for n, (_, core_id) in CORE.items():
            if int(mid) == core_id:
                return n
        return next(
            (n for n in self.lib.folders if nxid(self.lib.info(n).get("url")) == int(mid)),
            f"Nexus {mid}",
        )

    def get_files(self, n, mid=None):
        if self.no_game():
            return
        info = self.remote.get(n) or self.lib.info(n)
        mid = mid or nxid(info.get("url")) or {"autopatch": 709}.get(n)
        if not mid:
            return self.fail("No Nexus page assigned.")
        if not self.need_key(lambda: self.get_files(n, mid), "view downloads for " + (info.get("name") or n)):
            return

        def done(result):
            files = ordered_files(result["files"])
            if not files:
                return self.fail("No current downloads.")
            dlg, l = self.dialog(info.get("name") or n, 630)
            w = QListWidget()
            d.Columns(w, below=True)
            l.addWidget(w)
            for i in files:
                version = "Version " + str(i["version"]) if i.get("version") else ""
                parts = [version, FILE_KINDS.get(i.get("category_name"), "Old version").lower()]
                if i.get("uploaded_timestamp"):
                    parts.append(
                        datetime.fromtimestamp(i["uploaded_timestamp"])
                        .astimezone()
                        .strftime(self.lib.pref("date"))
                    )
                if i.get("size_in_bytes"):
                    parts.append(f"{i['size_in_bytes'] / 1048576:.1f} MB")
                text = ", ".join(filter(None, parts))
                item = QListWidgetItem(i["name"], w)
                item.setData(d.Columns.ROLE, text[0].upper() + text[1:])
            w.setCurrentRow(0)
            l.addLayout(
                row(
                    btn("Files page", lambda: self.web(NEXUS + str(mid) + "?tab=files"), "link"),
                    None,
                    btn("Cancel", dlg.reject),
                    btn("Download", dlg.accept, "download", "primary"),
                )
            )
            if dlg.exec():
                f = files[w.currentRow()]
                self.batch([(n, mid, f["file_id"], {}, f)])

        self.work(lambda progress: api(self.api_key, GAME + f"{mid}/files.json"), done)

    def paste_link(self):
        link, ok = self.ask_text("Install via Nexus", "Paste a Darktide nxm:// file link", QLineEdit.Password)
        if ok:
            self.handle_link(link)

    def handle_link(self, link):
        if found := re.fullmatch(
            rf"nxm://{DOMAIN}/collections/([\w-]+)(?:/revisions/(\d+|latest))?/?(?:\?.*)?",
            link.strip(),
            re.IGNORECASE,
        ):
            revision = found[2] if found[2] and found[2].isdigit() else ""
            return self.collection(found[1] + (f"/revisions/{revision}" if revision else ""))
        mid, fid, params = parse_link(link)
        self.log("Nexus", "Received a download link for " + self.lib.title(self.by_id(mid)))
        if not self.need_key():
            self.pending_link = link
            return
        self.batch([(self.by_id(mid), mid, fid, params, {})])

    def batch(self, items, archives=None, tmp=None):
        """Download files and review them together. Archives that are already here are used as they are. The
        ones from an earlier try are in tmp."""
        if items and self.no_game():
            return
        if not items or not self.need_key(
            lambda: self.batch(items, archives, tmp), "continue with the selected files"
        ):
            return
        if self.job:
            return self.hint("Wait for the current Nexus request to finish.")
        archives = archives or {}
        if any(
            fid not in archives and not signed(params) and (self.premium is False or params)
            for _, _, fid, params, _ in items
        ):
            return Approvals(self, items, "", archives, tmp).run()
        tmp = tmp or tempfile.TemporaryDirectory()
        folder = Path(tmp.name)
        titles = [info.get("name") or self.lib.title(n) for n, _, _, _, info in items]

        def fetch(j, progress):
            """One file as (path, source). The source says what the file is, for the installation."""
            n, mid, fid, params, info = items[j]
            path = archives.get(fid)
            by_hand = path is not None and path.parent != folder
            count = f" ({j + 1} of {len(items)})" if len(items) > 1 else ""
            if not info and not by_hand:
                info = api(self.api_key, GAME + f"{int(mid)}/files/{int(fid)}.json")
            size = info.get("size_in_bytes")
            fresh = path is None
            if fresh:
                path = folder / f"{int(fid)}.archive"
            try:
                if fresh:
                    download(
                        self.api_key,
                        mid,
                        fid,
                        params,
                        path,
                        lambda s: progress(f"Downloading {titles[j]}{count}   ·   {s}"),
                    )
                if not path.is_file() or path.is_symlink() or (size and path.stat().st_size != int(size)):
                    raise ValueError(
                        f"The archive for {n} is incomplete or does not match the selected Nexus file."
                    )
            except Exception:
                if fresh:
                    path.unlink(missing_ok=True)
                raise
            progress(f"Reading the release notes for {titles[j]}")
            source = {"name": n, "changes": self.release_notes(n, mid, info, not by_hand), "requires": []}
            try:
                source["requires"] = public.requirements(public.details(mid))
            except (ValueError, OSError, KeyError):
                pass  # The install can continue without this hint.
            source["record"] = record = {
                "version": info.get("version", ""),
                "timestamp": info.get("uploaded_timestamp", 0),
                "url": NEXUS + str(mid),
                "file_id": int(fid),
            }
            if not by_hand and not self.lib.info(n).get("nexus_picture_url"):
                try:
                    details = api(self.api_key, GAME + f"{int(mid)}.json")
                    record.update(
                        nexus_picture_url=details.get("picture_url") or "",
                        name=details.get("name") or n,
                        author=details.get("author") or "",
                    )
                except (ValueError, OSError):
                    pass
            return path, source

        def run(progress):
            """Each file on its own, so one that fails does not take the finished ones with it."""
            ready, failed = {}, {}
            for j in range(len(items)):
                try:
                    ready[j] = fetch(j, progress)
                except ApprovalRequired as error:
                    return ready, failed, (j, str(error))
                except (ValueError, KeyError, OSError, HTTPException) as error:
                    failed[j] = error
                    if "Invalid or expired Nexus" in str(error) or "rate limit" in str(error):
                        failed.update(dict.fromkeys(range(j + 1, len(items)), error))
                        break
            if not ready:
                raise next(iter(failed.values()))
            return ready, failed, None

        def done(result):
            ready, failed, denied = result
            if denied:
                kept = archives | {items[j][2]: path for j, (path, _) in ready.items()}
                again = [
                    (n, mid, fid, {} if j == denied[0] else params, info)
                    for j, (n, mid, fid, params, info) in enumerate(items)
                ]
                # Only hand off the temporary directory if it holds completed files.
                staged = any(path.parent == folder for path in kept.values())
                if not staged:
                    tmp.cleanup()
                return Approvals(self, again, denied[1], kept, tmp if staged else None).run()
            for j, (path, _) in ready.items():
                if path.parent == folder:
                    size = f"   ·   {path.stat().st_size / 1048576:.1f} MB"
                    self.log("Nexus", "Downloaded " + titles[j] + size)
                else:
                    self.log("Nexus", f"Found the download for {titles[j]}   ·   {path.name}")
            self.alert("notify_downloads", "Downloads are ready", "Review the installation in Hammer.")
            try:
                self.install(
                    [path for path, _ in ready.values()],
                    [source for _, source in ready.values()],
                    [(titles[j], explain(error)) for j, error in failed.items()],
                )
            finally:
                tmp.cleanup()

        self.work(run, done, cleanup=tmp.cleanup)
        self.downloading = True

    def release_notes(self, n, mid, info, ask=True):
        """Changes in the selected file, or in every release since the installed one."""
        if text := public.plain(re.sub(r"<(?=br|li|p|div)", "\0<", info.get("changelog_html") or "")):
            return "\n".join(part.strip() for part in text.split("\0") if part.strip())
        if not ask or n not in self.lib.folders:
            return ""
        try:
            return self.changes_since(
                api(self.api_key, GAME + f"{int(mid)}/changelogs.json"), self.lib.version(n)
            )
        except (ValueError, OSError):
            return ""

    @staticmethod
    def changes_since(data, current):
        # Nexus returns an empty list when the author wrote no changelog.
        data = data if isinstance(data, dict) else {}
        versions = sorted(data, key=release_order, reverse=True)
        new = [v for v in versions if current and release_order(v) > release_order(current)]
        return "\n\n".join(
            v + "\n" + "\n".join("•  " + unescape(s) for s in data[v]) for v in new or versions[:4]
        )

    def collection(self, value=None):
        if value is None:
            value, ok = self.ask_text("Nexus collection", "Darktide collection URL or slug")
            if not ok:
                return
        if not self.need_key(lambda: self.collection(value), "open the Nexus collection"):
            return
        match = re.fullmatch(
            r"(?:https://(?:www\.)?nexusmods\.com/(?:games/)?warhammer40kdarktide/collections/)?([\w-]+)(?:/revisions/(\d+))?/?",
            value.strip(),
        )
        if not match:
            return self.fail("Expected a Darktide collection URL or slug.")
        query = "query($slug:String!,$domain:String,$rev:Int){collectionRevision(slug:$slug,domainName:$domain,revision:$rev){collection{name} modFiles{fileId optional version file{modId name version}}}}"
        args = {"slug": match[1], "domain": DOMAIN, "rev": int(match[2]) if match[2] else None}

        def done(result):
            data = result.get("collectionRevision")
            if not data:
                return self.fail("Collection not found.")
            dlg, l = self.dialog(data["collection"]["name"], 640)
            w = QListWidget()
            l.addWidget(w)
            d.Columns(w)
            for i in data["modFiles"]:
                f = i.get("file")
                if not f:
                    continue
                item = QListWidgetItem(f["name"], w)
                item.setData(d.Columns.ROLE, "Optional" if i["optional"] else "")
                item.setCheckState(Qt.Unchecked if i["optional"] else Qt.Checked)
                item.setData(Qt.UserRole, (self.by_id(f["modId"]), f["modId"], i["fileId"], {}, f))
            l.addWidget(
                label(
                    "Downloads selected Nexus files into the active setup. Collection-specific installer scripts are skipped.",
                    "muted",
                    True,
                )
            )
            l.addLayout(
                row(
                    None,
                    btn("Cancel", dlg.reject),
                    btn("Download selection", dlg.accept, "download", "primary"),
                )
            )
            if dlg.exec():
                self.batch(
                    [
                        w.item(j).data(Qt.UserRole)
                        for j in range(w.count())
                        if w.item(j).checkState() == Qt.Checked
                    ]
                )

        self.work(lambda progress: graph(self.api_key, query, args), done)

    def check_updates(self, only=None, automatic=False):
        if not self.api_key:
            self.pending_action = None
            self.pending_updates = list(only or [])
            self.account()
            return
        lib = self.lib
        targets = only or dict.fromkeys([*CORE, *lib.folders])
        mods = {}
        for n in targets:
            info = lib.info(n)
            if nxid(info.get("url")):
                mods[n] = info

        def run(progress):
            results = {}
            errors = []
            for n, info in mods.items():
                progress("Checking " + (info.get("name") or n))
                mid = nxid(info["url"])
                try:
                    files = api(self.api_key, GAME + f"{mid}/files.json")["files"]
                    f = choose_file(files)
                    if n in CORE and (not f or not f.get("version") or not f.get("file_id")):
                        # Multiple main files may refer to different installers. Show
                        # the advertised version but require an explicit file choice.
                        page = api(self.api_key, GAME + f"{mid}.json")
                        f = {"ambiguous": True, "version": page.get("version", "")}
                    results[n] = dict(f) if f else {"ambiguous": True}
                    if n not in CORE and not info.get("nexus_picture_url"):
                        try:
                            results[n]["picture"] = api(self.api_key, GAME + f"{mid}.json").get("picture_url")
                        except (ValueError, OSError) as exc:
                            if "Invalid or expired Nexus" in str(exc) or "rate limit" in str(exc):
                                raise
                except Exception as e:
                    if (
                        isinstance(e, (URLError, TimeoutError))
                        or "Invalid or expired Nexus" in str(e)
                        or "rate limit" in str(e)
                    ):
                        raise
                    errors.append(f"{info.get('name') or n} • {e}")
                    results[n] = {"failed": True}
                    if isinstance(e, (OSError, HTTPException, json.JSONDecodeError)) or re.fullmatch(
                        r"Nexus error (408|5\d\d)", str(e)
                    ):
                        results[n]["retry"] = True
            return results, errors

        def done(pair):
            results, errors = pair
            for n, f in list(results.items()):
                if nxid(self.lib.info(n).get("url")) != nxid(mods[n]["url"]):
                    del results[n]
                    continue
                f["page"] = nxid(mods[n]["url"])
                if url := f.pop("picture", None):
                    self.lib.meta.setdefault(n, {})["nexus_picture_url"] = url
            dump(self.lib.root / "metadata.json", self.lib.meta)
            self.lib.latest.update(results)
            dump(self.lib.root / "updates.json", self.lib.latest)
            # A delisted mod completes a check. An outage affecting every request does not.
            if not only and any(not item.get("retry") for item in results.values()):
                self.config("last_check", time.time())
            if automatic:
                self.redraw()
            else:
                self.go("Updates")
            waiting = [self.lib.title(n) for n in self.lib.folders if self.lib.update(n)]
            updates = len(waiting)
            # Without a version on both sides there is nothing to compare. The rows say what is missing.
            unknown = sum(
                not v or (f.get("version") != v and bool(f.get("ambiguous") or not f.get("version")))
                for n, f in results.items()
                if n in self.lib.folders and not f.get("failed")
                for v in [self.lib.version(n)]
            )
            if automatic and updates:
                self.alert(
                    "notify_updates",
                    f"{updates} mod update{'s' * (updates != 1)} available",
                    ", ".join(waiting[:4]) + (f" and {updates - 4} more" if updates > 4 else ""),
                )
            self.notify(
                "   ·   ".join(
                    filter(
                        None,
                        [
                            f"Checked {len(mods)} item{'s' * (len(mods) != 1)}"
                            + (" automatically" if automatic else ""),
                            f"{updates} update{'s' * (updates != 1)} available: {names(waiting, 6)}"
                            if updates
                            else ""
                            if errors
                            else "No updates found"
                            if unknown
                            else "Up to date",
                            f"{unknown} could not be compared" if unknown else "",
                            f"{len(errors)} failed" if errors else "",
                        ],
                    )
                ),
                "Nexus",
            )
            for error in errors if automatic else ():  # Otherwise the message below logs them.
                self.log("Problems", "Update check   ·   " + error)
            if errors and not automatic:
                self.fail("\n".join(errors[:8]))

        def quiet(error):
            # A scheduled check at startup should not interrupt with a panel.
            if "Invalid or expired Nexus" in error:
                return self.session_error(error)
            self.notify("Update check failed   ·   " + error, "Problems")

        self.work(run, done, quiet if automatic else None)

    def update_item(self, n):
        latest = self.lib.on_nexus(n)
        return n, nxid(self.lib.info(n)["url"]), latest["file_id"], {}, latest

    def set_ignored(self, n, text, **values):
        """Remember a pinned mod or a skipped version with the mod's other notes."""
        entry = self.lib.meta.setdefault(n, {})
        for key, value in values.items():
            if value:
                entry[key] = value
            else:
                entry.pop(key, None)
        self.write_meta()
        self.notify(text, "Mods")

    def ignore_actions(self, n):
        """Menu entries that decide whether updates for one mod are offered."""
        lib, title = self.lib, self.lib.title(n)
        version = lib.on_nexus(n).get("version", "")
        state = lib.ignored(n)
        if state == "Pinned":
            return [
                (
                    "Unpin",
                    lambda: self.set_ignored(n, f"Offering updates for {title} again", pinned=0),
                    "unpin",
                )
            ]
        items = [
            (
                "Pin this version",
                lambda: self.set_ignored(n, f"Pinned {title}. Its updates stay quiet.", pinned=True),
                "pin",
            )
        ]
        if state:
            items.insert(
                0,
                (
                    "Offer " + version + " again",
                    lambda: self.set_ignored(n, f"Offering {title} {version} again", skipped=""),
                    "undo",
                ),
            )
        elif lib.newer(n):
            items.insert(
                0,
                (
                    "Skip " + version,
                    lambda: self.set_ignored(
                        n, f"Skipped {title} {version}. Newer releases will show.", skipped=version
                    ),
                    "skip",
                ),
            )
        return items

    def ignore_button(self, n):
        return btn("", lambda: self.menu(self.ignore_actions(n)), "more", "", "Update options")

    def set_core_version(self, n):
        version, ok = self.ask_text(self.lib.title(n), "Installed version", text=self.lib.version(n))
        if ok:
            version = version.strip()
            if version and not re.fullmatch(r"[vV]?\d[0-9A-Za-z._+-]{0,39}", version):
                return self.hint("Enter a version such as 26.10.22")
            data = self.lib.meta.setdefault(n, {})
            data["version"] = version
            data.pop("timestamp", None)
            data.pop("version_source", None)
            data.pop("version_digest", None)
            self.log("Mods", f"Set the installed version of {self.lib.title(n)} to {version or 'unknown'}")
            self.write_meta()

    def version_status(self, current, found):
        """One sentence about an installed version and what Nexus lists for it."""
        have = "Version " + current if current else "Installed version unknown"
        listed = found.get("version")
        if found.get("failed"):
            return have + ". The last check failed."
        if not found:
            return have + ", not checked yet"
        if listed and listed == current:
            return have + ", up to date"
        if found.get("ambiguous") or not listed:
            return have + ". Nexus has several files to choose from."
        if current and release_order(current) > release_order(listed):
            return f"{have}, newer than {listed} on Nexus"
        return f"{have}. Nexus has {listed}."

    def core_panel(self, n, choices=None):
        lib = self.lib
        name, mid = CORE[n]
        installed = lib.core_installed(n)
        current = lib.version(n) if installed else ""
        f = lib.on_nexus(n)
        version = f.get("version")
        status = (
            self.version_status(current, f) if installed else "Not installed. Mods can't load without it."
        )
        actions = []
        glyph = "check" if installed else "issues"
        if f.get("failed"):
            glyph = "issues"
        elif version and not f.get("ambiguous") and lib.newer(n):
            status = f"{current}   →   {version}"
            if ignored := lib.ignored(n):
                glyph = "pin" if ignored == "Pinned" else "skip"
                actions.append(d.badge(ignored))
            else:
                glyph = "updates"
                if choices is None:
                    actions.append(d.badge("Update available"))
                elif f.get("file_id"):
                    choices[n] = QCheckBox()
                    choices[n].setAccessibleName("Update " + name)
                    actions.append(choices[n])
                    actions.append(btn("", lambda: self.changelog(n), "book", "", "View changes"))
        if choices is not None and installed:
            actions.append(
                btn(
                    "" if current else "Set version",
                    lambda: self.set_core_version(n),
                    "edit",
                    "",
                    "Set installed version",
                )
            )
        if choices is None and installed:
            actions.append(btn("Check", lambda: self.check_updates([n]), "refresh", "", "Check for updates"))
        actions.extend(
            [
                btn("Files", lambda: self.get_files(n), "download")
                if installed
                else self.with_game(btn("Install", lambda: self.get_files(n, mid), "download", "primary")),
                btn("", lambda: self.web(NEXUS + str(mid)), "link", "", "Open " + name + " on Nexus"),
            ]
        )
        if choices is not None and current:
            actions.append(self.ignore_button(n))
        self.panel(name, status, actions, glyph)

    def updates_page(self):
        lib = self.lib
        self.title.addWidget(btn("Check updates", self.check_updates, "refresh", "primary"))
        if self.premium is False:
            self.stack.addWidget(label("Select updates, then approve each download on Nexus.", "muted", True))
        linked = [n for n in lib.folders if n not in CORE and nxid(lib.info(n).get("url"))]
        checked = "No full check yet"
        if last := lib.config.get("last_check"):
            stamp = datetime.fromtimestamp(last).astimezone()
            checked = "Last checked " + stamp.strftime(lib.pref("date") + " at %H:%M")
        self.stack.addWidget(label(checked, "muted", True))
        missing = [n for n in linked if not lib.version(n)]
        if missing:
            self.stack.addWidget(
                label(
                    f"Missing installed versions for {len(missing)} linked mods. Use Set version beside each one.",
                    "muted",
                    True,
                )
            )
        choices = {}
        self.section("Core components")
        for n in CORE:
            self.core_panel(n, choices)
        updates = [n for n in linked if lib.update(n) and lib.on_nexus(n).get("file_id")]

        def install():
            if not any(w.isChecked() for w in choices.values()):
                return self.hint("Select at least one update first.")
            self.batch([self.update_item(n) for n, w in choices.items() if w.isChecked()])

        if updates or choices:

            def toggle_all():
                state = not all(w.isChecked() for w in choices.values())
                for w in choices.values():
                    w.setChecked(state)

            select = btn("Select all", toggle_all, "select")
            update = btn("Update selected", install, "download")
            self.title.addWidget(select)
            self.title.addWidget(update)
        if updates:
            self.section("Updates available")
            for n in updates:
                w = QCheckBox()
                choices[n] = w
                self.panel(
                    lib.title(n),
                    lib.version(n) + "   →   " + lib.on_nexus(n)["version"],
                    [
                        w,
                        btn("Changes", lambda n=n: self.changelog(n)),
                        btn("Files", lambda n=n: self.get_files(n), "download"),
                        self.ignore_button(n),
                    ],
                    "updates",
                )
        if choices:

            def refresh_selection():
                select.setText(
                    "  Clear all" if all(w.isChecked() for w in choices.values()) else "  Select all"
                )
                update.setEnabled(any(w.isChecked() for w in choices.values()))

            for name, choice in choices.items():
                choice.setAccessibleName("Update " + lib.title(name))
                choice.toggled.connect(refresh_selection)
            refresh_selection()
        ignored = [n for n in linked if lib.ignored(n) == "Pinned" or (lib.ignored(n) and lib.newer(n))]
        if ignored:
            self.section("Ignored updates")
            for n in ignored:
                current = lib.version(n) or "Unknown"
                if lib.newer(n):
                    status = f"{current}   →   {lib.on_nexus(n)['version']}"
                else:
                    status = "Version " + current
                self.panel(
                    lib.title(n),
                    status,
                    [
                        d.badge(lib.ignored(n)),
                        *(
                            btn(text, fn, key)
                            for text, fn, key in self.ignore_actions(n)
                            if key in ("unpin", "undo")
                        ),
                        btn("Files", lambda n=n: self.get_files(n), "download"),
                    ],
                    "pin" if lib.ignored(n) == "Pinned" else "skip",
                )
        rest = [n for n in linked if n not in updates and n not in ignored]

        def up_to_date(n):
            f = lib.on_nexus(n)
            return not f.get("failed") and f.get("version") and lib.version(n) == f.get("version")

        fine = [n for n in rest if up_to_date(n)]
        # Mods that need a look come first. Up-to-date ones fold into one row until asked for.
        shown = [n for n in rest if n not in fine] + (fine if self.show_current else [])
        self.section("Linked mods", str(len(rest)))
        if fine:
            count = f"{len(fine)} mod{'s' * (len(fine) != 1)}"
            self.panel(
                f"{count} up to date",
                "",
                [
                    btn(
                        "Hide" if self.show_current else "Show",
                        self.toggle_current,
                        "up" if self.show_current else "down",
                    )
                ],
                "check",
            )
        for n in shown:
            f = lib.on_nexus(n)
            current = lib.version(n)
            listed = "" if f.get("failed") else f.get("version") or ""
            status = self.version_status(current, f)
            self.panel(
                lib.title(n),
                status,
                [
                    btn(
                        "" if current else "Set version",
                        lambda n=n: self.metadata(n),
                        "edit",
                        "",
                        "Set installed version",
                    ),
                    btn("Files", lambda n=n: self.get_files(n), "download"),
                    self.ignore_button(n),
                ],
                "check" if listed and current == listed else "issues" if f.get("failed") else "box",
            )

    show_current = False

    def toggle_current(self):
        self.show_current = not self.show_current
        self.redraw()

    def changelog(self, n):
        if self.need_key(lambda: self.changelog(n), "view changes for " + self.lib.title(n)):
            mid = nxid(self.lib.info(n)["url"])
            current = self.lib.version(n)

            def done(data):
                self.message(
                    self.lib.title(n) + " changes",
                    self.changes_since(data, current)
                    or "The author has not written a changelog for this mod.",
                )

            self.work(lambda progress: api(self.api_key, GAME + f"{mid}/changelogs.json"), done)
