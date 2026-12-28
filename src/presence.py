# SPDX-License-Identifier: GPL-3.0-or-later
"""Starting, hiding, restarting and quitting, with an optional icon in the system tray."""

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import design as d
from library import VERSION, atomic, load, read
from options import accepts

active_scale = 100


def tray_available():
    return QSystemTrayIcon.isSystemTrayAvailable()


def scaled_application(root, args):
    """Create the application at the saved scale. Qt only reads the scale at this point."""
    global active_scale
    value = load(root / "settings.json").get("scale")
    active_scale = value if accepts("scale", value) else 100
    original = os.environ.get("QT_SCALE_FACTOR")
    if active_scale != 100:
        try:
            base = float(original or 1)
        except ValueError:
            base = 1
        os.environ["QT_SCALE_FACTOR"] = str(base * active_scale / 100)
    app = QApplication(args)
    # Steam, file managers and browsers started from here must not inherit the scale.
    if original is None:
        os.environ.pop("QT_SCALE_FACTOR", None)
    else:
        os.environ["QT_SCALE_FACTOR"] = original
    return app


class Presence:
    tray = None
    quitting = False
    restarting = False
    summon = False  # Bring the window forward when a panel opens.

    def update_icon(self):
        """Tint the body of the hammer. Its translucent highlights and shadows follow the tint."""
        asset = d.ASSETS / "hammer.svg"
        self.icon_svg = asset.read_text("utf-8").replace("#ff8138", d.ACCENT)
        icon = d.svg_icon(self.icon_svg, (16, 22, 24, 30, 32, 48, 60, 64, 96, 128, 256))
        self.setWindowIcon(icon)
        if self.tray:
            self.tray.setIcon(icon)
        # Launchers and notify-send need a file that survives the AppImage unmounting.
        self.icon_path = self.lib.root / "hammer.svg"
        try:
            if read(self.icon_path) != self.icon_svg:
                atomic(self.icon_path, self.icon_svg)
        except OSError:
            self.icon_path = asset

    def begin(self, links=False):
        """Show the window in the way the person chose."""
        self.log("Hammer", "Hammer " + VERSION + " started")
        self.set_tray()
        if links or not self.lib.pref("start_small"):
            self.show()
        elif not self.tray:
            self.showMinimized()

    def show_window(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()

    def put_away(self):
        if self.tray:
            self.hide()
        else:
            self.showMinimized()

    def set_tray(self):
        """Match the tray icon to the setting. The desktop can offer its tray later than Hammer starts."""
        wanted = self.lib.pref("tray") and "--self-test" not in sys.argv
        if wanted and not self.tray and tray_available():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip("Hammer")
            self.tray_menu = QMenu()
            for item in (
                ("Open Hammer", self.show_window),
                None,
                ("Launch modded", lambda: self.from_tray(lambda: self.launch(True))),
                ("Launch vanilla", lambda: self.from_tray(lambda: self.launch(False))),
                ("Restart Darktide", lambda: self.from_tray(self.restart_game)),
                ("Stop Darktide", lambda: self.from_tray(self.stop_game)),
                ("Check for updates", lambda: self.from_tray(self.check_updates)),
                None,
                ("Quit", self.quit_app),
            ):
                if item is None:
                    self.tray_menu.addSeparator()
                    continue
                title, fn = item
                action = QAction(title, self.tray_menu)
                action.triggered.connect(lambda _=False, f=fn: f())
                self.tray_menu.addAction(action)
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(self.tray_clicked)
            self.tray.show()
        elif not wanted and self.tray:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
            if not self.isVisible():
                self.show_window()
        # A menu or message closing must not end Hammer while its window is hidden.
        QApplication.setQuitOnLastWindowClosed(not self.tray)

    def tray_clicked(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
                self.hide()
            else:
                self.show_window()

    def from_tray(self, fn):
        """Run an action that may need an answer, which a hidden window could not show."""
        self.summon = True
        try:
            fn()
        except Exception:
            self.show_window()
            raise  # The main handler shows the message.
        finally:
            self.summon = False

    def after_launch(self):
        choice = self.lib.pref("after_launch")
        if choice == "stay":
            return
        busy = self.steps or self.job or self.lib.dirty or self.incoming
        if choice == "quit" and not busy:
            self.quit_app()
        else:
            self.put_away()

    def quit_app(self):
        if self.steps or self.lib.dirty or self.downloading:
            self.show_window()
        self.quitting = True
        if not self.close():
            # A running request finishes the exit by itself.
            self.quitting = self.closing
            self.restarting = self.restarting and self.closing

    def restart(self):
        self.restarting = True
        self.quit_app()

    def leave(self):
        """End the application. Closing the window is not enough while the tray keeps it running."""
        self.end_notices()
        if self.tray:
            self.tray.hide()
            QTimer.singleShot(0, QApplication.quit)
