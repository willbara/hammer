"""Nexus API integration and the catalogue. Credentials never go to download mirrors."""

import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

import design as d
from design import box, btn, label, row
from library import NEXUS, dump, nxid
from thumbs import source

DOMAIN = "warhammer40kdarktide"
BASE = "https://api.nexusmods.com"
GAME = f"/v1/games/{DOMAIN}/mods/"
KEYS = "https://www.nexusmods.com/users/myaccount?tab=api"


def api(key, path, body=None):
    req = Request(
        BASE + path,
        data=json.dumps(body).encode() if body else None,
        headers={
            "User-Agent": "Hammer/1.0",
            "Application-Name": "Hammer",
            "Application-Version": "1.0",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    req.add_unredirected_header("apikey", key)
    try:
        with urlopen(req, timeout=20) as r:
            obj = json.loads(r.read(16 * 1024**2))
    except HTTPError as e:
        raise ValueError(
            {
                401: "Invalid or expired Nexus API key.",
                403: "Nexus declined this request. Use Download with Manager on the file page and paste its NXM link.",
                429: "Nexus rate limit reached. Try again later.",
            }.get(e.code, f"Nexus error {e.code}")
        ) from None
    if isinstance(obj, dict) and obj.get("errors"):
        raise ValueError(obj["errors"][0]["message"])
    return obj


def graph(key, query, variables):
    return api(key, "/v2/graphql", {"query": query, "variables": variables})["data"]


def parse_link(url):
    u = urlparse(url)
    match = re.fullmatch(r"/mods/(\d+)/files/(\d+)/?", u.path)
    if u.scheme != "nxm" or u.netloc.lower() != DOMAIN or not match:
        raise ValueError("Expected a Darktide nxm:// file link.")
    query = parse_qs(u.query)
    return int(match[1]), int(match[2]), {k: query[k][0] for k in ("key", "expires") if k in query}


def download(key, mid, fid, params, path, progress):
    query = "?" + urlencode(params) if params else ""
    links = api(key, GAME + f"{int(mid)}/files/{int(fid)}/download_link.json" + query)
    if not links:
        raise ValueError("Nexus returned no mirrors.")
    url = links[0]["URI"]
    if urlparse(url).scheme != "https":
        raise ValueError("Expected an HTTPS Nexus mirror.")
    with (
        urlopen(Request(url, headers={"User-Agent": "Hammer/1.0"}), timeout=30) as stream,
        path.open("xb") as out,
    ):
        total = 0
        while buf := stream.read(256 * 1024):
            total += len(buf)
            if total > 2 * 1024**3:
                raise ValueError("Download exceeds 2 GiB")
            out.write(buf)
            progress(f"Downloading mod {mid}   ·   {total / 1048576:.1f} MB")


def choose_file(files, pattern):
    main = [i for i in files if i.get("category_name") == "MAIN" or i.get("category_id") == 1]
    if len(main) == 1:
        return main[0]
    match = [
        i for i in main if pattern and pattern.casefold() in (i["name"] + " " + i["file_name"]).casefold()
    ]
    return match[0] if len(match) == 1 else None


class Job(QThread):
    progress = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.error = None

    def run(self):
        try:
            self.result = self.fn(self.progress.emit)
        except Exception as exc:  # noqa: BLE001 - forward worker errors to the main window
            self.error = str(exc)


class Thumb(QLabel):
    def __init__(self, ui, n, info):
        super().__init__()
        self.ui = ui
        self.n = n
        self.info = info
        self.setFixedSize(108, 62)
        self.setAlignment(Qt.AlignCenter)
        self.refresh(source(info))
        ui.thumbs.ready.connect(self.refresh)

    def refresh(self, url):
        if source(self.info) == url:
            self.setPixmap(
                d.artwork(self.ui, self.n, self.info).scaled(
                    108, 62, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                )
            )


class Online:
    def work(self, fn, done):
        if self.job:
            return self.fail("A Nexus request is already running.")
        self.job = Job(fn)
        self.status.show()
        self.status.setText("Contacting Nexus Mods…")
        self.job.progress.connect(self.progress)

        def finish():
            job = self.job
            self.job = None
            self.status.hide()
            job.deleteLater()
            if job.error:
                self.fail(job.error)
            else:
                done(job.result)

        self.job.finished.connect(finish)
        self.job.start()

    def progress(self, s):
        self.status.setText(s)
        self.status.show()

    def need_key(self):
        if self.api_key:
            return True
        if self.lib.config.get("remember_key") and shutil.which("secret-tool"):
            r = subprocess.run(
                ["secret-tool", "lookup", "application", "hammer-darktide"],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.api_key = r.stdout.strip()
            if self.api_key:
                return True
        self.go("Settings")
        self.notify("Connect a personal API key under Nexus Mods to use this action.")
        self.key_edit.setFocus()
        return False

    def nexus_controls(self):
        def connect():
            key = self.key_edit.text().strip()
            if not key:
                return self.web(KEYS)
            store = remember.isChecked()

            def done(user):
                self.api_key = key
                if store:
                    subprocess.run(
                        [
                            "secret-tool",
                            "store",
                            "--label=Hammer Nexus Mods",
                            "application",
                            "hammer-darktide",
                        ],
                        input=key,
                        text=True,
                        check=True,
                        timeout=45,
                    )
                    self.config("remember_key", True)
                self.redraw()
                self.notify("Connected to Nexus Mods")
                if getattr(self, "pending_link", None):
                    link = self.pending_link
                    self.pending_link = None
                    self.handle_link(link)

            self.work(lambda progress: api(key, "/v1/users/validate.json"), done)

        def disconnect():
            if self.lib.config.get("remember_key"):
                subprocess.run(
                    ["secret-tool", "clear", "application", "hammer-darktide"], timeout=30, check=True
                )
            self.api_key = ""
            self.config("remember_key", False)
            self.redraw()

        if self.api_key or self.lib.config.get("remember_key"):
            self.panel(
                "Nexus API",
                "Key saved in the system keyring."
                if self.lib.config.get("remember_key")
                else "Connected for this session.",
                [btn("Disconnect", disconnect)],
            )
        else:
            self.key_edit = QLineEdit()
            self.key_edit.setEchoMode(QLineEdit.Password)
            self.key_edit.setPlaceholderText("Personal Nexus API key")
            self.stack.addLayout(
                row(
                    self.key_edit,
                    btn("Get API key", lambda: self.web(KEYS), "link"),
                    btn("Connect", connect, "check", "primary"),
                )
            )
            remember = QCheckBox("Remember in system keyring")
            remember.setEnabled(bool(shutil.which("secret-tool")))
            self.stack.addWidget(remember)
        toggle = QCheckBox("Download public Nexus thumbnails and cache them locally")
        toggle.setChecked(self.lib.config.get("thumbnails", True))
        toggle.toggled.connect(lambda v: self.config("thumbnails", v))
        self.stack.addWidget(toggle)
        w = QComboBox()
        w.addItems(["Manual", "Every launch", "Daily", "Weekly"])
        w.setCurrentText(self.lib.config.get("check", "Manual"))
        w.currentTextChanged.connect(lambda v: self.config("check", v))
        self.panel("Check for updates", "Automatic checks require a saved API key.", [w])

    def schedule_updates(self):
        c = self.lib.config
        period = {"Every launch": 0, "Daily": 86400, "Weekly": 604800}.get(c.get("check"))
        if period is not None and c.get("remember_key") and time.time() - c.get("last_check", 0) > period:
            QTimer.singleShot(2000, self.check_updates)

    def catalog_rows(self, names):
        offset = self.browse_offset
        if offset >= len(names):
            offset = self.browse_offset = 0

        def page(n):
            self.browse_offset = n
            self.show_page()

        pager = row(label(f"{offset + 1}–{min(offset + 24, len(names))} of {len(names)}", "muted"), None)
        if offset:
            pager.addWidget(btn("Previous", lambda: page(offset - 24)))
        if offset + 24 < len(names):
            pager.addWidget(btn("Next", lambda: page(offset + 24)))
        self.stack.addLayout(pager)
        for n in names[offset : offset + 24]:
            info = self.remote.get(n) or self.lib.info(n)
            frame = QWidget()
            frame.setObjectName("panel")
            l = box(QHBoxLayout, frame, (10, 9, 12, 9), 14)
            l.addWidget(Thumb(self, n, info))
            text = box(QVBoxLayout, space=4)
            text.addWidget(label(info.get("name") or self.lib.title(n), "head", True))
            text.addWidget(
                label(
                    "   ·   ".join(
                        filter(
                            None,
                            [
                                info.get("category"),
                                info.get("author"),
                                "Installed" if n in self.lib.folders else "",
                            ],
                        )
                    ),
                    "muted",
                    True,
                )
            )
            l.addLayout(text, 1)
            l.addWidget(btn("Details", lambda n=n: self.details(n)))
            if info.get("url"):
                l.addWidget(btn("", lambda url=info["url"]: self.web(url), "link", "", "Open Nexus"))
                l.addWidget(btn("", lambda n=n: self.get_files(n), "download", "", "Download files"))
            self.stack.addWidget(frame)

    def clear_online(self):
        self.remote = {}
        self.reset_filters()

    def search_online(self):
        q = self.queries.get("Browse", "").strip()
        if not self.need_key():
            return
        filters = {"gameDomainName": [{"value": DOMAIN, "op": "EQUALS"}]}
        if q:
            filters["name"] = [{"value": "*" + q + "*", "op": "WILDCARD"}]
        query = "query($q: ModsFilter){mods(filter:$q,count:50){nodes{modId name summary author pictureUrl modCategory{name} version}}}"

        def done(result):
            remote = {}
            for i in result["mods"]["nodes"]:
                n = self.by_id(i["modId"])
                remote[n] = {
                    "url": NEXUS + str(i["modId"]),
                    "name": i["name"],
                    "description": i.get("summary") or "",
                    "author": i.get("author") or "",
                    "category": (i.get("modCategory") or {}).get("name", ""),
                    "version": i.get("version", ""),
                    "nexus_picture_url": i.get("pictureUrl"),
                }
            if not remote:
                return self.message("Search", "No results on Nexus.")
            self.remote = remote
            self.queries["Browse"] = ""
            self.browse_offset = 0
            self.go("Browse")

        self.work(lambda progress: graph(self.api_key, query, {"q": filters}), done)

    def by_id(self, mid):
        return next(
            (
                n
                for n in [*self.lib.folders, *self.lib.catalog]
                if nxid(self.lib.info(n).get("url")) == int(mid)
            ),
            f"Nexus {mid}",
        )

    def get_files(self, n, mid=None):
        info = self.remote.get(n) or self.lib.info(n)
        mid = mid or nxid(info.get("url")) or {"base": 19, "dmf": 8, "autopatch": 709}.get(n)
        if not mid:
            return self.fail("No Nexus page assigned.")
        if not self.need_key():
            return

        def done(result):
            files = [x for x in result["files"] if x.get("category_name") not in ("ARCHIVED", "REMOVED")]
            if not files:
                return self.fail("No current downloads.")
            dlg, l = self.dialog(info.get("name") or n, 630)
            w = QListWidget()
            l.addWidget(w)
            for i in files:
                w.addItem(f"{i['name']}   ·   {i['version']}   ·   {i.get('category_name', '')}")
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
        link, ok = QInputDialog.getText(
            self, "Install via Nexus", "Paste a Darktide nxm:// file link", QLineEdit.Password
        )
        if ok:
            self.handle_link(link)

    def handle_link(self, link):
        mid, fid, params = parse_link(link)
        if not self.need_key():
            self.pending_link = link
            return
        self.batch([(self.by_id(mid), mid, fid, params, {})])

    def batch(self, items):
        if not items or not self.need_key():
            return
        tmp = tempfile.TemporaryDirectory()

        def run(progress):
            paths = []
            versions = {}
            for j, (n, mid, fid, params, info) in enumerate(items):
                path = Path(tmp.name) / f"{j}.archive"
                if not info:
                    info = api(self.api_key, GAME + f"{int(mid)}/files/{int(fid)}.json")
                download(self.api_key, mid, fid, params, path, progress)
                paths.append(path)
                item = {
                    "version": info.get("version", ""),
                    "timestamp": info.get("uploaded_timestamp", 0),
                    "url": NEXUS + str(mid),
                }
                if not self.lib.info(n).get("nexus_picture_url"):
                    try:
                        details = api(self.api_key, GAME + f"{int(mid)}.json")
                        item.update(
                            nexus_picture_url=details.get("picture_url") or "",
                            name=details.get("name") or n,
                            author=details.get("author") or "",
                        )
                    except (ValueError, OSError):
                        pass
                versions[n] = item
            return paths, versions

        def done(result):
            try:
                self.install(*result)
            finally:
                tmp.cleanup()

        self.work(run, done)

    def collection(self):
        value, ok = QInputDialog.getText(self, "Nexus collection", "Darktide collection URL or slug")
        if not ok or not self.need_key():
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
            for i in data["modFiles"]:
                f = i.get("file")
                if not f:
                    continue
                item = QListWidgetItem(f["name"] + ("    ·   Optional" if i["optional"] else ""), w)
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

    def check_updates(self, names=None):
        if not self.need_key():
            return
        lib = self.lib
        mods = {n: lib.info(n) for n in (names or list(lib.folders)) if nxid(lib.info(n).get("url"))}
        if not names and lib.rules:
            mods["Sorting Rules"] = {"url": NEXUS + "139"}

        def run(progress):
            results = {}
            errors = []
            for n, info in mods.items():
                progress("Checking " + n)
                mid = nxid(info["url"])
                try:
                    files = api(self.api_key, GAME + f"{mid}/files.json")["files"]
                    if n == "Sorting Rules":
                        candidates = [
                            i
                            for i in files
                            if "sort" in i.get("name", "").lower() and i.get("category_id") in (1, 2, 3)
                        ]
                        f = max(candidates, key=lambda x: x.get("uploaded_timestamp", 0), default=None)
                    else:
                        f = choose_file(files, info.get("nexus_file_pattern", ""))
                    results[n] = f or {"ambiguous": True}
                    if n != "Sorting Rules" and not info.get("nexus_picture_url"):
                        results[n]["picture"] = api(self.api_key, GAME + f"{mid}.json").get("picture_url")
                except Exception as e:
                    if not results:
                        raise
                    errors.append(f"{n} • {e}")
            return results, errors

        def done(pair):
            results, errors = pair
            for n, f in results.items():
                if url := f.pop("picture", None):
                    self.lib.meta.setdefault(n, {})["nexus_picture_url"] = url
            dump(self.lib.root / "metadata.json", self.lib.meta)
            self.lib.latest.update(results)
            dump(self.lib.root / "updates.json", self.lib.latest)
            if not names:
                self.config("last_check", time.time())
            self.go("Updates")
            self.notify(f"Checked {len(results)} mods   ·   {len(errors)} failed")
            if errors:
                self.fail("\n".join(errors[:8]))

        self.work(run, done)

    def updates_page(self):
        lib = self.lib
        self.title.addWidget(btn("Check updates", self.check_updates, "refresh", "primary"))
        linked = [n for n in lib.folders if nxid(lib.info(n).get("url"))]
        self.stack.addWidget(
            label(
                f"{len(linked)} linked to Nexus Mods. Check individual files when the local version is unknown or there are multiple main files.",
                "muted",
                True,
            )
        )
        rules = lib.latest.get("Sorting Rules", {})
        if rules.get("version") and rules.get("version") != lib.rules.get("version"):
            self.panel(
                "Sorting rules",
                f"Local   {lib.rules.get('version', 'Unknown')}     ·     Nexus   {rules['version']}",
                [btn("Review files", lambda: self.get_files("Sorting Rules", 139), "download")],
                "order",
            )
        updates = [n for n in linked if lib.update(n)]
        choices = {}

        def install():
            self.batch(
                [
                    (n, nxid(lib.info(n)["url"]), lib.latest[n]["file_id"], {}, lib.latest[n])
                    for n, w in choices.items()
                    if w.isChecked()
                ]
            )

        if updates:
            self.title.addWidget(
                btn("Select all", lambda: [w.setChecked(True) for w in choices.values()], "select")
            )
            self.title.addWidget(btn("Update selected", install, "download"))
            self.section("Updates available")
            for n in updates:
                w = QCheckBox()
                choices[n] = w
                self.panel(
                    lib.title(n),
                    lib.version(n) + "   →   " + lib.latest[n]["version"],
                    [
                        w,
                        btn("Changes", lambda n=n: self.changelog(n)),
                        btn("Files", lambda n=n: self.get_files(n), "download"),
                    ],
                )
        self.section("Linked mods")
        for n in linked:
            if n in updates:
                continue
            f = lib.latest.get(n, {})
            self.panel(
                lib.title(n),
                "Installed   "
                + (lib.version(n) or "Unknown")
                + "     ·     Nexus   "
                + (f.get("version") or ("Choose file" if f else "Unchecked")),
                [
                    btn("Set version", lambda n=n: self.metadata(n)),
                    btn("Files", lambda n=n: self.get_files(n), "download"),
                ],
            )

    def changelog(self, n):
        if self.need_key():
            mid = nxid(self.lib.info(n)["url"])
            self.work(
                lambda progress: api(self.api_key, GAME + f"{mid}/changelogs.json"),
                lambda data: self.message(
                    "Changes",
                    "\n".join(k + "   " + ", ".join(v) for k, v in list(data.items())[:4])[:1500]
                    or "No changelog.",
                ),
            )
