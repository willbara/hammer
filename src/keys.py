# SPDX-License-Identifier: GPL-3.0-or-later
"""Every action that can have a keyboard shortcut, and which keys are allowed."""

# Groups of actions as (icon, description, actions), and each action as (title, default keys). The command bar uses the same titles and shows the keys beside them.
SHORTCUTS = {
    "Changes": (
        "order",
        "Switches and load order that are not applied yet.",
        {
            "apply": ("Apply changes", "Ctrl+S"),
            "undo": ("Undo the last change", "Ctrl+Z"),
            "redo": ("Redo", "Ctrl+Shift+Z"),
            "discard": ("Discard all changes", ""),
            "autosort": ("Auto-sort load order", ""),
        },
    ),
    "Mods": (
        "box",
        "Adding, updating and backing up mods.",
        {
            "install": ("Install archives…", "Ctrl+O"),
            "paste": ("Paste NXM link…", "Ctrl+Shift+V"),
            "select": ("Select several mods", "Ctrl+M"),
            "updates": ("Check for updates", "Ctrl+U"),
            "backup": ("Back up mods now", "Ctrl+B"),
            "mods_folder": ("Open mods folder", ""),
        },
    ),
    "Game": (
        "gamepad",
        "Starting and stopping Darktide.",
        {
            "launch": ("Launch modded", "Ctrl+Return"),
            "vanilla": ("Launch vanilla", ""),
            "restart": ("Restart Darktide", ""),
            "stop": ("Stop Darktide", ""),
        },
    ),
    "Hammer": (
        "window",
        "Searching and getting around.",
        {
            "commands": ("Find anything", "Ctrl+K"),
            "search": ("Search this page", "Ctrl+F"),
            "reload": ("Refresh library", "F5"),
            "sidebar": ("Collapse or expand sidebar", "Ctrl+\\"),
        },
    ),
    "Pages": (
        "layers",
        "Open a page directly.",
        {
            "page_installed": ("Installed", "Ctrl+1"),
            "page_browse": ("Browse", "Ctrl+2"),
            "page_order": ("Load order", "Ctrl+3"),
            "page_updates": ("Updates", "Ctrl+4"),
            "page_issues": ("Issues", "Ctrl+5"),
            "page_profiles": ("Profiles", "Ctrl+6"),
            "page_backups": ("Backups", "Ctrl+7"),
            "page_tools": ("Game tools", "Ctrl+8"),
            "page_history": ("Play history", "Ctrl+H"),
            "page_activity": ("Activity", ""),
            "page_settings": ("Settings", "Ctrl+,"),
        },
    ),
}
ACTIONS = {key: entry for _, _, group in SHORTCUTS.values() for key, entry in group.items()}
# Text fields need these, so a shortcut on them would only work some of the time.
TYPING = ("Ctrl+A", "Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Backspace", "Ctrl+Left", "Ctrl+Right")


def shown(keys):
    """Keys as they are printed on a keyboard."""
    return keys.replace("Return", "Enter")


def problem(keys):
    """Why some keys cannot be a shortcut, or nothing."""
    if keys in TYPING:
        return f"{keys} is needed for editing text."
    last = keys.rpartition("+")[2]
    function = last[:1] == "F" and last[1:].isdigit()
    if not function and not keys.startswith(("Ctrl+", "Alt+", "Meta+")):
        return "Use Ctrl or Alt with another key, or a function key such as F6."
    return ""


def usable(changes):
    """Whether saved changes to the shortcuts are what Hammer writes."""
    return isinstance(changes, dict) and all(
        k in ACTIONS and isinstance(v, str) and (not v or (len(v) < 40 and not problem(v)))
        for k, v in changes.items()
    )
