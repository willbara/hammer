# SPDX-License-Identifier: GPL-3.0-or-later
"""The activity log: one line of plain text for everything Hammer does."""

import re
from contextlib import suppress
from datetime import datetime

# Each kind with its icon.
KINDS = {
    "Game": "gamepad",
    "Mods": "box",
    "Nexus": "download",
    "Backups": "archive",
    "Settings": "settings",
    "Problems": "issues",
    "Hammer": "info",
}
LIMIT = 600_000
LINE = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d)[:.](\d\d)[:.]\d\d   (?:\[(\w+)\] )?(.*)")
# Lines from before version 1.9 have no kind.
EARLIER = {
    "Checked": "Nexus",
    "Installed": "Mods",
    "Removed": "Mods",
    "Saved load order": "Mods",
    "Launch request": "Game",
    "Mod snapshot": "Backups",
    "Restored": "Backups",
}


def record(root, kind, text):
    """Add a line. A full disk or a read-only folder must never stop the action being recorded."""
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    path = root / "activity.log"
    with suppress(OSError):
        root.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LIMIT:
            recent = path.read_bytes()[-LIMIT // 2 :]
            path.write_bytes(recent[recent.find(b"\n") + 1 :])
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{now}   [{kind}] {' '.join(str(text).split())}\n")


def record_details(root, text):
    """Lines that belong to the last one, such as where an error came from. The Activity page leaves them out."""
    with suppress(OSError), (root / "activity.log").open("a", encoding="utf-8") as f:
        f.writelines(f"    {line}\n" for line in text.splitlines())


def read_log(root):
    try:
        return (root / "activity.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def entries(text):
    """Every line as (date, time, kind, text), newest first."""
    result = []
    for line in text.splitlines():
        if found := LINE.fullmatch(line):
            day, hour, minute, kind, message = found.groups()
            if kind not in KINDS:
                kind = next((k for start, k in EARLIER.items() if message.startswith(start)), "Hammer")
            result.append((day, f"{hour}:{minute}", kind, " ".join(message.split())))
    result.reverse()
    return result


def names(items, limit=12):
    """A list that stays readable for large changes."""
    items = list(items)
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def span(seconds):
    minutes = int(seconds // 60)
    if minutes < 1:
        return "less than a minute"
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"
