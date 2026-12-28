# SPDX-License-Identifier: GPL-3.0-or-later
"""Darktide library model. Scanning never writes to the game."""

import json
import os
import re
import tempfile
from bisect import bisect_left
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from hashlib import file_digest, sha256
from pathlib import Path

import journal
from options import PREFS, accepts

VERSION = "1.19.2"
HOME = Path.home()
GAME = "Warhammer 40,000 DARKTIDE"
ROOT = Path(os.getenv("HAMMER_HOME", HOME / ".local/share/Hammer"))
ORDER = "mod_load_order.txt"
CORE = {"base": ("Darktide Mod Loader", 19), "dmf": ("Darktide Mod Framework", 8)}
SYSTEM = set(CORE)
VERSION_FIELDS = ("version", "timestamp", "version_digest", "version_source", "file_id")
RULES = "rules.json"
SORT_FILE = "sort_order.txt"
# Files Hammer 1.14 and earlier copied from Servo-Modquisitor. Read once by Library.adopt_legacy.
LEGACY_RULES = "mandatory_obsolete_incompatible_dependencies.json"
LEGACY_DB = "mod_database.json"
RULE_KINDS = {
    "before": "loads before",
    "requires": "requires",
    "conflict": "conflicts with",
    "obsolete": "is obsolete",
}
NEXUS = "https://www.nexusmods.com/warhammer40kdarktide/mods/"
PATCH = "9ba626afa44a3aa3.patch_999"
GLOBAL = [
    "binaries/mod_loader",
    "bundle/" + PATCH,
    "tools/dtkit-patch",
    "tools/dtkit-patch.exe",
    "toggle_darktide_mods.bat",
    "handle_darktide_mods.sh",
    "toggle_dt_mod_autopatch.cmd",
    "binaries/_dt_mod_autopatch.dll",
    "binaries/plugins/_dt_mod_autopatch.dll",
]


LOADER_FILES = GLOBAL[:2]  # The loader cannot start without these.
NO_GAME = "Choose the Darktide game folder in Settings first."
PLUGIN_PATHS = tuple(rel for rel in GLOBAL if rel.endswith(".dll"))
SNAPSHOT_PATHS = [*GLOBAL, *(rel + ".disabled" for rel in PLUGIN_PATHS)]


def read(path, default=""):
    try:
        return Path(path).read_text("utf-8-sig", errors="replace")
    except OSError:
        return default


