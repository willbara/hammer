# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded archive extraction, file transactions, profiles and recovery."""

import ctypes as ct
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zlib import crc32

import journal
from desktop import host_env
from library import (
    CORE,
    GLOBAL,
    NEXUS,
    ORDER,
    PLUGIN_PATHS,
    SNAPSHOT_PATHS,
    SYSTEM,
    VERSION_FIELDS,
    atomic,
    dump,
    folder_digest,
    nxid,
    read,
    sort_names,
    stamp,
    valid,
)

MAX_BYTES = 2 * 1024**3
MAX_FILES = 50000
GAME_SETTINGS = "game-settings.config"
MOD_SETTINGS = "hammer-mod-settings.sjson"
SOURCES = "hammer-sources.json"


def mod_settings_span(text):
    """The lines of the top-level mods_settings block in user_settings.config, as a slice of the text."""
    start = depth = None
    position = 0
    for line in text.splitlines(keepends=True):
        if start is None:
            if re.fullmatch(r"mods_settings\s*=\s*\{\s*", line):
                start, depth = position, 1
        else:
            plain = re.sub(r'"(?:[^"\\]|\\.)*"', "", line)
            depth += plain.count("{") + plain.count("[") - plain.count("}") - plain.count("]")
            if depth <= 0:
                return start, position + len(line)
        position += len(line)
    return None


def mod_settings_block(text):
    span = mod_settings_span(text)
    return text[span[0] : span[1]] if span else None


def without_mod(text, name):
    """The settings without what one mod saved. The mod framework fills in its defaults at the next start."""
    if not (span := mod_settings_span(text)):
        return text
    kept, depth, inside = [], 0, False
    for line in text[span[0] : span[1]].splitlines(keepends=True):
        entry = re.match(r'\s*"?([^"=]+?)"?\s*=\s*\{', line) if depth == 1 else None
        inside = inside or bool(entry and entry[1].casefold() == name.casefold())
        plain = re.sub(r'"(?:[^"\\]|\\.)*"', "", line)
        depth += plain.count("{") + plain.count("[") - plain.count("}") - plain.count("]")
        if not inside:
            kept.append(line)
        elif depth <= 1:
            inside = False
    return text[: span[0]] + "".join(kept) + text[span[1] :]


def with_mod_settings(text, block):
    """The settings with another profile's mod options. The game's own settings stay as they are."""
    if not block.endswith("\n"):
        block += "\n"
    if span := mod_settings_span(text):
        return text[: span[0]] + block + text[span[1] :]
    newline = "" if not text or text.endswith("\n") else "\n"
    return text + newline + block


def saved_mod_settings(path):
    with zipfile.ZipFile(path) as z:
        if not (entry := entries(z).get(MOD_SETTINGS)):
            return None
        block = z.read(entry).decode("utf-8")
    if mod_settings_block(block) != block:
        raise ValueError("The profile's mod settings are damaged.")
    return block


def destination(root, name):
    parts = name.replace("\\", "/").rstrip("/").split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if not parts or any(x in ("", ".", "..") or ":" in x or "\x00" in x for x in parts):
        raise ValueError("Unsafe archive path: " + name)
    return root.joinpath(*parts)


def portable(name):
    """Older archives store names in a local code page. Keep them valid for later snapshots."""
    raw = os.fsencode(name)
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return raw.decode("cp437")


@contextmanager
def opened(src):
    """A ZIP, RAR or 7z in libarchive, as (the archive, its functions, a check for their results)."""
    lib = ct.CDLL("libarchive.so.13")
    ptr, num, string = ct.c_void_p, ct.c_int, ct.c_char_p

    def api(name, result=num, *args):
        fn = getattr(lib, "archive_" + name)
        fn.restype = result
        fn.argtypes = [ptr, *args]
        return fn

    new = lib.archive_read_new
    new.restype = ptr
    obj = new()

    def checked(code):
        if code < 0:
            raise ValueError(
                (api("error_string", string)(obj) or b"Cannot read archive").decode(errors="replace")
            )
        return code

    try:
        checked(api("read_support_filter_all")(obj))
        for fmt in ("zip", "7zip", "rar", "rar5", "tar"):
            if hasattr(lib, "archive_read_support_format_" + fmt):  # libarchive before 3.4 has no rar5.
                api("read_support_format_" + fmt)(obj)
        checked(api("read_open_filename", num, string, ct.c_size_t)(obj, os.fsencode(src), 65536))
        yield obj, api, checked
    finally:
        api("read_free")(obj)


