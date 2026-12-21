# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch host applications without exposing them to the AppImage's bundled Qt."""

import ctypes
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer


def host_env():
    env = os.environ.copy()
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        return env
    original = env.pop("LD_LIBRARY_PATH_ORIG", "")
    if original:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    for key in (
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
        "QML2_IMPORT_PATH",
        "QML_IMPORT_PATH",
        "PATH",
        "XDG_DATA_DIRS",
    ):
        if key in env:
            paths = [p for p in env[key].split(os.pathsep) if p and not Path(p).is_relative_to(bundle)]
            if paths:
                env[key] = os.pathsep.join(paths)
            else:
                env.pop(key)
    return env


def command():
    """How to start this copy of Hammer."""
    if exe := os.getenv("APPIMAGE"):
        return [exe]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).with_name("app.py").absolute())]


def relaunch():
    env = {k: v for k, v in host_env().items() if not k.startswith("_PYI")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen(
        command(),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def game_running():
    return game_session()[0] == "running"


GAME_ID = "1361210"


def game_session():
    """Return "running", "starting" or "" with the time the game process began.

    Linux shows the name of a program's main thread as the process name, and Darktide renames that thread. The
    command line keeps the executable. Steam's own process is there from the launcher until everything closed.
    """
    waiting = ""
    for pid, args in processes():
        if is_game(args):
            return "running", started(pid)
        if "SteamLaunch" in args and "AppId=" + GAME_ID in args:
            waiting = "starting"
    return waiting, 0


def processes():
    """(pid, first arguments) of every process this user may read."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                yield pid, f.read(4096).decode(errors="replace").split("\0")[:6]
        except OSError:
            continue


def is_game(args):
    programs = [re.split(r"[\\/]", a)[-1].casefold() for a in args]
    return programs[0] == "darktide.exe" or (
        programs[0].startswith("wine") and "darktide.exe" in programs[1:3]
    )


def close_windows(pids):
    """Ask the windows of these processes to close, as their close button does. Returns how many were asked.

    Darktide runs as an X11 window, and Wine turns this request into the game's normal shutdown. That one
    writes the rest of the console log and leaves it ending with "[Log end]". A signal ends the game at once.
    """
    if not pids or not os.getenv("DISPLAY"):
        return 0
    try:
        x = ctypes.CDLL("libX11.so.6")
    except OSError:
        return 0
    ulong, ptr, c_int = ctypes.c_ulong, ctypes.c_void_p, ctypes.c_int
    x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = ptr, [ctypes.c_char_p]
    x.XInternAtom.restype, x.XInternAtom.argtypes = ulong, [ptr, ctypes.c_char_p, c_int]
    x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = ulong, [ptr]
    x.XGetWindowProperty.argtypes = [ptr, ulong, ulong, ctypes.c_long, ctypes.c_long, c_int, ulong]
    x.XGetWindowProperty.argtypes += [ctypes.POINTER(ulong), ctypes.POINTER(c_int)]
    x.XGetWindowProperty.argtypes += [ctypes.POINTER(ulong), ctypes.POINTER(ulong), ctypes.POINTER(ptr)]
    x.XSendEvent.argtypes = [ptr, ulong, c_int, ctypes.c_long, ptr]
    x.XFree.argtypes = [ptr]
    x.XSync.argtypes = [ptr, c_int]
    x.XCloseDisplay.argtypes = [ptr]
    handler = ctypes.CFUNCTYPE(c_int, ptr, ptr)
    x.XSetErrorHandler.restype, x.XSetErrorHandler.argtypes = ptr, [handler]
    ignore = handler(lambda display, event: 0)  # Xlib ends the program on an error otherwise.
    display = x.XOpenDisplay(None)
    if not display:
        return 0
    previous = x.XSetErrorHandler(ignore)
    atom = lambda name: x.XInternAtom(display, name, 0)

    def values(window, name, kind):
        found, form, count, rest, data = ulong(), c_int(), ulong(), ulong(), ptr()
        got = x.XGetWindowProperty(
            display,
            window,
            atom(name),
            0,
            4096,
            0,
            kind,
            *map(ctypes.byref, (found, form, count, rest, data)),
        )
        if got != 0 or not data.value:
            return []
        try:
            return list((ulong * count.value).from_address(data.value)) if form.value == 32 else []
        finally:
            x.XFree(data)

    class Message(ctypes.Structure):  # An XClientMessageEvent inside the 192 bytes of an XEvent.
        _fields_ = [
            ("type", c_int),
            ("serial", ulong),
            ("send_event", c_int),
            ("display", ptr),
            ("window", ulong),
            ("message_type", ulong),
            ("format", c_int),
            ("data", ctypes.c_long * 5),
            ("padding", ctypes.c_long * 12),
        ]

    asked = 0
    try:
        for window in values(x.XDefaultRootWindow(display), b"_NET_CLIENT_LIST", 33):  # XA_WINDOW
            if not set(values(window, b"_NET_WM_PID", 6)) & set(pids):  # XA_CARDINAL
                continue
            if atom(b"WM_DELETE_WINDOW") not in values(window, b"WM_PROTOCOLS", 4):  # XA_ATOM
                continue
            message = Message(type=33, window=window, message_type=atom(b"WM_PROTOCOLS"), format=32)
            message.data[0] = atom(b"WM_DELETE_WINDOW")
            asked += bool(x.XSendEvent(display, window, 0, 0, ctypes.byref(message)))
        x.XSync(display, 0)
    finally:
        x.XSetErrorHandler(ctypes.cast(previous, handler) if previous else handler())
        x.XCloseDisplay(display)
    return asked


def stop_game(force=False):
    """Ask Darktide to close, or end it at once. Returns how many processes were asked."""
    pids = [int(pid) for pid, args in processes() if is_game(args)]
    if not force and close_windows(pids):
        return len(pids)
    count = 0
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
            count += 1
        except (ProcessLookupError, PermissionError):
            continue
    return count


def started(pid):
    """When a process began, in seconds since the epoch."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            ticks = int(f.read().rpartition(")")[2].split()[19])
        with open("/proc/uptime", encoding="utf-8") as f:
            up = float(f.read().split()[0])
        return time.time() - up + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return time.time()


def nxm_handler():
    """The desktop file that currently receives nxm links."""
    folder = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    section = ""
    try:
        lines = (folder / "mimeapps.list").read_text(errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        if line.startswith("["):
            section = line.strip()
        elif section == "[Default Applications]" and line.startswith("x-scheme-handler/nxm="):
            return line.split("=", 1)[1].split(";")[0].strip()
    return ""


def open_target(window, target, success=None, failed=None):
    """Wait for the desktop opener's exit status without blocking the UI."""
    commands = iter((["xdg-open", target], ["gio", "open", target]))
    env = host_env()
    timer = QTimer(window)
    timer.setInterval(75)
    child = None
    started = 0
    errors = []

    def launch():
        nonlocal child, started
        for command in commands:
            try:
                child = subprocess.Popen(
                    command,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                errors.append(f"{command[0]} • {exc.strerror}")
                continue
            started = time.monotonic()
            timer.start()
            return
        timer.deleteLater()
        if failed:
            failed()
        window.log("Problems", "Could not open " + target.split("?")[0])
        window.message(
            "Could not open destination",
            "Check your default applications or copy the address below.\n\n"
            + target
            + "\n\n"
            + "\n".join(errors),
        )

    def check():
        result = child.poll()
        if result is None and time.monotonic() - started < 15:
            return
        # Some openers stay alive for as long as the application they started.
        timer.stop()
        if result:
            errors.append(f"{child.args[0]} • exit {result}")
            launch()
        else:
            timer.deleteLater()
            if success:
                success()

    timer.timeout.connect(check)
    launch()
