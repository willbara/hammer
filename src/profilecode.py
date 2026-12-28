# SPDX-License-Identifier: GPL-3.0-or-later
"""A profile as a short text: the mods, their order, on or off, and where they are on Nexus.

The code holds no files. Hammer downloads what is missing from Nexus, so it can be pasted in a chat.
"""

import base64
import json
import re
import zipfile
import zlib

import storage
from library import ORDER, SYSTEM, nxid, valid

PREFIX = "HAMMER1-"
MAX_CODE = 200_000
MAX_MODS = 1000


def encode(name, mods):
    """mods: [(folder, Nexus id or 0, version, enabled, file id or 0)] in load order."""
    data = {
        "n": name,
        "m": [[f, int(i or 0), str(v or ""), int(bool(on)), int(fid or 0)] for f, i, v, on, fid in mods],
    }
    packed = zlib.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode(), 9)
    return PREFIX + base64.urlsafe_b64encode(packed).decode().rstrip("=")


def decode(code):
    """The name and mods of a code, after checking every field. Raises ValueError for anything else."""
    code = re.sub(r"\s+", "", code or "")
    if not code.startswith(PREFIX):
        raise ValueError("This is not a Hammer profile code. It starts with " + PREFIX)
    if len(code) > MAX_CODE:
        raise ValueError("This profile code is too long.")
    body = code[len(PREFIX) :]
    try:
        packed = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        unpack = zlib.decompressobj()
        raw = unpack.decompress(packed, 2_000_000)
        if unpack.unconsumed_tail or not unpack.eof:
            raise ValueError
        data = json.loads(raw)
    except (ValueError, zlib.error, UnicodeDecodeError):
        raise ValueError("This profile code is incomplete. Copy all of it and try again.") from None
    name, mods = (
        data.get("n") if isinstance(data, dict) else None,
        data.get("m") if isinstance(data, dict) else None,
    )
    if not isinstance(name, str) or not isinstance(mods, list) or len(mods) > MAX_MODS:
        raise ValueError("This profile code is damaged.")
    result, seen = [], set()
    for entry in mods:
        if not (
            isinstance(entry, list)
            and len(entry) == 5
            and isinstance(entry[0], str)
            and valid(entry[0])
            and entry[0].casefold() not in SYSTEM
            and entry[0] not in seen
            and all(type(x) is int and 0 <= x < 10**10 for x in (entry[1], entry[3], entry[4]))
            and entry[3] in (0, 1)
            and isinstance(entry[2], str)
            and len(entry[2]) <= 80  # As long as library.version_text allows.
        ):
            raise ValueError("This profile code is damaged.")
        seen.add(entry[0])
        result.append((entry[0], entry[1], entry[2], bool(entry[3]), entry[4]))
    name = " ".join(name.split())[:60] or "Shared profile"
    return name, result


def from_library(lib):
    return [
        (
            n,
            nxid(lib.info(n).get("url")) or 0,
            lib.version(n),
            n in lib.enabled,
            lib.meta.get(n, {}).get("file_id") or 0,
        )
        for n in lib.order
    ]


def from_snapshot(lib, path):
    """The mods of a saved profile ZIP, read without unpacking it."""
    with zipfile.ZipFile(path) as z:
        names = storage.entries(z)
        folders = {p.split("/")[1] for p in names if p.startswith("mods/") and p.count("/") >= 2}

        def text(name):
            return z.read(names[name]).decode("utf-8-sig", "replace") if name in names else ""

        sources, order = storage.sources(text(storage.SOURCES)), text("mods/" + ORDER)
        try:
            versions = json.loads(text("hammer-versions.json") or "{}")
        except ValueError:
            versions = {}
        if not isinstance(versions, dict):
            versions = {}
    listed = []
    for line in order.splitlines():
        s = line.strip()
        on = not s.startswith("--")
        listed.append(((s if on else s[2:]).split("--")[0].strip(), on))
    # Mods the load order does not name are off and come last, as in the live setup.
    listed += [(n, False) for n in sorted(folders, key=str.casefold) if f"mods/{n}/{n}.mod" in names]
    mods, seen = [], set()
    for n, on in listed:
        if n in folders and n not in seen and valid(n) and n.casefold() not in SYSTEM:
            seen.add(n)
            # Different variants often share a version. Never infer a saved file ID from the live mod.
            mid, fid = sources.get(n, (nxid(lib.info(n).get("url")) or 0, 0))
            mods.append((n, mid, str(versions.get(n) or ""), on, fid))
    return mods
