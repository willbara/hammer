# SPDX-License-Identifier: GPL-3.0-or-later
"""Keyboard shortcuts: connecting them, and changing them in Settings."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

import design as d
from design import box, btn, label, line
from keys import ACTIONS, SHORTCUTS, problem, shown

MODIFIERS = (
    Qt.Key_Control,
    Qt.Key_Shift,
    Qt.Key_Alt,
    Qt.Key_AltGr,
    Qt.Key_Meta,
    Qt.Key_Super_L,
    Qt.Key_Super_R,
    Qt.Key_unknown,
)


class KeyButton(QPushButton):
    """Shows the keys of one action. After a click, the next key press replaces them."""

    def __init__(self, ui, action):
        super().__init__()
        self.ui, self.action = ui, action
        self.waiting = False
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(162)
        self.clicked.connect(self.wait)
        self.rest()

    def rest(self):
        self.waiting = False
        title, keys = ACTIONS[self.action][0], shown(self.ui.keys_for(self.action))
        self.setText(keys or "None")
        self.setAccessibleName(f"{title}: {keys or 'no shortcut'}")
        self.setToolTip("Change the shortcut")

    def wait(self):
        self.waiting = True
        self.setText("Press the new keys")
        self.setToolTip("Esc cancels, Backspace removes the shortcut")
        self.setFocus()

    def event(self, event):
        # Claims the keys before a shortcut that already uses them runs.
        if self.waiting and event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        if self.waiting and event.type() == QEvent.KeyPress:
            self.press(event)
            return True
        return super().event(event)

    def press(self, event):
        key = Qt.Key(event.key())
        if key in MODIFIERS:
            return
        if event.modifiers() == Qt.NoModifier and key == Qt.Key_Escape:
            return self.rest()
        if event.modifiers() == Qt.NoModifier and key in (Qt.Key_Backspace, Qt.Key_Delete):
            self.rest()
            return self.ui.set_shortcut(self.action, "")
        if key == Qt.Key_Enter:
            key = Qt.Key_Return
        # The number block sends the same digits, so it should not make another shortcut.
        keys = QKeySequence(event.modifiers().value & ~Qt.KeypadModifier.value | key.value)
        self.rest()
        self.ui.set_shortcut(self.action, keys.toString(QKeySequence.PortableText))

    def focusOutEvent(self, event):
        if self.waiting:
            self.rest()
        super().focusOutEvent(event)


class Shortcuts:
    def shortcut_actions(self):
        page = lambda name: lambda: self.go(name)
        return {
            "apply": self.apply,
            "undo": self.undo,
            "redo": self.redo,
            "discard": self.discard,
            "autosort": self.autosort,
            "install": self.files,
            "paste": self.paste_link,
            "select": self.select_mods,
            "updates": self.check_updates,
            "backup": self.manual_backup,
            "mods_folder": lambda: self.open_path(self.lib.mods),
            "launch": lambda: self.launch(True),
            "vanilla": lambda: self.launch(False),
            "restart": self.restart_game,
            "stop": self.stop_game,
            "commands": self.command_bar,
            "search": self.focus_search,
            "reload": self.reload,
            "sidebar": self.compact_rail,
            **{k: page(title) for k, (title, _) in SHORTCUTS["Pages"][1].items()},
        }

    def keys_for(self, action):
        return self.lib.pref("shortcuts").get(action, ACTIONS[action][1])

    def bind_shortcuts(self):
        """Connect every shortcut as it is set now."""
        for shortcut in self.shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self.shortcuts = []
        found = [(self.keys_for(a), fn) for a, fn in self.shortcut_actions().items()]
        for keys, fn in [*found, ("Escape", self.escape)]:
            if not keys:
                continue
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(lambda fn=fn: fn())
            self.shortcuts.append(shortcut)
            if keys.endswith("+Return"):  # The Enter key of the number block.
                shortcut.setKeys([QKeySequence(keys), QKeySequence(keys[:-6] + "Enter")])

    def select_mods(self):
        if self.page != "Installed":
            self.go("Installed")
        self.select_mode()

    def set_shortcut(self, action, keys):
        """Use other keys for an action. Keys that belong to another action move here after a question."""
        if keys == self.keys_for(action):
            return
        if keys and (reason := problem(keys)):
            return self.hint(reason)
        title = ACTIONS[action][0]
        other = next((a for a in ACTIONS if keys and a != action and self.keys_for(a) == keys), None)
        if other and not self.confirm(
            "Shortcut in use",
            f"{shown(keys)} belongs to “{ACTIONS[other][0]}”. Use it for “{title}” instead? The other one is then "
            "left without a shortcut.",
            "Use it here",
        ):
            return
        changes = dict(self.lib.pref("shortcuts"))
        for a, value in ((action, keys), (other, "")):
            if not a:
                continue
            if value == ACTIONS[a][1]:
                changes.pop(a, None)
            else:
                changes[a] = value
        self.save_shortcuts(changes)
        self.log("Settings", f"Shortcut for {title.rstrip('…')}: {shown(keys) or 'None'}")

    def reset_shortcut(self, action):
        self.set_shortcut(action, ACTIONS[action][1])

    def reset_shortcuts(self):
        if self.confirm("Reset shortcuts", "Return every shortcut to its default keys?", "Reset", "danger"):
            self.save_shortcuts({})
            self.log("Settings", "Reset the keyboard shortcuts")

    def save_shortcuts(self, changes):
        self.config("shortcuts", changes)
        self.bind_shortcuts()
        self.redraw()

    # The Settings tab

    def shortcut_prefs(self):
        changed = self.lib.pref("shortcuts")
        if self.section_note:  # A search shows the headings of every tab.
            self.section("Keyboard shortcuts")
        top = QWidget()
        intro = box(QHBoxLayout, top, (2, 8, 0, 4))
        intro.addWidget(
            label("Select the keys, then press the new ones. Backspace removes them.", "muted"), 1
        )
        if changed:
            intro.addWidget(btn("Reset all", self.reset_shortcuts, "undo", "danger"))
        self.stack.addWidget(top)
        for group, (key, actions) in SHORTCUTS.items():
            frame = QWidget()
            frame.setObjectName("panel")
            outer = box(QVBoxLayout, frame, (16, 13, 14, 8), 0)
            head = box(QHBoxLayout, space=13)
            head.addWidget(d.glyph(key, d.QUIET, 20))
            head.addWidget(label(group, "head", True), 1)
            outer.addLayout(head)
            outer.addSpacing(10)
            for action, (title, default) in actions.items():
                outer.addWidget(line())
                item = box(QHBoxLayout, margin=(35, 6, 0, 6), space=8)
                item.addWidget(label(title.rstrip("…"), "", True), 1)
                if action in changed:
                    tip = f"Reset to {shown(default)}" if default else "Remove this shortcut"
                    item.addWidget(btn("", lambda a=action: self.reset_shortcut(a), "undo", "flat", tip))
                item.addWidget(KeyButton(self, action))
                outer.addLayout(item)
            self.stack.addWidget(frame)
