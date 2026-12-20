"""Every preference with its default and the values it accepts.

Locations, the login and the active profile are not preferences. They belong to one computer, so exporting,
importing and resetting leaves them alone.
"""

import re

PAGES = ("Installed", "Browse", "Load order", "Updates", "Issues", "Profiles", "Game tools", "Last used")
LANGUAGES = {
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
    "it": "Italiano",
    "ja": "日本語",
    "ko": "한국어",
    "pl": "Polski",
    "pt-br": "Português (BR)",
    "ru": "Русский",
    "zh-hans": "简体中文",
    "zh-hant": "繁體中文",
}
DATES = {"%Y-%m-%d": "YYYY-MM-DD", "%d-%m-%Y": "DD-MM-YYYY", "%m-%d-%Y": "MM-DD-YYYY"}
SORTS = ("Load order", "Name", "Category", "Recently modified")
CHECKS = ("Manual", "Every launch", "Daily", "Weekly")
SIZES = {0: "No limit", 250: "250 MB", 500: "500 MB", 1024: "1 GB", 2048: "2 GB", 5120: "5 GB"}
SCALES = (80, 90, 100, 110, 125, 150)
SWITCH = (False, True)


def colour(value):
    return isinstance(value, str) and bool(re.fullmatch(r"#[0-9a-fA-F]{6}", value))


# The second item is a list of values, a range, or a function that checks one value.
PREFS = {
    # Appearance
    "accent": ("#ff8138", colour),
    "black": (False, SWITCH),
    "cards": ("Medium", ("Small", "Medium", "Large")),
    "scale": (100, SCALES),
    "calm": (False, SWITCH),
    "layout": ("grid", ("grid", "list")),
    "collapsed": (False, SWITCH),
    "sort": (SORTS[0], SORTS),
    # General
    "start_page": ("Installed", PAGES),
    "start_small": (False, SWITCH),
    "tray": (False, SWITCH),
    "launch": ("modded", ("modded", "vanilla")),
    "launch_warn": (True, SWITCH),
    "sort_launch": (False, SWITCH),
    "after_launch": ("stay", ("stay", "minimise", "quit")),
    "notify": (True, SWITCH),
    "notify_updates": (True, SWITCH),
    "notify_downloads": (True, SWITCH),
    "notify_game": (True, SWITCH),
    "language": ("en", tuple(LANGUAGES)),
    "date": ("%Y-%m-%d", tuple(DATES)),
    # Library
    "activate": (True, SWITCH),
    "name_only": (False, SWITCH),
    "backup_install": (True, SWITCH),
    "backup_remove": (True, SWITCH),
    "backup_edit": (True, SWITCH),
    "backup_launch": (False, SWITCH),
    "backup_settings": (False, SWITCH),
    "profile_settings": (True, SWITCH),
    "limit_backups": (True, SWITCH),
    "limit": (15, range(1, 101)),
    "backup_size": (0, tuple(SIZES)),
    # Nexus Mods
    "thumbnails": (True, SWITCH),
    "check": ("Manual", CHECKS),
    "clear_archives": (False, SWITCH),
}


def accepts(key, value):
    if key not in PREFS:
        return False
    default, allowed = PREFS[key]
    if type(value) is not type(default):  # True would otherwise pass as 1.
        return False
    return allowed(value) if callable(allowed) else value in allowed


def portable(config):
    """The preferences that were changed, without anything tied to this computer."""
    return {k: v for k, v in config.items() if accepts(k, v)}
