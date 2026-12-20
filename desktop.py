"""Launch host applications without exposing them to the AppImage's bundled Qt."""

import os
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
    """Wine names each process after its executable."""
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            if path.read_text(errors="replace").strip().casefold() == "darktide.exe":
                return True
        except OSError:
            continue
    return False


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


def open_target(window, target, success=None):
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