def load(path):
    try:
        obj = json.loads(read(path))
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    return {}


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data if isinstance(data, bytes) else data.encode())
            f.flush()
            os.fsync(f.fileno())
            if path.is_file():
                tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def dump(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def valid(name):
    return bool(
        name
        and name.lower() != ORDER
        and name == name.strip()
        and len(name) <= 190
        and not name.startswith((".", "#", "--"))
        and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
    )


def folder_digest(folder):
    """Identify installed content independently of timestamps and Git housekeeping."""
    digest = sha256()
    files, folders = [], [("", str(folder))]
    try:
        for inside, path in folders:
            with os.scandir(path) as entries:
                for entry in entries:
                    if not inside and entry.name == ".git":
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        folders.append((inside + entry.name + "/", entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        files.append((inside + entry.name, entry.path))
                    else:
                        return None  # A link or something else that is not a plain file.
        # Folder by folder, as paths sort. Saved digests depend on this order.
        for relative, path in sorted(files, key=lambda f: f[0].split("/")):
            digest.update(os.fsencode(relative) + b"\0")
            with open(path, "rb") as stream:
                digest.update(file_digest(stream, "sha256").digest())
    except OSError:
        return None
    return digest.hexdigest()


def version_text(value):
    if type(value) not in (str, int, float):
        return ""
    text = str(value).strip()
    return (
        text
        if text.isprintable() and len(text) <= 80 and text.lower() not in ("unknown", "n/a", "none")
        else ""
    )


def declared_version(folder, manifest):
    """Read explicit releases only, without loading or running any Lua."""

    def small_file(path):
        try:
            return path.is_file() and not path.is_symlink() and path.stat().st_size <= 1024 * 1024
        except OSError:
            return False

    info = folder / "info.json"
    if small_file(info) and (version := version_text(load(info).get("version"))):
        return version, "info.json"
    field = re.compile(r"""(?im)^\s*version\s*=\s*["']([^"'\r\n]+)["']""")
    if (match := field.search(manifest)) and (version := version_text(match[1])):
        return version, "Mod manifest"
    root = folder / "scripts" / "mods" / folder.name
    if any(parent.is_symlink() for parent in (root, root.parent, root.parent.parent)):
        return "", ""
    updater = root / "updater/version.lua"
    if not updater.parent.is_symlink() and small_file(updater):
        version = read(updater).strip()
        if re.fullmatch(r"[vV]?\d[\w.+-]{0,79}", version):
            return version, "Updater version"
    main = root / (folder.name + ".lua")
    if small_file(main):
        block = re.search(r"(?m)^\s*mod\._info\s*=\s*\{([^{}]*)\}", read(main))
        if block and (match := field.search(block[1])) and (version := version_text(match[1])):
            return version, "Mod script"
    return "", ""


def release_order(version):
    """Compare common numbered releases, including prereleases and letter revisions such as 6.5.0b."""
    match = re.fullmatch(
        r"[vV]?(\d+(?:\.\d+)*)(?:([a-z])|[-._ ]?(alpha|beta|rc)[-._ ]?(\d*))?", version, re.IGNORECASE
    )
    if not match:
        return tuple(map(int, re.findall(r"\d+", version))), 3, 0, ""
    parts = list(map(int, match[1].split(".")))
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    stage = {"alpha": 0, "beta": 1, "rc": 2, "": 3}[(match[3] or "").lower()]
    return tuple(parts), stage, int(match[4] or "0"), (match[2] or "").lower()


STEAM = [
    HOME / ".local/share/Steam",
    HOME / ".steam/steam",
    HOME / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
]


def steam_games():
    """Where Steam installs games, or nothing when it is not in a usual place. It is in a hidden folder."""
    return next((str(p) for s in STEAM if (p := s / "steamapps/common").is_dir()), "")


def detect():
    candidates = []
    for steam in STEAM:
        libs = [
            steam,
            *map(Path, re.findall(r'"path"\s+"([^"]+)"', read(steam / "steamapps/libraryfolders.vdf"))),
        ]
        candidates.extend(p / "steamapps/common" / GAME for p in libs)
    candidates += list(Path("/mnt").glob("*/Steam*/steamapps/common/" + GAME))
    return next((str(p) for p in candidates if p and (Path(p) / "binaries/Darktide.exe").exists()), "")


NUMBER = (int, float)
# The settings that are not preferences, which options.accepts checks. A list means a list of those.
SETTINGS = {
    **dict.fromkeys(
        ("game", "settings_path", "download_dir", "profile", "last_page", "crash_seen", "sort_name"), str
    ),
    "dismissed_crashes": [str],
    "ignored_issues": [str],
    "stops": [NUMBER],
    "last_check": NUMBER,
    "remember_key": bool,
}
RECORD = {
    **dict.fromkeys(
        ("name", "author", "category", "description", "notes", "url", "source_code_url", "nexus_picture_url"),
        str,
    ),
    **dict.fromkeys(("file_name", "version_digest", "installed_digest"), str),
    **dict.fromkeys(("timestamp", "uploaded_timestamp", "installed_at"), NUMBER),
    **dict.fromkeys(("file_id", "page"), int),
}


def fits(value, kind):
    if isinstance(kind, list):
        return isinstance(value, list) and all(isinstance(v, kind[0]) for v in value)
    return isinstance(value, kind)


def usable_settings(data):
    return {k: v for k, v in data.items() if k not in SETTINGS or fits(v, SETTINGS[k])}


def usable_records(data):
    """What is known about each mod, without entries of a type that Hammer never writes."""
    return {
        n: {k: v for k, v in record.items() if v is None or k not in RECORD or fits(v, RECORD[k])}
        for n, record in data.items()
        if isinstance(record, dict)
    }


def pretty(name):
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("_", " ")).title()


def local(d, language):
    return (d.get(language) or d.get("en", "")) if isinstance(d, dict) else d or ""


def nxid(url):
    m = re.search(r"/warhammer40kdarktide/mods/(\d+)", url or "")
    return int(m[1]) if m else 0


def validate_rules(obj):
    """Hammer's rules file. Every list may be missing."""

    def strings(val):
        return isinstance(val, list) and all(isinstance(v, str) for v in val)

    if not isinstance(obj, dict):
        raise TypeError("Expected a JSON object")
    for key, (one, many) in {
        "load_order": ("before", "after"),
        "dependencies": ("required", "dependents"),
        "incompatible_pairs": ("mod1", "mod2"),
    }.items():
        entries = obj.get(key, [])
        if not isinstance(entries, list):
            raise TypeError("Expected a list in " + key)
        for e in entries:
            other = e.get(many) if isinstance(e, dict) else None
            if not (
                isinstance(e, dict)
                and isinstance(e.get(one), str)
                and (isinstance(other, str) if key == "incompatible_pairs" else strings(other))
            ):
                raise ValueError("Invalid entry in " + key)
    if not strings(obj.get("obsolete_mods", [])):
        raise ValueError("Invalid obsolete list")


def sort_names(text):
    """Mod folders in a sort order file such as english_sort_order.txt: one per line, # starts a comment."""
    return list(dict.fromkeys(s.strip() for s in text.splitlines() if valid(s.strip())))


def rule_items(rules):
    """Each rule as (kind, mod, other): mod loads before, requires or conflicts with other, or is obsolete."""
    items = [("before", e["before"], n) for e in rules.get("load_order", []) for n in e["after"]]
    items += [("requires", n, e["required"]) for e in rules.get("dependencies", []) for n in e["dependents"]]
    items += [("conflict", e["mod1"], e["mod2"]) for e in rules.get("incompatible_pairs", [])]
    items += [("obsolete", n, "") for n in rules.get("obsolete_mods", [])]
    return list(dict.fromkeys(items))


def rules_from(items):
    before, needs = {}, {}
    for kind, a, b in items:
        if kind == "before":
            before.setdefault(a, []).append(b)
        elif kind == "requires":
            needs.setdefault(b, []).append(a)
    return {
        "load_order": [{"before": a, "after": bs} for a, bs in before.items()],
        "dependencies": [{"required": r, "dependents": ds} for r, ds in needs.items()],
        "incompatible_pairs": [{"mod1": a, "mod2": b} for kind, a, b in items if kind == "conflict"],
        "obsolete_mods": [a for kind, a, _ in items if kind == "obsolete"],
    }


def displaced(before, after):
    """The fewest entries whose move explains the new order; the others only shifted along."""
    place = {n: i for i, n in enumerate(before)}
    tails, ends, previous = [], [], {}
    for n in (n for n in after if n in place):
        i = bisect_left(ends, place[n])
        previous[n] = tails[i - 1] if i else None
        tails[i:], ends[i:] = [n, *tails[i + 1 :]], [place[n], *ends[i + 1 :]]
    kept, n = set(), tails[-1] if tails else None
    while n:
        kept.add(n)
        n = previous[n]
    return [n for n in after if n in place and n not in kept]


# Issues someone may decide to live with. The rest have a fix in Hammer.
IGNORABLE = ("Conflict", "Obsolete", "Dependency", "Priority", "AML", "Unmanaged")


def issue_key(issue):
    return f"{issue.kind}:{issue.name}:{issue.target}"


@dataclass
class Issue:
    kind: str
    name: str
    message: str
    target: str = ""
    url: str = ""


@lru_cache(4)
def contains_patch(path, modified, size, inode):
    name, tail = PATCH.encode(), b""
    with path.open("rb", buffering=0) as f:
        while part := f.read(1024 * 1024):
            if name in tail + part:
                return True
            tail = part[-len(name) :]
    return False


class Library:
    def __init__(self, root=ROOT, game=None):
        self.root = Path(root)
        self.errors = []
        self.config = self.own("settings.json", keep=usable_settings)
        self.meta = self.own("metadata.json", keep=usable_records)
        self.latest = {
            n: item
            for n, item in usable_records(load(self.root / "updates.json")).items()
            if isinstance(item.get("version"), str | None)
        }
        self.game = Path(game or self.config.get("game") or detect() or self.root / "unconfigured")
        self.mods = self.game / "mods"
        self.orderfile = self.mods / ORDER
        self.settings = Path(
            self.config.get("settings_path")
            or self.game.parent.parent
            / "compatdata/1361210/pfx/drive_c/users/steamuser/AppData/Roaming/Fatshark/Darktide/user_settings.config"
        )
        self.rules = self.own(RULES, validate_rules)
        self.versions = usable_records(load(self.root / "imported-versions.json"))
        self.sort_list = sort_names(read(self.root / SORT_FILE))
        self.scan()

    def own(self, name, check=None, keep=None):
        """One of the files that only Hammer writes. A damaged one is set aside, because the next save would
        replace it and everything in it. keep returns the usable part of one with odd values."""
        path = self.root / name
        try:
            data = json.loads(path.read_text("utf-8-sig", errors="replace"))
            if not isinstance(data, dict):
                raise TypeError("Expected a JSON object")
            if check:
                check(data)
            usable = keep(data) if keep else data
            if usable == data:
                return data
            text = name + " had values Hammer cannot use."
        except FileNotFoundError:
            return {}
        except (OSError, TypeError, ValueError):
            usable = {}
            text = name + " could not be read."
        with suppress(OSError):
            kept = path.rename(path.with_name(f"{path.stem} damaged {stamp()}{path.suffix}"))
            text += " Kept as " + kept.name
            if usable:
                dump(path, usable)
        self.errors.append(text)
        self.log("Problems", text)
        return usable

    def remember(self):
        self.adopt_legacy()
        if self.ready and not self.config.get("game"):
            self.config["game"] = str(self.game)
            self.save()

    def adopt_legacy(self):
        """Hammer 1.14 and earlier read Servo-Modquisitor's catalogue and rules. Keep what concerns the
        installed mods as Hammer's own metadata and rules, once, then set the old copies aside."""
        old = [p for p in (self.root / "rules", self.root / "imported") if p.is_dir()]
        if not old:
            return

        def first(name):
            return next((load(p / name) for p in old if (p / name).is_file()), {})

        mine = set(self.folders)
        for entry in first(LEGACY_DB).get("mod_database", []):
            n = entry.get("folder") if isinstance(entry, dict) else None
            if n not in mine or self.meta.get(n, {}).get("url"):
                continue
            record = self.meta.setdefault(n, {})
            for key in (
                "name",
                "author",
                "category",
                "description",
                "url",
                "source_code_url",
                "nexus_picture_url",
            ):
                value = local(entry.get(key), "en")
                if value and isinstance(value, str) and key not in record:
                    record[key] = value
        dump(self.root / "metadata.json", self.meta)
        legacy = first(LEGACY_RULES)
        try:
            validate_rules(legacy)
        except (TypeError, ValueError):
            legacy = {}
        if not (self.root / RULES).is_file():
            # Conflicts still warn if the other mod is installed later. Other rules only matter between mods
            # that are already here.
            self.save_rules(
                [
                    (kind, a, b)
                    for kind, a, b in rule_items(legacy)
                    if (a in mine or b in mine if kind == "conflict" else a in mine and (not b or b in mine))
                ]
            )
        aside = self.root / "servo-legacy"
        aside.mkdir(exist_ok=True)
        for p in old:
            target = aside / p.name
            p.rename(target if not target.exists() else aside / f"{p.name} {stamp()}")
        if self.config.pop("data", None) is not None:
            self.save()

    def set_sort_file(self, text, name):
        """Keep the saved ranking and its displayed name together, including when clearing it."""
        names = sort_names(text)
        if name is not None and not names:
            raise ValueError(name + " lists no mod folders.")
        path = self.root / SORT_FILE
        history = self.root / "rules-history" / (stamp() + " " + SORT_FILE) if path.is_file() else None
        if history:
            atomic(history, path.read_bytes())
        before = self.config.copy()
        if name is None:
            path.unlink(missing_ok=True)
            self.config.pop("sort_name", None)
        else:
            atomic(path, text)
            self.config["sort_name"] = name
        try:
            self.save()
        except BaseException:
            self.config = before
            if history:
                history.replace(path)  # Restore without needing room for another copy.
            else:
                path.unlink(missing_ok=True)
            raise
        self.sort_list = names

    def clear_sort_file(self):
        self.set_sort_file("", None)

    def save_rules(self, items):
        rules = rules_from(items)
        validate_rules(rules)
        dump(self.root / RULES, rules)
        self.rules = rules

    def save(self):
        dump(self.root / "settings.json", self.config)

    listener = None
    # While a change runs, and whether old backups are waiting to be deleted after it. See storage.keeping.
    keeping = due = False

    def log(self, kind, text):
        journal.record(self.root, kind, text)
        if self.listener:
            self.listener()

    def pref(self, key):
        """A preference, or its default when the settings file holds something unusable."""
        value = self.config.get(key)
        return value if accepts(key, value) else PREFS[key][0]

    def info(self, n):
        info = dict(self.meta.get(n, {}))
        if n in CORE:
            name, mid = CORE[n]
            info.update(name=name, url=NEXUS + str(mid))
        if not info.get("url") and n in self.links and "url" not in self.meta.get(n, {}):
            info["url"] = self.links[n]
        return info

    def title(self, n):
        return self.info(n).get("name") or pretty(n)

    def category(self, n):
        return self.info(n).get("category") or "Other"

    def group(self, n):
        """The person's own group for a mod, or nothing."""
        name = self.meta.get(n, {}).get("group")
        return name if isinstance(name, str) else ""

    def core_installed(self, n):
        return n in self.folders and not (n == "base" and self.missing_loader_files())

    def missing_loader_files(self):
        return [rel for rel in LOADER_FILES if not (self.game / rel).is_file()]

    def version(self, n):
        record = self.meta.get(n, {})
        local_version = version_text(record.get("version")) or self.declared.get(n, "")
        if local_version or record.get("version_source") == "Unversioned install":
            return local_version
        return version_text(self.versions.get(n, {}).get("version"))

    def on_nexus(self, n):
        """What the last update check found for a mod on the page it is linked to now.

        Before 1.19.2 the results did not say which page they were for. They count as not checked yet."""
        item = self.latest.get(n, {})
        return item if item.get("page") and item["page"] == nxid(self.info(n).get("url")) else {}

    def archive_version(self, name, archive):
        """Match a manually selected archive to a previously checked Nexus file."""
        item = self.on_nexus(name)
        if not item.get("file_id") or item.get("file_name") != archive.name:
            return None
        if not item.get("size_in_bytes") or archive.stat().st_size != item["size_in_bytes"]:
            return None
        if not (version := version_text(item.get("version"))):
            return None
        return {
            "version": version,
            "version_source": "Nexus filename and size",
            "timestamp": item.get("uploaded_timestamp", 0),
            "file_id": item["file_id"],
        }

    def keep_version(self, n):
        """Hammer's own manifest edits leave the installed release the same."""
        item = self.meta.get(n, {})
        if item.get("version_digest") and (digest := folder_digest(self.mods / n)):
            item.setdefault("installed_digest", item["version_digest"])  # An update still replaces the edit.
            item["version_digest"] = digest
            dump(self.root / "metadata.json", self.meta)

    def edited(self, n):
        """Whether files of a mod changed since Hammer installed it."""
        item = self.meta.get(n, {})
        installed = item.get("installed_digest") or item.get("version_digest")
        if not installed or n not in self.folders:
            return False
        return (now := folder_digest(self.folders[n])) is not None and now != installed

    def version_source(self, n):
        item = self.meta.get(n, {})
        if version_text(item.get("version")):
            return item.get("version_source") or (
                "Nexus download" if item.get("timestamp") else "Saved version"
            )
        if n in self.declared:
            return self.declared_sources[n]
        if self.version(n):
            return "Imported record"
        return ""

    def update(self, n):
        """Whether an update should be offered."""
        return self.newer(n) and not self.ignored(n)

    def ignored(self, n):
        """Why updates for a mod stay quiet: Pinned, Skipped or an empty string."""
        record = self.meta.get(n, {})
        if record.get("pinned"):
            return "Pinned"
        skipped = record.get("skipped")
        return "Skipped" if skipped and skipped == self.on_nexus(n).get("version") else ""

    def newer(self, n):
        if n in CORE and not self.core_installed(n):
            return False
        item = self.on_nexus(n)
        v = self.version(n)
        if (
            not item.get("version")
            or item.get("ambiguous")
            or not v
            or v.startswith("Local ")
            or item.get("version") == v
        ):
            return False
        record = self.meta.get(n, {})
        old = record.get("timestamp") if record.get("version") else self.versions.get(n, {}).get("timestamp")
        if old and item.get("uploaded_timestamp") and not self.declared.get(n) and n not in CORE:
            return item["uploaded_timestamp"] > old
        return release_order(str(item["version"])) > release_order(v)

    @property
    def ready(self):
        return (self.game / "binaries/Darktide.exe").is_file()

    @property
    def dirty(self):
        return self.initial != (self.order, self.enabled)

    @property
    def aml(self):
        return (
            any(n.lower() in ("aml", "aml_base", "auto_mod_loading") for n in self.folders)
            or any((self.mods / "base").glob("*auto*load*"))
            or "aml_hook_load_order" in read(self.mods / "base/mod_manager.lua")
        )

    @property
    def patched(self):
        db = self.game / "bundle/bundle_database.data"
        try:
            stat = db.stat()
        except OSError:
            return False
        # The database is about 17 MB, so only read it again after it changes.
        return contains_patch(db, stat.st_mtime_ns, stat.st_size, stat.st_ino)

    def scan(self):
        self.folders = {}
        self.broken = {}
        from manifest import parse

        self.constraints = {}
        self.declared = {}
        self.declared_sources = {}
        self.links = {}
        self.problems = []
        self.order = []
        self.enabled = set()
        self.lines = []
        self.order_comments = {}
        unmanaged = set()
        if self.mods.is_dir():
            for p in sorted(self.mods.iterdir(), key=lambda p: p.name.casefold()):
                n = p.name
                if not p.is_dir() or n.startswith("."):
                    continue
                if p.is_symlink() or not valid(n):
                    unmanaged.add(n)
                    self.problems.append(
                        Issue(
                            "Unmanaged",
                            n,
                            "This folder is a link. The game can load it, but Hammer leaves it alone."
                            if p.is_symlink()
                            else "Hammer cannot manage a folder with this name.",
                        )
                    )
                    continue
                f = p / (n + ".mod")
                if not f.is_file():
                    files = list(p.glob("*.mod")) or list(p.glob("*/*.mod"))
                    target = files[0].stem if len(files) == 1 and valid(files[0].stem) else ""
                    self.broken[n] = target
                    self.problems.append(
                        Issue(
                            "Folder",
                            n,
                            "Expected " + n + ".mod" + (f" • Found {target}.mod" if target else ""),
                            target,
                        )
                    )
                    continue
                self.folders[n] = p
                manifest = read(f)
                if mid := nxid(manifest):
                    self.links[n] = NEXUS + str(mid)
                if parsed := parse(manifest):
                    self.constraints[n] = parsed
                version, source = declared_version(p, manifest)
                if version:
                    self.declared[n] = version
                    self.declared_sources[n] = source
                item = self.meta.get(n, {})
                if item.get("version_digest") and folder_digest(p) != item["version_digest"]:
                    item.setdefault("installed_digest", item["version_digest"])
                    for k in VERSION_FIELDS:
                        item.pop(k, None)
        self.raw = self.orderfile.read_bytes() if self.orderfile.exists() else None
        self.saved_dirs = set(self.folders)
        seen = set()
        for line in (self.raw or b"").decode("utf-8-sig", "replace").splitlines():
            s = line.strip()
            on = not s.startswith("--")
            n = (s if on else s[2:]).split("--")[0].strip()
            # Lines Hammer does not manage stay exactly where they are.
            if not valid(n) or n in unmanaged or (not on and n not in self.folders and n not in self.broken):
                self.lines.append(line)
                continue
            if n.lower() in SYSTEM or n in seen:
                self.problems.append(
                    Issue("Order", n, "System or duplicate entry. Apply a clean order to omit it.")
                )
                continue
            seen.add(n)
            if n not in self.folders:
                self.problems.append(
                    Issue("Missing", n, "No matching installed folder. Apply a clean order to omit it.")
                )
                continue
            self.order.append(n)
            entry = s if on else s[2:].lstrip()
            if "--" in entry:
                self.order_comments[n] = entry[len(n) :]
            self.lines.append(None)
            if on:
                self.enabled.add(n)
        self.order.extend(n for n in self.folders if n.lower() not in SYSTEM and n not in seen)
        self.initial = (self.order.copy(), self.enabled.copy())
        self.seen_state = self.disk_state()

    def disk_state(self):
        """Cheap fingerprint of the installed setup, used to notice changes made outside Hammer."""

        def modified(path):
            try:
                return os.stat(path).st_mtime_ns
            except OSError:
                return 0

        mods = str(self.mods)
        try:
            names = sorted(e.name for e in os.scandir(mods) if e.is_dir() and not e.name.startswith("."))
            order = self.orderfile.read_bytes() if self.orderfile.exists() else None
        except OSError:
            return None
        return order, [(n, modified(f"{mods}/{n}/{n}.mod"), modified(f"{mods}/{n}/info.json")) for n in names]

    def modified(self, n):
        """When a mod's folder last changed. It may have been deleted since the last look."""
        try:
            return self.folders[n].stat().st_mtime
        except OSError:
            return 0

    def changed_outside(self):
        return self.ready and self.disk_state() != self.seen_state

    def check(self):
        if not self.ready:
            raise ValueError(NO_GAME)
        if self.mods.is_symlink() or self.orderfile.is_symlink():
            raise ValueError("Linked mods folder or load order. Choose a regular installation.")
        if (self.orderfile.read_bytes() if self.orderfile.exists() else None) != self.raw:
            raise ValueError("Load order changed outside Hammer. Refresh to review it before writing.")
        current = (
            {
                p.name
                for p in self.mods.iterdir()
                if valid(p.name) and not p.is_symlink() and (p / (p.name + ".mod")).is_file()
            }
            if self.mods.exists()
            else set()
        )
        if current != self.saved_dirs:
            raise ValueError("Installed folders changed. Refresh and try again.")

    def render(self, order, enabled):
        if len(set(order)) != len(order) or any(not valid(n) or n.lower() in SYSTEM for n in order):
            raise ValueError("Invalid load order")
        values = iter([("" if n in enabled else "-- ") + n + self.order_comments.get(n, "") for n in order])
        lines = [next(values, "") if s is None else s for s in self.lines]
        lines.extend(values)
        original = self.raw or b""
        bom = "\ufeff" if original.startswith(b"\xef\xbb\xbf") else ""
        return bom + ("\r\n" if b"\r\n" in original else "\n").join(lines + [""])

    def prepare_order(self):
        """Check the proposed order and keep the previous one before replacing it."""
        self.check()
        if set(self.order) != self.saved_dirs - SYSTEM:
            raise ValueError("Order does not match installed folders.")
        if self.raw is not None:
            atomic(self.root / "orders" / (stamp() + ".txt"), self.raw)
        return self.render(self.order, self.enabled).encode()

    def apply(self):
        atomic(self.orderfile, self.prepare_order())
        self.log("Mods", self.describe_changes())
        self.scan()

    def pending(self):
        """What is not applied yet, in a few words."""
        order, enabled = self.initial
        counts = [
            (len(self.enabled - enabled), "turned on"),
            (len(enabled - self.enabled), "turned off"),
            (len(displaced(order, self.order)), "moved"),
        ]
        return ", ".join(f"{n} {what}" for n, what in counts if n)

    def describe_changes(self):
        """What saving the load order changes."""
        order, enabled = self.initial
        on = [self.title(n) for n in self.order if n in self.enabled - enabled]
        off = [self.title(n) for n in self.order if n in enabled - self.enabled]
        parts = ["Saved load order"]
        if on:
            parts.append("Enabled " + journal.names(on))
        if off:
            parts.append("Disabled " + journal.names(off))
        if order != self.order:
            parts.append("Moved " + journal.names(self.title(n) for n in displaced(order, self.order)))
        return "   ·   ".join(parts)

    def edges(self, constraints=None):
        if constraints is None:
            constraints = self.constraints
        for n, rules in constraints.items():
            for a in rules.get("require", []):
                yield a, n, self.info(a).get("url", "")
            for a in rules.get("load_after", []):
                yield a, n, None
            for b in rules.get("load_before", []):
                yield n, b, None
        for dep in self.rules.get("dependencies", []):
            for n in dep["dependents"]:
                yield dep["required"], n, dep.get("url") or self.info(dep["required"]).get("url", "")
        for pair in self.rules.get("load_order", []):
            for n in pair["after"]:
                yield pair["before"], n, None

    def with_new(self, order, incoming):
        """The order with new mods in it: before the first mod that has to load after them, or at the end.
        What a new mod needs moves up in front of it when it comes later.
        Returns the installed mods that moved as well."""
        from manifest import parse

        order = list(order)
        new = [n for n in incoming if n not in order]
        if not new:
            return order, []
        # An update in the same batch can add or drop a requirement for a new mod.
        constraints = self.constraints.copy()
        for n, folder in incoming.items():
            constraints[n] = parse(read(folder / (n + ".mod"))) or {}
        later, earlier = {}, {}
        for a, b, _ in self.edges(constraints):
            later.setdefault(a, set()).add(b)
            earlier.setdefault(b, set()).add(a)
        for n in new:
            order.insert(next((i for i, x in enumerate(order) if x in later.get(n, ())), len(order)), n)

        moved = []

        def pull(n, path):
            for a in [x for x in order[order.index(n) + 1 :] if x in earlier.get(n, ())]:
                # Mods that need each other stay as they are, and another one can have moved this one already.
                if a not in path and order.index(a) > order.index(n):
                    order.remove(a)
                    order.insert(order.index(n), a)
                    moved.append(a)
                    pull(a, {*path, a})

        for n in new:
            pull(n, {n})
        return order, [n for n in order if n in moved and n not in new]

    def sorted_order(self):
        """Mods in the sort order file first, in its order, then the rest as they are. Rules and .mod
        files then move a mod only as far as they require."""
        rank = {n: i for i, n in enumerate(self.sort_list)}
        todo = sorted(self.order, key=lambda n: rank.get(n, len(rank)))
        pred = {n: set() for n in todo}
        for a, b, _ in self.edges():
            if a in pred and b in pred:
                pred[b].add(a)
        place = {n: i for i, n in enumerate(todo)}
        result, done = [], set()

        def add(n, path):
            # A mod that must come later pulls what it needs up in front of itself.
            if n in done:
                return
            if n in path:
                raise ValueError("Circular sorting rules involving " + ", ".join(path))
            for p in sorted(pred[n], key=place.get):
                add(p, [*path, n])
            done.add(n)
            result.append(n)

        for n in todo:
            add(n, [])
        return result

    def issue_ignored(self, issue):
        return issue.kind in IGNORABLE and issue_key(issue) in self.config.get("ignored_issues", [])

    def active_issues(self):
        return [i for i in self.issues() if not self.issue_ignored(i)]

    def issues(self):
        issues = self.problems.copy()
        if self.aml:
            issues.append(
                Issue(
                    "AML",
                    "AML_base",
                    "Auto Mod Loading can override the order. Edit individual .mod files in Installed.",
                )
            )
        for n in SYSTEM if self.ready else ():  # Without a game folder there is nothing to look at.
            if n not in self.folders:
                issues.append(Issue("Core", n, "Install the required component in Game tools."))
            elif not self.core_installed(n):
                missing = " and ".join(self.missing_loader_files())
                issues.append(Issue("Core", n, f"No {missing}. Install the loader again in Game tools."))
        for n in self.rules.get("obsolete_mods", []):
            if n in self.folders:
                issues.append(
                    Issue("Obsolete", n, "Marked obsolete in your rules. Check for a maintained version.")
                )
        for i in self.rules.get("incompatible_pairs", []):
            a, b = i["mod1"], i["mod2"]
            if {a, b} <= self.enabled:
                issues.append(
                    Issue(
                        "Conflict",
                        a,
                        f"Conflicts with {self.title(b)}. Choose one.",
                        b,
                    )
                )
        for a, b, url in self.edges():
            if b not in self.enabled:
                continue
            if a not in self.enabled and url is not None and a not in SYSTEM:
                issues.append(Issue("Dependency", b, "Requires " + self.title(a), a, url))
            elif a in self.enabled and self.order.index(a) > self.order.index(b):
                issues.append(Issue("Priority", b, "Load after " + self.title(a), a))
        return list({(i.kind, i.name, i.target): i for i in issues}.values())


def stamp():
    from datetime import datetime

    return datetime.now().astimezone().strftime("%Y-%m-%d %H.%M.%S.%f")
