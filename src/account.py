# SPDX-License-Identifier: GPL-3.0-or-later
"""Nexus login UI, validation and optional desktop keyring integration."""

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from urllib.parse import urlencode

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QVBoxLayout, QWidget

import design as d
from design import box, btn, label, row
from desktop import host_env, nxm_handler
from library import CORE
from nexus_downloads import downloads_dir

KEYS = "https://www.nexusmods.com/settings/api-keys"
# Use an application reference issued to Hammer by Nexus, never another client's identity.
SSO_APP = os.getenv("HAMMER_NEXUS_APP", "").strip()
KEY_ATTR = ["application", "hammer-darktide"]


def keyring(operation, key=None):
    cmd = ["secret-tool", operation]
    if operation == "store":
        cmd += ["--label=Hammer Nexus Mods"]
    r = subprocess.run(
        cmd + KEY_ATTR, input=key, text=True, capture_output=True, timeout=35, check=False, env=host_env()
    )
    if r.returncode or (operation == "lookup" and not r.stdout.strip()):
        raise ValueError(
            "Could not access the saved Nexus login. Unlock the desktop keyring or log in again."
        )
    return r.stdout.strip()


class Account:
    premium = None
    socket = None
    pending_updates = None
    pending_action = None
    login_error = ""
    verifying = False

    def account(self):
        self.pref_tab = "Nexus Mods"
        self.go("Settings")

    def need_key(self, action=None, description=""):
        if self.api_key:
            return True
        self.pending_updates = None
        self.pending_action = (action, description) if action else None
        self.account()
        return False

    def session_error(self, message):
        self.verifying = False
        self.auth_state = "Logged out"
        self.premium = None
        self.api_key = ""
        self.username = ""
        self.login_error = message
        self.log("Problems", "Nexus login   ·   " + message)
        self.redraw()

    def authenticate(self, key="", remember=False, restore=False):
        from online import api

        if self.job:
            return self.hint("Wait for the current request to finish.")
        if not restore and not key.strip():
            self.key_edit.setFocus()
            self.key_hint.setText("Paste your personal key to finish signing in.")
            return
        self.verifying = True
        self.auth_state = "Checking login…"
        self.login_error = ""
        self.redraw()

        def run(progress):
            token = keyring("lookup") if restore else key.strip()
            if not token.isascii() or not token.isprintable():
                raise ValueError("Invalid Nexus key format.")
            user = api(token, "/v1/users/validate.json")
            if not isinstance(user, dict) or not user.get("name"):
                raise ValueError("Nexus did not return a verified account.")
            stored = restore
            if remember and not restore:
                try:
                    keyring("store", token)
                    stored = True
                except (OSError, ValueError, subprocess.SubprocessError):
                    stored = False
            premium = user.get("is_premium", user.get("is_premium?"))
            return token, user["name"], stored, premium if isinstance(premium, bool) else None

        def done(data):
            self.api_key, self.username, stored, self.premium = data
            self.auth_state = "Logged in"
            self.log("Nexus", "Logged in to Nexus Mods" + (" with the saved login" if restore else ""))
            self.verifying = False
            if not restore:
                self.config("remember_key", stored)
            self.redraw()
            if remember and not stored:
                self.notify("Logged in for this session. The keyring was unavailable.", "Nexus")
            pending = self.pending_updates
            action = self.pending_action
            self.pending_updates = self.pending_action = None
            if getattr(self, "pending_link", None):
                link = self.pending_link
                self.pending_link = None
                self.handle_link(link)
            elif pending is not None:
                self.check_updates(pending or None)
            elif action:
                action[0]()
            elif restore:
                self.check_if_due()

        self.work(run, done, self.session_error)

    def check_if_due(self, periods=(("Every launch", 0), ("Daily", 86400), ("Weekly", 604800))):
        c = self.lib.config
        period = dict(periods).get(self.lib.pref("check"))
        if period is None:
            return
        if time.time() - c.get("last_check", 0) > period:
            self.check_updates(automatic=True)
        else:
            # Retry transient failures at the next half-hour tick without polling healthy pages again.
            retry = [
                n
                for n in dict.fromkeys([*CORE, *self.lib.folders])
                if self.lib.latest.get(n, {}).get("retry")
            ]
            if retry:
                self.check_updates(retry, automatic=True)

    def recheck(self):
        """Daily and weekly checks also run while Hammer stays open."""
        if self.api_key and not (self.job or self.steps or self.selecting or self.lib.dirty):
            self.check_if_due((("Daily", 86400), ("Weekly", 604800)))

    def logout(self):
        if self.job:
            return self.hint("Wait for the current request to finish.")
        self.log("Nexus", "Logged out of Nexus Mods")
        self.premium = None
        self.api_key = ""
        self.username = ""
        self.auth_state = "Logged out"
        self.login_error = ""
        self.pending_link = None
        self.pending_updates = self.pending_action = None
        if self.lib.config.get("remember_key"):
            self.config("remember_key", False)
            self.work(
                lambda _: keyring("clear"),
                lambda _: self.notify("Saved Nexus login removed", "Nexus"),
                lambda _: self.session_error(
                    "Logged out. The desktop keyring could not remove the saved entry."
                ),
            )
        self.redraw()

    def schedule_updates(self):
        self.recheck_timer = QTimer(self)
        self.recheck_timer.timeout.connect(self.recheck)
        self.recheck_timer.start(30 * 60 * 1000)
        if self.lib.config.get("remember_key"):
            QTimer.singleShot(
                0, lambda: self.authenticate(restore=True) if not self.job and not self.closing else None
            )

    def cancel_sso(self):
        if self.socket:
            sock = self.socket
            self.socket = None
            sock.abort()
            sock.deleteLater()
            self.auth_state = "Logged out"

    def start_sso(self, remember):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", SSO_APP):
            return self.web(KEYS)
        try:
            from PySide6.QtNetwork import QSslSocket
            from PySide6.QtWebSockets import QWebSocket
        except ImportError:
            return self.session_error("Browser login is unavailable. Use a personal API key.")
        if not QSslSocket.supportsSsl():
            return self.session_error("Browser login requires TLS support. Use a personal API key.")
        self.cancel_sso()
        self.login_error = ""
        self.auth_state = "Awaiting login"
        sock = QWebSocket(parent=self)
        self.socket = sock
        request_id = str(uuid.uuid4())
        timer = QTimer(sock)
        timer.setSingleShot(True)

        def stop():
            if self.socket is sock:
                self.cancel_sso()
                self.session_error("The Nexus sign-in request ended. Retry or use your personal key.")

        def receive(raw):
            if self.socket is not sock:
                return
            try:
                result = json.loads(raw)
                if not result.get("success"):
                    return stop()
                data = result["data"]
                if isinstance(data.get("api_key"), str) and data["api_key"].strip():
                    self.cancel_sso()
                    self.authenticate(data["api_key"], remember)
                elif data.get("connection_token"):
                    self.web(
                        "https://www.nexusmods.com/sso?"
                        + urlencode({"id": request_id, "application": SSO_APP})
                    )
            except (ValueError, TypeError, KeyError, AttributeError):
                stop()

        timer.timeout.connect(stop)
        timer.start(120000)
        sock.connected.connect(
            lambda: sock.sendTextMessage(json.dumps({"id": request_id, "token": None, "protocol": 2}))
        )
        sock.textMessageReceived.connect(receive)
        sock.disconnected.connect(stop)
        sock.errorOccurred.connect(lambda _: stop())
        sock.open(QUrl("wss://sso.nexusmods.com"))
        self.redraw()

    def nexus_controls(self):
        self.section("Account")
        if self.pending_action:
            self.stack.addWidget(label("Log in to " + self.pending_action[1] + ".", "muted", True))
        if self.pending_updates is not None:
            target = self.lib.title(self.pending_updates[0]) if self.pending_updates else "your library"
            self.stack.addWidget(
                label("After login, Hammer will check " + target + " for updates.", "muted", True)
            )
        if self.api_key:
            self.panel(
                self.username or "Nexus Mods",
                {True: "Premium account. ", False: "Free account. "}.get(self.premium, "")
                + (
                    "Your login is saved in the system keyring."
                    if self.lib.config.get("remember_key")
                    else "You are logged in until Hammer closes."
                ),
                [btn("Log out", self.logout, "logout")],
                "profile",
            )
        elif self.verifying:
            self.panel(
                "Verifying your Nexus account", "Waiting for Nexus Mods to confirm the login.", [], "refresh"
            )
        elif self.socket:
            self.panel(
                "Finish signing in on Nexus Mods",
                "After you approve access, Hammer will verify your account.",
                [btn("Cancel", lambda: (self.cancel_sso(), self.redraw()))],
                "login",
            )
        else:
            frame = QWidget()
            frame.setObjectName("panel")
            form = box(QVBoxLayout, frame, 18, 13)
            form.addLayout(
                row(d.glyph("login", d.ACCENT, 20), label("Log in to Nexus Mods", "head"), None, space=13)
            )
            if self.login_error:
                error = label(self.login_error, "", True)
                error.setStyleSheet("color:#ff9f84")
                form.addWidget(error)
            remember = QCheckBox("Remember me in the system keyring")
            remember.setEnabled(bool(shutil.which("secret-tool")))
            remember.setChecked(remember.isEnabled() and self.lib.config.get("remember_key", False))
            if re.fullmatch(r"[A-Za-z0-9_-]+", SSO_APP):
                form.addLayout(
                    row(
                        btn(
                            "Log in with Nexus Mods",
                            lambda: self.start_sso(remember.isChecked()),
                            "login",
                            "primary",
                        ),
                        None,
                    )
                )
            self.key_hint = label(
                "Open the login, copy your personal API key and paste it here.",
                "muted",
                True,
            )
            form.addWidget(self.key_hint)
            self.key_edit = QLineEdit()
            self.key_edit.setEchoMode(QLineEdit.Password)
            self.key_edit.setPlaceholderText("Personal Nexus API key")

            def connect():
                self.authenticate(self.key_edit.text(), remember.isChecked())

            def copy_login():
                QApplication.clipboard().setText(KEYS)
                self.key_hint.setText(
                    "Login link copied. Open it in your browser, then paste your personal API key below."
                )

            submit = btn("Log in", connect, "login", "primary")
            submit.setEnabled(False)
            self.key_edit.textChanged.connect(lambda text: submit.setEnabled(bool(text.strip())))
            self.key_edit.returnPressed.connect(connect)
            form.addLayout(
                row(
                    btn("Open Nexus login", lambda: self.web(KEYS), "link"),
                    btn("", copy_login, "copy", "", "Copy Nexus login link"),
                    self.key_edit,
                    submit,
                )
            )
            options = row(remember, None)
            if self.lib.config.get("remember_key"):
                options.addWidget(
                    btn("Retry saved login", lambda: self.authenticate(restore=True), "refresh")
                )
                options.addWidget(btn("Forget", self.logout))
            form.addLayout(options)
            self.stack.addWidget(frame)
        self.update_prefs()
        self.section("Downloads")
        chosen = downloads_dir(self.lib)
        self.panel(
            "Download folder",
            str(chosen).replace("/", "/\u200b") + "",
            [
                *(
                    [btn("", lambda: self.choose_downloads(True), "undo", "", "Use the default folder")]
                    if self.lib.config.get("download_dir")
                    else []
                ),
                btn("Choose", self.choose_downloads, "folder"),
            ],
            "folder",
        )
        self.pref_toggle(
            "watch_downloads", "Offer to install new downloads", "", "download", self.watch_downloads
        )
        self.pref_toggle(
            "clear_archives",
            "Clear installed archives",
            "Archives go to the trash once everything in them is installed.",
            "trash",
        )
        registered = nxm_handler() == "hammer.desktop"
        self.panel(
            "Download with Manager",
            "" if registered else "Let the Nexus website open Darktide downloads in Hammer.",
            [btn("Register again" if registered else "Register NXM", lambda: self.shortcut(True), "link")],
            "check" if registered else "link",
        )