def names_in(src):
    """The file names in an archive, without unpacking it."""
    ptr = ct.c_void_p
    with opened(src) as (obj, api, checked):
        head, entry = api("read_next_header", ct.c_int, ct.POINTER(ptr)), ptr()
        path = api("entry_pathname", ct.c_char_p)
        for _ in range(MAX_FILES):
            if checked(head(obj, ct.byref(entry))) == 1:
                return
            yield portable(path(entry) or b"").replace("\\", "/")


def extract(src, root):
    """Unpack an archive. Never invoke archive-supplied paths."""
    ptr, num, string = ct.c_void_p, ct.c_int, ct.c_char_p
    with opened(src) as (obj, api, checked):
        head = api("read_next_header", num, ct.POINTER(ptr))
        entry = ptr()
        total = 0
        buf = ct.create_string_buffer(131072)
        get = api("read_data", ct.c_ssize_t, ptr, ct.c_size_t)
        for i in range(MAX_FILES):
            if checked(head(obj, ct.byref(entry))) == 1:
                return
            name = portable(api("entry_pathname", string)(entry) or b"")
            kind = api("entry_filetype")(entry)
            if kind == stat.S_IFDIR:
                continue
            if kind != stat.S_IFREG or api("entry_hardlink", string)(entry):
                raise ValueError("Only regular files can be installed.")
            path = destination(root, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                while size := checked(get(obj, buf, len(buf))):
                    total += size
                    if total > MAX_BYTES:
                        raise ValueError("Archive exceeds 2 GiB.")
                    out.write(buf.raw[:size])
        raise ValueError("Too many files in archive")


def entries(z):
    """The entries of a snapshot by their path in the game folder.

    A ZIP made by hand can hold everything inside another folder, or only what belongs in the mods folder."""
    found = {}
    for entry in z.infolist():
        name = entry.filename.replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        found[name] = entry
    orders = [n for n in found if n.rsplit("/", 1)[-1] == ORDER]
    if "mods/" + ORDER in found or len(orders) != 1:
        return found
    mods = orders[0].removesuffix(ORDER)
    around = mods[: mods.rstrip("/").rfind("/") + 1]
    result = {n.removeprefix(around): e for n, e in found.items() if mods and n.startswith(around)}
    return result | {"mods/" + n.removeprefix(mods): e for n, e in found.items() if n.startswith(mods)}


def contents(src):
    """The mods in a snapshot with their versions."""
    with zipfile.ZipFile(src) as z:
        inside = entries(z)
        try:
            versions = json.loads(z.read(inside["hammer-versions.json"]))
        except (KeyError, ValueError):
            versions = {}
    if not isinstance(versions, dict):
        versions = {}
    mods = [
        Path(s).stem for s in inside if s.endswith(".mod") and s.count("/") == 2 and s.startswith("mods/")
    ]
    return {
        n: str(versions.get(n) or "") for n in sorted(mods, key=str.casefold) if f"mods/{n}/{n}.mod" in inside
    }


def broken_in(src):
    """Folders in a snapshot without a .mod file of their own name. Removing one from Issues saves it."""
    with zipfile.ZipFile(src) as z:
        parts = [s.split("/") for s in entries(z)]
    return {p[1] for p in parts if len(p) > 2 and p[0] == "mods" and valid(p[1])} - contents(src).keys()


def different_files(lib, src, mods):
    """Compare local files with the ZIP directory, including edits without a version change."""
    with zipfile.ZipFile(src) as z:
        saved = {}
        for name, entry in entries(z).items():
            parts = name.split("/", 2)
            if len(parts) == 3 and parts[0] == "mods" and parts[1] in mods and not entry.is_dir():
                saved.setdefault(parts[1], {})[parts[2]] = (entry.file_size, entry.CRC)

    def matches(folder, files):
        for path in walk(folder):
            name = path.relative_to(folder).as_posix()
            if name not in files or not same_file(path, *files.pop(name)):
                return False
        return not files

    return {n for n in mods if not matches(lib.folders[n], saved.get(n, {}))}


def same_file(path, size, checksum):
    """Whether a file has the size and checksum from a ZIP directory."""
    if path.stat().st_size != size:
        return False
    found = 0
    with path.open("rb") as stream:
        while chunk := stream.read(256 * 1024):
            found = crc32(chunk, found)
    return found == checksum


def different_game_files(lib, src):
    """The loader files, patch tool and autopatcher that restoring this ZIP adds or replaces."""
    with zipfile.ZipFile(src) as z:
        saved = {n: e for n, e in entries(z).items() if n in SNAPSHOT_PATHS}
    return [
        rel
        for rel in SNAPSHOT_PATHS
        if (entry := saved.get(rel))
        and not ((live := lib.game / rel).is_file() and same_file(live, entry.file_size, entry.CRC))
    ]


def sources(raw):
    """Saved Nexus page and file IDs. Older backups have neither."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        n: pair
        for n, pair in data.items()
        if isinstance(pair, list) and len(pair) == 2 and all(type(v) is int and 0 <= v < 10**10 for v in pair)
    }


def saved_order(src):
    with zipfile.ZipFile(src) as z:
        return z.read(entries(z)["mods/" + ORDER])


def listed_in(src):
    """The load order of a snapshot as {mod: whether it was on}. Comments can look like mods that were off."""
    lines = (s.strip() for s in saved_order(src).decode("utf-8-sig", "replace").splitlines())
    return {s.removeprefix("--").split("--")[0].strip(): not s.startswith("--") for s in lines if s}


def enabled_in(src):
    """The mods that were on in a snapshot."""
    return {n for n, on in listed_in(src).items() if on}


def take(src, name, root):
    """Unpack one folder from a snapshot and return where it is."""
    with zipfile.ZipFile(src) as z:
        for item in z.infolist():
            if item.filename.startswith(f"mods/{name}/"):
                path = destination(root, item.filename)
                if item.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(item) as data, path.open("xb") as out:
                    shutil.copyfileobj(data, out)
    folder = root / "mods" / name
    if not folder.is_dir():
        raise ValueError(f"{Path(src).name} does not contain {name}")
    return folder


def regular(path):
    if path.is_symlink() or not (path.is_dir() or path.is_file()):
        raise ValueError("Unsupported link or special file: " + str(path))


def walk(root):
    regular(root)
    for path in root.rglob("*"):
        regular(path)
        if path.is_file():
            yield path


class TooLarge(ValueError):
    """More than Hammer could restore again."""


def pack(lib, dest, extras=(), settings=False, mod_settings=False):
    lib.check()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        temp = Path(td) / "snapshot.zip"
        total = count = 0
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=2, strict_timestamps=False) as z:

            def note(size=0):
                """Count everything that goes in, as unpacking does too."""
                nonlocal total, count
                total += size
                count += 1
                if count >= MAX_FILES or total > MAX_BYTES:
                    raise TooLarge(
                        f"Your mods are too large to back up. The limit is {MAX_BYTES // 1024**3} GiB "
                        f"or {MAX_FILES:,} files."
                    )

            def add(path, key):
                note(path.stat().st_size)
                z.write(path, portable(key))

            def write(key, data):
                data = data if isinstance(data, bytes) else data.encode()
                note(len(data))
                z.writestr(key, data)

            for n in [*lib.folders, *extras]:
                for path in walk(lib.mods / n):
                    add(path, path.relative_to(lib.game))
            for n in extras:
                note()
                z.mkdir(portable(f"mods/{n}"))  # Also when it is empty.
            for rel in SNAPSHOT_PATHS:
                p = lib.game / rel
                if p.is_file():
                    safe_parent(lib, p)
                    add(p, rel)
            write("mods/" + ORDER, lib.raw if lib.raw is not None else lib.render(lib.order, lib.enabled))
            write("hammer-versions.json", json.dumps({n: lib.version(n) for n in lib.folders}))
            write(
                SOURCES,
                json.dumps(
                    {
                        n: [nxid(lib.info(n).get("url")) or 0, lib.meta.get(n, {}).get("file_id") or 0]
                        for n in lib.folders
                    }
                ),
            )
            if settings and lib.settings.is_file():
                add(lib.settings, GAME_SETTINGS)
            if mod_settings and lib.settings.is_file():
                block = mod_settings_block(lib.settings.read_bytes().decode("utf-8-sig", "replace"))
                if block:
                    write(MOD_SETTINGS, block)
        temp.replace(dest)
    return dest


def backup(lib, reason="Manual", extras=()):
    path = pack(
        lib,
        lib.root / "backups" / (stamp() + " " + reason + ".zip"),
        extras,
        lib.pref("backup_settings"),
    )
    lib.log(
        "Backups", f"Saved backup “{snapshot_name(path, lib)}”   ·   {path.stat().st_size / 1048576:.1f} MB"
    )
    if not manual(path):
        prune(lib)
    return path


@contextmanager
def keeping(lib):
    """Delete no old backups until everything inside has worked. A change that fails may still need one."""
    if lib.keeping:
        yield
        return
    lib.keeping, lib.due = True, False
    try:
        yield
    finally:
        lib.keeping = False
    if lib.due:
        prune(lib)


def manual(path):
    """Whether someone made or named this snapshot. Those are never deleted automatically."""
    return bool(re.match(r"\S+ \S+ Manual( |$)", path.stem))


# What automatic snapshots are called. The first word of their file name also says which setting they follow.
BEFORE = {
    "Restore mod": "restoring",
    "Install": "installing",
    "Update": "updating",
    "Removal": "removing",
    "Repair": "repairing",
    "Replacement": "repairing",
    "Go back": "going back",
    "Downgrade": "downgrading",
    "Restore": "a restore",
    "Undo": "an undo",
    "Launch": "a modded launch",
    "Manifest": "editing a .mod file",
    "Patcher": "installing the patch tool",
}


def snapshot_name(path, lib):
    """What a snapshot is called, without its time."""
    reason = path.stem.split(" ", 2)[-1]
    if manual(path):
        return reason.removeprefix("Manual ") or reason
    start = next((s for s in BEFORE if f"{reason} ".startswith(s + " ")), "")
    if not start:
        return reason
    what = reason.removeprefix(start).strip()
    if what and not re.fullmatch(r"\d+ mods", what):
        what = lib.title(what)
    return f"Before {BEFORE[start]} {what}".strip()


def manual_reason(name):
    """The reason to save a snapshot under, with the name someone gave it."""
    name = " ".join(name.split())
    if name and (not valid(name) or len(name) > 80):
        raise ValueError('A name can be 80 characters long, without any of \\ / : * ? " < > |')
    return f"Manual {name}".strip()


def rename_snapshot(path, name):
    """Name a snapshot. An automatic one becomes one to keep."""
    day, clock = path.stem.split(" ", 2)[:2]
    target = path.with_name(f"{day} {clock} {manual_reason(name)}.zip")
    if target != path and target.exists():
        raise ValueError("A backup with that name already exists.")
    return path.rename(target)


def prune(lib):
    """Delete the oldest automatic snapshots beyond the chosen number or size, if any. The newest always stays."""
    if lib.keeping:
        lib.due = True
        return
    files = sorted((lib.root / "backups").glob("*.zip"), reverse=True)
    limit, size = lib.pref("limit") if lib.pref("limit_backups") else 0, lib.pref("backup_size") * 1024**2
    total = 0
    for i, f in enumerate(p for p in files if not manual(p)):
        total += f.stat().st_size
        if i and ((limit and i >= limit) or (size and total > size)):
            try:
                f.unlink()
            except OSError as error:  # The change itself has worked, so this is no reason to stop.
                lib.log("Problems", f"Could not delete an old backup   ·   {error}")
                continue
            lib.log("Backups", f"Deleted the old automatic backup “{snapshot_name(f, lib)}”")


# Each automatic snapshot that can be turned off. Restoring and switching profiles always saves one.
TRIGGERS = {
    "Install": "backup_install",
    "Update": "backup_install",
    "Patcher": "backup_install",
    "Removal": "backup_remove",
    "Repair": "backup_remove",
    "Manifest": "backup_edit",
    "Launch": "backup_launch",
}


def wanted(lib, reason):
    key = TRIGGERS.get(reason.split(" ")[0])
    return lib.pref(key) if key else True


def automatic(lib, reason, extras=()):
    if not wanted(lib, reason):
        return None
    try:
        return backup(lib, reason, extras)
    except TooLarge as error:
        if reason.split(" ")[0] not in TRIGGERS:
            raise
        raise TooLarge(f"{error} To go on without one, turn off this automatic backup in Backups.") from None


def fingerprint(lib):
    """Changes whenever a mod file or the load order does."""
    digest = sha256(lib.raw or b"")
    for n in sorted(lib.folders):
        for path in sorted(walk(lib.folders[n])):
            stat = path.stat()
            digest.update(
                f"{path.relative_to(lib.mods)}|{stat.st_size}|{stat.st_mtime_ns}\n".encode(errors="replace")
            )
    return digest.hexdigest()


def before_launch(lib):
    """Save a snapshot when the setup changed since the last one made here."""
    if not lib.pref("backup_launch"):
        return None
    state = fingerprint(lib)
    if state == lib.config.get("launch_state"):
        return None
    path = automatic(lib, "Launch")
    lib.config["launch_state"] = state
    lib.save()
    return path


def saved_settings(path):
    """The game settings inside a snapshot, if it has them."""
    with zipfile.ZipFile(path) as z:
        return z.read(GAME_SETTINGS) if GAME_SETTINGS in z.namelist() else None


def safe_parent(lib, path):
    path.relative_to(lib.game)
    if path.is_symlink() or any(
        p.is_symlink() for p in path.parents if p != lib.game and lib.game in p.parents
    ):
        raise ValueError("Linked destination: " + str(path))


@contextmanager
def transaction(lib, mapping):
    """Stage all copies before swapping. An error inside puts the old files back."""
    lib.check()
    with tempfile.TemporaryDirectory(prefix=".hammer-", dir=lib.game, ignore_cleanup_errors=True) as td:
        stage = Path(td)
        moves = []
        for i, (dst, src) in enumerate(mapping.items()):
            safe_parent(lib, dst)
            tmp = stage / str(i)
            if isinstance(src, bytes):
                tmp.write_bytes(src)
            elif src is not None:
                regular(src)
                if src.is_dir():
                    list(walk(src))
                    shutil.copytree(src, tmp)
                else:
                    shutil.copy2(src, tmp)
            if tmp.exists() and dst.name in ("dtkit-patch", "handle_darktide_mods.sh"):
                tmp.chmod(0o755)
            moves.append((dst, tmp, stage / ("old" + str(i))))
        undo = []
        lib.check()
        try:
            for dst, tmp, old in moves:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists():
                    dst.rename(old)
                undo.append((dst, old))
                if tmp.exists():
                    tmp.rename(dst)
            yield
        except BaseException:
            for dst, old in reversed(undo):
                if dst.is_dir():
                    shutil.rmtree(dst)
                else:
                    dst.unlink(missing_ok=True)
                if old.exists():
                    old.rename(dst)
            raise


class Plan:
    def __init__(self):
        self.mods = {}
        self.sources = {}
        self.files = {}
        self.sorting = None

    def use_sort(self, path):
        if not sort_names(read(path)):
            raise ValueError(path.name + " lists no mod folders.")
        self.sorting = path

    def add(self, root):
        regular(root)
        before = len(self.mods) + len(self.files) + bool(self.sorting)
        files = list(walk(root))
        for p in files:
            if p.suffix == ".mod":
                n = p.stem
                if not valid(n) or n.lower() in SYSTEM and n not in SYSTEM:
                    raise ValueError("Invalid mod name: " + n)
                if n.casefold() in {x.casefold() for x in self.mods}:
                    raise ValueError("Duplicate mod: " + n)
                if any(s.parent == p.parent and s != p and s.suffix == ".mod" for s in files):
                    raise ValueError("Multiple manifests in one folder.")
                self.mods[n] = p.parent
            for rel in GLOBAL:
                if p.as_posix().endswith("/" + rel):
                    self.files[rel] = p
        # Sort order packs often ship one file per language. English is the usual default.
        sorts = sorted(
            (p for p in files if p.name.casefold().endswith("sort_order.txt")), key=lambda p: p.name
        )
        if sorts:
            self.use_sort(next((p for p in sorts if p.name.casefold() == "english_sort_order.txt"), sorts[0]))
        if len(self.mods) + len(self.files) + bool(self.sorting) == before:
            raise ValueError("No Darktide .mod manifests, loader files or sort order files found.")

    def merge(self, other):
        """Add everything from another plan, or nothing when both contain the same mod."""
        mine = {n.casefold() for n in self.mods}
        for n in other.mods:
            if n.casefold() in mine:
                raise ValueError("Duplicate mod: " + n)
        self.mods.update(other.mods)
        self.files.update(other.files)
        self.sorting = other.sorting or self.sorting

    def install(
        self, lib, remove=(), restore=None, reason="Install", versions=None, activate=None, commit=None
    ):
        """Put the planned mods and files in place. Returns the snapshot that was made first, if any.

        commit writes what belongs to the same change, as its last step. When it fails, nothing changes."""

        def finish():
            if commit:
                commit()
            if self.sorting:
                lib.set_sort_file(read(self.sorting), self.sorting.name)

        with keeping(lib):
            saved = self.place(lib, set(remove), restore, reason, versions, activate, finish)
            if self.sorting:
                lib.log("Mods", "Set the sort order file to " + self.sorting.name)
        return saved

    def place(self, lib, remove, restore, reason, versions, activate, commit):
        if activate is None:
            activate = lib.pref("activate")
        if not remove <= set(lib.folders) | set(lib.broken):
            raise ValueError("Unknown folder")
        if remove.intersection(SYSTEM):
            raise ValueError("Core components cannot be removed here.")
        for n in self.mods:
            if (lib.mods / n).exists() and n not in lib.folders and n not in remove:
                raise ValueError("Unmanaged folder already exists: " + n)
        if self.mods or self.files or remove or restore is not None:
            changed = sorted({*self.mods, *remove}) if restore is None else []
            if reason == "Install" and len(changed) == 1 and changed[0] in lib.folders:
                reason = "Update"
            if changed:
                reason += " " + (changed[0] if len(changed) == 1 else f"{len(changed)} mods")
            saved = automatic(lib, reason, remove.intersection(lib.broken))
            mapping, moved = {lib.mods / n: None for n in remove}, []
            mapping.update({lib.mods / n: p for n, p in self.mods.items()})
            for rel, p in self.files.items():
                base = rel.removesuffix(".disabled")
                if base in PLUGIN_PATHS:
                    disabled = base + ".disabled"
                    both = base in self.files and disabled in self.files
                    if both and restore is None:
                        raise ValueError("Both enabled and disabled copies of the autopatcher are present.")
                    if restore is not None:  # Exactly as it was, also when that was both.
                        alternate = lib.game / (disabled if rel == base else base)
                        if alternate.is_file() and not both:
                            mapping[alternate] = None
                    elif (lib.game / disabled).is_file():
                        rel = disabled
                mapping[lib.game / rel] = p
            if restore is not None:
                raw = restore
            else:
                incoming = {
                    n: p for n, p in self.mods.items() if n not in SYSTEM and (p / (n + ".mod")).is_file()
                }
                enabled = lib.enabled - remove
                if activate:
                    enabled.update(incoming.keys() - lib.order)
                order, moved = lib.with_new([n for n in lib.order if n not in remove], incoming)
                raw = lib.render(order, enabled).encode()
            mapping[lib.orderfile] = raw
            record = lib.root / "metadata.json"
            meta, written = deepcopy(lib.meta), record.read_bytes() if record.is_file() else None
            swapped = False
            try:
                with transaction(lib, mapping):
                    swapped = True
                    lib.scan()
                    if lib.orderfile.read_bytes() != raw:
                        raise OSError("Failed to verify saved order")
                    self.describe(lib, remove, versions)
                    dump(record, lib.meta)
                    commit()
            except BaseException:
                if swapped:
                    lib.meta = meta
                    lib.scan()
                    if written is None:
                        record.unlink(missing_ok=True)
                    elif record.read_bytes() != written:
                        atomic(record, written)
                raise
            if moved:
                titles = journal.names(map(lib.title, moved))
                lib.log("Mods", f"Moved {titles} in front of the mods that need them")
            return saved
        commit()  # A standalone sort order has no game files to swap.
        return None

    def describe(self, lib, remove, versions):
        """Note where the new files come from in the mods' records."""
        for n in set(self.mods) | remove:
            item = lib.meta.setdefault(n, {})
            for k in VERSION_FIELDS:
                item.pop(k, None)
            if versions and versions.get(n):
                item["version"] = versions[n]
                item["version_source"] = "Snapshot"
            elif n in self.mods:
                item["version_source"] = "Unversioned install"
            # What the mod looked like when it was installed, to notice edits before an update.
            item.pop("installed_digest", None)
            item.pop("installed_at", None)
            if n in self.mods:
                item["installed_at"] = time.time()
                item["installed_digest"] = digest = folder_digest(lib.mods / n)
                if item.get("version") and digest:
                    item["version_digest"] = digest
                mid, fid = self.sources.get(n, (0, 0))
                if fid and mid:
                    # These files were downloaded from that page, whatever the mod was linked to since.
                    if mid != nxid(lib.info(n).get("url")):
                        item["url"] = NEXUS + str(mid)
                        item.pop("nexus_picture_url", None)
                    item["file_id"] = fid


def restore(lib, src, only=None, commit=None):
    with tempfile.TemporaryDirectory() as td:
        # One level down, as a ZIP without a folder around its mods is read from there on.
        root = Path(td) / "files"
        extract(src, root)
        order = root / "mods" / ORDER
        if not order.exists():
            candidates = list(root.rglob(ORDER))
            if len(candidates) != 1:
                raise ValueError("Expected a profile with mods/mod_load_order.txt.")
            order = candidates[0]
            root = order.parent.parent
        plan = Plan()
        # Hammer's own backups can hold folders without a matching .mod file, or no mods at all yet.
        own = Path(src).parent == lib.root / "backups"
        if own:
            for n in broken_in(src):  # Unpacking leaves out the empty ones.
                (order.parent / n).mkdir(exist_ok=True)
        for path in order.parent.iterdir():
            if path.is_dir() and valid(path.name) and (own or (path / (path.name + ".mod")).is_file()):
                plan.mods[path.name] = path
        recorded = read(root / "hammer-versions.json")
        versions = json.loads(recorded or "{}")
        plan.sources = sources(read(root / SOURCES, "{}"))
        if not isinstance(versions, dict) or not all(isinstance(v, str) for v in versions.values()):
            raise ValueError("Invalid version data")
        # Hammer notes that a profile has no mods. Any other ZIP without mods is damaged or not a profile.
        if not plan.mods and not own and (versions or not recorded):
            raise ValueError("This archive contains no restorable mod folders.")
        if only:
            if only not in plan.mods:
                raise ValueError("This backup does not contain " + only)
            plan.mods = {only: plan.mods[only]}
            broken = plan.mods.keys() & lib.broken.keys()
            plan.install(lib, broken, reason="Restore mod", versions=versions, commit=commit)
        else:
            for rel in SNAPSHOT_PATHS:
                if (root / rel).is_file():
                    plan.files[rel] = root / rel
            if any(n.lower() in SYSTEM and n not in SYSTEM for n in plan.mods):
                raise ValueError("Invalid core folder")
            remove = (set(lib.order) - set(plan.mods)) | (plan.mods.keys() & lib.broken.keys())
            plan.install(lib, remove, order.read_bytes(), "Restore", versions, commit=commit)


def patch(lib, enable):
    lib.check()
    if enable and (
        missing := [name for n, (name, _) in CORE.items() if n not in lib.folders]
        + lib.missing_loader_files()
    ):
        raise ValueError(
            f"Install the loader and framework in Game tools first. Missing: {', '.join(missing)}."
        )
    if lib.patched == enable:
        return
    exe = lib.game / "tools/dtkit-patch"
    db = lib.game / "bundle/bundle_database.data"
    safe_parent(lib, exe)
    safe_parent(lib, db)
    if not exe.is_file() or not db.exists():
        raise ValueError("Install the Linux dtkit-patch tool and verify the game files first.")

    env = host_env()
    with tempfile.TemporaryDirectory(dir=lib.game) as temp:
        stage = Path(temp) / "bundle"
        stage.mkdir()
        old = db.read_bytes()
        copy = stage / db.name
        copy.write_bytes(old)
        bak = db.with_suffix(".data.bak")
        safe_parent(lib, bak)
        if not enable:
            if not bak.exists():
                raise ValueError("The loader backup bundle_database.data.bak is missing.")
            shutil.copy2(bak, stage / bak.name)
        result = subprocess.run(
            [exe, "--patch" if enable else "--unpatch", "bundle"],
            cwd=temp,
            check=False,
            capture_output=True,
            text=True,
            timeout=45,
            env=env,
        )
        from library import PATCH

        new = copy.read_bytes()
        if result.returncode or (PATCH.encode() in new) != enable or abs(len(new) - len(old)) > 4096:
            raise ValueError("Patcher failed. " + (result.stderr or result.stdout)[-500:])
        if db.read_bytes() != old:
            raise ValueError("Game database changed during patching.")
        atomic(lib.root / "previous-bundle.data", old)
        if not enable:
            verify = subprocess.run(
                [exe, "--patch", "bundle"], cwd=temp, check=False, capture_output=True, timeout=45, env=env
            )
            if verify.returncode or copy.read_bytes() != old:
                raise ValueError("The loader backup does not match this game build.")
        else:
            atomic(bak, old)
        atomic(db, new)
        lib.log("Game", "Turned mods " + ("on" if enable else "off") + " in the game files")
