# SPDX-License-Identifier: GPL-3.0-or-later
import contextlib
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QWidget,
)

import crashes
import design
import desktop
import evidence
import library
import manifest
import options
import prefs
import storage
from app import PAGES, Hammer
from journal import entries as log_entries
from library import NEXUS, ORDER, RULES, Library, displaced, dump
from nexus_downloads import downloads_dir
from online import choose_file, parse_link
from pages import edited, entries
from thumbs import source

find_session = desktop.game_session  # The real one, which most tests replace.


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "Darktide"
        self.mods = self.game / "mods"
        self.cfg = self.root / "config"
        (self.game / "binaries").mkdir(parents=True)
        (self.game / "binaries/Darktide.exe").touch()
        # A complete loader install, so no missing-loader banner.
        (self.game / "bundle").mkdir()
        for rel in library.LOADER_FILES:
            (self.game / rel).touch()
        for n in ["base", "dmf", "First", "Second", "Third"]:
            (self.mods / n).mkdir(parents=True)
            (self.mods / n / (n + ".mod")).write_text('return {\n version = "1.0",\n}\n')
        self.order = self.mods / ORDER
        self.order.write_bytes(b"-- my order\r\nFirst\r\n-- Second\r\nThird\r\n")
        (self.root / "downloads").mkdir()  # Never the real one.
        dump(
            self.cfg / "settings.json",
            {"game": str(self.game), "thumbnails": False, "download_dir": str(self.root / "downloads")},
        )
        dump(self.cfg / "metadata.json", {"First": {"name": "First Mod", "url": NEXUS + "123"}})
        dump(
            self.cfg / RULES,
            {
                "obsolete_mods": ["Second"],
                "dependencies": [{"required": "Second", "dependents": ["First"]}],
                "load_order": [{"before": "Third", "after": ["Second"]}],
                "incompatible_pairs": [{"mod1": "First", "mod2": "Third"}],
            },
        )
        self.l = Library(self.cfg)
        # The screen that Qt makes up without a display is smaller than any real one.
        screen = patch("PySide6.QtGui.QScreen.availableSize", lambda _: QSize(1920, 1080))
        screen.start()
        self.addCleanup(screen.stop)
        # "running", "starting" or "" as Linux would report it.
        closed = patch("desktop.game_session", return_value=("", 0))
        self.session = closed.start()
        self.addCleanup(closed.stop)
        offline = patch("public.urlopen", side_effect=OSError("Tests stay offline"))
        self.public = offline.start()
        self.addCleanup(offline.stop)

    def archive(self, files):
        f = self.root / "test.zip"
        with zipfile.ZipFile(f, "w") as z:
            for n, s in files.items():
                z.writestr(n, s)
        storage.extract(f, self.root / "dest")
        return self.root / "dest"

    def zipped(self, files):
        path = self.root / "made.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        return path

    def test_order(self):
        self.assertEqual(self.l.enabled, {"First", "Third"})
        self.assertEqual(self.l.order, ["First", "Second", "Third"])
        self.assertEqual({i.kind for i in self.l.issues()}, {"Conflict", "Obsolete", "Dependency"})
        self.l.enabled.add("Second")
        self.l.order = self.l.sorted_order()
        self.assertEqual(self.l.order, ["Third", "Second", "First"])
        original = self.order.read_bytes()
        self.l.apply()
        self.assertEqual(self.order.read_bytes(), b"-- my order\r\nThird\r\nSecond\r\nFirst\r\n")
        self.assertEqual(next((self.cfg / "orders").glob("*")).read_bytes(), original)

    def test_invalid_order(self):
        self.order.write_text("First\nFirst\nDMF\nbase\nMissing\n-- Second\n")
        self.l.scan()
        self.assertEqual(self.l.order, ["First", "Second", "Third"])
        self.assertIn("Missing", [i.kind for i in self.l.issues()])
        self.l.apply()
        self.assertEqual(self.order.read_text(), "First\n-- Second\n-- Third\n")

    def test_linked_mods_keep_their_place(self):
        source = self.root / "project"
        source.mkdir()
        (source / "Linked.mod").write_text("return {}")
        (self.mods / "Linked").symlink_to(source)
        self.order.write_text("First\nLinked\nSecond\n-- Third\n")
        self.l.scan()
        self.assertEqual([i.kind for i in self.l.problems], ["Unmanaged"])
        self.l.enabled.discard("First")
        self.l.apply()
        self.assertEqual(self.order.read_text(), "-- First\nLinked\nSecond\n-- Third\n")
        storage.restore(self.l, storage.backup(self.l))
        self.assertTrue((self.mods / "Linked").is_symlink())
        self.assertIn("\nLinked\n", self.order.read_text())
        self.assertTrue((source / "Linked.mod").is_file())

    def test_stale(self):
        self.order.write_text("New order")
        with self.assertRaises(ValueError):
            self.l.apply()
        self.assertEqual(self.order.read_text(), "New order")

    def test_cycle(self):
        self.l.rules["load_order"].append({"before": "First", "after": ["Third"]})
        with self.assertRaises(ValueError):
            self.l.sorted_order()

    def test_traversal(self):
        with self.assertRaises(ValueError):
            self.archive({"../outside": "bad"})
        self.assertFalse((self.root / "outside").exists())

    def test_link(self):
        (self.mods / "First" / "link").symlink_to(self.order)
        with self.assertRaises(ValueError):
            storage.backup(self.l)

    def test_install_restore(self):
        before = self.order.read_bytes()
        root = self.archive(
            {
                "outer/mods/Archive-1-2/NewMod.mod": "new",
                "outer/mods/Archive-1-2/scripts/a.lua": "y",
                "outer/mods/Second/Second.mod": "updated",
            }
        )
        plan = storage.Plan()
        plan.add(root)
        plan.install(self.l)
        self.assertIn("NewMod", self.l.enabled)
        self.assertNotIn("Second", self.l.enabled)
        self.assertEqual((self.mods / "Second/Second.mod").read_text(), "updated")
        self.assertEqual((self.mods / "NewMod/scripts/a.lua").read_text(), "y")
        f = next((self.cfg / "backups").glob("*.zip"))
        storage.restore(self.l, f, "Second")
        self.assertIn("NewMod", self.l.order)
        self.assertIn("version", (self.mods / "Second/Second.mod").read_text())
        storage.restore(self.l, f)
        self.assertEqual(self.order.read_bytes(), before)
        self.assertFalse((self.mods / "NewMod").exists())

    def test_rollback(self):
        original = self.order.read_bytes()
        with (
            self.assertRaises(RuntimeError),
            storage.transaction(self.l, {self.order: b"changed", self.mods / "Second": None}),
        ):
            self.assertFalse((self.mods / "Second").exists())
            raise RuntimeError
        self.assertEqual(self.order.read_bytes(), original)
        self.assertTrue((self.mods / "Second").is_dir())

    def test_sevenzip(self):
        if not shutil.which("7z"):
            self.skipTest("7z not installed")
        import subprocess

        file = self.root / "mods.7z"
        subprocess.run(["7z", "a", str(file), "First"], cwd=self.mods, stdout=subprocess.DEVNULL, check=True)
        storage.extract(file, self.root / "seven")
        self.assertTrue((self.root / "seven/First/First.mod").exists())

    def test_archives_open_with_an_older_libarchive(self):
        real = storage.ct.CDLL("libarchive.so.13")

        class Old:
            def __getattr__(self, name):
                if "rar5" in name:
                    raise AttributeError(name)
                return getattr(real, name)

        file = self.root / "mods.zip"
        with zipfile.ZipFile(file, "w") as z:
            z.writestr("First/First.mod", "return {}")
        with patch.object(storage.ct, "CDLL", return_value=Old()):
            storage.extract(file, self.root / "old")
        self.assertTrue((self.root / "old/First/First.mod").exists())

    def test_settings(self):
        text = 'mods_settings = {\r\n First = {\r\n a = true\r\n b = "a"\r\n }\r\n Second = {\r\n a = true\r\n }\r\n}\r\n'
        self.assertEqual(len(list(entries(text, "First"))), 2)
        self.assertEqual(edited(text, {2: "false", 6: "false"}, "First"), text.replace("true", "false", 1))
        with self.assertRaises(ValueError):
            edited(text, {2: "1"})

    def test_manifest(self):
        s = 'return {\n load_after = { "A", },\n run = function() end,\n}\n'
        self.assertEqual(manifest.parse(s), {"load_after": ["A"]})
        out = manifest.update(s, {"require": ["Foo"], "load_after": ["B"]})
        self.assertEqual(manifest.parse(out), {"require": ["Foo"], "load_after": ["B"]})
        self.assertIn("run = function() end", out)

    def test_nexus(self):
        self.assertEqual(
            parse_link("nxm://warhammer40kdarktide/mods/2/files/3?key=abc&expires=123&user_id=55"),
            (2, 3, {"key": "abc", "expires": "123"}),
        )
        with self.assertRaises(ValueError):
            parse_link("nxm://other/mods/2/files/3")
        files = [
            {"category_id": 1, "name": "Main", "file_name": "main.zip"},
            {"category_id": 1, "name": "Alternative", "file_name": "alt.zip"},
        ]
        self.assertIsNone(choose_file(files))
        self.assertEqual(choose_file(files[:1]), files[0])
        self.assertFalse(
            source({"url": "", "nexus_picture_url": "https://staticdelivery.nexusmods.com/mods/4943/foo.jpg"})
        )

    def window(self):
        w = Hammer(self.cfg)
        w.show()
        self.app.processEvents()

        def done():
            w.lib.scan()
            w.close()
            self.app.processEvents()

        self.addCleanup(done)
        return w

    def test_pages(self):
        w = self.window()
        for name, _ in PAGES:
            w.go(name)
            self.app.processEvents()
        w.change_accent("#bd94fb")
        self.assertEqual(Library(self.cfg).config["accent"], "#bd94fb")
        w.go("Installed")
        w.set_layout("list")
        w.search.setText("first")
        QTest.qWait(175)
        self.assertEqual(w.visible, ["First"])
        w.select_mode()
        w.select_all()
        self.assertEqual(w.selection, {"First"})

    def test_hammer_icon_follows_the_accent(self):
        def check(window, accent):
            self.app.processEvents()
            logo = window.sidebar.findChild(QLabel, "hammerLogo")
            self.assertIn(f'fill="{accent}"', (self.cfg / "hammer.svg").read_text())
            images = [logo.pixmap(), window.windowIcon().pixmap(64)]
            if window.tray:
                images.append(window.tray.icon().pixmap(32))
            for pixmap in images:
                image = pixmap.toImage()
                pixels = [
                    image.pixelColor(x, y).name()
                    for x in range(image.width())
                    for y in range(image.height())
                    if image.pixelColor(x, y).alpha() == 255
                ]
                self.assertGreater(pixels.count(accent), len(pixels) // 4)
                self.assertGreater(len(set(pixels)), 2)  # The bevel and grip keep their shading.

        w = self.window()
        check(w, "#ff8138")
        w.lib.config["tray"] = True
        with patch("presence.tray_available", return_value=True):
            w.set_tray()
        try:
            self.assertIsNotNone(w.tray)
            w.change_accent("#65c9a4")
            check(w, "#65c9a4")
            w.change_accent("#368BD2")
            check(w, "#368bd2")
        finally:
            w.lib.config["tray"] = False
            w.set_tray()
        reopened = self.window()
        check(reopened, "#368bd2")
        reopened.replace_prefs({})
        check(reopened, "#ff8138")

    def test_click_toggle(self):
        w = self.window()
        c = w.cards[0]
        QTest.mouseClick(c, Qt.LeftButton, pos=QPoint(c.width() - 32, c.height() - 23))
        self.assertTrue(w.lib.dirty)
        self.assertFalse("First" in w.lib.enabled)
        self.assertTrue(w.apply())
        self.assertNotIn("First", Library(self.cfg).enabled)

    def test_move(self):
        w = self.window()
        w.go("Load order")
        w.orderlist.item(1).setSelected(True)
        w.orderlist.item(2).setSelected(True)
        w.move_selected("Top")
        self.assertEqual(w.lib.order, ["Second", "Third", "First"])
        self.assertTrue(w.lib.dirty)
        w.undo()
        self.assertFalse(w.lib.dirty)

    def test_download_mock(self):
        w = self.window()
        w.api_key = "fake"
        with patch(
            "online.api",
            return_value={
                "files": [{"version": "1.5", "category_id": 1, "uploaded_timestamp": 500, "file_id": 10}]
            },
        ):
            w.check_updates(["First"])
            for _ in range(100):
                QTest.qWait(15)
                if not w.job:
                    break
            self.assertEqual(w.page, "Updates")
            self.assertTrue(w.lib.update("First"))

    def test_profile_switch(self):
        w = self.window()
        p = w.profile_path("Other")
        storage.pack(w.lib, p)
        storage.Plan().install(w.lib, remove={"First"})
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(p)
        self.assertIn("First", w.lib.folders)
        self.assertTrue(w.profile_path("Default").exists())

    def test_switching_shows_what_changes(self):
        w = self.window()
        other = w.profile_path("Other")
        w.pack_profile(other)  # First and Third on, all at 1.0.
        self.assertFalse(any(lines for _, lines in w.profile_changes(other)))
        self.update_first(w, "2.0")
        for n in ("Fourth", "Fifth"):
            (self.mods / n).mkdir()
            (self.mods / n / (n + ".mod")).write_text("return {}")
        shutil.rmtree(self.mods / "Third")
        self.order.write_bytes(b"Fourth\r\nSecond\r\nFirst\r\nFifth\r\n")
        w.lib.scan()
        self.assertEqual(
            [(heading, lines) for heading, lines in w.profile_changes(other) if lines],
            [
                ("Turns on", ["Third"]),
                ("Turns off", ["Second"]),
                ("Not in this profile", ["Fifth, Fourth"]),
                ("Other versions", ["First Mod: 2.0 to 1.0"]),
            ],
        )
        shown = []

        def cancel():
            shown.extend(x.text() for x in w.steps[-1].findChildren(QLabel))
            w.steps[-1].reject()

        QTimer.singleShot(40, cancel)
        w.switch(other)
        self.assertIn("First Mod: 2.0 to 1.0", shown)
        self.assertEqual(w.lib.config.get("profile", "Default"), "Default", "nothing happens on Cancel")
        elsewhere = w.profile_path("Elsewhere")
        with zipfile.ZipFile(elsewhere, "w") as z:
            z.writestr("pack/mods/First/First.mod", "return {}")
            z.writestr("pack/mods/" + ORDER, "First")
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(elsewhere)
        self.assertEqual(w.lib.order, ["First"])

    def test_profile_preview_and_edits_after_restore(self):
        w = self.window()
        self.update_first(w, "2.0")
        other = w.profile_path("Saved")
        w.pack_profile(other)
        script = self.mods / "First/new.lua"
        script.write_text("patch")
        shutil.rmtree(self.mods / "Second")
        w.lib.scan()
        changes = dict(w.profile_changes(other))
        self.assertEqual(changes["Adds, turned off"], ["Second"])
        self.assertEqual(changes["Other files"], ["First Mod"])
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(other)
        with zipfile.ZipFile(w.profile_path("Default")) as outgoing:
            self.assertEqual(outgoing.read("mods/First/new.lua"), b"patch")
        self.assertFalse(w.lib.edited("First"))
        script.write_text("edit")
        self.assertTrue(w.lib.edited("First"))
        (self.mods / "First/First.mod").write_text('return {\n version = "3.0",\n}\n')
        w.reload()
        self.assertEqual(w.lib.version("First"), "3.0")

    def test_mod_settings_follow_profiles(self):
        config = self.root / "user_settings.config"
        game = "fullscreen = true\n"
        first = 'mods_settings = {\n\tFirst = {\n\t\ttext = "a}"\n\t}\n}\n'
        config.write_text(game + first + "vsync = false\n")
        w = self.window()
        w.lib.settings = config
        other = w.profile_path("Other")
        w.pack_profile(other)
        config.write_text('fullscreen = false\nmods_settings = {\n\tFirst = {\n\t\ttext = "b"\n\t}\n}\n')
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(other)
        self.assertEqual(config.read_text(), "fullscreen = false\n" + first)
        self.assertEqual(storage.saved_mod_settings(w.profile_path("Default")).count('"b"'), 1)
        self.assertTrue(list((self.cfg / "settings-backups").glob("*.config")))
        w.config("profile_settings", False)
        config.write_text("fullscreen = false\n")
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(w.profile_path("Default"))
        self.assertEqual(config.read_text(), "fullscreen = false\n")

    def test_reset_the_settings_of_one_mod(self):
        config = self.root / "user_settings.config"
        rest = "fullscreen = true\r\nmods_settings = {\r\n\tSecond = {\r\n\t\tFirst = {\r\n\t\t\ta = 1\r\n\t\t}\r\n\t}\r\n"
        mine = '\tFirst = {\r\n\t\ttext = "a}"\r\n\t\tspots = [\r\n\t\t\t{\r\n\t\t\t\tx = 1\r\n\t\t\t}\r\n\t\t]\r\n\t}\r\n'
        end = '\t"First two" = {\r\n\t}\r\n}\r\nFirst = {\r\n}\r\n'
        config.write_bytes(b"\xef\xbb\xbf" + (rest + mine + end).encode())
        before = config.read_bytes()
        w = self.window()
        w.lib.settings = config
        QTimer.singleShot(40, lambda: self.click(w.steps[-1], "Reset to defaults"))
        with patch.object(w, "confirm", return_value=True):
            w.mod_settings("First")
        self.assertEqual(config.read_bytes(), b"\xef\xbb\xbf" + (rest + end).encode())
        self.assertEqual(next((self.cfg / "settings-backups").glob("*.config")).read_bytes(), before)
        w.status.answer()
        self.assertEqual(config.read_bytes(), before)
        with patch.object(w, "confirm", return_value=False):
            w.reset_mod_settings("First")
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(storage.without_mod("vsync = true\n", "First"), "vsync = true\n")
        self.assertEqual(
            storage.without_mod("mods_settings = {\n\ta = {}\n\tb = {\n\t}\n}\n", "A"),
            "mods_settings = {\n\tb = {\n\t}\n}\n",
        )

    def test_profile_code(self):
        import profilecode

        w = self.window()
        w.lib.meta.setdefault("Third", {})["file_id"] = 77
        mods = profilecode.from_library(w.lib)
        code = profilecode.encode("Friends", mods)
        self.assertTrue(code.startswith(profilecode.PREFIX) and len(code) < 300)
        name, decoded = profilecode.decode(" " + code[:20] + "\n" + code[20:])
        self.assertEqual((name, decoded), ("Friends", [tuple(m) for m in mods]))
        self.assertEqual(decoded[0][1], 123)
        self.assertEqual(decoded[2][4], 77)
        for bad in ("", "HAMMER1-abc", code[:-6], "something else"):
            with self.assertRaises(ValueError):
                profilecode.decode(bad)
        tampered = profilecode.encode("x", [("../evil", 1, "", True, 0)])
        with self.assertRaises(ValueError):
            profilecode.decode(tampered)
        storage.pack(w.lib, w.profile_path("Saved"))
        self.assertEqual(profilecode.from_snapshot(w.lib, w.profile_path("Saved")), mods)

        shared = profilecode.encode(
            "Friends", [("Third", 0, "1.0", True, 0), ("First", 123, "", False, 0), ("Gone", 9, "", True, 5)]
        )
        QTimer.singleShot(50, lambda: w.steps[-1].accept())
        with patch.object(w, "download_code") as fetch:
            w.import_code(shared)
        self.assertEqual(w.lib.config["profile"], "Friends")
        self.assertTrue(w.profile_path("Default").exists() and w.profile_path("Friends").exists())
        self.assertEqual(w.lib.order[:2], ["Third", "First"])
        self.assertEqual(Library(self.cfg).enabled, {"Third"})
        fetch.assert_called_once_with([("Gone", 9, 5)])
        self.assertEqual(w.pending_code[0], "Friends")
        w.finish_code({"Unrelated"})
        self.assertTrue(w.pending_code)
        w.finish_code({"Gone"})
        self.assertIsNone(w.pending_code)
        self.assertIn(
            "Backups: Created profile Friends from a code · 3 mods",
            " | ".join(f"{k}: {t}" for k, t in self.activity()),
        )
        QTimer.singleShot(50, lambda: w.steps[-1].accept())
        with patch.object(w, "download_code"):
            w.import_code(shared)
        self.assertEqual(w.lib.config["profile"], "Friends 2")

    def test_adopt_legacy_servo_files(self):
        (self.cfg / RULES).unlink()
        dump(self.cfg / "metadata.json", {})
        old = self.cfg / "imported"
        dump(
            old / "mod_database.json",
            {
                "mod_database": [
                    {"folder": "Second", "name": {"en": "Second Mod", "de": "Zweite"}, "url": NEXUS + "5"},
                    {"folder": "Elsewhere", "name": "Not installed", "url": NEXUS + "6"},
                ]
            },
        )
        dump(
            old / "mandatory_obsolete_incompatible_dependencies.json",
            {
                "mandatory_order": ["Third"],
                "obsolete_mods": ["Gone"],
                "dependencies": [],
                "load_order": [{"before": "Third", "after": ["Second", "Faraway"]}],
                "incompatible_pairs": [{"mod1": "First", "mod2": "Other"}, {"mod1": "Nope", "mod2": "Never"}],
            },
        )
        (self.cfg / "rules").mkdir()
        (self.cfg / "rules/english_sort_order.txt").write_text("Third\n")
        dump(self.cfg / "settings.json", {"game": str(self.game), "data": "/old/servo"})
        lib = Library(self.cfg)
        lib.remember()
        self.assertEqual(lib.meta["Second"], {"name": "Second Mod", "url": NEXUS + "5"})
        self.assertNotIn("Elsewhere", lib.meta)
        self.assertEqual(
            Library(self.cfg).rules,
            {
                "load_order": [{"before": "Third", "after": ["Second"]}],
                "dependencies": [],
                "incompatible_pairs": [{"mod1": "First", "mod2": "Other"}],
                "obsolete_mods": [],
            },
        )
        self.assertFalse(old.exists() or (self.cfg / "rules").exists())
        self.assertTrue((self.cfg / "servo-legacy/imported/mod_database.json").is_file())
        self.assertNotIn("data", Library(self.cfg).config)
        lib.save_rules([])
        lib.remember()
        self.assertEqual(Library(self.cfg).rules["load_order"], [])

    def test_sort_order_file(self):
        from library import SORT_FILE, sort_names

        text = "# ╔══ header ══╗\n# [AUDIO]\nThird\n\n-- note\nGhost\r\nSecond\nThird\n"
        self.assertEqual(sort_names(text), ["Third", "Ghost", "Second"])
        self.l.rules = {}
        self.assertEqual(self.l.sorted_order(), ["First", "Second", "Third"])
        self.l.set_sort_file(text, "english_sort_order.txt")
        self.assertEqual(self.l.sorted_order(), ["Third", "Second", "First"])
        reopened = Library(self.cfg)
        self.assertEqual(reopened.sort_list, ["Third", "Ghost", "Second"])
        self.assertEqual(reopened.config["sort_name"], "english_sort_order.txt")
        reopened.rules = {"load_order": [{"before": "First", "after": ["Third"]}]}
        self.assertEqual(reopened.sorted_order(), ["First", "Third", "Second"])
        with self.assertRaises(ValueError):
            self.l.set_sort_file("# only comments\n", "empty.txt")
        self.l.clear_sort_file()
        self.assertFalse((self.cfg / SORT_FILE).exists())
        self.assertEqual(len(list((self.cfg / "rules-history").iterdir())), 1)
        self.assertEqual(Library(self.cfg).sort_list, [])

    def test_sort_order_file_install(self):
        from library import SORT_FILE

        dest = self.archive(
            {"pack/russian_sort_order.txt": "Second\n", "pack/english_sort_order.txt": "# c\nThird\nFirst\n"}
        )
        plan = storage.Plan()
        plan.add(dest)
        self.assertEqual(plan.sorting.name, "english_sort_order.txt")
        plan.install(self.l)
        self.assertEqual(self.l.sort_list, ["Third", "First"])
        self.assertIn("Third", (self.cfg / SORT_FILE).read_text())
        w = self.window()
        dropped = self.root / "mine.txt"
        dropped.write_text("Second\n")
        with patch.object(w, "review_install", return_value=False) as review:
            w.install([dropped])
        self.assertEqual(review.call_args.args[0].sorting, dropped)
        self.assertEqual(w.lib.sort_list, ["Second"])
        self.assertTrue(dropped.exists())
        bad = self.root / "notes.txt"
        bad.write_text("# nothing\n")
        with self.assertRaises(ValueError):
            w.install([bad])

    def test_sheet_fits_window(self):
        w = self.window()
        w.resize(930, 610)
        self.app.processEvents()
        w.lib.save_rules([("conflict", f"Mod{i}", f"Other{i}") for i in range(30)])
        overflow = []

        def show(dlg):
            dlg.fit()
            dlg.setGeometry(w.stage.rect())
            dlg.show()
            self.app.processEvents()
            overflow.append(dlg.scroll.verticalScrollBar().maximum())
            dlg.hide()

        with patch("panels.Sheet.exec", show):
            w.rules_editor()
            w.ask_item("Add mod", "Installed folder", [f"Mod {i}" for i in range(150)])
        self.assertEqual(overflow, [0, 0])

    def test_rules_round_trip(self):
        from library import rule_items, rules_from

        items = rule_items(self.l.rules)
        self.assertEqual(
            set(items),
            {
                ("before", "Third", "Second"),
                ("requires", "First", "Second"),
                ("conflict", "First", "Third"),
                ("obsolete", "Second", ""),
            },
        )
        self.assertEqual(rule_items(rules_from(items)), items)

    def test_rules_editor(self):
        from PySide6.QtWidgets import QComboBox, QPushButton

        w = self.window()
        seen = []

        def use(dlg):
            boxes = dlg.findChildren(QComboBox)
            first, kind, other = boxes
            first.setCurrentIndex(first.findData("Third"))
            kind.setCurrentIndex(kind.findData("conflict"))
            other.setEditText("FutureMod")
            add = next(b for b in dlg.findChildren(QPushButton) if b.text().strip() == "Add")
            add.click()
            seen.append(("conflict", "Third", "FutureMod") in rule_items(w.lib.rules))
            kind.setCurrentIndex(kind.findData("before"))
            first.setCurrentIndex(first.findData("Second"))
            other.setCurrentIndex(other.findData("Third"))
            with patch("sys.excepthook") as hook:
                add.click()  # Third already loads before Second.
            seen.append(hook.call_args.args[0] is ValueError)
            seen.append(("before", "Second", "Third") in rule_items(w.lib.rules))
            dlg.accept()

        from library import rule_items

        with patch("panels.Sheet.exec", lambda dlg: use(dlg)), patch("sys.excepthook") as unexpected:
            w.rules_editor()
        unexpected.assert_not_called()
        self.assertEqual(seen, [True, True, False])
        self.assertIn(("conflict", "Third", "FutureMod"), rule_items(Library(self.cfg).rules))

    def test_enable_requirements(self):
        w = self.window()
        w.go("Issues")
        w.fix_dependencies()
        self.assertIn("Second", w.lib.enabled)
        self.assertEqual(w.lib.order, ["Third", "Second", "First"])
        self.assertTrue(w.lib.dirty)
        self.assertNotIn("Second", Library(self.cfg).enabled)

    def test_settings_editor(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton, QTableWidget

        config = self.root / "user_settings.config"
        original = 'mods_settings = {\n First = {\n enabled = true\n text = "hello"\n }\n Second = {\n enabled = true\n }\n}\n'
        config.write_text(original)
        w = self.window()
        w.lib.settings = config

        def change():
            dlg = w.steps[-1]
            table = dlg.findChild(QTableWidget)
            table.cellWidget(0, 1).click()
            table.item(1, 1).setText("changed")
            next(b for b in dlg.findChildren(QPushButton) if "Save" in b.text()).click()

        QTimer.singleShot(20, change)
        w.mod_settings("First")
        self.assertEqual(config.read_text(), original.replace("true", "false", 1).replace("hello", "changed"))
        self.assertEqual(next((self.cfg / "settings-backups").glob("*.config")).read_text(), original)

    def test_local_only_no_request(self):
        from thumbs import Thumbnails

        thumbs = Thumbnails(self.l)
        with patch.object(thumbs.pool, "start") as start:
            self.assertIsNone(thumbs.get(self.l.info("Third")))
            self.assertIsNone(thumbs.get(self.l.info("First"), False))
            start.assert_not_called()

    def test_lazy_card_art_and_order(self):
        w = self.window()
        w.lib.order.reverse()
        w.sort = "Name"
        w.redraw()
        self.assertTrue(all(c.art is None for c in w.cards))
        self.assertEqual({c.n: c.pos for c in w.cards}, {"First": 3, "Second": 2, "Third": 1})
        self.app.processEvents()
        self.assertEqual(w.cards[0].art.cacheKey(), design.pattern().cacheKey())

    def test_drag_card_to_reorder(self):
        from PySide6.QtCore import QPoint

        w = self.window()
        self.assertEqual(w.lib.order[:3], ["First", "Second", "Third"])
        w.move_mod("First", "Third", True)
        self.assertEqual(w.lib.order[:3], ["Second", "Third", "First"])
        self.assertTrue(w.lib.dirty)
        self.assertEqual({c.n: c.pos for c in w.cards}, {"Second": 1, "Third": 2, "First": 3})
        w.move_mod("First", "Second", False)
        self.assertEqual(w.lib.order[:3], ["First", "Second", "Third"])
        self.assertFalse(w.lib.dirty)

        tiles = w.cards[0].parentWidget()
        self.app.processEvents()
        first, second = [c for c in w.cards if c.parentWidget() is tiles][:2]
        left = first.geometry().center() - QPoint(first.width() // 4, 0)
        right = first.geometry().center() + QPoint(first.width() // 4, 0)
        self.assertEqual(tiles.drop_spot(left), (first, False))
        self.assertEqual(tiles.drop_spot(right), (first, True))
        self.assertIs(tiles.drop_spot(second.geometry().center())[0], second)
        tiles.source = first
        tiles.show_marker(right)
        self.assertTrue(tiles.marker.isHidden())
        tiles.show_marker(second.geometry().center())
        self.assertFalse(tiles.marker.isHidden())

        w.sort = "Name"
        with patch.object(w, "hint") as hint:
            w.cards[0].drag(QPoint(5, 5))
        hint.assert_called_once()
        self.assertFalse(w.lib.dirty)

    def test_card_cover_cache(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QColor, QImage

        path = self.cfg / "covers/First.jpg"
        path.parent.mkdir()
        image = QImage(880, 540, QImage.Format_RGB32)
        image.fill(QColor("red"))
        self.assertTrue(image.save(str(path)))
        w = self.window()
        first = w.cards[0].art
        self.assertLess(first.width(), image.width())
        self.assertEqual(design.artwork(w, "First", {}).size(), image.size())
        w.redraw()
        self.app.processEvents()
        self.assertEqual(w.cards[0].art.cacheKey(), first.cacheKey())
        small = w.thumbs.card_pixmap(path, QSize(112, 70))
        self.assertEqual(small.height(), 70)
        self.assertGreaterEqual(small.width(), 112)
        old = path.stat().st_mtime_ns
        image.fill(QColor("blue"))
        self.assertTrue(image.save(str(path)))
        os.utime(path, ns=(old, old + 1_000_000_000))
        changed = w.thumbs.card_pixmap(path, QSize(112, 70))
        self.assertGreater(changed.toImage().pixelColor(0, 0).blue(), 240)

    def test_card_cover_retains_only_latest_size_per_path(self):
        from PySide6.QtCore import QSize

        from thumbs import Thumbnails

        thumbs = Thumbnails(self.l)
        paths = [self.root / name for name in ("one.jpg", "two.jpg")]
        for path in paths:
            self.assertTrue(design.pattern().save(str(path), "JPEG"))
        for i in range(1, 21):
            target = QSize(i * 64, 64)
            for path in paths:
                pixmap = thumbs.card_pixmap(path, target)
                self.assertFalse(pixmap.isNull())
                self.assertEqual(thumbs.scaled[path], (path.stat().st_mtime_ns, target, pixmap))
                self.assertIs(thumbs.card_pixmap(path, target), pixmap)
        self.assertEqual(set(thumbs.scaled), set(paths))

    def test_thumbnail_invalidates_scaled_art(self):
        w = self.window()
        url = source(w.lib.info("First"))
        path = w.thumbs.path(url)
        path.parent.mkdir(exist_ok=True)
        self.assertTrue(design.pattern().save(str(path), "JPEG"))
        w.thumbs.ready.emit(url)
        self.app.processEvents()
        self.assertIn(path, w.thumbs.scaled)
        with patch.object(w.thumbs.pool, "start") as start:
            w.refresh_thumb("First")
            start.assert_called_once()
        self.assertNotIn(path, w.thumbs.scaled)
        w.redraw()
        self.app.processEvents()
        self.assertIn(path, w.thumbs.scaled)
        w.thumbs.ready.emit(url)
        self.assertNotIn(path, w.thumbs.scaled)
        self.assertIsNone(w.cards[0].art)

    def test_thumbnail_fallback(self):
        import io

        from PySide6.QtCore import QBuffer, QByteArray, QIODevice

        from design import pattern
        from thumbs import fetch

        url = "https://staticdelivery.nexusmods.com/mods/4943/images/123/123.png"
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.WriteOnly)
        pattern().save(buf, "PNG")
        with (
            patch(
                "public.query",
                side_effect=[{"mod": {"pictureUrl": u}} for u in (url, "https://e.org/4943/a.png")],
            ),
            patch("thumbs.urlopen", side_effect=[io.BytesIO(bytes(raw))]) as http,
        ):
            self.assertTrue(fetch(NEXUS + "123").startswith(b"\xff\xd8"))
            self.assertEqual(http.call_args.args[0].full_url, url)
            with self.assertRaises(ValueError):
                fetch(NEXUS + "124")

    def test_reject_empty_profile(self):
        path = self.root / "empty.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mods/" + ORDER, "")
        with self.assertRaises(ValueError):
            storage.restore(self.l, path)
        self.assertTrue((self.mods / "First").is_dir())

    def test_manifest_rules_sort(self):
        (self.mods / "First/First.mod").write_text('return {\n load_before = {"Second"},\n}\n')
        self.l.scan()
        with self.assertRaises(ValueError):
            self.l.sorted_order()

    def test_install_review(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QListWidget, QPushButton

        w = self.window()
        source = self.archive({"A/A.mod": "return {}", "B/B.mod": "return {}"})

        def change():
            dlg = w.steps[-1]
            dlg.findChild(QCheckBox).setChecked(False)
            dlg.findChild(QListWidget).item(0).setCheckState(Qt.Unchecked)
            next(b for b in dlg.findChildren(QPushButton) if "Install" in b.text()).click()

        QTimer.singleShot(25, change)
        w.install([source])
        installed = {"A", "B"} & set(w.lib.order)
        self.assertEqual(len(installed), 1)
        self.assertFalse(installed & w.lib.enabled)

    def test_sidebar_toggle_centered(self):
        w = self.window()
        for height in (800, 610):
            w.resize(930, height)
            for compact in (False, True):
                QTest.qWait(25)
                toggle = w.rail_buttons[0]
                toggle.setFocus()
                self.assertEqual(w.small, compact)
                glyph = toggle.findChild(QLabel)
                self.assertEqual(glyph.geometry().center(), toggle.rect().center())
                QTest.mouseMove(toggle, toggle.rect().center())
                rail = w.sidebar.grab().toImage()
                scale = rail.devicePixelRatio()
                x, y = toggle.geometry().center().x(), toggle.y()
                background = rail.pixelColor(round(3 * scale), round(y * scale))
                for offset in (0, 3):
                    self.assertEqual(
                        rail.pixelColor(round(x * scale), round((y + offset) * scale)), background
                    )
                toggle.click()

    def test_collapsed_alignment(self):
        w = self.window()
        w.rail_buttons[0].click()
        self.assertTrue(w.small)
        for height in (610, 695, 742, 800):
            w.resize(930, height)
            QTest.qWait(25)
            for b in w.rail_buttons:
                glyph = b.findChild(QLabel)
                center = glyph.mapTo(w.sidebar, glyph.rect().center())
                frame = QRect(b.mapTo(w.sidebar, QPoint(0, 0)), b.size())
                self.assertLessEqual(abs(center.x() - w.sidebar.rect().center().x()), 1)
                self.assertLessEqual((center - frame.center()).manhattanLength(), 1)
                self.assertEqual(b.width(), 44)
                self.assertTrue(w.sidebar.rect().contains(frame))

    def test_inspect_mod_and_switch_to_actions(self):
        from PySide6.QtWidgets import QPushButton

        w = self.window()
        QTest.mouseClick(w.cards[0], Qt.LeftButton)
        QTest.qWait(210)
        self.assertEqual(w.inspecting, ("First", "Details"))
        self.assertFalse(w.inspector.isWindow())
        self.assertEqual(w.main.width() + w.inspector.width(), w.workspace.width())
        c = w.cards[1]
        QTest.mouseClick(c, Qt.LeftButton, pos=QPoint(c.width() - 25, 18))
        self.assertEqual(w.inspecting, ("Third", "Actions"))
        self.assertIn("Notes & metadata", [b.accessibleName() for b in w.inspector.findChildren(QPushButton)])
        w.escape()
        self.assertIsNone(w.inspecting)
        self.assertTrue(w.inspector.isHidden())

    def test_embedded_picker(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLineEdit

        w = self.window()
        states = []

        def choose():
            panel = w.steps[-1]
            states.append((panel.isWindow(), QApplication.activeModalWidget()))
            path = panel.findChild(QLineEdit)
            path.setText(str(self.order))
            QTest.keyClick(path, Qt.Key_Return)

        QTimer.singleShot(40, choose)
        self.assertEqual(w.pick_path("Test", str(self.mods)), str(self.order))
        self.assertEqual(states, [(False, None)])
        self.assertFalse(w.steps)

    def wait_request(self, w):
        for _ in range(100):
            QTest.qWait(15)
            if not w.job:
                return
        self.fail("Request did not complete")

    def test_nexus_login(self):
        from PySide6.QtWidgets import QPushButton

        w = self.window()
        w.account_btn.click()
        self.assertEqual(w.pref_tab, "Nexus Mods")
        with patch("desktop.open_target", return_value=True) as web:
            next(b for b in w.content.findChildren(QPushButton) if "Open Nexus login" in b.text()).click()
            self.assertEqual(web.call_args.args[1], "https://www.nexusmods.com/settings/api-keys")
        with patch("account.QApplication.clipboard") as clipboard:
            next(
                b for b in w.content.findChildren(QPushButton) if b.toolTip() == "Copy Nexus login link"
            ).click()
            clipboard.return_value.setText.assert_called_once_with(
                "https://www.nexusmods.com/settings/api-keys"
            )
        with patch("online.api", side_effect=ValueError("Invalid or expired Nexus key")):
            w.key_edit.setText("bad-key")
            QTest.keyClick(w.key_edit, Qt.Key_Return)
            self.wait_request(w)
            self.assertEqual(w.auth_state, "Logged out")
            self.assertFalse(w.api_key)
        with patch("online.api", return_value={"name": "Tester"}) as api:
            submit = next(b for b in w.content.findChildren(QPushButton) if b.text().strip() == "Log in")
            self.assertFalse(submit.isEnabled())
            w.key_edit.setText("dummy-token")
            self.assertTrue(submit.isEnabled())
            submit.click()
            self.wait_request(w)
            api.assert_called_once_with("dummy-token", "/v1/users/validate.json")
        self.assertEqual(w.username, "Tester")
        self.assertIn("Logged in", w.account_btn.toolTip())
        self.assertNotIn("dummy-token", (self.cfg / "settings.json").read_text())
        w.logout()
        self.assertFalse(w.api_key)
        self.assertIn("Logged out", w.account_btn.toolTip())

    def test_desktop_environment(self):
        import sys

        from desktop import host_env

        env = {
            "LD_LIBRARY_PATH": "/bundle:/host",
            "LD_LIBRARY_PATH_ORIG": "/host",
            "QT_PLUGIN_PATH": "/bundle/PySide6/plugins:/other",
            "QML2_IMPORT_PATH": "/bundle/qml",
            "WAYLAND_DISPLAY": "wayland-1",
        }
        with patch.object(sys, "_MEIPASS", "/bundle", create=True), patch.dict(os.environ, env, clear=True):
            clean = host_env()
            self.assertEqual(
                clean,
                {"LD_LIBRARY_PATH": "/host", "QT_PLUGIN_PATH": "/other", "WAYLAND_DISPLAY": "wayland-1"},
            )
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle:/host")
            del os.environ["LD_LIBRARY_PATH_ORIG"]
            self.assertNotIn("LD_LIBRARY_PATH", host_env())

    def test_open_buttons_and_fallback(self):
        from unittest.mock import Mock

        from PySide6.QtWidgets import QPushButton

        w = self.window()
        w.go("Game tools")
        with patch("desktop.subprocess.Popen") as spawn:
            spawn.side_effect = [
                Mock(args=["xdg-open"], poll=lambda: 1),
                Mock(poll=lambda: 0),
                Mock(poll=lambda: 0),
            ]
            next(
                b
                for b in w.content.findChildren(QPushButton)
                if b.toolTip() == "Open Darktide Mod Loader on Nexus"
            ).click()
            QTest.qWait(210)
            next(
                b
                for b in w.main.findChildren(QPushButton)
                if b.isVisible() and b.text().strip() == "Game folder"
            ).click()
            QTest.qWait(110)
            self.assertEqual(
                [call.args[0] for call in spawn.call_args_list],
                [["xdg-open", NEXUS + "19"], ["gio", "open", NEXUS + "19"], ["xdg-open", str(self.game)]],
            )
        with (
            patch("desktop.subprocess.Popen", side_effect=FileNotFoundError(2, "Missing")),
            patch.object(w, "message") as message,
        ):
            w.web(NEXUS + "8")
            self.assertIn(NEXUS + "8", message.call_args.args[1])
            self.assertIn("gio", message.call_args.args[1])

    def test_core_update_without_catalogue(self):
        from PySide6.QtWidgets import QPushButton

        from online import GAME

        (self.game / "binaries/mod_loader").touch()
        (self.mods / "base/base.mod").write_text("return {}")
        w = self.window()
        w.api_key = "demo"
        w.lib.meta["base"] = {"version": "unknown"}
        w.lib.meta["dmf"] = {"version": "1.0"}
        del w.lib.meta["First"]["url"]
        self.assertEqual(w.by_id(19), "base")
        self.assertEqual(w.by_id(8), "dmf")
        w.lib.rules = {}

        def response(key, path):
            return {"files": [{"file_id": 10 if "/19/" in path else 20, "category_id": 1, "version": "2.0"}]}

        with patch("online.api", side_effect=response) as api:
            w.check_updates()
            self.wait_request(w)
            self.assertEqual(
                [c.args[1] for c in api.call_args_list], [GAME + "19/files.json", GAME + "8/files.json"]
            )
        self.assertFalse(w.lib.update("base"))
        self.assertTrue(w.lib.update("dmf"))
        with patch.object(w, "ask_text", return_value=("1.0", True)):
            w.set_core_version("base")
        self.assertTrue(Library(self.cfg).update("base"))
        with patch.object(w, "batch") as batch:
            QTest.qWait(40)
            for title in ("Select all", "Update selected"):
                next(
                    b for b in w.main.findChildren(QPushButton) if b.text().strip() == title and b.isVisible()
                ).click()
            self.assertEqual(
                [item[:3] for item in batch.call_args.args[0]], [("base", 19, 10), ("dmf", 8, 20)]
            )
        self.assertNotIn("base", w.lib.order)
        self.assertNotIn("dmf", w.lib.order)

    def test_core_check_individual_and_ambiguous(self):
        from PySide6.QtWidgets import QPushButton

        from online import GAME

        (self.game / "binaries/mod_loader").touch()
        w = self.window()
        w.api_key = "demo"
        w.go("Game tools")
        files = [
            {"file_id": i, "category_id": 1, "version": "2.0", "name": "Variant " + str(i)} for i in (1, 2)
        ]
        with patch("online.api", side_effect=[{"files": files}, {"version": "2.0"}]) as api:
            next(b for b in w.content.findChildren(QPushButton) if b.text().strip() == "Check").click()
            self.wait_request(w)
            self.assertEqual(
                [c.args[1] for c in api.call_args_list], [GAME + "19/files.json", GAME + "19.json"]
            )
        self.assertEqual(w.lib.latest["base"], {"ambiguous": True, "version": "2.0", "page": 19})
        self.assertFalse(w.lib.update("base"))
        self.assertNotIn("dmf", w.lib.latest)

    def test_core_failure_does_not_skip_framework(self):
        w = self.window()
        w.api_key = "demo"
        with (
            patch(
                "online.api",
                side_effect=[
                    ValueError("Unavailable"),
                    {"files": [{"category_id": 1, "file_id": 2, "version": "1.1"}]},
                ],
            ),
            patch.object(w, "fail") as report,
        ):
            w.check_updates(["base", "dmf"])
            self.wait_request(w)
            self.assertIn("Darktide Mod Loader", report.call_args.args[0])
        self.assertTrue(w.lib.latest["base"]["failed"])
        self.assertTrue(w.lib.update("dmf"))

    def test_core_check_resumes_after_login(self):
        from online import GAME

        w = self.window()
        w.check_updates(["dmf"])
        self.assertEqual(w.pref_tab, "Nexus Mods")
        with patch(
            "online.api",
            side_effect=[{"name": "Tester"}, {"files": [{"category_id": 1, "file_id": 2, "version": "1.1"}]}],
        ) as api:
            w.authenticate("test-key")
            self.wait_request(w)
            self.assertEqual(api.call_args.args[1], GAME + "8/files.json")
        self.assertIsNone(w.pending_updates)
        self.assertTrue(w.lib.update("dmf"))
        self.assertEqual(w.page, "Updates")

    def test_free_nexus_approval_and_manual_install(self):
        from unittest.mock import patch

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton

        w = self.window()
        with patch("online.api", return_value={"name": "Tester", "is_premium": False}):
            w.authenticate("test-key")
            self.wait_request(w)
        self.assertIs(w.premium, False)
        file = self.root / "First update.zip"
        with zipfile.ZipFile(file, "w") as z:
            z.writestr("First/First.mod", "return {}")
            z.writestr("First/extra.txt", "updated")
        second = self.root / "Third.zip"
        with zipfile.ZipFile(second, "w") as z:
            z.writestr("Third/Third.mod", "return {}")
        items = [
            (
                "First",
                123,
                77,
                {},
                {"file_name": file.name, "size_in_bytes": file.stat().st_size, "version": "2.0"},
            ),
            (
                "Third",
                456,
                86,
                {},
                {"file_name": second.name, "size_in_bytes": second.stat().st_size, "version": "3.1"},
            ),
        ]
        w.lib.meta["First"] = {"nexus_picture_url": "cached"}
        file.rename(self.root / "payload")
        seen = []

        def approve():
            panel = w.download_panel
            seen.append(panel.counter.text())
            next(b for b in panel.sheet.findChildren(QPushButton) if "Open Nexus" in b.text()).click()
            w.receive_link("nxm://warhammer40kdarktide/mods/123/files/77?key=ab%2Bc&expires=4102444800")
            seen.append(panel.counter.text())
            panel.review.click()

        def download(key, mid, fid, params, dest, progress):
            seen.append((mid, fid, params))
            shutil.copyfile(self.root / "payload", dest)

        with (
            patch("nexus_downloads.downloads_dir", return_value=self.root),
            patch.object(w, "web") as web,
            patch("online.download", side_effect=download),
            patch.object(w, "review_install", return_value=False),
            patch("online.api") as api,
        ):
            QTimer.singleShot(30, approve)
            w.batch(items)
            self.wait_request(w)
            web.assert_called_once_with(NEXUS + "123?tab=files&file_id=77&nmm=1")
            # Only the release notes are requested. Approved links never ask for a download permission.
            self.assertTrue(all(c.args[1].endswith("/123/changelogs.json") for c in api.call_args_list))
        self.assertEqual(
            seen,
            [
                "1 of 2 ready",
                "All files ready. Continuing…",
                (123, 77, {"key": "ab+c", "expires": "4102444800"}),
            ],
        )
        self.assertEqual(w.lib.version("First"), "2.0")
        self.assertEqual(w.lib.version("Third"), "3.1")
        self.assertEqual((self.mods / "First/extra.txt").read_text(), "updated")
        self.assertTrue(second.exists())
        self.assertIsNone(w.download_panel)

    def test_premium_and_denied_link(self):
        from io import BytesIO
        from urllib.error import HTTPError

        from online import ApprovalRequired, api

        w = self.window()
        with patch("online.api", return_value={"name": "Tester", "is_premium": True}):
            w.authenticate("test-key")
            self.wait_request(w)
        self.assertTrue(w.premium)
        with patch(
            "online.urlopen", side_effect=HTTPError("https://example.com", 403, "denied", {}, BytesIO())
        ):
            with self.assertRaises(ApprovalRequired):
                api("demo", "/v1/files/1/download_link.json")
            with self.assertRaisesRegex(ValueError, "denied access"):
                api("demo", "/v1/files.json")
        with (
            patch("online.download", side_effect=ApprovalRequired("Needs approval")) as download,
            patch("online.Approvals") as approvals,
        ):
            w.batch([("First", 123, 1, {}, {"version": "2.0"})])
            self.wait_request(w)
            download.assert_called_once()
            approvals.return_value.run.assert_called_once()
            self.assertIsNone(approvals.call_args.args[-1], "no staged files to carry forward")
        self.assertEqual(w.auth_state, "Logged in")

    def test_stale_and_mismatched_approval(self):
        from nexus_downloads import Approvals

        w = self.window()
        with patch("nexus_downloads.downloads_dir", return_value=self.root):
            panel = Approvals(w, [("First", 123, 77, {}, {"file_name": "First.zip", "size_in_bytes": 8})])
        (self.root / "First.zip").write_bytes(b"short")
        panel.refresh()
        self.assertFalse(panel.review.isEnabled())
        self.assertFalse(
            panel.accept_link("nxm://warhammer40kdarktide/mods/125/files/77?key=test&expires=4102444800")
        )
        self.assertTrue(panel.accept_link("nxm://warhammer40kdarktide/mods/123/files/77?key=test&expires=1"))
        self.assertFalse(panel.review.isEnabled())
        (self.root / "First.zip").write_bytes(b"12345678")
        panel.refresh()
        self.assertTrue(panel.review.isEnabled())
        panel.sheet.deleteLater()

    def test_route_to_running_instance(self):
        from handoff import LinkRouter

        w = self.window()
        server = LinkRouter(self.cfg, self.root)
        self.addCleanup(server.close)
        try:
            self.assertTrue(server.start([]))
        except PermissionError:
            self.skipTest("Sandbox blocks local sockets")
        server.listen(w)
        client = LinkRouter(self.cfg, self.root)
        link = "nxm://warhammer40kdarktide/mods/123/files/77?key=sample&expires=4102444800"
        with patch.object(w, "receive_link") as received:
            self.assertFalse(client.start([link]))
            QTest.qWait(40)
            received.assert_called_once_with(link)

    def test_signed_download_credentials_stay_on_nexus(self):
        import io
        from urllib.parse import parse_qs, urlsplit

        from online import download

        _, _, params = parse_link(
            "nxm://warhammer40kdarktide/mods/123/files/8?key=a%2Bb%3D&expires=4102444800&user_id=123"
        )
        dest = self.root / "demo.archive"
        with patch(
            "online.urlopen",
            side_effect=[io.BytesIO(b'[{"URI":"https://example.org/file.zip"}]'), io.BytesIO(b"fixture")],
        ) as http:
            download("dummy-api", 123, 8, params, dest, lambda _: None)
        api_request, mirror = [call.args[0] for call in http.call_args_list]
        self.assertEqual(api_request.get_header("Apikey"), "dummy-api")
        self.assertEqual(
            parse_qs(urlsplit(api_request.full_url).query), {"key": ["a+b="], "expires": ["4102444800"]}
        )
        self.assertEqual(mirror.full_url, "https://example.org/file.zip")
        self.assertIsNone(mirror.get_header("Apikey"))
        self.assertEqual(dest.read_bytes(), b"fixture")

    def test_detect_versions_without_executing_lua(self):
        dump(self.mods / "First/info.json", {"version": "2.6.9"})
        for name in ("Second", "Third"):
            mod = self.mods / name
            (mod / f"{name}.mod").write_text("return {}")
            scripts = mod / "scripts/mods" / name
            scripts.mkdir(parents=True)
            if name == "Second":
                (scripts / "updater").mkdir()
                (scripts / "updater/version.lua").write_text("0.12.9\n")
            else:
                (scripts / "Third.lua").write_text(
                    'mod._info = {\n title="Third",\n version = "1.7.6"\n}\nerror("never run")'
                )
        self.l.latest["First"] = {"version": "2.7.4", "page": 123}
        self.l.meta["First"] = {"version": "unknown", "url": NEXUS + "123"}
        self.l.scan()
        self.assertEqual(self.l.version("First"), "2.6.9")
        self.assertEqual(self.l.version_source("First"), "info.json")
        self.assertTrue(self.l.update("First"))
        self.assertEqual(self.l.version("Second"), "0.12.9")
        self.assertEqual(self.l.version("Third"), "1.7.6")
        (scripts / "Third.lua").write_text('other = {\n version="3.2"\n}')
        self.l.scan()
        self.assertEqual(self.l.version("Third"), "")

    def test_archive_version_requires_matching_content(self):
        from library import folder_digest

        folder = self.mods / "First"
        self.l.meta["First"] = {
            "version": "7",
            "version_source": "Archive",
            "version_digest": folder_digest(folder),
            "notes": "Keep",
        }
        self.l.scan()
        self.assertEqual(self.l.version("First"), "7")
        self.assertEqual(self.l.version_source("First"), "Archive")
        (folder / "helper.lua").write_text("return 1")
        self.l.scan()
        self.assertEqual(self.l.version("First"), "1.0")
        self.assertEqual(set(self.l.meta["First"]), {"notes", "installed_digest"})
        self.assertTrue(self.l.edited("First"), "an update would replace this change")

    def test_local_build_date_is_not_a_release(self):
        self.l.meta["First"] = {"version": "Local 2026-11-07", "url": NEXUS + "123"}
        self.l.latest["First"] = {"version": "2027.01.01", "page": 123}
        self.assertFalse(self.l.update("First"))

    def test_snapshot_recovers_loader_framework_and_disabled_plugin(self):
        plugin = self.game / "binaries/_dt_mod_autopatch.dll"
        disabled = plugin.with_suffix(".dll.disabled")
        disabled.write_bytes(b"old")
        self.l.meta["base"] = {"version": "23.01"}
        self.l.meta["dmf"] = {"version": "26.11"}
        saved = storage.pack(self.l, self.root / "snapshot.zip")
        disabled.rename(plugin)
        plugin.write_bytes(b"new")
        self.l.meta["base"]["version"] = "24.01"
        self.l.meta["dmf"]["version"] = "26.12"
        storage.restore(self.l, saved)
        self.assertEqual(self.l.version("base"), "23.01")
        self.assertEqual(self.l.version("dmf"), "26.11")
        self.assertEqual(disabled.read_bytes(), b"old")
        self.assertFalse(plugin.exists())
        plan = storage.Plan()
        plan.add(self.archive({"binaries/_dt_mod_autopatch.dll": "update"}))
        plan.install(self.l)
        self.assertEqual(disabled.read_bytes(), b"update")
        self.assertFalse(plugin.exists())

    def test_order_keeps_comments_and_encoding(self):
        self.order.write_bytes(b"\xef\xbb\xbfFirst  -- early\r\n-- Second -- disabled\r\nThird\r\n")
        self.l.scan()
        self.l.order.reverse()
        self.l.enabled.add("Second")
        self.l.apply()
        self.assertEqual(
            self.order.read_bytes(), b"\xef\xbb\xbfThird\r\nSecond -- disabled\r\nFirst  -- early\r\n"
        )
        self.assertFalse(self.l.dirty)

    def test_prerelease_ordering(self):
        for current, new, expected in [
            ("1.5.0-beta4", "1.5.0", True),
            ("1.5.0", "1.5.0-rc1", False),
            ("v1.3", "1.3.0", False),
            ("1.2.9", "1.2.10", True),
            ("26.06.01", "26.5.9", False),
        ]:
            self.l.meta["First"] = {"version": current, "url": NEXUS + "123"}
            self.l.latest["First"] = {"version": new, "page": 123}
            self.assertEqual(self.l.update("First"), expected, (current, new))

    def test_selection_excludes_hidden_mods(self):
        w = self.window()
        w.select_mode()
        self.assertTrue(all(not b.isEnabled() for b in w.selection_buttons))
        w.collapse(("state", "Disabled"))
        w.select_all()
        self.assertEqual(w.selection, {"First", "Third"})
        w.search.setText("first")
        QTest.qWait(155)
        self.assertEqual(w.selection, {"First"})
        w.collapse(("state", "Enabled"))
        self.assertFalse(w.selection)
        self.assertTrue(all(not b.isEnabled() for b in w.selection_buttons))

    def test_failed_recheck_clears_stale_update(self):
        w = self.window()
        w.lib.latest["First"] = {"version": "2", "file_id": 10, "page": 123}
        w.api_key = "demo"
        with patch("online.api", side_effect=ValueError("Not available")), patch.object(w, "fail"):
            w.check_updates(["First"])
            self.wait_request(w)
        self.assertFalse(w.lib.update("First"))
        self.assertEqual(w.lib.latest["First"], {"failed": True, "page": 123})

    def test_update_survives_thumbnail_error(self):
        w = self.window()
        w.api_key = "demo"
        with (
            patch(
                "online.api",
                side_effect=[
                    {"files": [{"category_id": 1, "file_id": 3, "version": "2.0"}]},
                    OSError("No image"),
                ],
            ),
            patch.object(w, "fail") as fail,
        ):
            w.check_updates(["First"])
            self.wait_request(w)
            fail.assert_not_called()
        self.assertTrue(w.lib.update("First"))

    def test_files_request_continues_after_sign_in(self):
        w = self.window()
        w.get_files("First")
        self.assertEqual(w.pref_tab, "Nexus Mods")
        with patch.object(w, "get_files") as resumed, patch("online.api", return_value={"name": "Tester"}):
            w.authenticate("dummy")
            self.wait_request(w)
            resumed.assert_called_once_with("First", 123)

    def test_manual_archive_match_and_unversioned_replacement(self):
        w = self.window()
        path = self.root / "First-123-2.0.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("First/First.mod", "return {}")
        record = {
            "file_id": 14,
            "version": "2.0",
            "size_in_bytes": path.stat().st_size,
            "file_name": path.name,
            "page": 123,
        }
        dump(self.cfg / "updates.json", {"First": record})
        dump(self.cfg / "imported-versions.json", {"First": {"version": "1.0"}})
        w.reload()
        with patch.object(w, "review_install", return_value=False):
            w.install([path])
            self.assertEqual(w.lib.version("First"), "2.0")
            self.assertEqual(w.lib.version_source("First"), "Nexus filename and size")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("First/First.mod", "return {name='custom build'}")
            w.install([path])
            self.assertEqual(w.lib.version("First"), "")

    def test_update_buttons_follow_checkboxes(self):
        from PySide6.QtWidgets import QCheckBox, QPushButton

        w = self.window()
        w.lib.latest["First"] = {"version": "2.0", "file_id": 10, "page": 123}
        w.go("Updates")
        QTest.qWait(40)
        buttons = {b.text().strip(): b for b in w.main.findChildren(QPushButton) if b.isVisible()}
        update = buttons["Update selected"]
        toggle = buttons["Select all"]
        self.assertFalse(update.isEnabled())
        toggle.click()
        self.assertTrue(update.isEnabled())
        self.assertEqual(toggle.text().strip(), "Clear all")
        toggle.click()
        self.assertFalse(w.content.findChild(QCheckBox).isChecked())
        self.assertFalse(update.isEnabled())

    def test_letter_revisions(self):
        for current, new, expected in [
            ("6.5.0b", "6.5.0c", True),
            ("6.5.0", "6.5.0b", True),
            ("6.5.0b", "6.5.0", False),
            ("6.5.0b", "6.5.1", True),
        ]:
            self.l.meta["First"] = {"version": current, "url": NEXUS + "123"}
            self.l.latest["First"] = {"version": new, "page": 123}
            self.assertEqual(self.l.update("First"), expected, (current, new))

    def test_backup_accepts_old_dates_and_legacy_names(self):
        raw = self.root / "legacy.zip"
        with zipfile.ZipFile(raw, "w") as z:
            z.writestr("New/New.mod", "return {}")
            z.writestr("New/XXXX.lua", "y")
        raw.write_bytes(raw.read_bytes().replace(b"XXXX", b"\xd6\xd0\xce\xc4"))
        storage.extract(raw, self.root / "legacy")
        plan = storage.Plan()
        plan.add(self.root / "legacy")
        plan.install(self.l)
        old = self.mods / "First/old.lua"
        old.write_text("x")
        os.utime(old, (0, 0))
        (self.mods / "First" / os.fsdecode(b"\xd6\xd0.txt")).write_text("by hand")
        storage.restore(self.l, storage.backup(self.l))
        self.assertEqual(old.read_text(), "x")
        self.assertEqual(len(list((self.mods / "New").iterdir())), 2)

    def test_restore_order_listing_core(self):
        self.order.write_text("dmf\n# note\nFirst\n-- Second\nThird\n")
        self.l.scan()
        saved = storage.pack(self.l, self.root / "core.zip")
        storage.Plan().install(self.l, remove={"First"})
        storage.restore(self.l, saved)
        self.assertEqual(self.l.order, ["First", "Second", "Third"])
        self.assertEqual(self.l.enabled, {"First", "Third"})

    def test_rule_edit_keeps_verified_version(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLineEdit, QPushButton

        from library import folder_digest

        (self.mods / "Third/Third.mod").write_text("return {\n}\n")
        dump(
            self.cfg / "metadata.json",
            {"Third": {"version": "7", "version_digest": folder_digest(self.mods / "Third")}},
        )
        w = self.window()

        def change():
            dlg = w.steps[-1]
            dlg.findChildren(QLineEdit)[1].setText("First")
            next(b for b in dlg.findChildren(QPushButton) if "Save" in b.text()).click()

        QTimer.singleShot(20, change)
        w.aml_settings("Third")
        self.assertEqual(w.lib.constraints["Third"], {"load_after": ["First"]})
        self.assertEqual(w.lib.version("Third"), "7")
        (self.mods / "Third/extra.lua").write_text("different build")
        self.assertEqual(Library(self.cfg).version("Third"), "")

    def test_number_settings_accept_decimals(self):
        self.assertEqual(edited("a = 1\n", {0: "1.5"}), "a = 1.5\n")
        for value in ("true", '"1"'):
            with self.assertRaises(ValueError):
                edited("a = 1\n", {0: value})

    def test_mirror_spaces_and_connection_errors(self):
        import io
        from urllib.error import URLError

        from online import Job, download

        with patch(
            "online.urlopen",
            side_effect=[io.BytesIO(b'[{"URI":"https://e.org/a b%20c.zip?md5=x-_&e=1"}]'), io.BytesIO(b"z")],
        ) as http:
            download("k", 1, 2, {}, self.root / "m.archive", lambda _: None)
        self.assertEqual(http.call_args.args[0].full_url, "https://e.org/a%20b%20c.zip?md5=x-_&e=1")

        def raising(error):
            def fn(_):
                raise error

            job = Job(fn)
            job.run()
            return job.error

        self.assertIn("connection", raising(URLError("no route")))
        self.assertTrue(raising(RuntimeError()))

    def test_collection_link(self):
        w = self.window()
        with patch.object(w, "collection") as opened:
            w.handle_link("nxm://warhammer40kdarktide/collections/abc123/revisions/4")
            w.handle_link("nxm://warhammer40kdarktide/collections/abc123/revisions/latest")
        self.assertEqual([c.args[0] for c in opened.call_args_list], ["abc123/revisions/4", "abc123"])
        with self.assertRaises(ValueError):
            w.handle_link("nxm://skyrim/collections/abc123/revisions/4")

    def test_refresh_after_outside_change(self):
        w = self.window()
        with patch.object(w, "reload") as reload:
            w.refresh_outside()
            reload.assert_not_called()
        (self.mods / "Added").mkdir()
        (self.mods / "Added/Added.mod").write_text("return {}")
        w.toggle(["First"], False)
        w.refresh_outside()
        self.assertNotIn("Added", w.lib.folders)
        w.undo()
        w.refresh_outside()
        self.assertIn("Added", w.lib.folders)
        self.assertFalse(w.lib.changed_outside())

    def test_running_game_blocks_changes(self):
        w = self.window()
        self.session.return_value = ("running", time.time() - 300)
        with patch.object(w, "confirm", side_effect=lambda title, *_: title != "Darktide is running"):
            w.remove({"First"})
            self.assertTrue((self.mods / "First").is_dir())
            with patch("storage.patch") as change:
                w.change_patch(True)
                change.assert_not_called()
            self.session.return_value = ("", 0)
            w.remove({"First"})
        self.assertFalse((self.mods / "First").exists())

    def test_delete_snapshot_and_remember_view(self):
        w = self.window()
        saved = storage.backup(w.lib)
        with patch.object(w, "confirm", return_value=True):
            w.delete_backup(saved)
        self.assertFalse(saved.exists())
        w.set_filter("sort", "Name")
        w.resize(930, 700)
        self.app.processEvents()
        w.close()
        self.assertEqual(Library(self.cfg).config["window"], [930, 700])
        again = self.window()
        self.assertEqual((again.sort, again.width(), again.height()), ("Name", 930, 700))

    def test_files_list_starts_with_current_release(self):
        from online import ordered_files

        files = [
            {"file_id": 1, "category_name": "OLD_VERSION", "uploaded_timestamp": 1},
            {"file_id": 2, "category_name": "OPTIONAL", "uploaded_timestamp": 9},
            {"file_id": 3, "category_name": "MAIN", "uploaded_timestamp": 5},
            {"file_id": 4, "category_name": "MAIN", "uploaded_timestamp": 8},
            {"file_id": 5, "category_name": "ARCHIVED", "uploaded_timestamp": 10},
        ]
        self.assertEqual([f["file_id"] for f in ordered_files(files)], [4, 3, 2, 1])

    def test_changelog(self):
        w = self.window()
        w.api_key = "demo"
        w.lib.meta["First"]["version"] = "1.9"
        for data, expected in [
            ([], "not written"),
            ({"1.8": ["Old"], "2.0": ["B &amp; C"], "1.10": ["A"]}, "2.0\n•  B & C\n\n1.10\n•  A"),
        ]:
            with patch("online.api", return_value=data), patch.object(w, "message") as shown:
                w.changelog("First")
                self.wait_request(w)
            self.assertIn(expected, shown.call_args.args[1])
            self.assertNotIn("Old", shown.call_args.args[1])

    def test_menu_opens_below_its_button(self):
        from PySide6.QtWidgets import QPushButton

        w = self.window()
        button = next(b for b in w.main.findChildren(QPushButton) if b.text().strip() == "Filters")
        QTest.mouseClick(button, Qt.LeftButton)
        top = button.mapTo(w.stage, QPoint(0, button.height())).y()
        self.assertAlmostEqual(w.actions.panel.y(), top, delta=8)
        next(b for b in w.actions.buttons if b.accessibleName() == "Category…").click()
        self.assertAlmostEqual(w.actions.panel.y(), top, delta=8)

    def slow_request(self, w):
        import threading

        started = threading.Event()

        def run(progress):
            while True:
                started.set()
                progress("Working")
                threading.Event().wait(0.01)

        done = []
        w.work(run, done.append)
        started.wait(2)
        return done

    def test_cancel_request(self):
        w = self.window()
        done = self.slow_request(w)
        w.go("Updates")
        QTest.qWait(30)
        self.assertTrue(w.status.cancel.isVisible())
        w.status.cancel.click()
        self.wait_request(w)
        self.assertIsNone(w.job)
        self.assertEqual((done, w.status.text()), ([], "Cancelled the Nexus request"))

    def test_quit_during_request(self):
        w = self.window()
        self.slow_request(w)
        with patch("online.QApplication.quit") as quit_app:
            w.close()
            self.assertFalse(w.isVisible())
            self.wait_request(w)
            quit_app.assert_called_once()
        w.closing = False

    def test_snapshot_names_describe_the_change(self):
        for files in ({"First/First.mod": "return {}"}, {"A/A.mod": "1", "B/B.mod": "2"}):
            shutil.rmtree(self.root / "dest", ignore_errors=True)
            plan = storage.Plan()
            plan.add(self.archive(files))
            plan.install(self.l)
        storage.Plan().install(self.l, remove={"A"}, reason="Removal")
        names = [storage.snapshot_name(p, self.l) for p in sorted((self.cfg / "backups").glob("*.zip"))]
        self.assertEqual(
            names, ["Before updating First Mod", "Before installing 2 mods", "Before removing A"]
        )

    def test_numbered_browser_download(self):
        from nexus_downloads import Approvals

        w = self.window()
        (self.root / "First.zip").write_bytes(b"old")
        (self.root / "First(1).zip").write_bytes(b"12345678")
        (self.root / "First extra.zip").write_bytes(b"12345678")
        with patch("nexus_downloads.downloads_dir", return_value=self.root):
            panel = Approvals(w, [("First", 123, 77, {}, {"file_name": "First.zip", "size_in_bytes": 8})])
        self.assertEqual(panel.ready, [(0, self.root / "First(1).zip")])
        panel.sheet.deleteLater()

    def test_link_handler_and_running_launch(self):
        import desktop

        (self.root / "mimeapps.list").write_text(
            "[Added Associations]\nx-scheme-handler/nxm=other.desktop;\n"
            "[Default Applications]\nx-scheme-handler/nxm=hammer.desktop;other.desktop;\n"
        )
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}):
            self.assertEqual(desktop.nxm_handler(), "hammer.desktop")
        w = self.window()
        self.session.return_value = ("running", time.time() - 300)
        with patch("desktop.open_target") as opened:
            w.launch(True)
            opened.assert_not_called()

    def test_scheduled_check_stays_quiet(self):
        w = self.window()
        w.api_key = "demo"
        with patch("online.api", side_effect=ValueError("Not available")), patch.object(w, "fail") as fail:
            w.check_updates(automatic=True)
            self.wait_request(w)
            fail.assert_not_called()
        self.assertIn("failed", w.status.text())

    def log(self, body, name="console-2026-12-19-23.30.41-a.log"):
        folder = self.game.parent / "logs/console_logs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text("23:30:40.000 [Lua] INFO start\n" + body + "\n[Log end]\n")
        return path

    MOD_CRASH = (
        "<<Crash Dump>>C:\\\\a.dmp<</Crash Dump>>\n"
        "<<Lua Stack>>  [0] =[C]: in function peer_id\n"
        "  [1] @scripts/managers/player_manager.lua:496: in function local_player\n"
        '  [2] ./../mods/First/scripts/mods/First/First.lua:88:in function <[string "./../mods/First/sc..."]:82>\n'
        "  [3] ./../mods/dmf/scripts/mods/dmf/modules/core/hooks.lua:199: in function update\n"
        "  [4] ./../mods/Third/scripts/x.lua:5: in function update\n<</Lua Stack>>"
    )

    def test_crash_names_the_mod(self):
        import crashes

        def read(body):
            path = self.log(body)
            crashes.cached.cache_clear()
            return crashes.inspect(path)

        crash = read(self.MOD_CRASH)
        self.assertEqual((crash.kind, crash.mods, crash.where), ("mod", ("First", "Third"), "First.lua:88"))
        self.assertIsNone(read("23:30:41.000 [Lua] [MOD][First][ERROR] harmless"))
        dump = "\n<<Crash Dump>>x<</Crash Dump>>\n"
        late = read(
            "23:29:00.000 [Lua] [MOD][Third][ERROR] old\n23:30:41.000 [Lua] [MOD][First][ERROR] bad\n"
            "23:30:43.000 [Lua] x" + dump
        )
        self.assertEqual((late.kind, late.mods, late.error), ("hint", ("First",), "bad"))
        loader = read(
            "x Error executing file './mod_loader'." + dump + "<<Script Error>>nil value<</Script Error>>"
        )
        self.assertEqual((loader.kind, loader.error), ("loader", "nil value"))
        engine = read(dump + "<<Error Context>>\nParticleSystem\t#ID[3]\n<</Error Context>>")
        self.assertEqual((engine.kind, engine.error), ("engine", "ParticleSystem #ID[3]"))
        self.assertEqual(crashes.resolve("funny_h...", ["funny_hats", "First"]), "funny_hats")
        self.assertEqual(crashes.resolve("firs...", ["First", "Firm"]), "First")
        self.assertEqual(crashes.resolve("f...", ["First", "Firm"]), "")

    def crash_window(self):
        path = self.log(self.MOD_CRASH)
        os.utime(path, (4102444800, 4102444800))
        config = Library(self.cfg).config
        dump(self.cfg / "settings.json", {**config, "settings_path": str(path.parent.parent / "u.config")})
        return self.window()

    def test_crash_banner_and_disable(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton

        w = self.crash_window()
        self.assertTrue(w.banners.isVisible())
        self.assertEqual(w.suspect(w.crash), "First")

        def press():
            next(b for b in w.steps[-1].findChildren(QPushButton) if "Disable" in b.text()).click()

        QTimer.singleShot(40, press)
        next(b for b in w.banners.findChildren(QPushButton) if "See what" in b.text()).click()
        self.assertEqual(Library(self.cfg).enabled, {"Third"})
        self.assertFalse(w.banners.isVisible())
        self.assertFalse(self.window().banners.isVisible())

    def dismiss_buttons(self, w):
        from PySide6.QtWidgets import QPushButton

        return [b for b in w.content.findChildren(QPushButton) if b.toolTip() == "Dismiss" and b.isVisible()]

    def test_banner_dismissal_keeps_the_crash_listed(self):
        w = self.crash_window()
        self.assertTrue(w.banners.isVisible())
        w.dismiss_crash()
        self.assertFalse(w.banners.isVisible())
        config = Library(self.cfg).config
        self.assertIn("crash_seen", config)
        self.assertNotIn("dismissed_crashes", config)
        later = self.window()
        self.assertFalse(later.banners.isVisible())
        later.go("Issues")
        self.app.processEvents()
        self.assertEqual(len(self.dismiss_buttons(later)), 1)

    def test_crashes_count_in_the_sidebar(self):
        w = self.crash_window()
        (issues,) = [b for b in w.rail_buttons if b.accessibleName() == "Issues"]
        counts = [x.text() for x in issues.findChildren(QLabel) if x.text().isdigit()]
        self.assertEqual(counts, [str(len(w.problems) + 1)])

    def test_missing_loader_is_flagged(self):
        (self.game / "binaries/mod_loader").unlink()
        w = self.window()
        w.go("Installed")
        self.app.processEvents()
        heads = [x.text() for x in w.banners.findChildren(QLabel)]
        self.assertTrue(w.banners.isVisible())
        self.assertIn("Darktide Mod Loader is missing", heads)
        w.go("Updates")
        self.app.processEvents()
        self.assertFalse(w.banners.isVisible(), "Updates shows the row itself")
        install = [b for b in w.content.findChildren(QPushButton) if b.text().strip() == "Install"]
        self.assertEqual([b.objectName() for b in install], ["primary"])

    def test_up_to_date_mods_fold_into_one_row(self):
        w = self.window()
        w.lib.meta["First"] = {"version": "1.0", "url": NEXUS + "123"}
        w.lib.latest["First"] = {"version": "1.0", "file_id": 5, "page": 123}
        w.go("Updates")

        def shown():
            self.app.processEvents()
            return [x.text() for x in w.content.findChildren(QLabel) if not x.isHidden()]

        self.assertIn("1 mod up to date", shown())
        self.assertNotIn("Version 1.0, up to date", shown())
        self.click(w, "Show")
        self.assertIn("Version 1.0, up to date", shown())
        self.click(w, "Hide")
        self.assertNotIn("Version 1.0, up to date", shown())

    def test_dismissing_a_listed_crash(self):
        w = self.crash_window()
        crash_id = w.crash.id
        w.go("Issues")
        self.app.processEvents()
        (button,) = self.dismiss_buttons(w)
        button.click()
        self.app.processEvents()
        self.assertEqual(self.dismiss_buttons(w), [])
        self.assertTrue(any("No crashes found" in x.text() for x in w.content.findChildren(QLabel)))
        self.assertIsNone(w.crash, "the banner shows the crash that was just dismissed")
        self.assertEqual(Library(self.cfg).config["dismissed_crashes"], [crash_id])
        later = self.window()
        self.assertFalse(later.banners.isVisible())
        later.go("Issues")
        self.app.processEvents()
        self.assertEqual(self.dismiss_buttons(later), [])

    def test_dismissed_crashes_are_capped(self):
        import crashpage

        w = self.crash_window()
        crash_id = w.crash.id
        w.dismiss([f"old-{i}" for i in range(crashpage.KEPT + 5)])
        w.dismiss([crash_id])
        w.dismiss([crash_id])
        kept = Library(self.cfg).config["dismissed_crashes"]
        self.assertEqual(len(kept), crashpage.KEPT)
        self.assertEqual(kept[-1], crash_id)
        self.assertEqual(len(set(kept)), len(kept), "an id that is dismissed twice is kept once")

    def test_crash_found_when_game_closes(self):
        w = self.window()
        self.session.return_value = ("running", time.time() - 300)
        w.watch_game()
        self.assertIn(
            "Darktide running",
            [b.accessibleName() or b.toolTip() for b in w.rail_buttons]
            + [x.text() for x in w.play.findChildren(QLabel)],
        )
        path = self.log(self.MOD_CRASH)
        w.lib.settings = path.parent.parent / "u.config"
        with patch.object(w, "alert") as alert:
            w.after_game()
            self.assertIn("First Mod", alert.call_args.args[2])
            # A later session that left no log does not report the same crash again.
            alert.reset_mock()
            w.game_since = time.time() + 60
            w.after_game()
            self.assertEqual(alert.call_args.args[1], "Darktide closed without a log")
        self.session.return_value = ("", 0)
        w.watch_game()
        self.assertIn("Launch modded", [x.text() for x in w.play.findChildren(QLabel)])

    def test_finder_always_lands_on_the_mod(self):
        import random

        from finder import Finder, closure

        random.seed(7)
        for _ in range(400):
            mods = [f"m{i}" for i in range(random.randint(2, 40))]
            needs = {m: random.sample(mods[:i], 1) for i, m in enumerate(mods) if i and random.random() < 0.3}
            finder = Finder.start(mods, set(mods), needs)
            bad, limit = random.choice(mods), finder.steps + 1
            while finder.phase in ("split", "confirm"):
                tested = set(finder.testing)
                self.assertEqual(closure(tested, needs), tested)
                finder.answer(bad in tested)
            self.assertEqual((finder.phase, finder.suspects), ("found", [bad]))
            self.assertLessEqual(finder.step, limit)
        finder = Finder.start(mods, set(mods), {})
        while finder.phase in ("split", "confirm"):
            finder.answer(True)
        self.assertEqual(finder.phase, "unclear")

    def test_finder_starts_with_the_likeliest_mods(self):
        import random

        from finder import Finder, closure

        random.seed(11)
        for _ in range(400):
            mods = [f"m{i}" for i in range(random.randint(2, 30))]
            needs = {m: random.sample(mods[:i], 1) for i, m in enumerate(mods) if i and random.random() < 0.3}
            bad = random.choice(mods)
            likely = random.sample(mods, min(len(mods), random.randint(1, 3)))
            finder = Finder.start(mods, set(mods), needs, likely)
            limit = finder.steps + 1
            while finder.phase in ("split", "confirm"):
                tested = set(finder.testing)
                self.assertEqual(closure(tested, needs), tested)
                finder.answer(bad in tested)
            self.assertEqual((finder.phase, finder.suspects), ("found", [bad]))
            self.assertLessEqual(finder.step, limit)
        # A good first guess needs a single test, without a second one that would be the same.
        finder = Finder.start(mods, set(mods), {}, [mods[1]])
        self.assertEqual(set(mods) - set(finder.testing), {mods[1]})
        finder.answer(False)
        self.assertEqual((finder.phase, finder.suspects, finder.step), ("found", [mods[1]], 1))

    def test_finder_reads_the_log_after_a_test(self):
        self.MOD_CRASH = "23:33:40.000 [Lua] playing\n" + self.MOD_CRASH
        w = self.crash_window()
        w.lib.rules["dependencies"] = []
        crash = w.crash
        self.assertEqual(w.case(crash)[1].suspects, ["First"])
        with patch.object(w, "confirm", return_value=True) as ask:
            w.start_finder(crash)
        self.assertIn("First Mod, the likeliest", ask.call_args.args[1])
        self.assertEqual(w.finder.testing, ["Third"])
        self.assertEqual(w.test_result(), (None, ""))

        def play(body, minutes=9):
            path = self.log(
                f"23:30:41.000 <<crashify-property>>Mod:Third = true<</crashify-property>>\n{body}\n"
                f"23:{30 + minutes}:41.000 [Lua] x",
                "console-2030-01-01-10.00.00-t.log",
            )
            crashes.cached.cache_clear()
            os.utime(path, (time.time() + 60, time.time() + 60))
            w.redraw()
            primary = [
                b.text().strip() for b in w.content.findChildren(QPushButton) if b.objectName() == "primary"
            ]
            return w.test_result()[0], primary

        self.assertEqual(play(self.MOD_CRASH), (True, ["Still broken"]))
        self.assertEqual(
            play(self.ENGINE_CRASH.replace("Mod:First = true", "x = 1")), (None, ["Launch again"])
        )
        self.assertEqual(play("fine"), (False, ["Problem gone"]))
        self.assertEqual(play("fine", 0)[0], None, "too short to say anything")
        play("fine")
        w.finder_answer(False)
        self.assertEqual((w.finder.phase, w.finder.suspects), ("found", ["First"]))
        with patch.object(w, "confirm", return_value=True):
            w.stop_finder()

    def test_finder_takes_back_answers(self):
        w = self.window()
        w.lib.rules["dependencies"] = []
        before = self.order.read_bytes()

        def back():
            return [b for b in w.content.findChildren(QPushButton) if "Take back" in b.text()]

        with patch.object(w, "confirm", return_value=True):
            w.start_finder()
            self.assertFalse(back(), "nothing answered yet")
            first = w.finder.testing, w.finder.suspects, w.finder.step
            began = w.finder.state["since"]
            path = self.log(
                "".join(
                    f"23:30:41.000 <<crashify-property>>Mod:{n} = true<</crashify-property>>\n"
                    for n in first[0]
                )
                + "23:39:41.000 [Lua] x",
                "console-2030-01-01-10.00.00-t.log",
            )
            crashes.cached.cache_clear()
            os.utime(path, (began + 0.001, began + 0.001))
            w.lib.config["settings_path"] = str(path.parent.parent / "u.config")
            w.lib.save()
            w.reload()
            read = w.test_result()
            self.assertIn("closed normally", read[1])
            w.finder_answer(True)
            w.finder_answer(True)
            self.assertEqual(w.finder.phase, "unclear")
            w.resize(930, 620)
            self.app.processEvents()
            self.assertLessEqual(w.content.minimumSizeHint().width(), w.area.viewport().width())
            back()[0].click()
            self.assertEqual(w.finder.phase, "confirm")
            again = self.window()  # The answers are kept when Hammer closes.
            again.take_back_answer()
            self.assertEqual((again.finder.testing, again.finder.suspects, again.finder.step), first)
            self.assertEqual(Library(self.cfg).enabled, set(first[0]))
            self.assertEqual(again.test_result(), read, "the log of that test still counts")
            self.assertFalse(again.finder.state["past"])
            again.stop_finder()
        self.assertEqual(self.order.read_bytes(), before)

    def test_finder_asks_which_problem(self):
        w = self.crash_window()
        with patch.object(w, "decision", return_value=1), patch.object(w, "confirm", return_value=True):
            w.start_finder()
        self.assertIsNone(w.finder.state["target"])

    def test_finder_survives_restart_and_restores(self):
        w = self.window()
        w.lib.rules["dependencies"] = []
        before = self.order.read_bytes()
        with patch.object(w, "confirm", return_value=True):
            w.start_finder()
        self.assertEqual(len(Library(self.cfg).enabled), 1)
        again = self.window()
        self.assertTrue(again.banners.isVisible())
        with patch.object(again, "confirm", return_value=True):
            while again.finder.phase in ("split", "confirm"):
                again.finder_answer("Third" in again.lib.enabled)
            self.assertEqual((again.finder.phase, again.finder.suspects), ("found", ["Third"]))
            again.stop_finder({"Third"})
            self.assertEqual(Library(self.cfg).enabled, {"First"})
            again.toggle(["Third"], True)
            again.apply()
            again.start_finder()
            self.assertNotEqual(self.order.read_bytes(), before)
            again.stop_finder()
        self.assertEqual(self.order.read_bytes(), before)
        self.assertFalse((self.cfg / "finder.json").exists())

    def test_update_that_removes_the_patch(self):
        from library import PATCH

        db = self.game / "bundle/bundle_database.data"
        db.parent.mkdir(exist_ok=True)
        db.write_bytes(b"data" + PATCH.encode())
        w = self.window()
        self.assertTrue(w.lib.config["modded"])
        self.assertFalse(w.banners.isVisible())
        db.write_bytes(b"new game data")
        w.watch_game()
        self.assertTrue(w.banners.isVisible())
        w.keep_vanilla()
        w.watch_game()
        self.assertFalse(w.banners.isVisible())

    def test_approvals_continue_when_ready(self):
        from nexus_downloads import Approvals

        w = self.window()
        (self.root / "First.zip").write_bytes(b"12345678")
        items = [("First", 123, 77, {}, {"file_name": "First.zip", "size_in_bytes": 8})]
        with (
            patch("nexus_downloads.downloads_dir", return_value=self.root),
            patch("nexus_downloads.PAUSE", 20),
            patch.object(w, "batch") as batch,
        ):
            Approvals(w, items).run()
        batch.assert_called_once_with(items, {77: self.root / "First.zip"}, None)
        self.assertFalse(w.steps)

    def test_requirements(self):
        w = self.window()
        w.lib.enabled.add("Second")
        w.apply()
        with patch.object(w, "confirm", return_value=False) as confirm:
            w.remove({"Second"})
        self.assertIn("Still needed by First Mod", confirm.call_args.args[1])
        w.lib.rules["dependencies"].append(
            {"required": "Extra", "dependents": ["Third"], "url": NEXUS + "55"}
        )
        found = w.missing_requirements(
            {"First", "Third"}, {"First": [(8, "DMF", ""), (77, "Assets", "3.0+")]}
        )
        self.assertEqual(found["Extra"], ["Extra", 55, "", ["Third"]])
        self.assertEqual(found["Nexus 77"], ["Assets", 77, "3.0+", ["First Mod"]])
        self.assertEqual(len(found), 2)

    def test_review_shows_versions(self):
        w = self.window()
        new = self.archive({"New/New.mod": 'return {\n version = "3.0",\n}', "First/First.mod": "return {}"})
        describe = w.version_change
        self.assertEqual(describe("New", new / "New", {}), "New   3.0")
        self.assertEqual(describe("First", new / "First", {"First": {"version": "1.2"}}), "1.0   →   1.2")
        self.assertIn("older", describe("First", new / "First", {"First": {"version": "0.9"}}))
        self.assertEqual(describe("First", new / "First", {"First": {"version": "1.0"}}), "Reinstall   1.0")
        self.assertIn("unknown version", describe("First", new / "First", {}))

    def test_nexus_feeds_without_account(self):
        import public

        def mods(start, count):
            return [
                {
                    "modId": i,
                    "name": f"Mod {i}",
                    "summary": "A &amp; B<br />C",
                    "pictureUrl": None,
                    "endorsements": 1234,
                }
                for i in range(start, start + count)
            ]

        w = self.window()
        w.go("Browse")
        w.search.setText("hud *tweak*")
        pages = [
            {"mods": {"totalCount": 60, "nodes": mods(1000, 50)}},
            {"mods": {"totalCount": 60, "nodes": mods(1050, 10)}},
        ]
        with patch("public.query", side_effect=pages) as query:
            QTest.keyClick(w.search, Qt.Key_Return)
            self.wait_request(w)
            sent = query.call_args.args[1]
            self.assertEqual(sent["f"]["name"], [{"value": "hud tweak", "op": "WILDCARD"}])
            self.assertEqual((len(w.remote), len(w.visible), w.feed), (50, 50, "Popular"))
            self.assertEqual(w.remote["Nexus 1000"]["description"], "A & B C")
            w.load_feed("Popular", True)
            self.wait_request(w)
            self.assertEqual((query.call_args.args[1]["o"], len(w.remote)), (50, 60))
        with patch("public.query", return_value={"mods": {"totalCount": 0, "nodes": []}}) as query:
            w.load_feed("Trending")
            self.wait_request(w)
            self.assertIn("createdAt", query.call_args.args[1]["f"])
        self.assertEqual(w.feed, "Popular")
        self.assertEqual(
            [public.short(n) for n in (815, 1234, 11000, 1234567)], ["815", "1.2k", "11k", "1.2M"]
        )

    def test_public_requests_carry_no_key(self):
        import io

        import public

        self.public.side_effect = [io.BytesIO(b'{"data": {"mod": {"name": "x"}}}')]
        self.assertEqual(public.details(5), {"name": "x"})
        request = self.public.call_args.args[0]
        self.assertNotIn("apikey", {k.casefold() for k in [*request.headers, *request.unredirected_hdrs]})

    def test_command_bar(self):
        w = self.window()
        w.command_bar()
        bar = w.commands
        self.assertIn("Launch modded", [c[0] for c in bar.shown])
        QTest.keyClicks(bar.search, "first")
        self.assertEqual(bar.shown[0][0], "First Mod")
        QTest.keyClick(bar.search, Qt.Key_Return)
        QTest.qWait(20)
        self.assertIsNone(w.commands)
        self.assertEqual(w.inspecting, ("First", "Details"))
        w.command_bar()
        QTest.keyClicks(w.commands.search, "zzqx")
        self.assertFalse(w.commands.shown)
        QTest.keyClick(w.commands.search, Qt.Key_Escape)
        self.assertIsNone(w.commands)
        self.assertTrue(w.workspace.isEnabled())

    def test_header_stays_on_one_row(self):
        w = self.window()
        for page in ("Installed", "Browse"):
            w.go(page)
            for width in (930, 1000, 1100, 1280, 1600):
                for inspect in (False, True):
                    w.resize(width, 640)
                    if bool(w.inspecting) != inspect:
                        w.details("First")
                    QTest.qWait(15)
                    items = [w.title.itemAt(i).widget() for i in range(w.title.count())]
                    shown = [x for x in items if x and x.isVisible()]
                    where = (page, width, inspect)
                    self.assertEqual(len({x.geometry().center().y() // 3 for x in shown}), 1, where)
                    for a, b in pairwise(shown):
                        self.assertLess(a.geometry().right(), b.geometry().left(), where)
                    self.assertGreaterEqual(w.search.width(), 100, where)
                    self.assertLessEqual(shown[-1].geometry().right(), w.main.width() - 24, where)
            w.close_inspector()

    def test_search_icon_is_centred(self):
        w = self.window()
        middle = w.search.rect().center().y()
        self.assertLessEqual(abs(w.search.glass.geometry().center().y() - middle), 1)
        w.search.setText("x")
        self.assertLessEqual(abs(w.search.wipe.geometry().center().y() - middle), 1)
        w.search.wipe.click()
        self.assertEqual(w.search.text(), "")

    def test_desktop_notification(self):
        tool = self.root / "bin/notify-send"
        tool.parent.mkdir()
        tool.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.root}/sent"\necho default\n')
        tool.chmod(0o755)
        w = self.window()
        with (
            patch.dict(os.environ, {"PATH": f"{tool.parent}:{os.environ['PATH']}"}),
            patch("health.QApplication.platformName", return_value="wayland"),
            patch.object(w, "isActiveWindow", return_value=True) as active,
            patch.object(w, "receive_link") as opened,
        ):
            w.alert("notify_game", "Title", "Seen")
            self.assertFalse(w.notices)
            active.return_value = False
            w.alert("notify_game", "-Title", "Body")
            for _ in range(60):
                QTest.qWait(20)
                if not w.notices:
                    break
            opened.assert_called_once_with("")
        arguments = (self.root / "sent").read_text().splitlines()
        self.assertIn(f"--icon={self.cfg / 'hammer.svg'}", arguments)
        self.assertEqual(arguments[-3:], ["--", "-Title", "Body"])

    def test_waiting_notifications_end_with_hammer(self):
        """Each one used to report an error when the window it belonged to was destroyed."""
        tool = self.root / "bin/notify-send"
        tool.parent.mkdir()
        tool.write_text("#!/bin/sh\nexec sleep 20\n")
        tool.chmod(0o755)
        w = self.window()
        with (
            patch.dict(os.environ, {"PATH": f"{tool.parent}:{os.environ['PATH']}"}),
            patch("health.QApplication.platformName", return_value="wayland"),
            patch.object(w, "isActiveWindow", return_value=False),
        ):
            w.alert("notify_game", "Title", "Never clicked")
            QTest.qWait(50)
            process = next(iter(w.notices))
            self.assertEqual(process.state(), process.ProcessState.Running)
            w.close()
        self.assertFalse(w.notices)
        self.assertEqual(process.state(), process.ProcessState.NotRunning)

    def test_card_size_ignores_the_scroll_bar(self):
        """A card height that followed the scroll bar could switch the bar on and off until Hammer crashed."""
        area = design.QScrollArea()
        area.setWidgetResizable(True)
        holder = QWidget()
        layout = design.box(design.QVBoxLayout, holder, 24)
        tiles = design.Tiles([QWidget() for _ in range(9)], False)
        layout.addWidget(tiles)
        layout.addStretch()
        area.setWidget(holder)
        area.show()
        for width in range(900, 1700, 7):
            sizes = set()
            for policy in (Qt.ScrollBarAlwaysOn, Qt.ScrollBarAlwaysOff):
                area.setVerticalScrollBarPolicy(policy)
                area.resize(width, 400)
                QApplication.processEvents()
                sizes.add((tiles.cols, tiles.height()))
            self.assertEqual(len(sizes), 1, width)

    def test_wheel_does_not_change_numbers(self):
        w = self.window()
        w.go("Backups")
        field = w.findChild(design.Number)
        value = field.value()
        for delta in (120, -120):
            event = QWheelEvent(
                QPoint(5, 5),
                field.mapToGlobal(QPoint(5, 5)),
                QPoint(),
                QPoint(0, delta),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(field, event)
        self.assertEqual(field.value(), value)
        self.assertNotIn("limit", w.lib.config)

    def test_damaged_finder_file(self):
        for state in ([], {"suspects": ["First"], "testing": []}, {"suspects": "x", "testing": 4}):
            dump(self.cfg / "finder.json", state)
            self.assertIsNone(self.window().finder)

    def test_outside_changes_wait_for_the_command_bar(self):
        w = self.window()
        with patch.object(w.lib, "changed_outside", return_value=True), patch.object(w, "reload") as reload:
            w.command_bar()
            w.refresh_outside()
            reload.assert_not_called()
            w.close_commands()
            w.refresh_outside()
            reload.assert_called_once()

    def click(self, w, name, kind=QPushButton):
        """Click the visible control with this name or text."""
        self.app.processEvents()
        for b in w.findChildren(kind):
            if b.isVisible() and name in (b.text().strip(), b.accessibleName()):
                b.click()
                self.app.processEvents()
                return b
        self.fail("No visible control named " + name)

    def update_for(self, w, n, version):
        w.lib.meta[n] = {"version": "1.0", "url": NEXUS + "123"}
        w.lib.latest[n] = {"version": version, "file_id": 5, "page": 123}

    def test_unusable_preferences_fall_back(self):
        config = {"limit": True, "scale": 101, "cards": "Huge", "accent": "red", "notify": 1, "date": None}
        self.l.config.update(config)
        for key in config:
            self.assertEqual(self.l.pref(key), options.PREFS[key][0], key)
        self.l.config.update(limit=3, scale=125)
        self.assertEqual((self.l.pref("limit"), self.l.pref("scale")), (3, 125))
        for key, (default, _) in options.PREFS.items():
            self.assertTrue(options.accepts(key, default), key)

    def test_settings_file(self):
        w = self.window()
        w.lib.config.update(
            remember_key=True, download_dir="/private", limit=4, cards="Large", accent="#65c9a4"
        )
        out = self.root / "mine.json"
        with patch.object(w, "pick_path", return_value=str(out)):
            w.export_prefs()
        saved = json.loads(out.read_text())
        self.assertEqual(
            saved[prefs.FORMAT], {"thumbnails": False, "limit": 4, "cards": "Large", "accent": "#65c9a4"}
        )
        self.assertNotIn(str(self.root), out.read_text())
        with patch.object(w, "confirm", return_value=True):
            w.reset_prefs()
        self.assertEqual(w.lib.pref("limit"), 15)
        for key in ("game", "remember_key", "download_dir"):
            self.assertIn(key, w.lib.config)
        saved[prefs.FORMAT].update(game="/elsewhere", after_launch="explode")
        out.write_text(json.dumps(saved))
        with (
            patch.object(w, "pick_path", return_value=str(out)),
            patch.object(w, "confirm", return_value=True),
        ):
            w.import_prefs()
        self.assertEqual((w.lib.pref("limit"), w.lib.pref("cards")), (4, "Large"))
        self.assertEqual(w.lib.config["game"], str(self.game))
        self.assertEqual(w.lib.pref("after_launch"), "stay")
        out.write_text("[1]")
        with patch.object(w, "pick_path", return_value=str(out)), self.assertRaises(ValueError):
            w.import_prefs()

    def test_pin_and_skip_updates(self):
        w = self.window()
        self.update_for(w, "First", "2.0")
        self.assertTrue(w.lib.update("First"))
        w.go("Updates")
        {t: f for t, f, _ in w.ignore_actions("First")}["Skip 2.0"]()
        self.assertFalse(w.lib.update("First"))
        self.assertEqual(Library(self.cfg).meta["First"]["skipped"], "2.0")
        self.click(w, "Offer 2.0 again")
        self.assertTrue(w.lib.update("First"))
        {t: f for t, f, _ in w.ignore_actions("First")}["Skip 2.0"]()
        w.lib.latest["First"]["version"] = "2.1"
        self.assertTrue(w.lib.update("First"), "a newer release shows again")
        {t: f for t, f, _ in w.ignore_actions("First")}["Pin this version"]()
        w.lib.latest["First"]["version"] = "3.0"
        self.assertFalse(w.lib.update("First"))
        self.click(w, "Unpin")
        self.assertTrue(w.lib.update("First"))

    def test_pinned_core_component(self):
        w = self.window()
        (self.game / "binaries/mod_loader").touch()
        w.lib.meta["dmf"] = {"version": "1.0", "pinned": True}
        w.lib.latest["dmf"] = {"version": "2.0", "file_id": 5, "page": 8}
        w.go("Updates")
        texts = [x.text() for x in w.content.findChildren(QLabel)]
        self.assertTrue(any("Pinned" in t for t in texts))
        self.assertFalse(
            any(b.accessibleName() == "Update Darktide Mod Framework" for b in w.findChildren(QCheckBox))
        )

    def snapshots(self):
        return sorted(p.stem.split(" ", 2)[-1] for p in (self.cfg / "backups").glob("*.zip"))

    def test_backup_triggers(self):
        self.l.config.update(backup_remove=False)
        storage.Plan().install(self.l, remove=["Third"], reason="Removal")
        self.assertEqual(self.snapshots(), [])
        self.assertNotIn("Third", self.l.folders)
        plan = storage.Plan()
        plan.add(self.mods / "Second")
        plan.install(self.l)
        self.assertEqual(self.snapshots(), ["Update Second"])
        self.l.config.update(backup_install=False, backup_edit=False)
        self.assertIsNone(storage.automatic(self.l, "Manifest"))
        storage.restore(self.l, next((self.cfg / "backups").glob("*.zip")))
        self.assertIn("Restore", self.snapshots(), "restoring always saves one")

    def test_backup_settings_are_on_backups(self):
        w = self.window()

        def names():
            return {
                x.accessibleName() for x in w.content.findChildren(design.Switch) if x.isVisibleTo(w.content)
            }

        wanted = {
            "Before installing or updating",
            "Before removing or repairing",
            "Before editing a mod's .mod file",
            "Before a modded launch",
            "Include game settings in backups",
            "Limit automatic backups",
        }
        w.go("Backups")
        self.assertEqual(names(), wanted)
        for name in sorted(wanted):  # Each one changes without an error.
            self.click(w, name, design.Switch)
            self.app.processEvents()
        self.assertFalse(w.lib.pref("backup_install"))
        self.assertTrue(w.lib.pref("backup_settings"))
        w.go("Settings")
        for tab in prefs.TABS:
            w.switch_preferences(tab)
            self.assertFalse(names() & wanted, tab)
        w.search.setText("modded launch")  # The search still finds them.
        QTest.qWait(160)
        self.assertIn("Before a modded launch", names())

    def test_older_backups_fold(self):
        folder = self.cfg / "backups"
        folder.mkdir(parents=True)
        for day in range(1, 6):
            (folder / f"2026-01-0{day} 10.00.00.000000 Install {day}.zip").write_bytes(b"x")
        w = self.window()

        def titles():
            panels = w.content.findChildren(QWidget, "panel")
            return [
                t
                for p in panels
                for x in p.findChildren(QLabel)
                if (t := x.text()).startswith("Before installing ") and t[-1].isdigit()
            ]

        w.go("Backups")
        self.assertEqual(titles(), ["Before installing 5", "Before installing 4", "Before installing 3"])
        self.assertIn("2 older backups", [x.text() for x in w.content.findChildren(QLabel)])
        self.click(w, "Show")
        self.assertEqual(len(titles()), 5)
        self.click(w, "Hide")
        self.assertEqual(len(titles()), 3)
        (folder / "2026-01-01 10.00.00.000000 Install 1.zip").unlink()
        (folder / "2026-01-02 10.00.00.000000 Install 2.zip").unlink()
        w.redraw()
        self.assertFalse([x for x in w.content.findChildren(QLabel) if "older backup" in x.text()])

    def test_backup_count_limit(self):
        folder = self.cfg / "backups"
        folder.mkdir(parents=True)
        for day in range(1, 6):
            (folder / f"2026-01-0{day} 10.00.00.000000 Install.zip").write_bytes(b"x")
        (folder / "2025-01-01 10.00.00.000000 Manual.zip").write_bytes(b"x")
        w = self.window()
        w.pref_tab = "Library"
        w.go("Settings")
        self.assertIsNone(w.content.findChild(design.Number))
        w.go("Backups")
        field = w.content.findChild(design.Number)
        field.setValue(2)
        self.click(w, "Limit automatic backups", design.Switch)
        self.app.processEvents()
        storage.prune(w.lib)
        self.assertEqual(len(list(folder.glob("*.zip"))), 6, "nothing goes while the limit is off")
        w.go("Backups")
        field = w.content.findChild(design.Number)
        self.assertEqual((field.value(), field.isHidden()), (2, True))
        self.click(w, "Limit automatic backups", design.Switch)
        self.app.processEvents()
        self.assertFalse(w.content.findChild(design.Number).isHidden())
        self.assertEqual(len(list(folder.glob("*.zip"))), 6, "turning it on waits for the next backup")
        storage.prune(w.lib)
        self.assertEqual(
            sorted(p.name[:10] for p in folder.glob("*.zip")), ["2025-01-01", "2026-01-04", "2026-01-05"]
        )

    def test_backup_size_limit(self):
        folder = self.cfg / "backups"
        folder.mkdir(parents=True)
        for day in range(1, 6):
            (folder / f"2026-01-0{day} 10.00.00.000000 Install.zip").write_bytes(b"x" * 1024 * 1024)
        (folder / "2025-01-01 10.00.00.000000 Manual.zip").write_bytes(b"x" * 1024 * 1024)
        with patch.dict(options.PREFS, backup_size=(0, (0, 1, 3))):
            self.l.config["backup_size"] = 3
            storage.prune(self.l)
            self.assertEqual(len(self.snapshots()), 4)
            (folder / "2026-01-06 10.00.00.000000 Install.zip").write_bytes(b"x" * 4 * 1024 * 1024)
            self.l.config["backup_size"] = 1
            storage.prune(self.l)
        left = sorted(p.name[:10] for p in folder.glob("*.zip"))
        self.assertEqual(left, ["2025-01-01", "2026-01-06"], "the newest and manual ones stay")

    def test_backup_before_launch_only_after_changes(self):
        self.assertIsNone(storage.before_launch(self.l))
        self.l.config["backup_launch"] = True
        self.assertTrue(storage.before_launch(self.l))
        self.assertIsNone(storage.before_launch(self.l))
        (self.mods / "First/extra.lua").write_text("return 1")
        self.assertTrue(storage.before_launch(self.l))

    def test_game_settings_in_backups(self):
        settings = self.root / "user_settings.config"
        settings.write_text("volume = 1\n")
        w = self.window()
        w.lib.settings = settings
        storage.backup(w.lib)
        plain = next((self.cfg / "backups").glob("*.zip"))
        self.assertIsNone(storage.saved_settings(plain))
        plain.unlink()
        w.lib.config["backup_settings"] = True
        path = storage.backup(w.lib)
        for answer, expected in ((1, "volume = 2\n"), (2, "volume = 1\n")):
            settings.write_text("volume = 2\n")
            with patch.object(w, "decision", return_value=answer):
                w.restore(path)
            self.assertEqual(settings.read_text(), expected)
        kept = list((self.cfg / "settings-backups").glob("*.config"))
        self.assertEqual([p.read_text() for p in kept], ["volume = 2\n"])

    def test_notification_switches(self):
        w = self.window()
        with (
            patch("health.QApplication.platformName", return_value="wayland"),
            patch("health.shutil.which", return_value="/usr/bin/notify-send"),
            patch("health.QProcess") as process,
            patch.object(w, "isActiveWindow", return_value=False),
        ):
            w.lib.config["notify_updates"] = False
            w.alert("notify_updates", "a", "b")
            process.assert_not_called()
            w.alert("notify_game", "a", "b")
            process.assert_called_once()
            w.lib.config["notify"] = False
            w.alert("notify_game", "a", "b")
            process.assert_called_once()

    def test_download_folder_and_clearing(self):
        folder = self.root / "incoming"
        folder.mkdir()
        w = self.window()
        w.config("download_dir", str(folder))
        self.assertEqual(downloads_dir(w.lib), folder)
        inside, outside = folder / "new.zip", self.root / "other.zip"
        for path, n in ((inside, "New"), (outside, "Other")):
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"{n}/{n}.mod", "return {}")
        with (
            patch.object(w, "review_install", return_value=True),
            patch("app.QFile.moveToTrash", return_value=(True, "")) as trash,
        ):
            w.install([inside])
            trash.assert_not_called()
            w.config("clear_archives", True)
            w.install([inside, outside])
            trash.assert_called_once_with(str(inside))
            trash.reset_mock()

            def partly(plan, *_):
                plan.mods.pop("New")
                return True

            both = folder / "both.zip"
            with zipfile.ZipFile(both, "w") as z:
                z.writestr("New/New.mod", "return {}")
                z.writestr("More/More.mod", "return {}")
            with patch.object(w, "review_install", side_effect=partly):
                w.install([both])
            trash.assert_not_called()
        folder.rename(self.root / "gone")
        self.assertNotEqual(downloads_dir(w.lib), folder)

    def test_opening_page(self):
        dump(self.cfg / "settings.json", {**self.l.config, "start_page": "Updates"})
        self.assertEqual(self.window().page, "Updates")
        dump(
            self.cfg / "settings.json", {**self.l.config, "start_page": "Last used", "last_page": "Profiles"}
        )
        w = self.window()
        self.assertEqual(w.page, "Profiles")
        w.go("Issues")
        w.close()
        self.assertEqual(Library(self.cfg).config["last_page"], "Issues")

    def test_start_minimised(self):
        w = Hammer(self.cfg)
        self.addCleanup(w.close)
        w.lib.config["start_small"] = True
        with patch("presence.tray_available", return_value=False):
            w.begin()
            self.assertTrue(w.isMinimized())
        w.begin(links=True)
        w.show_window()
        self.assertTrue(w.isVisible() and not w.isMinimized())

    def test_tray_keeps_hammer_running(self):
        w = Hammer(self.cfg)
        w.lib.config.update(tray=True, start_small=True)
        with (
            patch("presence.tray_available", return_value=True),
            patch("presence.QApplication.quit") as leave,
        ):
            w.begin()
            self.assertFalse(w.isVisible())
            w.receive_link("")
            self.assertTrue(w.isVisible())
            w.close()
            self.app.processEvents()
            self.assertFalse(w.isVisible())
            leave.assert_not_called()
            # A question asked from the tray has to be visible.
            w.toggle(["First"], False)
            seen = []
            QTimer.singleShot(100, lambda: (seen.append(w.isVisible()), w.steps[-1].reject()))
            w.from_tray(lambda: w.launch(True))
            self.assertEqual(seen, [True])
            w.undo()
            w.hide()
            w.quit_app()
            self.app.processEvents()
            leave.assert_called_once()
        w.lib.config["tray"] = False
        w.set_tray()
        self.assertTrue(QApplication.quitOnLastWindowClosed())
        w.close()

    def test_launch_menu_offers_what_the_main_button_does_not(self):
        w = self.window()
        w.lib.config["launch"] = "modded"
        with patch.object(w, "menu") as menu:
            w.launch_menu()
        names = [i[0] for i in menu.call_args[0][0] if i]
        self.assertEqual(names[:2], ["Launch vanilla instead", "Steam launch options"])
        self.assertNotIn("Launch modded", names)
        self.assertEqual(names[2:] == ["Review issues first"], bool(w.lib.active_issues()))
        w.lib.config["launch"] = "vanilla"
        with patch.object(w, "menu") as menu:
            w.launch_menu()
        self.assertEqual(menu.call_args[0][0][0][0], "Launch modded instead")
        with patch.object(w, "menu") as menu, patch.object(w.lib, "active_issues", return_value=[]):
            w.launch_menu()
        self.assertFalse(any(i and i[0] == "Review issues first" for i in menu.call_args[0][0]))
        with patch.object(w, "menu") as menu, patch.object(w.lib, "active_issues", return_value=["x"]):
            w.launch_menu()
        items = menu.call_args[0][0]
        with patch.object(w, "go") as go:
            next(i for i in items if i and i[0] == "Review issues first")[1]()
        go.assert_called_once_with("Issues")

    def test_launch_preferences(self):
        w = self.window()
        w.lib.config.update(launch="vanilla", launch_warn=False)
        w.redraw()
        main = next(b for b in w.rail_buttons if b.objectName() == "railLaunch")
        self.assertEqual(main.accessibleName(), "Launch vanilla")
        self.assertTrue(w.lib.issues())
        with (
            patch.object(w, "change_patch", return_value=True) as patcher,
            patch.object(w, "confirm") as ask,
            patch("pages.desktop.open_target") as opened,
        ):
            main.click()
            patcher.assert_called_once_with(False)
            w.launch_failed()
            w.launch(True)
            w.launch_failed()
            ask.assert_not_called()
            self.assertEqual(opened.call_count, 2)
            w.lib.config["launch_warn"] = True
            ask.return_value = False
            w.launch(True)
            self.assertEqual(opened.call_count, 2)
        done = opened.call_args[0][2]
        with patch.object(w, "put_away") as away, patch.object(w, "quit_app") as leave:
            done()
            away.assert_not_called()
            w.lib.config["after_launch"] = "minimise"
            done()
            away.assert_called_once()
            w.lib.config["after_launch"] = "quit"
            done()
            leave.assert_called_once()
            w.toggle(["First"], False)
            done()
            leave.assert_called_once()  # Pending changes keep it open.
            self.assertEqual(away.call_count, 2)
        w.undo()

    def test_settings_search(self):
        w = self.window()
        w.go("Settings")
        w.search.setText("archives trash")
        QTest.qWait(160)
        panels = [p for p in w.content.findChildren(QWidget, "panel") if p.isVisible()]
        self.assertEqual(len(panels), 1)
        self.assertIn("Clear installed archives", [x.text() for x in panels[0].findChildren(QLabel)])
        self.assertTrue(w.search.hasFocus() or w.search.text())
        w.search.setText("zzzz")
        QTest.qWait(160)
        self.assertIn("No matching settings", [x.text() for x in w.content.findChildren(QLabel)])
        self.click(w, "Appearance")
        self.assertEqual((w.pref_tab, w.search.text()), ("Appearance", ""))
        for tab in prefs.TABS:  # Each setting is drawn and changes without an error.
            w.switch_preferences(tab)
            for i in range(len(w.content.findChildren(design.Switch))):
                w.content.findChildren(design.Switch)[i].click()
                self.app.processEvents()

    def test_panels_have_icons(self):
        w = self.window()
        for page, tabs in (("Settings", prefs.TABS), ("Game tools", [""]), ("Backups", [""])):
            for tab in tabs:
                w.pref_tab = tab or w.pref_tab
                w.go(page)
                for panel in w.content.findChildren(QWidget, "panel"):
                    marks = [x for x in panel.findChildren(QLabel) if not x.pixmap().isNull()]
                    self.assertTrue(marks, [x.text() for x in panel.findChildren(QLabel)])

    def test_card_sizes_and_black_theme(self):
        w = self.window()
        w.resize(1280, 800)
        columns = []
        for size in ("Small", "Medium", "Large"):
            w.config("cards", size)
            w.redraw()
            self.app.processEvents()
            columns.append(w.content.findChild(design.Tiles).cols)
        self.assertEqual(columns, sorted(columns, reverse=True))
        self.assertGreater(columns[0], columns[2])
        w.config("black", True)
        w.redraw()
        self.assertIn("background:#000000", self.app.styleSheet())
        w.config("black", False)
        w.redraw()
        self.assertNotIn("background:#000000", self.app.styleSheet())

    def test_scale_applies_without_leaking(self):
        dump(self.cfg / "settings.json", {"scale": 150})
        script = (
            "import os, sys; from pathlib import Path; import presence\n"
            "app = presence.scaled_application(Path(sys.argv[1]), ['x'])\n"
            "print(app.devicePixelRatio(), os.environ.get('QT_SCALE_FACTOR'))"
        )
        env = {k: v for k, v in os.environ.items() if k != "QT_SCALE_FACTOR"}
        for extra, expected in (({}, "1.5 None"), ({"QT_SCALE_FACTOR": "2"}, "3.0 2")):
            result = subprocess.run(
                [sys.executable, "-c", script, str(self.cfg)],
                env={**env, **extra},
                cwd=SRC,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(result.stdout.strip(), expected)

    def test_restart_offer(self):
        w = self.window()
        w.config("scale", 125)
        w.pref_tab = "Appearance"
        w.go("Settings")
        with patch.object(w, "close", return_value=True) as close:
            self.click(w, "Restart now")
            close.assert_called_once()
            self.assertTrue(w.restarting)
        w.quitting = w.restarting = False
        with (
            patch.dict(os.environ, {"APPIMAGE": "/x/Hammer", "_PYI_HOME": "1"}),
            patch("desktop.subprocess.Popen") as run,
        ):
            desktop.relaunch()
        self.assertEqual(run.call_args[0][0], ["/x/Hammer"])
        self.assertNotIn("_PYI_HOME", run.call_args[1]["env"])

    def activity(self):
        return [(kind, text) for _, _, kind, text in log_entries((self.cfg / "activity.log").read_text())]

    def test_ignore_an_issue(self):
        w = self.window()
        w.go("Issues")
        conflict = next(i for i in w.problems if i.kind == "Conflict")
        before = len(w.problems)
        w.ignore_issue(conflict, True)
        self.assertEqual(len(w.problems), before - 1)
        self.assertNotIn(conflict, w.lib.active_issues())
        self.assertTrue(w.lib.issue_ignored(conflict))
        self.assertTrue(any(x.text().startswith("Ignored<") for x in w.content.findChildren(QLabel)))
        self.assertIn(
            "Mods: Ignored issue · Conflict, First Mod and Third", [f"{k}: {t}" for k, t in self.activity()]
        )
        w.lib.enabled.discard("Second")
        with (
            patch.object(w, "confirm", return_value=False) as asked,
            patch("desktop.open_target"),
            patch("storage.patch"),
        ):
            w.launch(True)
        self.assertTrue(asked.called)  # Other issues still warn.
        w.ignore_issue(conflict, False)
        self.assertEqual(len(w.problems), before)
        core = (
            next(i for i in w.lib.issues() if i.kind == "Core")
            if any(i.kind == "Core" for i in w.lib.issues())
            else None
        )
        if core:
            w.ignore_issue(core, True)
            self.assertIn(core, w.lib.active_issues())

    def test_mod_overlap(self):
        import overlap

        code = {
            "First": 'mod:hook(CLASS.HudElement, "update", f)\nmod:hook_safe("UIHud", "init", f)\n-- mod:hook_origin(X, "update", f)',
            "Third": 'mod:hook_origin(HudElement, "update", f)\nmod:hook_safe(UIHud, \'init\', f)\nmod:hook(target, "x", f)',
            "Second": 'mod:hook(CLASS.HudElement, "update", f)\n--[[ mod:hook("UIHud", "init") ]]',
        }
        for n, text in code.items():
            (self.mods / n / "scripts").mkdir()
            (self.mods / n / "scripts" / (n + ".lua")).write_text(text)
        found = overlap.overlaps({n: self.mods / n for n in code})
        self.assertEqual(
            [(o.target, o.level) for o in found], [("HudElement.update", "Conflict"), ("UIHud.init", "Fine")]
        )
        self.assertEqual(found[0].mods, {"First": "hook", "Third": "hook_origin", "Second": "hook"})
        self.assertEqual(found[1].mods, {"First": "hook_safe", "Third": "hook_safe"})
        w = self.window()
        w.go("Issues")
        texts = [x.text() for x in w.content.findChildren(QLabel)]
        self.assertIn("Mod overlap", texts)
        self.assertTrue(any("2 game functions shared by several mods. 1 may conflict." == t for t in texts))
        QTimer.singleShot(50, lambda: w.steps[-1].reject())
        w.overlap_view()

    def test_steam_launch_options(self):
        import steamlaunch

        vdf = self.root / "localconfig.vdf"
        apps = '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"apps"\n\t\t\t\t{\n'
        game = '\t\t\t\t\t"1361210"\n\t\t\t\t\t{\n\t\t\t\t\t\t"cloud"\n\t\t\t\t\t\t{\n\t\t\t\t\t\t\t"LaunchOptions"\t\t"no"\n\t\t\t\t\t\t}\n\t\t\t\t\t}\n'
        other = '\t\t\t\t\t"9"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LaunchOptions"\t\t"-x"\n\t\t\t\t\t}\n'
        vdf.write_text(apps + other + game + "\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n")
        self.assertEqual(steamlaunch.read(vdf), "")
        steamlaunch.write(vdf, 'gamemoderun %command% --name "a b"', self.root / "b1")
        self.assertEqual(steamlaunch.read(vdf), 'gamemoderun %command% --name "a b"')
        self.assertIn('"-x"', vdf.read_text())
        self.assertIn('"LaunchOptions"\t\t"no"', vdf.read_text())
        self.assertEqual((self.root / "b1/localconfig.vdf").read_text().count("gamemoderun"), 0)

        w = self.window()
        from PySide6.QtWidgets import QLineEdit

        typed = """FOO="/a  b" gamemoderun %command% --lua-heap-mb-size 3072"""

        def edit(running):
            def act():
                dlg = w.steps[-1]
                self.assertEqual(dlg.findChild(QLineEdit).text(), 'gamemoderun %command% --name "a b"')
                dlg.findChild(QLineEdit).setText(f" {typed} ")
                with (
                    patch("steamlaunch.steam_running", return_value=running),
                    patch.object(w, "message") as told,
                ):
                    next(b for b in dlg.findChildren(QPushButton) if b.text().strip() == "Save").click()
                self.assertEqual(told.called, running)
                if w.steps and w.steps[-1] is dlg:
                    dlg.reject()

            QTimer.singleShot(50, act)
            w.launch_options(vdf)

        edit(True)
        self.assertNotIn("3072", steamlaunch.read(vdf))
        edit(False)
        self.assertEqual(steamlaunch.read(vdf), typed)
        self.assertIn(
            "Settings: Changed Steam launch options", " | ".join(f"{k}: {t}" for k, t in self.activity())
        )
        self.assertEqual(len(list((self.cfg / "steam-backups").glob("*/localconfig.vdf"))), 1)

    def test_stop_game(self):
        w = self.window()
        self.session.return_value = ("running", time.time() - 100)
        w.watch_game()
        self.app.processEvents()
        self.assertTrue(
            any(
                b.accessibleName() == "Stop Darktide" and b.isVisible()
                for b in w.play.findChildren(QPushButton)
            )
        )
        with patch.object(w, "confirm", return_value=False), patch("desktop.stop_game") as stop:
            w.stop_game()
        stop.assert_not_called()
        with (
            patch.object(w, "confirm", return_value=True),
            patch("desktop.stop_game", return_value=1) as stop,
        ):
            w.stop_game()
        stop.assert_called_once_with()
        self.assertEqual(len(w.lib.config["stops"]), 1)
        self.assertIn(("Game", "Asked Darktide to close"), self.activity())
        with (
            patch.object(w, "confirm", return_value=True),
            patch("desktop.stop_game", return_value=1) as stop,
        ):
            w.stop_follow_up()
        stop.assert_called_once_with(force=True)
        log = self.root / "console-2026.log"
        log.write_text("x")
        frozen = crashes.Crash("x", log, None, "frozen")
        self.assertTrue(w.stopped_by_hammer(frozen))
        self.assertFalse(w.stopped_by_hammer(crashes.Crash("x", log, None, "engine")))
        os.utime(log, (time.time() + 999, time.time() + 999))
        self.assertFalse(w.stopped_by_hammer(frozen))
        self.session.return_value = ("", 0)
        w.watch_game()
        self.app.processEvents()
        self.assertFalse(
            any(
                b.accessibleName() == "Stop Darktide" and b.isVisible()
                for b in w.play.findChildren(QPushButton)
            )
        )

    def test_find_real_game_processes(self):
        """The engine renames its main thread, so the process name is not Darktide.exe."""
        sleep = "import time; time.sleep(20)"
        game = [r"S:\common\Warhammer 40,000 DARKTIDE\binaries\Darktide.exe", "-c", sleep]
        steam = ["/steam/reaper", "-c", sleep, "SteamLaunch", "AppId=1361210", "--"]
        others = [
            ["vim", "-c", sleep, "Darktide.exe"],
            ["/steam/reaper", "-c", sleep, "SteamLaunch", "AppId=4"],
        ]
        before = find_session()[0]
        if before:
            self.skipTest("Darktide is open on this computer")

        def start(args):
            child = subprocess.Popen(args, executable=sys.executable)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            for _ in range(100):
                if args[0].encode() in Path(f"/proc/{child.pid}/cmdline").read_bytes():
                    break
                time.sleep(0.01)

        for args in others:
            start(args)
        self.assertEqual(find_session(), ("", 0))
        start(steam)
        self.assertEqual(find_session()[0], "starting")
        start(game)
        state, since = find_session()
        self.assertEqual(state, "running")
        self.assertLess(abs(time.time() - since), 5)

    def test_launch_status_from_click_to_exit(self):
        w = self.window()
        w.watched = True

        def shown():
            return [x.text() for x in w.play.findChildren(QLabel) if x.text() and not x.isHidden()]

        with patch("pages.desktop.open_target") as opened, patch.object(w, "confirm", return_value=True):
            with patch.object(w, "change_patch", return_value=True):
                w.launch(True)
                self.assertIn("Starting Darktide…", shown())
                w.launch(True)
            opened.assert_called_once()  # The second click only explains.
            self.assertIn("already starting", w.status.text())
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.assertIn("Launcher is open", shown())
        self.session.return_value = ("running", time.time() - 130)
        w.watch_game()
        self.assertIn("Darktide running", shown())
        self.assertTrue(any("2 min" in t for t in shown()))
        # Steam stays around for a moment after the game.
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.assertIn("Launch modded", shown())
        self.session.return_value = ("", 0)
        w.watch_game()
        self.assertIn("Launch modded", shown())
        game = [t for k, t in self.activity() if k == "Game"]
        self.assertEqual(len(game), 3)
        self.assertTrue(game[2].startswith("Asked Steam to launch Darktide"))
        self.assertTrue(game[1].startswith("Darktide started"))
        self.assertIn("Played for 2 min", game[0])

    def test_launcher_hands_over_to_the_game(self):
        """The launcher closes a moment before the game appears, which is not a failed launch."""
        w = self.window()
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.session.return_value = ("", 0)
        w.watch_game()
        self.assertEqual(w.game_state, "starting")
        self.assertEqual(w.game_detail(), "Waiting for the game")
        self.session.return_value = ("running", time.time() - 2)
        w.watch_game()
        self.assertEqual(w.game_state, "running")
        self.assertFalse(any("launcher closed" in t for _, t in self.activity()))
        self.session.return_value = ("", 0)
        w.watch_game()
        self.assertEqual(w.game_state, "")
        # Closing the launcher without playing is still reported, once the game had time to appear.
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.session.return_value = ("", 0)
        w.watch_game()
        self.assertEqual(w.game_state, "starting")
        w.handover -= 60
        w.watch_game()
        self.assertEqual(w.game_state, "")
        self.assertEqual(self.activity()[0], ("Game", "The launcher closed without starting Darktide"))

    def test_stop_asks_the_window_to_close_first(self):
        """The window's close request lets Darktide shut down and finish its log. A signal does not."""
        import signal

        processes = [("11", ["Z:\\game\\Darktide.exe", "--x"]), ("12", ["other"])]
        with (
            patch("desktop.processes", return_value=processes),
            patch("desktop.close_windows", return_value=1) as close,
            patch("os.kill") as kill,
        ):
            self.assertEqual(desktop.stop_game(), 1)
        close.assert_called_once_with([11])
        kill.assert_not_called()
        with (
            patch("desktop.processes", return_value=processes),
            patch("desktop.close_windows", return_value=0),
            patch("os.kill") as kill,
        ):
            self.assertEqual(desktop.stop_game(), 1)
        kill.assert_called_once_with(11, signal.SIGTERM)
        with (
            patch("desktop.processes", return_value=processes),
            patch("desktop.close_windows") as close,
            patch("os.kill") as kill,
        ):
            self.assertEqual(desktop.stop_game(force=True), 1)
        close.assert_not_called()
        kill.assert_called_once_with(11, signal.SIGKILL)

    def test_close_windows_without_a_display(self):
        self.assertEqual(desktop.close_windows([]), 0)
        with patch.dict(os.environ):
            os.environ.pop("DISPLAY", None)
            self.assertEqual(desktop.close_windows([1]), 0)
        with patch.dict(os.environ, {"DISPLAY": ":0"}), patch("ctypes.CDLL", side_effect=OSError):
            self.assertEqual(desktop.close_windows([1]), 0)

    def test_game_restarting_itself_is_not_a_close(self):
        """Darktide starts a second copy of itself and the first one ends. A real launch showed it."""
        w = self.window()
        self.session.return_value = ("running", time.time() - 1)
        w.watch_game()
        self.session.return_value = ("starting", 0)  # Steam's process is still there.
        w.watch_game()
        self.assertEqual(w.game_state, "starting")
        self.session.return_value = ("running", time.time() - 1)
        w.watch_game()
        self.assertEqual(w.game_state, "running")
        lines = [t for kind, t in self.activity() if kind == "Game"]
        self.assertEqual(len([t for t in lines if "started" in t or "is running" in t]), 1)
        self.assertFalse(any("closed" in t for t in lines))
        # A game that ran for a while is closed as before, with Steam still cleaning up.
        w.game_since = time.time() - 600
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.assertEqual(w.game_state, "")
        self.assertIn("Darktide closed", self.activity()[0][1])
        # A game that ends right after its start is a close, not a missing launcher.
        self.session.return_value = ("running", time.time() - 1)
        w.watch_game()
        self.session.return_value = ("starting", 0)
        w.watch_game()
        self.session.return_value = ("", 0)
        w.watch_game()
        w.handover -= 60
        w.watch_game()
        self.assertEqual(w.game_state, "")
        self.assertIn("Darktide closed", self.activity()[0][1])

    def test_stop_belongs_to_the_session_that_was_running(self):
        """Darktide writes its log in blocks, so a stopped game's log ends well before the stop."""
        from datetime import datetime
        from types import SimpleNamespace

        w = self.window()
        folder = self.root / "console_logs"
        folder.mkdir()
        first = folder / "console-2026-12-21-00.25.44-a.log"
        first.write_text("x")
        now = time.time()
        os.utime(first, (now - 150, now - 150))
        w.lib.config["stops"] = [now]
        at = datetime.fromtimestamp
        frozen = crashes.Crash("a", first, at(now - 200), "frozen")
        self.assertTrue(w.stopped_by_hammer(frozen), "the newest session was running at the stop")
        (folder / "console-2026-12-21-01.00.00-b.log").write_text("y")
        with patch("crashes.session", return_value=SimpleNamespace(when=at(now + 100))):
            self.assertTrue(w.stopped_by_hammer(frozen), "the next session began after it")
        with patch("crashes.session", return_value=SimpleNamespace(when=at(now - 100))):
            self.assertFalse(w.stopped_by_hammer(frozen), "another session was running at the stop")
        self.assertFalse(w.stopped_by_hammer(crashes.Crash("a", first, at(now + 5), "frozen")))
        os.utime(first, (now + 999, now + 999))
        self.assertFalse(w.stopped_by_hammer(frozen), "the game kept writing, so it did not stop")

    def test_launch_that_never_arrives(self):
        w = self.window()
        w.asked = time.monotonic()
        w.watch_game()
        self.assertEqual(w.game_state, "starting")
        w.asked -= 1000
        w.watch_game()
        self.assertEqual(w.game_state, "")
        self.assertEqual(self.activity()[0][0], "Problems")
        w.asked = time.monotonic()
        w.watch_game()
        w.launch_failed()
        self.assertEqual(w.game_state, "")
        self.assertFalse(any("launcher closed" in t for _, t in self.activity()))

    def test_moved_mods_are_the_fewest_that_explain_the_order(self):
        order = list("abcdefghij")
        self.assertEqual(displaced(order, ["j", *order[:-1]]), ["j"])
        self.assertEqual(displaced(order, [*order[1:], "a"]), ["a"])
        self.assertEqual(len(displaced(order, list("bacdefghji"))), 2)
        self.assertEqual(displaced(order, ["new", *order]), [])
        self.assertEqual(displaced([], []), [])

    def test_activity_covers_changes(self):
        w = self.window()
        seen = lambda: " | ".join(f"{k}: {t}" for k, t in self.activity())
        w.toggle(["First"], False)
        w.lib.order.reverse()
        w.apply()
        self.assertRegex(
            seen(),
            r"Mods: Saved load order   ·   Disabled First Mod   ·   Moved Third, Second".replace("   ", " "),
        )
        path = self.root / "new.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("New/New.mod", 'return {\n version = "3.1",\n}\n')
        with patch.object(w, "review_install", return_value=True):
            w.install([path])
        self.assertIn("Mods: Installed New · New 3.1", seen())
        self.assertIn("Backups: Saved backup “Before installing New”", seen())
        w.config("limit", 1)
        with patch.object(w, "confirm", return_value=True):
            w.remove({"New", "Third"})
        self.assertIn("Mods: Removed New, Third", seen())
        self.assertIn("Backups: Deleted the old automatic backup", seen())
        w.favorite("First")
        w.set_ignored("First", "Pinned First Mod", pinned=True)
        w.pref_tab = "Appearance"
        w.go("Settings")
        self.click(w, "True black", design.Switch)
        self.assertIn("Settings: True black: On", seen())
        w.config("black", False)
        w.change_accent("#65c9a4")
        self.assertIn("Settings: Accent colour: Mint", seen())
        with patch.object(w, "message"):
            w.fail("Something broke\nbadly")
        self.assertIn("Problems: Something broke badly", seen())
        count = len(self.activity())
        w.hint("Only for now")
        self.assertEqual(len(self.activity()), count)

    def test_activity_page(self):
        log = self.cfg / "activity.log"
        today = time.strftime("%Y-%m-%d")
        log.write_text(
            "2026-12-19 23.48.01   Installed FpsDoctor\n"
            "broken line\n"
            f"{today} 01:48:01   Launch request sent to Steam\n"
            + "".join(f"{today} 02:{i % 60:02}:00   [Nexus] Checked {i} items\n" for i in range(200))
        )
        w = self.window()
        w.go("Activity")

        def texts():
            self.app.processEvents()
            return [x.text() for x in w.content.findChildren(QLabel) if not x.isHidden()]

        self.assertIn("Today", texts())
        # Activity opens from Game tools, so that stays marked in the sidebar.
        on = [b.accessibleName() for b in w.rail_buttons if b.objectName() == "railOn"]
        self.assertEqual(on, ["Game tools"])
        self.assertIn("Checked 199 items", texts())
        self.assertNotIn("Installed FpsDoctor", texts())
        self.click(w, "Show older")
        self.assertIn("Checked 105 items", texts())
        # Scrolling down brings in the rest.
        bar = w.area.verticalScrollBar()
        while w.log_rest:
            bar.setValue(bar.maximum())
            self.app.processEvents()
        self.assertIn("Installed FpsDoctor", texts())
        self.assertEqual(len([x for x in texts() if x.startswith("Checked")]), 200)
        self.click(w, "Game")
        self.assertIn("Launch request sent to Steam", texts())
        self.assertNotIn("Checked 199 items", texts())
        w.log("Game", "Happened just now")
        QTest.qWait(300)
        self.assertIn("Happened just now", texts())
        w.search.setText("steam")
        QTest.qWait(250)
        self.assertNotIn("Happened just now", texts())
        w.go("Installed")
        self.assertEqual((w.log_kind, w.queries.get("Activity")), ("", None))

    def test_log_stays_bounded_and_never_blocks(self):
        log = self.cfg / "activity.log"
        log.write_text(
            "2026-12-19 10:00:00   [Mods] " + "é" * 400_000 + "\n" + "2026-12-19 10:00:00   [Mods] kept\n" * 9
        )
        self.l.log("Game", "newest")
        self.assertLess(log.stat().st_size, 310_000)
        self.assertEqual(self.activity()[0], ("Game", "newest"))
        self.assertEqual(len(self.activity()), 10)
        with patch("pathlib.Path.open", side_effect=OSError):
            self.l.log("Game", "lost")

    ENGINE_CRASH = (
        "23:30:41.000 [Lua] <<crashify-property>>Mod:First = true<</crashify-property>>\n"
        "23:30:41.000 [Lua] <<crashify-property>>Mod:Third = true<</crashify-property>>\n"
        "23:30:41.000 [Lua] <<crashify-property>>mission = hub_ship<</crashify-property>>\n"
        "23:30:41.000 [Lua] \t<<value>>Entering Game State StateGameplay<</value>>\n"
        "23:34:32.000 [Lua] [MOD][First][INFO] Theme: Inferno\n"
        "23:34:40.000 <<Crash>>Access violation (0xc0000005) in build 45e1\n"
        "    accessing address 0000000000000000 from 00000001405770FF\n<</Crash>>\n"
        "<<Callstack>>\n{0000000140000000, 0290e000, 00000000, x}\n{00006ffffff10000, 000d7000, 6a16, y}\n\n"
        "0x00006ffffff10000:0x000000000005b745 \n0x0000000140000000:0x00000000005770ff \n"
        "0x0000000140000000:0x000000000057603b \n<</Callstack>>\n"
        "<<crashify-property>>game_version = 1.13.0-b809318<</crashify-property>>\n"
        "<<crashify-property>>steam_user_name = somebody<</crashify-property>>\n"
        "<<Crash Dump>>C:\\users\\x\\crash_dumps\\a.dmp<</Crash Dump>>\n"
        "<<Memory Status>>\nMemory\n\tTotal: \t30941 MB\n\tAvailable:\t26146 MB\n\tUsed: \t4795 MB\n<</Memory Status>>\n"
        "<<Error Context>>\nParticleSystem\t#ID[323c4e50b3ce277b]\n<</Error Context>>"
    )

    def investigated(self, body, system=(), mods=None, earlier=(), activity=()):
        crashes.cached.cache_clear()
        path = self.log(body)
        session = crashes.session(path)
        folders = {}
        for n, script in (mods or {}).items():
            folders[n] = self.root / "scripts" / n
            folders[n].mkdir(parents=True, exist_ok=True)
            (folders[n] / "a.lua").write_text(script)
        return session, evidence.investigate(
            session, [session, *earlier], folders, str, activity, list(system)
        )

    def test_engine_crash_is_traced_to_a_mod(self):
        mods = {"First": "World.create_particles(world, fx)", "Third": "print('particles')"}
        session, found = self.investigated(self.ENGINE_CRASH, mods=mods)
        crash = session.crash
        self.assertEqual(
            (crash.kind, crash.fault, crash.memory), ("engine", (0, 0x1405770FF), (30941, 26146, 4795))
        )
        self.assertEqual((found.level, found.mod), ("Possible cause", "First"))
        self.assertIn("also uses the particle system", found.text)
        self.assertEqual(evidence.place(session), "On the Mourningstar")
        self.assertEqual(session.played, 240)
        self.assertEqual(evidence.native_trail(crash)[0], ("Darktide.exe", 0x5770FF))
        # A mod that names the very effect that failed is more than a possibility.
        effect = "content/fx/particles/test"
        body = self.ENGINE_CRASH.replace("323c4e50b3ce277b", f"{evidence.resource_hash(effect):016x}")
        found = self.investigated(body, mods={**mods, "Third": f'local x = "{effect}"'})[1]
        self.assertEqual((found.level, found.mod), ("Likely cause", "Third"))
        self.assertNotIn("somebody", str(evidence.technical(session)))

    def past(self, hours, loaded, stack=(), closed=False, played=600, visited=("cm_raid",), **crash):
        """A session from some hours ago, for the comparison of many."""
        from datetime import datetime, timedelta

        when = datetime(2026, 12, 20, 12).astimezone() - timedelta(hours=hours)
        found = None
        if not closed:
            kind = crash.pop("kind", "script")
            found = crashes.Crash(f"s{hours}", Path("x.log"), when, kind, stack=tuple(stack), **crash)
        return crashes.Session(
            f"s{hours}",
            Path("x.log"),
            when,
            played,
            closed,
            "1.14",
            loaded=frozenset(loaded),
            crash=found,
            visited=visited,
        )

    WEAPON = ("[1] @scripts/extension_systems/weapon/weapon_system.lua:5: in function update",)

    def judged(self, sessions):
        folders = {n: self.mods / n for n in ("First", "Second", "Third")}
        return evidence.investigate(sessions[0], sessions, folders, str, (), [])

    def texts(self, w):
        self.app.processEvents()
        return [x.text() for x in w.content.findChildren(QLabel) if not x.isHidden()]

    def played(self, *sessions):
        """A window whose game logs hold these sessions, newest first."""
        w = self.window()
        found = patch.object(Hammer, "sessions", lambda ui, limit=40: list(sessions)[:limit])
        found.start()
        self.addCleanup(found.stop)
        return w

    def test_history_records_what_the_game_started_with(self):
        import history

        history.record(self.l, 1000.0)
        history.record(self.l, 2000.0)
        self.l.enabled.add("Second")
        self.l.order = ["Third", "First", "Second"]
        self.l.apply()
        history.record(self.l, 3000.0)
        saved = history.recorded(self.cfg)
        self.assertEqual([s["starts"] for s in saved], [[1000.0, 2000.0], [3000.0]], "one entry per setup")
        self.assertEqual(saved[0]["enabled"], ["First", "Third"])
        self.assertEqual(saved[1]["order"], ["Third", "First", "Second"])
        self.assertEqual(saved[1]["versions"]["First"], "1.0")
        (self.cfg / history.FILE).write_text('{"setups": [1, {"starts": "x"}]}')
        self.assertEqual(history.recorded(self.cfg), [], "a damaged file is no reason to fail")

    def test_history_matches_setups_to_sessions(self):
        import history

        new, old = self.past(0, ["First"], closed=True), self.past(5, ["First", "Third"], closed=True)
        start = old.when.timestamp() - old.played - 20
        entry = {"order": ["First", "Third"], "enabled": ["First", "Third"], "versions": {"First": "1.0"}}
        found = history.setups([new, old], [{"starts": [start], **entry}], lambda n: n)
        self.assertTrue(found[old.id].complete)
        self.assertFalse(found[new.id].complete, "the entry belongs to the earlier session")
        # The log knows better when the files were edited while the launcher was open.
        found = history.setups([new, old], [{"starts": [start], **entry, "enabled": ["First"]}], lambda n: n)
        self.assertEqual((found[old.id].complete, found[old.id].mods), (False, {"First", "Third"}))

    def test_history_differences(self):
        import history

        old = history.Setup(frozenset("ABC"), tuple("ABCD"), {"A": "1.0", "B": "2"})
        new = history.Setup(frozenset("ABD"), tuple("BACD"), {"A": "1.1", "B": "2"})
        self.assertEqual(
            history.differences(old, new, str),
            ["Turned on D", "Turned off C", "Changed A from 1.0 to 1.1", "Moved B"],
        )
        self.assertEqual(history.differences(old, old, str), [])
        self.assertEqual(history.differences(old, history.Setup(frozenset("ABC")), str), [])

    def test_going_back_restores_mods_order_and_versions(self):
        import history

        setup = history.current(self.l)  # First and Third on, all at 1.0.
        storage.backup(self.l)
        (self.mods / "First/First.mod").write_text('return {\n version = "2.0",\n}\n')
        (self.mods / "First/extra.lua").write_text("new")
        shutil.rmtree(self.mods / "Third")
        (self.mods / "Later").mkdir()
        (self.mods / "Later/Later.mod").write_text("return {}")
        self.order.write_bytes(b"Later\r\nSecond\r\nFirst\r\n")
        self.l.scan()
        w = self.window()
        way = history.way_back(w.lib, setup, history.snapshots(self.cfg))
        self.assertEqual((way.on, way.off), (["Third"], ["Later", "Second"]))
        self.assertEqual((set(way.restore), way.older, way.lost), ({"First", "Third"}, {"First"}, []))
        with patch("panels.Sheet.exec", return_value=1):
            w.go_back(self.past(0, ["First", "Third"], closed=True), setup)
        self.assertEqual(w.lib.enabled, {"First", "Third"})
        self.assertEqual(
            w.lib.order, ["First", "Second", "Third", "Later"], "what came later stays, turned off"
        )
        self.assertEqual(w.lib.version("First"), "1.0")
        self.assertFalse((self.mods / "First/extra.lua").exists())
        self.assertTrue((self.mods / "Third/Third.mod").is_file())
        self.assertTrue(list((self.cfg / "backups").glob("* Go back.zip")), "the replaced setup is backed up")
        self.assertFalse(history.way_back(w.lib, setup, []).needed)

    def test_going_back_says_what_it_cannot_do(self):
        import history

        setup = history.Setup(frozenset(["First", "Gone"]), ("First", "Gone"), {"First": "0.5"})
        way = history.way_back(self.l, setup, [])
        self.assertEqual((way.lost, way.kept), (["Gone"], {"First": ("1.0", "0.5")}))
        self.assertEqual((way.off, way.restore), (["Third"], {}))
        # A setup from the game's log alone changes neither the order nor the versions.
        way = history.way_back(self.l, history.Setup(frozenset(["Second"])), [])
        self.assertEqual((way.order, way.enabled, way.moved), (self.l.order, {"Second"}, []))

    def test_history_page(self):
        crash = self.past(1, ["First", "Third"], self.WEAPON)
        good = self.past(30, ["First"], closed=True, played=1500)
        w = self.played(crash, good)
        w.lib.log("Mods", "Updated Third   ·   1.0   →   1.1")
        w.go("Play history")
        shown = " ".join(self.texts(w))
        self.assertIn("Last session that went well", shown)
        self.assertIn("Turned on Third since.", shown)
        self.assertIn("Crash: ", shown)
        self.assertIn("Warren 6-19", shown)
        with patch.object(w, "decision", return_value=0), patch("panels.Sheet.exec", return_value=1):
            w.go_back(good, w.played_sessions()[1][good.id])
        self.assertEqual(w.lib.enabled, {"First"})
        self.assertFalse(w.lib.dirty)

    def test_starting_the_game_records_the_setup(self):
        import history

        w = self.window()
        w.watched = True
        with patch.object(Library, "patched", True):
            w.follow_game("running", time.time() - 100)
        self.assertEqual(len(history.recorded(self.cfg)), 1)
        w.follow_game("", 0)
        with patch.object(Library, "patched", False):
            w.follow_game("running", time.time() - 50)
        self.assertEqual(len(history.recorded(self.cfg)[0]["starts"]), 1, "a vanilla session has no mods")

    def test_selecting_with_the_keyboard_and_shift(self):
        w = self.window()
        w.go("Installed")

        def card(n):
            return next(c for c in w.cards if c.n == n)

        def click(n, keys):
            QTest.mouseClick(card(n), Qt.LeftButton, keys, QPoint(60, 60))
            self.app.processEvents()

        shown = [c.n for c in w.cards]  # Enabled ones first.
        self.assertEqual(shown, ["First", "Third", "Second"])
        click("First", Qt.NoModifier)
        self.assertEqual(w.inspecting[0], "First")
        click("Second", Qt.ShiftModifier)
        self.assertTrue(w.selecting)
        self.assertEqual(w.selection, set(shown), "from the open mod to this one")
        w.select_mode()
        click("Third", Qt.ControlModifier)
        self.assertEqual(w.selection, {"Third"})
        click("Second", Qt.ControlModifier)
        click("Third", Qt.ControlModifier)
        self.assertEqual(w.selection, {"Second"})
        click("First", Qt.ShiftModifier)
        self.assertEqual(w.selection, set(shown))
        w.select_mode()
        w.search.setFocus()
        QTest.keyClick(w.search, Qt.Key_A, Qt.ControlModifier)
        self.assertFalse(w.selecting, "the search field keeps its own keys")
        w.search.clearFocus()
        with patch.object(w, "remove") as remove:
            QTest.keyClick(w, Qt.Key_Delete)
            remove.assert_not_called()
            QTest.keyClick(w, Qt.Key_A, Qt.ControlModifier)
            self.assertEqual(w.selection, set(shown))
            QTest.keyClick(card("First"), Qt.Key_Delete)
            remove.assert_called_once_with(set(shown))
            w.go("Issues")
            QTest.keyClick(w, Qt.Key_A, Qt.ControlModifier)
            self.assertFalse(w.selecting)

    def test_copy_mod_list(self):
        w = self.window()
        w.lib.order.reverse()
        w.copy_list()
        self.assertEqual(
            QApplication.clipboard().text(),
            "2 Darktide mods in load order:\n1. Third 1.0\n2. First Mod 1.0\n\nTurned off: Second\n\n"
            "With Darktide Mod Loader 1.0 and Darktide Mod Framework 1.0",
        )

    def test_download_before_close_is_offered_on_reopen(self):
        w = self.window()
        time.sleep(0.02)
        path = self.root / "downloads/New.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("New/New.mod", "return {}")
        w.close()
        reopened = self.window()
        reopened.look_for_downloads()
        self.assertIn(path, reopened.arrivals)

    def test_new_downloads_are_offered(self):
        folder = self.root / "downloads"

        def add(name, files):
            with zipfile.ZipFile(folder / name, "w") as z:
                for f in files:
                    z.writestr(f, "return {}")
            return folder / name

        def titles(w):
            return [w.archive_title(p) for p in w.arrivals]

        add("before.zip", ["Old/Old.mod"])
        time.sleep(0.02)
        with patch("arrivals.SETTLE", 60):
            w = self.window()
            QTest.qWait(200)
            self.assertFalse(w.arrivals, "archives from before Hammer watched the folder")
            new = add("New-12-1-0.zip", ["New/New.mod", "New/a.lua"])
            add("song.zip", ["music/tune.mod"])
            add("other-game.zip", ["pack.mod", "pack/x.txt"])
            (folder / "broken.7z").write_text("not an archive")
            (folder / "loading.zip").write_bytes(new.read_bytes())
            (folder / "loading.zip.part").write_text("x")
            for _ in range(40):
                QTest.qWait(50)
                if w.arrivals:
                    break
            self.assertEqual(titles(w), ["New"])
            self.assertIn("New mod download", [x.text() for x in w.banners.findChildren(QLabel)])
            w.drop_arrivals()
            self.assertFalse(w.banners.isVisible())
            QTest.qWait(150)
            self.assertFalse(w.arrivals)
            w.close()
            pack = add("pack.zip", ["A/A.mod", "B/B.mod"])  # Hammer is closed now.
            w = self.window()
            QTest.qWait(300)
            self.assertEqual(titles(w), ["pack"])
            self.assertEqual(titles(w), ["pack"], "dismissed ones do not come back")
            with patch("panels.Sheet.exec", return_value=1):
                self.click(w, "Install")
            self.assertIn("A", w.lib.folders)
            self.assertFalse(w.arrivals)
            third = add("third.zip", ["C/C.mod"])
            with patch("panels.Sheet.exec", return_value=1):
                w.install([third])  # Before Hammer had a look at it.
            QTest.qWait(300)
            self.assertFalse(w.arrivals)
            again = add("again.zip", ["D/D.mod"])
            w.config("watch_downloads", False)
            w.watch_downloads()
            self.assertFalse(w.folder_watch)
            QTest.qWait(200)
            self.assertFalse(w.arrivals)
        self.assertTrue(pack.is_file() and again.is_file(), "nothing in the folder is touched")

    def test_groups(self):
        w = self.window()
        files = {p: p.read_bytes() for p in self.mods.rglob("*") if p.is_file()}
        with patch.object(w, "ask_text", return_value=("  Solo   testing ", True)):
            w.new_group(["First", "Second"])
        self.assertEqual(w.group_members("Solo testing"), ["First", "Second"])
        shown = self.texts(w)
        self.assertIn("1 of 2 on", shown)
        self.assertIn("1", shown)
        self.assertFalse(w.lib.dirty)
        self.click(w, "Enable all")
        self.assertEqual(w.lib.enabled, {"First", "Second", "Third"}, "only the group was switched")
        w.toggle(w.group_members("Solo testing"), False)
        self.assertEqual(w.lib.enabled, {"Third"})
        w.undo()
        # Another spelling of the same name is the same group, and a restart keeps it.
        with patch.object(w, "ask_text", return_value=("solo testing", True)):
            w.new_group(["Third"])
        self.assertEqual(Library(self.cfg).group("Third"), "Solo testing")
        with patch.object(w, "ask_text", return_value=("Visuals", True)):
            w.rename_group("Solo testing")
        self.assertEqual(w.group_names(), ["Visuals"])
        w.set_group(["Third"], "")
        w.select_group("Visuals")
        self.assertEqual(w.selection, {"First", "Second"})
        w.drop_group("Visuals")
        self.assertEqual((w.group_names(), w.selecting), ([], False))
        self.assertEqual({p: p.read_bytes() for p in self.mods.rglob("*") if p.is_file()}, files)

    def test_selection_row_fits_the_smallest_window(self):
        w = self.window()
        w.resize(930, 610)
        w.go("Installed")
        w.select_mode()
        w.select_all()
        self.app.processEvents()
        self.assertLessEqual(w.minimumSizeHint().width(), 930)
        self.assertEqual(w.width(), 930)

    def new_version(self, n, text="new"):
        folder = self.root / "download" / n
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (n + ".mod")).write_text('return {\n version = "2.0",\n}\n')
        (folder / "new.lua").write_text(text)
        return folder.parent

    def test_undo_an_update(self):
        w = self.window()
        w.lib.meta["First"]["notes"] = "mine"
        dump(self.cfg / "metadata.json", w.lib.meta)
        before = self.order.read_bytes()
        self.new_version("First")
        source = self.new_version("Fresh")
        with patch.object(w, "review_install", return_value=True):
            w.install([source])
        self.assertEqual((w.lib.version("First"), "Fresh" in w.lib.enabled), ("2.0", True))
        self.app.processEvents()
        self.assertTrue(w.status.action.isVisible())
        w.status.action.click()
        self.assertEqual(w.lib.version("First"), "1.0")
        self.assertFalse((self.mods / "First/new.lua").exists())
        self.assertFalse((self.mods / "Fresh").exists())
        self.assertEqual(self.order.read_bytes(), before)
        self.assertEqual(w.lib.info("First")["notes"], "mine")
        self.assertFalse(w.status.action.isVisible(), "the next notice has nothing to undo")

    def test_undo_a_removal(self):
        w = self.window()
        before, meta = self.order.read_bytes(), dict(w.lib.meta["First"])
        with patch.object(w, "confirm", return_value=True):
            w.remove(["First"])
        self.assertNotIn("First", w.lib.folders)
        w.status.action.click()
        self.assertIn("First", w.lib.enabled)
        self.assertEqual(self.order.read_bytes(), before)
        self.assertEqual(w.lib.meta["First"], meta)
        w.config("backup_remove", False)
        with patch.object(w, "confirm", return_value=True):
            w.remove(["First"])
        self.assertFalse(w.status.action.isVisible(), "without a backup there is nothing to bring back")

    def test_warning_about_edits_names_only_edited_mods(self):
        w = self.window()
        self.new_version("First")
        source = self.new_version("Third")
        with patch.object(w, "review_install", return_value=True):
            w.install([source])
        self.assertFalse(w.lib.edited("First"))

        def review():
            plan = storage.Plan()
            plan.add(source)
            seen = []

            def look(sheet):
                seen.extend(x.text() for x in sheet.inner.findChildren(QLabel))
                return 0

            with patch("panels.Sheet.exec", look):
                w.review_install(plan)
            return " ".join(seen)

        self.assertNotIn("You changed files", review())
        (self.mods / "First/new.lua").write_text("my own tweak")
        self.assertIn("You changed files in First Mod since installing it.", review())
        # An edit made in Hammer keeps the version, and an update would still replace it.
        (self.mods / "First/new.lua").write_text("new")
        w.lib.meta["Third"]["version_digest"] = library.folder_digest(self.mods / "Third")
        (self.mods / "Third/Third.mod").write_text("return {}")
        w.lib.keep_version("Third")
        self.assertIn("You changed files in Third since", review())
        self.assertFalse(w.lib.edited("Second"), "Hammer did not install this one")

    def test_stop_prompt_is_bound_to_the_old_game(self):
        w = self.window()
        self.session.return_value = ("running", time.time() - 100)
        w.watch_game()
        with (
            patch("desktop.stop_game", return_value=1) as stop,
            patch.object(w, "confirm", return_value=True) as ask,
        ):
            w.stop_game()
            request = w.stopping
            ask.reset_mock()
            self.session.return_value = ("running", time.time())
            w.stop_follow_up(request)
            ask.assert_not_called()
            self.session.return_value = ("running", request[1])

            def restarted_during_prompt(*args):
                self.session.return_value = ("running", time.time())
                return True

            ask.side_effect = restarted_during_prompt
            w.stop_follow_up(request)
            ask.assert_called_once()
            stop.assert_called_once_with()

    def test_restart_game(self):
        w = self.window()
        self.session.return_value = ("running", time.time() - 100)
        w.watch_game()
        self.app.processEvents()
        self.assertTrue(
            [b for b in w.play.findChildren(QPushButton) if b.accessibleName() == "Restart Darktide"]
        )
        with (
            patch.object(w, "confirm", return_value=True),
            patch("desktop.stop_game", return_value=1),
            patch.object(Library, "patched", True),
            patch.object(w, "launch") as launch,
        ):
            w.restart_game()
            w.finish_restart()
            launch.assert_not_called()  # The old game is still closing.
            self.session.return_value = ("starting", 0)
            w.finish_restart()
            launch.assert_not_called()  # Steam has not noticed yet.
            self.session.return_value = ("", 0)
            w.finish_restart()
            launch.assert_called_once_with(True)
            self.assertIsNone(w.stopping)
            w.finish_restart()
            launch.assert_called_once_with(True)
        self.session.return_value = ("running", time.time() - 100)
        w.watch_game()
        w.start_again = (True, time.monotonic() - 999)
        with patch.object(w, "launch") as launch:
            w.finish_restart()
        launch.assert_not_called()
        self.assertIsNone(w.start_again)

    def test_undo_and_redo_one_change_at_a_time(self):
        w = self.window()
        w.toggle(["Second"], True)
        w.toggle(["Third"], False)
        w.move_mod("Third", "First", 0)
        self.assertEqual(w.unsaved.text(), "1 turned on, 1 turned off, 1 moved")
        self.assertFalse(w.bar.isHidden())
        w.undo()
        self.assertEqual(w.lib.order, ["First", "Second", "Third"])
        w.undo()
        self.assertEqual((w.lib.enabled, w.unsaved.text()), ({"First", "Second", "Third"}, "1 turned on"))
        w.redo()
        self.assertEqual(w.lib.enabled, {"First", "Second"})
        w.toggle(["First"], False)
        w.redo()
        self.assertEqual(w.lib.enabled, {"Second"}, "a new change ends what could be redone")
        w.discard()
        self.assertFalse(w.lib.dirty)
        w.undo()
        self.assertEqual(w.lib.enabled, {"Second"}, "even Discard can be undone")
        w.apply()
        w.undo()
        self.assertEqual(w.lib.enabled, {"Second"})
        self.assertIn("No pending change", w.status.text())
        w.go("Load order")
        w.orderlist.item(0).setCheckState(Qt.Checked)
        self.assertEqual(w.unsaved.text(), "1 turned on")
        w.undo()
        self.assertFalse(w.lib.dirty)

    def test_search_the_load_order(self):
        w = self.window()
        w.go("Load order")
        w.focus_search()
        self.assertIs(self.app.focusWidget(), w.search)
        row = lambda: w.orderlist.currentRow()
        w.search.setText("ir")
        self.assertEqual(row(), 0)
        QTest.keyClick(w.search, Qt.Key_Return)
        self.assertEqual(row(), 2)
        QTest.keyClick(w.search, Qt.Key_Return)
        self.assertEqual(row(), 0)
        self.assertEqual(w.orderlist.count(), 3, "nothing is hidden, so dragging stays predictable")
        w.search.setText("nothing like this")
        self.assertFalse(w.orderlist.selectedItems())
        w.search.setText("third")
        self.assertEqual(row(), 2)
        w.escape()
        self.assertEqual(w.search.text(), "")
        self.assertFalse(w.lib.dirty)

    def test_named_snapshots(self):
        w = self.window()
        w.go("Backups")
        with patch.object(w, "ask_text", return_value=(" Before  the patch ", True)):
            w.manual_backup()
        with patch.object(w, "ask_text", return_value=("", True)):
            w.manual_backup()
        with patch.object(w, "ask_text", return_value=("a/b", True)), self.assertRaises(ValueError):
            w.manual_backup()
        with patch.object(w, "ask_text", return_value=("x", False)):
            w.manual_backup()
        files = sorted((self.cfg / "backups").glob("*.zip"))
        self.assertEqual([storage.snapshot_name(p, self.l) for p in files], ["Before the patch", "Manual"])
        self.assertIn("Before the patch", self.texts(w))
        # Named ones survive the limit, and naming an automatic one keeps it too.
        w.config("limit", 1)
        first = storage.backup(w.lib, "Update First")
        with patch.object(w, "ask_text", return_value=("Good one", True)):
            w.name_backup(first)
        for _ in range(3):
            storage.backup(w.lib, "Manualish Update")
        names = [storage.snapshot_name(p, self.l) for p in sorted((self.cfg / "backups").glob("*.zip"))]
        self.assertEqual(names, ["Before the patch", "Manual", "Good one", "Manualish Update"])

    def test_snapshot_lists_its_mods(self):
        w = self.window()
        path = storage.backup(w.lib, "Manual")
        (self.mods / "First/First.mod").write_text('return {\n version = "2.0",\n}\n')
        shutil.rmtree(self.mods / "Third")
        w.reload()
        seen = []

        def look(sheet):
            items = sheet.inner.findChild(QListWidget)
            for i in range(items.count()):
                seen.append((items.item(i).text(), items.item(i).data(design.Columns.ROLE)))
            items.setCurrentRow(2)
            return 1

        with patch("panels.Sheet.exec", look), patch.object(w, "restore") as restore:
            w.snapshot_mods(path)
        self.assertEqual(
            seen,
            [("First Mod", "1.0, now 2.0"), ("Second (off)", "1.0"), ("Third", "1.0, not installed now")],
        )
        restore.assert_called_once_with(path, "Third")

    def test_shortcuts_can_be_changed(self):
        import keys
        from shortcuts import KeyButton

        defaults = [k for _, k in keys.ACTIONS.values() if k]
        self.assertEqual(len(defaults), len(set(defaults)), "two actions share a default")
        self.assertFalse([k for k in defaults if keys.problem(k)])
        w = self.window()
        self.assertEqual(set(w.shortcut_actions()), set(keys.ACTIONS))
        w.pref_tab = "Shortcuts"
        w.go("Settings")
        w.activateWindow()  # Shortcuts only run in the active window, which every redraw has to stay.
        self.assertTrue(QTest.qWaitForWindowActive(w, 2000))
        self.app.processEvents()

        def press(action, key, modifiers=Qt.NoModifier):
            self.app.processEvents()
            b = next(b for b in w.content.findChildren(KeyButton) if b.action == action)
            b.click()
            self.assertEqual(b.text(), "Press the new keys")
            QTest.keyClick(b, key, modifiers)
            self.app.processEvents()

        w.toggle(["Second"], True)
        press("undo", Qt.Key_J, Qt.ControlModifier)
        self.assertEqual(w.lib.config["shortcuts"], {"undo": "Ctrl+J"})
        self.assertTrue(w.lib.dirty, "choosing keys does not run anything")
        QTest.keyClick(w, Qt.Key_J, Qt.ControlModifier)
        self.assertFalse(w.lib.dirty)
        w.toggle(["Second"], True)
        QTest.keyClick(w, Qt.Key_Z, Qt.ControlModifier)
        self.assertTrue(w.lib.dirty, "the old keys no longer work")
        w.discard()
        # Keys in use move after a question, and the other action is left without any.
        with patch.object(w, "confirm", return_value=False):
            press("redo", Qt.Key_S, Qt.ControlModifier)
        self.assertEqual(w.keys_for("redo"), "Ctrl+Shift+Z")
        with patch.object(w, "confirm", return_value=True):
            press("redo", Qt.Key_S, Qt.ControlModifier)
        self.assertEqual((w.keys_for("redo"), w.keys_for("apply")), ("Ctrl+S", ""))
        press("stop", Qt.Key_F6)
        self.assertEqual(w.keys_for("stop"), "F6")
        press("stop", Qt.Key_Backspace)
        self.assertEqual(w.keys_for("stop"), "")
        self.assertNotIn("stop", w.lib.config["shortcuts"], "that is its default")
        press("stop", Qt.Key_Escape)
        press("stop", Qt.Key_X)
        press("stop", Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(w.keys_for("stop"), "")
        w.reset_shortcut("undo")
        self.assertEqual(w.keys_for("undo"), "Ctrl+Z")
        with patch.object(w, "confirm", return_value=True):
            w.reset_shortcuts()
        self.assertEqual((w.lib.config["shortcuts"], w.keys_for("apply")), ({}, "Ctrl+S"))

    def test_damaged_shortcuts_fall_back_to_the_defaults(self):
        for bad in ({"undo": 5}, {"nonsense": "Ctrl+J"}, {"undo": "Q"}, ["undo"]):
            self.assertFalse(options.accepts("shortcuts", bad), bad)
        dump(
            self.cfg / "settings.json",
            {"game": str(self.game), "thumbnails": False, "shortcuts": {"undo": "Q"}},
        )
        self.assertEqual(self.window().keys_for("undo"), "Ctrl+Z")

    def test_pages_open_no_window_of_their_own(self):
        from PySide6.QtCore import QEvent, QObject

        w = self.window()
        w.lib.log("Mods", "Something")
        stray = []

        class Watch(QObject):
            def eventFilter(self, target, event):
                if event.type() == QEvent.Show and isinstance(target, QWidget) and target.isWindow():
                    stray.append((w.page, type(target).__name__))
                return False

        watch = Watch()
        self.app.installEventFilter(watch)
        self.addCleanup(self.app.removeEventFilter, watch)
        for page, _ in PAGES:
            w.go(page)
        w.toggle(["Second"], True)
        w.discard()
        self.assertEqual(stray, [], "a widget was shown before it had a parent")

    def test_command_bar_shows_shortcuts(self):
        w = self.window()
        w.lib.config["shortcuts"] = {"updates": "F9"}
        w.command_bar()
        shown = [x.text() for x in w.commands.list.findChildren(QLabel)]
        self.assertIn("F9", shown)
        self.assertIn("Ctrl+Enter", shown)
        w.close_commands()

    def test_writing_to_the_log_is_not_a_cause(self):
        chatty = self.past(0, ["First", "Third"], self.WEAPON, nearby=(("First", 2, "all is well"),))
        found = self.judged([chatty])
        self.assertEqual((found.level, found.mod), ("No clear cause", ""))
        self.assertIn("First, 2 seconds before: all is well", found.clues[-1].text)
        self.assertEqual(found.clues[-1].mod, "", "a message alone offers no button to disable the mod")

    def test_crashed_sessions_are_compared_with_normal_ones(self):
        bad = [self.past(i, ["First", "Third"], self.WEAPON) for i in range(5)]
        fine = [self.past(i, ["First"], closed=True) for i in range(10, 16)]
        found = self.judged(bad + fine)
        self.assertEqual((found.level, found.mod), ("Possible cause", "Third"))
        self.assertIn("all 5 similar crashes, but in only 0 of 6 normal sessions", found.text)
        # A mod that is always on says nothing, however often it crashes.
        everywhere = [self.past(i, ["First", "Third"], closed=True) for i in range(10, 16)]
        self.assertEqual(self.judged(bad + everywhere).mod, "")
        # Too few sessions, sessions of another game version and visits to the hub are no comparison.
        from dataclasses import replace

        for others in (
            bad[:2] + fine,
            bad + [replace(s, version="1.13") for s in fine],
            bad + [replace(s, visited=("hub_ship",)) for s in fine],
        ):
            self.assertNotIn("similar crashes", self.judged(others).text)
        # The same mod named in the trail of a similar crash settles it.
        named = self.past(6, ["First", "Third"], self.WEAPON, kind="mod", mods=("Third",))
        self.assertEqual(self.judged([*bad, named, *fine]).level, "Likely cause")

    def test_a_missing_mod_can_stand_out(self):
        bad = [self.past(i, ["First"], self.WEAPON) for i in range(5)]
        fine = [self.past(i, ["First", "Second"], closed=True) for i in range(10, 16)]
        found = self.judged(bad + fine)
        self.assertEqual(found.mod, "")
        self.assertIn("Second was off in all 5 similar crashes", [c.title for c in found.clues])

    def test_crashes_with_the_same_problem_share_a_card(self):
        import problems

        recoil = ("[1] @scripts/extension_systems/recoil/recoil_extension.lua:7: in function update",)
        weapon, other = self.past(1, ["First"], self.WEAPON).crash, self.past(2, ["First"], recoil).crash
        self.assertEqual(problems.key(weapon), problems.key(other))
        replayed = (*recoil, "[2] @scripts/x.lua:1: in function server_correction_occurred")
        self.assertEqual(problems.key(self.past(3, ["First"], replayed).crash), ("area", "sync"))
        self.assertEqual(problems.describe(weapon)[0], "Weapon handling")
        # The runners of every extension and a mod's own files do not name an area.
        runner = ("[1] @scripts/foundation/managers/extension/extension_system_base.lua:3: in function a",)
        self.assertIsNone(problems.area(self.past(4, ["First"], runner).crash))
        for crash in (weapon, self.past(5, [], kind="frozen").crash, self.past(6, [], kind="engine").crash):
            self.assertTrue(all(problems.describe(crash)))

    def test_what_came_after_a_crash(self):
        import problems

        def after(*sessions, mod=""):
            sessions = sorted(sessions, key=lambda s: s.when, reverse=True)
            return problems.outcome([s.crash for s in sessions if s.crash], sessions, mod)

        crash = self.past(20, ["First", "Third"], self.WEAPON)
        self.assertEqual(after(crash).state, "waiting")
        short = after(crash, self.past(10, ["First"], closed=True), mod="Third")
        self.assertEqual(short.state, "quiet")
        self.assertEqual(
            short.text,
            "No crash like this in 1 session with a mission since, 10 min in total, all without Third.",
        )
        later = [self.past(i, ["First", "Third"], closed=True, played=1500) for i in range(1, 6)]
        self.assertEqual(after(crash, *later, mod="Third").state, "over")
        hub = [self.past(i, ["First"], closed=True, visited=("hub_ship",)) for i in range(1, 6)]
        self.assertEqual(after(crash, *hub).state, "waiting", "the crash happens in missions")
        again = after(crash, self.past(10, ["First"], self.WEAPON))
        self.assertEqual((again.state, again.text), ("back", "It happened again without Third."))

    def test_missions_have_their_names(self):
        log = (
            "<<crashify-property>>mission = hub_ship<</crashify-property>>\n"
            "<<crashify-property>>mission = cm_raid<</crashify-property>>\n"
            "23:30:41.000 [Lua] <<value>>Entering Game State StateGameplay<</value>>"
        )
        session = crashes.session(self.log(log))
        self.assertEqual(session.visited, ("hub_ship", "cm_raid"))
        self.assertEqual(evidence.place(session), "In Warren 6-19")
        crashes.cached.cache_clear()
        new = crashes.session(self.log(log.replace("cm_raid", "zz_new_one")))
        self.assertEqual(evidence.place(new), "In a mission (zz new one)")

    def test_issues_lead_with_crashes(self):
        def headings(w):
            return [x.property("plain") for x in w.content.findChildren(QLabel) if x.objectName() == "label"]

        w = self.crash_window()
        w.go("Issues")
        self.assertTrue(headings(w)[0].startswith("Crashes"))
        w.dismiss([w.crash.id])
        self.assertTrue(headings(w)[0].startswith("Setup problems"))

    def test_a_crash_takes_one_line(self):
        w = self.crash_window()
        w.go("Issues")
        texts = [x.text() for x in w.content.findChildren(QLabel)]
        line = next(t for t in texts if t.startswith("Once, on "))
        self.assertNotIn("\n", line)
        self.assertFalse([t for t in texts if "error trail" in t], "the reasons are in the details")

    def test_automatic_checks_wait_for_a_login(self):
        def control(w):
            found = w.content.findChildren(QPushButton)
            return next(b for b in found if b.accessibleName().startswith("Check for updates"))

        w = self.window()
        w.go("Settings")
        w.switch_preferences("Nexus Mods")
        self.assertFalse(control(w).isEnabled())
        self.assertEqual(control(w).toolTip(), "Log in to Nexus Mods first")
        w.api_key = "key"
        w.redraw()
        self.assertTrue(control(w).isEnabled())

    def test_crash_report_fits_its_panel(self):
        w = self.crash_window()
        w.resize(1280, 900)
        wide = []

        def look():
            for area in w.steps[-1].findChildren(QScrollArea):
                wide.append(area.widget().minimumSizeHint().width() - area.viewport().width())
            w.steps[-1].reject()

        QTimer.singleShot(50, look)
        w.crash_report(w.crash)
        self.assertTrue(wide)
        self.assertLessEqual(max(wide), 0, "it would scroll sideways")

    def test_cards_of_a_short_group_are_as_wide_as_the_others(self):
        def width(count):
            cards = [QWidget() for _ in range(count)]
            tiles = design.Tiles(cards, False)
            tiles.resize(1000, 400)
            tiles.arrange(1000)
            tiles.grid.activate()
            self.assertGreater(tiles.cols, 3)
            return cards[0].width()

        self.assertAlmostEqual(width(2), width(8), delta=1)

    def update_first(self, w, version):
        """Install another version of First, as an update does."""
        folder = self.root / ("update " + version) / "First"
        folder.mkdir(parents=True)
        (folder / "First.mod").write_text(f'return {{\n version = "{version}",\n}}\n')
        plan = storage.Plan()
        plan.add(folder)
        plan.install(w.lib)

    def test_crash_offers_the_version_from_before_an_update(self):
        w = self.crash_window()
        path = w.crash.log
        dump(self.cfg / "updates.json", {"First": {"version": "3.0", "page": 123}})
        self.assertEqual(w.updated_before(w.crash), [], "no backup holds another version")
        self.update_first(w, "2.0")
        self.update_first(w, "3.0")
        crashes.cached.cache_clear()
        os.utime(path, (time.time() + 60, time.time() + 60))
        w.reload()
        w.find_crash()
        (clue,) = w.updated_before(w.crash)
        self.assertEqual((clue.back[0], clue.back[2]), ("First", "2.0"), "one update back, not two")
        self.assertIn("From 2.0 to 3.0", clue.text)

        def press():
            next(b for b in w.steps[-1].findChildren(QPushButton) if "Go back to 2.0" in b.text()).click()

        QTimer.singleShot(40, press)
        with patch.object(w, "decision", return_value=2) as choice:
            w.crash_report(w.crash)
        self.assertIn("Restore and skip 3.0", str(choice.call_args))
        self.assertEqual((w.lib.version("First"), w.lib.enabled), ("2.0", {"First", "Third"}))
        self.assertEqual(
            (w.lib.newer("First"), w.lib.update("First")), (True, False), "3.0 is not offered again"
        )
        w.status.answer()
        self.assertEqual((w.lib.version("First"), w.lib.ignored("First")), ("3.0", ""))
        # Files that changed after the crash did not cause it.
        os.utime(path, (time.time() - 60, time.time() - 60))
        crashes.cached.cache_clear()
        w.reload()
        self.assertEqual(w.updated_before(crashes.latest(w.lib.settings.parent)), [])

    def test_rollback_does_not_skip_a_release_by_default(self):
        w = self.crash_window()
        self.update_first(w, "2.0")
        after = time.time() + 60
        os.utime(w.crash.log, (after, after))
        w.find_crash()
        dump(self.cfg / "updates.json", {"First": {"version": "2.0", "page": 123}})
        (clue,) = w.updated_before(w.crash)
        with patch.object(w, "decision", return_value=1):
            w.return_version(*clue.back)
        self.assertEqual(w.lib.version("First"), "1.0")
        self.assertTrue(w.lib.update("First"))

    def test_rollback_excludes_an_install_after_the_crash_with_old_files(self):
        w = self.crash_window()
        self.update_first(w, "2.0")
        when = time.time()
        os.utime(w.crash.log, (when, when))
        self.update_first(w, "3.0")
        for file in storage.walk(self.mods / "First"):
            os.utime(file, (when - 100, when - 100))
        w.find_crash()
        self.assertTrue(w.changed_after("First", w.crash))
        self.assertFalse(w.updated_before(w.crash))

    def test_dismiss_all_crashes(self):
        self.log(self.MOD_CRASH, "console-2026-12-18-20.00.00-b.log")
        w = self.crash_window()
        with patch.object(crashes, "resolve", side_effect=lambda n, _: n):
            w.go("Issues")
        names = [b.text().strip() for b in w.content.findChildren(QPushButton)]
        self.assertNotIn("Dismiss all", names, "one problem has its own button")
        self.log(self.ENGINE_CRASH, "console-2026-12-17-20.00.00-c.log")
        w.redraw()
        with patch.object(w, "confirm", return_value=True):
            self.click(w, "Dismiss all")
        self.assertEqual(w.crash_count(), 0)
        self.assertIn("No crashes found", [x.text() for x in w.content.findChildren(QLabel)])

    def test_report_goes_to_the_authors_bug_page(self):
        w = self.crash_window()
        with patch.object(w, "web") as web:
            w.report_to_author(w.crash)
        web.assert_called_once_with(NEXUS + "123?tab=bugs")
        report = QApplication.clipboard().text()
        self.assertIn("First.lua:88", report)
        self.assertNotIn(str(Path.home()), report)

    def test_closing_without_a_log_is_reported(self):
        path = self.log("fine")
        config = Library(self.cfg).config
        dump(self.cfg / "settings.json", {**config, "settings_path": str(path.parent.parent / "u.config")})
        w = self.window()
        w.game_since = time.time() + 5
        with patch("evidence.system_lines", return_value=["Killed /x/Darktide.exe due to memory"]):
            w.after_game()
        self.assertIn("ran out of memory", w.silent_line())
        self.assertTrue(w.banners.isVisible())
        w.go("Issues")
        shown = [x.text() for x in w.content.findChildren(QLabel)]
        self.assertIn("Darktide closed without a log", shown)
        self.assertNotIn("No crashes found", shown)
        w.dismiss_silent()
        self.assertIn("No crashes found", [x.text() for x in w.content.findChildren(QLabel)])
        # Stopping the game from Hammer is no mystery, and a session with a log has its own ending.
        w.config("stops", [time.time() + 6])
        w.after_game()
        self.assertIsNone(w.silent)
        w.config("stops", [])
        w.game_since = path.stat().st_mtime - 60
        w.after_game()
        self.assertIsNone(w.silent)

    def test_resource_hash_matches_the_engine(self):
        # A pair that the game itself logged.
        self.assertEqual(
            f"{evidence.resource_hash('content/characters/empty_item/empty_item'):016x}", "c35a3fdc36cd42b1"
        )

    def test_system_failures_come_first(self):
        xid = "NVRM: Xid (PCI:0000:01:00): 79, pid=1, name=Darktide.exe, GPU has fallen off the bus."
        found = self.investigated(self.ENGINE_CRASH, [xid, xid])[1]
        self.assertEqual(
            (found.level, found.title, found.mod), ("Likely cause", "Graphics driver error 79", "")
        )
        self.assertEqual(sum("Graphics driver" in c.title for c in found.clues), 1)
        self.assertTrue(found.steps)
        killed = "Out of memory: Killed process 77 (Darktide.exe) total-vm:1kB"
        self.assertEqual(
            self.investigated(self.ENGINE_CRASH, [killed])[1].title, "The computer ran out of memory"
        )
        other = "Memory cgroup out of memory: Killed process 4 (python) total-vm:1kB"
        self.assertEqual(self.investigated(self.ENGINE_CRASH, [other])[1].level, "No clear cause")
        lost = "23:34:39.000 DXGI_ERROR_DEVICE_REMOVED: GetDeviceRemovedReason() = DXGI_ERROR_DEVICE_HUNG\n"
        body = self.ENGINE_CRASH.replace("23:34:40.000 <<Crash>>", lost + "23:34:40.000 <<Crash>>")
        self.assertEqual(self.investigated(body)[1].title, "The game lost the graphics card")
        low = self.ENGINE_CRASH.replace("26146 MB", "210 MB")
        self.assertEqual(self.investigated(low)[1].title, "Almost no memory left")

    def test_script_crash_finds_the_mod_that_changed_it(self):
        body = (
            "23:30:41.000 [Lua] x\n<<Lua Error>>a.lua:4: attempt to call field 'go' (a nil value)<</Lua Error>>\n"
            "<<Crash Dump>>a.dmp<</Crash Dump>>\n<<Lua Stack>>  [1] @scripts/managers/ui/ui_manager.lua:4: "
            "in function update_hud\n<</Lua Stack>>"
        )
        session, found = self.investigated(
            body,
            mods={
                "First": 'mod:hook_safe("UIManager", "update", f)',
                "Third": 'mod:hook(CLASS.UiManager, "update_hud", f)',
            },
        )
        self.assertEqual(session.crash.kind, "script")
        self.assertEqual((found.level, found.mod), ("Possible cause", "Third"))
        self.assertIn("function called go", evidence.explain(session.crash.error))
        nothing = self.investigated(body)[1]
        self.assertEqual((nothing.level, nothing.mod), ("No clear cause", ""))
        self.assertTrue(any("problem finder" in s for s in nothing.steps))

    def test_frozen_and_normal_endings(self):
        folder = self.game.parent / "logs/console_logs"
        folder.mkdir(parents=True, exist_ok=True)

        def ending(text):
            crashes.cached.cache_clear()
            path = folder / "console-2026-12-19-23.30.41-a.log"
            path.write_text("23:30:40.000 [Lua] start\n23:31:40.000 [Lua] more\n" + text)
            return crashes.session(path)

        self.assertEqual(ending("").crash.kind, "frozen")
        self.assertIsNone(ending("[Log end]\n").crash)
        closing = ending("<<crashify-property>>shutdown = true<</crashify-property>>\nstuck while closing")
        self.assertTrue(closing.closed)
        ending("")
        self.assertEqual(crashes.sessions(folder.parent, live=True), [])
        config = Library(self.cfg).config
        dump(self.cfg / "settings.json", {**config, "settings_path": str(folder.parent / "u.config")})
        w = self.window()
        w.find_crash()
        self.assertIsNone(w.crash, "freezing raises no alert")
        w.go("Issues")
        self.assertTrue(any("No normal ending" in x.text() for x in w.content.findChildren(QLabel)))
        self.session.return_value = ("running", time.time())
        w.watch_game()
        w.go("Issues")
        self.assertFalse(any("No normal ending" in x.text() for x in w.content.findChildren(QLabel)))

    def test_changes_since_the_last_good_session(self):
        from datetime import datetime, timedelta

        session, _ = self.investigated(self.ENGINE_CRASH)
        good = crashes.Session(
            "g",
            session.log,
            session.when - timedelta(hours=2),
            900,
            True,
            "1.12.0-b1",
            loaded=frozenset({"First"}),
        )
        short = crashes.Session(
            "s", session.log, session.when - timedelta(hours=1), 5, True, loaded=session.loaded
        )
        before = datetime.strftime(session.when - timedelta(hours=1), "%Y-%m-%d %H:%M").split()
        added, lines = evidence.changes(
            session,
            [session, short, good],
            [(*before, "Mods", "Updated First"), ("2020-01-01", "10:00", "Mods", "Updated Old")],
        )
        self.assertEqual(added, {"Third"})
        self.assertEqual(lines, ["Darktide updated from 1.12.0 to 1.13.0", "Updated First"])

    def test_dump_names_the_library(self):
        import struct

        name = "C:\\windows\\system32\\sl.dlss_g.dll".encode("utf-16le")
        at = 32 + 12 + 4 + 108
        data = struct.pack("<4sIII16x", b"MDMP", 1, 1, 32) + struct.pack("<III", 4, 112, 44)
        data += struct.pack("<I", 1) + struct.pack("<QIIII", 0x140000000, 0x290E000, 0, 0, at).ljust(
            108, b"\0"
        )
        data += struct.pack("<I", len(name)) + name
        folder = self.game.parent / "logs/crash_dumps"
        folder.mkdir(parents=True)
        (folder / "a.dmp").write_bytes(data)
        session, found = self.investigated(self.ENGINE_CRASH.replace("[MOD][First][INFO] Theme", "Theme"))
        self.assertEqual(evidence.native_trail(session.crash)[0][0], "sl.dlss_g.dll")
        self.assertEqual(found.title, "NVIDIA DLSS or Reflex")
        for broken in (b"", b"MDMP", data[:60], b"MDMP" + b"\xff" * 300):
            (folder / "a.dmp").write_bytes(broken)
            self.assertEqual(evidence.read_dump(folder / "a.dmp"), [])

    def test_crash_report_and_mod_errors(self):
        path = self.log("23:30:41.000 [Lua] [MOD][First][ERROR] attempt to index local 'x' (a nil value)")
        os.utime(path, (4102444800, 4102444800))
        (path.parent / "console-2026-12-18-20.00.00-b.log").write_text(
            "23:30:40.000 [Lua] INFO start\n" + self.ENGINE_CRASH + "\n[Log end]\n"
        )
        config = Library(self.cfg).config
        dump(self.cfg / "settings.json", {**config, "settings_path": str(path.parent.parent / "u.config")})
        w = self.window()
        w.go("Issues")
        texts = [x.text() for x in w.content.findChildren(QLabel)]
        self.assertTrue(any("1 in your last 2 sessions" in t for t in texts))
        self.assertTrue(any("expected x to hold something" in t for t in texts))

        def look():
            step = w.steps[-1]
            button = next(b for b in step.findChildren(QPushButton) if "Show details" in b.text())
            box = step.findChild(QPlainTextEdit)
            self.assertTrue(box.isHidden())
            button.click()
            self.assertIn("Darktide.exe + 0x5770ff", box.toPlainText())
            next(b for b in step.findChildren(QPushButton) if "Copy report" in b.text()).click()
            step.reject()

        QTimer.singleShot(60, look)
        w.crash_report(next(s.crash for s in w.sessions() if s.crash))
        report = QApplication.clipboard().text()
        self.assertIn("On the Mourningstar", report)
        self.assertNotIn("somebody", report)

    def test_collapsed_launch_buttons_stay_together(self):
        w = self.window()
        w.compact_rail()
        w.resize(1280, 1400)
        self.app.processEvents()
        first, second = (w.play_row.itemAt(i).widget() for i in range(2))
        self.assertLess(second.y() - first.geometry().bottom(), 12)

    def test_no_chains_of_facts(self):
        """Facts get a label, a badge or a sentence of their own instead of a row of dots."""
        w = self.window()
        w.api_key, w.username, w.premium = "demo", "Someone", False
        for n in w.lib.order:
            w.lib.latest[n] = {"version": "9.9"}

        def check(where):
            self.app.processEvents()
            for x in w.main.findChildren(QLabel):
                self.assertFalse("·" in x.text() and x.isVisible(), f"{where}: {x.text()}")

        for page, _ in PAGES:
            w.go(page)
            check(page)
        for tab in prefs.TABS:
            w.switch_preferences(tab)
            check(tab)
        w.go("Installed")
        for panel in (w.details, w.mod_menu):
            panel("First")
            check("panel")
        w.close_inspector()
        w.notify("Saved load order   ·   2 enabled")
        check("status")
        self.assertEqual(w.status.text(), "Saved load order   ·   2 enabled")

    def test_version_is_the_same_everywhere(self):
        import tomllib

        project = tomllib.loads((SRC.parent / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["version"], library.VERSION)

    def test_script_crash_with_an_engine_error_is_explained(self):
        """The engine names the system that failed for crashes inside scripts as well."""
        game = (
            "\n<<Lua Stack>>  [0] =[C]: in function create_particles\n"
            "  [1] @scripts/extension_systems/fx.lua:5: in function update\n<</Lua Stack>>"
        )
        mods = {"First": "World.create_particles(world, fx)"}
        session, found = self.investigated(self.ENGINE_CRASH + game, mods=mods)
        self.assertEqual((session.crash.kind, found.mod), ("script", "First"))
        self.assertIn("also uses the particle system", found.text)
        quiet = self.ENGINE_CRASH.replace("[MOD][First][INFO] Theme: Inferno", "")
        found = self.investigated(quiet + game, mods=mods)[1]
        self.assertIn("only mod that uses the particle system", found.text)

    def test_crash_in_a_mod_does_not_stop_hammer_from_opening(self):
        path = self.log(self.ENGINE_CRASH + "\n" + self.MOD_CRASH.split("\n", 1)[1])
        (self.mods / "First/a.lua").write_text("World.create_particles(world, fx)")
        config = json.loads((self.cfg / "settings.json").read_text())
        config["settings_path"] = str(path.parent.parent / "user_settings.config")
        dump(self.cfg / "settings.json", config)
        crashes.cached.cache_clear()
        with patch("evidence.system_lines", return_value=[]):
            w = self.window()
            self.assertEqual(w.crash.kind, "mod")
            self.assertTrue(w.banners.isVisible())

    def test_failed_switch_keeps_the_profiles_apart(self):
        config = self.root / "user_settings.config"
        w = self.window()
        w.lib.settings = config
        config.write_bytes(b'mods_settings = {\n\tx = "1"\n}\n')
        other = w.profile_path("Other")
        w.pack_profile(other)
        extra = self.archive({"Extra/Extra.mod": "return {}"})
        plan = storage.Plan()
        plan.add(extra)
        plan.install(w.lib)
        config.write_bytes(b'name = "\xff"\n')
        with patch("panels.Sheet.exec", return_value=1):
            with self.assertRaises(UnicodeDecodeError):
                w.switch(other)
            self.assertEqual(Library(self.cfg).config.get("profile", "Default"), "Default")
            self.assertIn("Extra", w.lib.folders)
            w.sync_profile()
        with zipfile.ZipFile(w.profile_path("Default")) as z:
            self.assertIn("mods/Extra/Extra.mod", z.namelist())

    def test_damaged_data_files_are_kept(self):
        broken = {
            "metadata.json": '{"First": {"notes": "mine"},}',
            "settings.json": f'{{"game": "{self.game}", "profile": "Hard",}}',
            RULES: '{"obsolete_mods": "First"}',
        }
        for name, text in broken.items():
            (self.cfg / name).write_text(text)
        with patch("library.detect", return_value=str(self.game)):
            w = self.window()
            w.favorite("Second")
            w.lib.save_rules([])
            self.assertEqual(len(w.lib.errors), 3)
            w.reload()  # The files are fine by now, but nobody has dismissed the notice.
        self.assertEqual(len(w.lib.errors), 3)
        for name, text in broken.items():
            stem, suffix = name.split(".")
            kept = list(self.cfg.glob(f"{stem} damaged *.{suffix}"))
            self.assertEqual([p.read_text() for p in kept], [text])
        self.app.processEvents()
        self.assertTrue(w.banners.isVisible())
        w.dismiss_errors()
        self.assertFalse(w.lib.errors or w.banners.isVisible())
        (self.cfg / "metadata.json").unlink()
        self.assertEqual(Library(self.cfg).errors, [])

    def test_profiles_wait_for_the_problem_finder(self):
        w = self.window()
        w.lib.rules = {}
        other = w.profile_path("Other")
        w.pack_profile(other)
        with patch.object(w, "confirm", return_value=True), patch.object(w, "fail") as fail:
            w.start_finder()
            testing = w.lib.enabled.copy()
            for action in (lambda: w.switch(other), w.sync_profile, w.create_profile, w.import_code):
                fail.reset_mock()
                action()
                fail.assert_called_once()
            self.assertEqual(w.lib.enabled, testing)
            self.assertFalse(w.profile_path("Default").exists())
            w.stop_finder()
        with patch("panels.Sheet.exec", return_value=1):
            w.switch(other)
        self.assertEqual(w.lib.config["profile"], "Other")

    def test_transient_update_errors_are_retried(self):
        w = self.window()
        w.api_key = "demo"
        w.lib.config["check"] = "Weekly"
        with patch("online.api", side_effect=ValueError("Nexus error 503")):
            w.recheck()
            self.wait_request(w)
        self.assertNotIn("last_check", w.lib.config)

        def partial(key, path):
            if "/123/" in path:
                raise ValueError("Nexus error 502")
            return {"files": [{"file_id": 1, "category_id": 1, "version": "1.0"}]}

        with patch("online.api", side_effect=partial):
            w.recheck()
            self.wait_request(w)
        self.assertIn("last_check", w.lib.config)
        self.assertTrue(w.lib.latest["First"]["retry"])
        files = [{"name": "Stable", "file_id": 10, "category_id": 1, "version": "2.0"}]
        with patch("online.api", return_value={"files": files}) as api:
            w.recheck()
            self.wait_request(w)
            self.assertTrue(all("/123" in call.args[1] for call in api.call_args_list))
            self.assertEqual(w.lib.latest["First"]["file_id"], 10)
            self.assertTrue(w.lib.update("First"))
            api.reset_mock()
            w.recheck()
            api.assert_not_called()

    def test_one_missing_mod_does_not_repeat_the_update_check(self):
        w = self.window()
        w.api_key = "demo"
        w.lib.config["check"] = "Weekly"
        w.lib.meta["Third"] = {"url": NEXUS + "9"}

        def api(key, path, body=None):
            if "/9/" in path:
                raise ValueError("Nexus error 404")
            return {"files": [{"file_id": 1, "category_id": 1, "version": "1.0"}]}

        with patch("online.api", side_effect=api) as request:
            w.recheck()
            self.wait_request(w)
            self.assertTrue(w.lib.latest["Third"]["failed"])
            request.reset_mock()
            w.recheck()
            self.assertIsNone(w.job)
            request.assert_not_called()

    def test_partial_profile_import_keeps_the_rest_of_the_code(self):
        import profilecode

        w = self.window()
        mods = [("M12", 12, "1", False, 12), ("M11", 11, "1", True, 11)]
        w.api_key, w.premium = "demo", True
        with patch("panels.Sheet.exec", return_value=1), patch.object(w, "download_code"):
            w.import_code(profilecode.encode("Friends", mods))
        with (
            patch("online.api", side_effect=ValueError("Offline")),
            patch.object(w, "review_install", return_value=True),
        ):
            with self.fake_download({12: ValueError("Unavailable")}):
                w.batch(self.nexus_items((11, 11), (12, 12)))
                self.wait_request(w)
            self.assertEqual(w.pending_code[3], {"M12"})
            w.toggle(["Third"], True)
            w.apply()
            with self.fake_download({}):
                w.batch(self.nexus_items((12, 12)))
                self.wait_request(w)
        self.assertIsNone(w.pending_code)
        self.assertEqual(w.lib.enabled, {"M11", "Third"})
        self.assertEqual(w.lib.order[:2], ["M12", "M11"])
        self.assertEqual(storage.enabled_in(w.profile_path("Friends")), {"M11", "Third"})

    def test_unavailable_profile_file_is_not_replaced_by_a_different_variant(self):
        w = self.window()
        w.api_key = "demo"
        files = [{"file_id": 56, "category_id": 1, "version": "1.0"}]
        with (
            patch("profileshare.api", return_value={"files": files}),
            patch.object(w, "message") as warning,
            patch.object(w, "batch") as batch,
        ):
            w.download_code([("A", 5, 55), ("B", 6, 56)])
            self.wait_request(w)
        self.assertIn("A", warning.call_args.args[1])
        batch.assert_called_once_with([("B", 6, 56, {}, files[0])])

    def test_unrelated_install_leaves_an_imported_profile_alone(self):
        import profilecode

        w = self.window()
        code = profilecode.encode("Friends", [("Third", 0, "1.0", True, 0), ("Gone", 9, "", True, 5)])
        archive = self.root / "new.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("New/New.mod", "return {}")
        QTimer.singleShot(50, lambda: w.steps[-1].accept())
        with patch.object(w, "download_code"):
            w.import_code(code)
        w.toggle(["First"], True)
        w.apply()
        with patch.object(w, "review_install", return_value=True):
            w.install([archive])
        self.assertEqual(w.lib.enabled, {"First", "Third", "New"})
        self.slow_request(w)
        w.cancel_job()
        self.wait_request(w)
        self.assertIsNone(w.pending_code)

    def nexus_items(self, *files):
        """Items for a batch as (mod page, file), each with a mod folder named after its file."""
        return [(f"Nexus {mid}", mid, fid, {}, {"name": f"File {fid}", "version": "1"}) for mid, fid in files]

    def once(self, ready, action):
        """Run an action as soon as the window is ready for it, also while a panel is open."""
        timer = QTimer()

        def check():
            if ready():
                timer.stop()
                action()

        timer.timeout.connect(check)
        timer.start(10)
        self.addCleanup(timer.stop)

    def fake_download(self, broken):
        def download(key, mid, fid, params, path, progress):
            path.write_bytes(b"part")
            if fid in broken:
                raise broken[fid]
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(f"M{fid}/M{fid}.mod", "return {}")

        return patch("online.download", side_effect=download)

    def test_failed_download_keeps_the_others(self):
        from http.client import IncompleteRead
        from urllib.error import URLError

        w = self.window()
        w.api_key, w.premium = "demo", True
        seen = []

        def review():
            seen.extend(x.text() for x in w.steps[-1].findChildren(QLabel))
            w.steps[-1].accept()

        broken = {2: URLError("reset"), 3: IncompleteRead(b"")}
        with self.fake_download(broken), patch("online.api", side_effect=ValueError("Unavailable")):
            self.once(lambda: w.steps, review)
            w.batch(self.nexus_items((1, 1), (2, 2), (3, 3), (4, 4)))
            self.wait_request(w)
            self.assertTrue({"M1", "M4"} <= set(w.lib.folders))
            self.assertFalse({"M2", "M3"} & set(w.lib.folders))
            self.assertTrue(any("File 2: Could not reach Nexus Mods" in t for t in seen))
            self.assertIn("Left out File 2", " ".join(t for _, t in self.activity()))
            # With nothing to install, the reason is shown as before.
            with patch.object(w, "fail") as fail:
                w.batch(self.nexus_items((2, 2)))
                self.wait_request(w)
                self.assertIn("Could not reach Nexus Mods", fail.call_args.args[0])

    def test_rate_limit_stops_the_remaining_downloads(self):
        w = self.window()
        w.api_key, w.premium = "demo", True
        limit = {2: ValueError("Nexus rate limit reached. Try again later.")}
        with (
            self.fake_download(limit) as download,
            patch("online.api", side_effect=ValueError("Unavailable")),
            patch.object(w, "review_install", return_value=None) as review,
        ):
            w.batch(self.nexus_items((1, 1), (2, 2), (3, 3)))
            self.wait_request(w)
            self.assertEqual(download.call_count, 2)
            self.assertEqual([title for title, _ in review.call_args.args[4]], ["File 2", "File 3"])

    def test_new_approval_keeps_finished_downloads(self):
        from online import ApprovalRequired

        w = self.window()
        w.api_key, w.premium = "demo", False
        signed = {"key": "a", "expires": "4102444800"}
        items = [(n, m, f, signed, i) for n, m, f, _, i in self.nexus_items((1, 1), (2, 2))]
        broken = {2: ApprovalRequired("Request a fresh link")}
        counts = []

        def approve():
            counts.append(w.download_panel.counter.text())
            broken.clear()
            w.receive_link("nxm://warhammer40kdarktide/mods/2/files/2?key=b&expires=4102444800")

        with (
            self.fake_download(broken) as download,
            patch("online.api", side_effect=ValueError("Unavailable")),
            patch("nexus_downloads.PAUSE", 0),
            patch.object(w, "review_install", return_value=True),
        ):
            self.once(lambda: w.download_panel, approve)
            w.batch(items)
            for _ in range(2):  # The second request starts once the panel closes.
                self.wait_request(w)
            self.assertEqual([c.args[2] for c in download.call_args_list], [1, 2, 2])
        self.assertEqual(counts, ["1 of 2 ready"])
        self.assertTrue({"M1", "M2"} <= set(w.lib.folders))

    def test_files_from_one_page_keep_their_records(self):
        w = self.window()
        w.api_key, w.premium = "demo", True
        needs = [(77, "Assets", "")]
        with (
            self.fake_download({}),
            patch("online.api", side_effect=ValueError("Unavailable")),
            patch("public.details", return_value={}),
            patch("public.requirements", return_value=needs),
            patch.object(w, "review_install", return_value=True),
            patch.object(w, "offer_requirements") as offer,
        ):
            w.batch(self.nexus_items((1, 1), (2, 2), (2, 4)))
            self.wait_request(w)
            # New mods are not known by their folder before they are unpacked.
            offer.assert_called_once_with({"M1", "M2", "M4"}, {"M1": needs, "M2": needs, "M4": needs})
        self.assertEqual(
            {n: (w.lib.info(n)["url"], w.lib.meta[n]["file_id"]) for n in ("M1", "M2", "M4")},
            {"M1": (NEXUS + "1", 1), "M2": (NEXUS + "2", 2), "M4": (NEXUS + "2", 4)},
        )

    def test_unusable_archive_does_not_stop_the_others(self):
        w = self.window()
        w.config("clear_archives", True)
        w.config("download_dir", str(self.root))
        good, empty, twin = (self.root / n for n in ("good.zip", "empty.zip", "twin.zip"))
        for path, name in ((good, "New/New.mod"), (empty, "readme.txt"), (twin, "x/New/New.mod")):
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(name, "return {}")
        with (
            patch.object(w, "review_install", return_value=True) as review,
            patch("app.QFile.moveToTrash", return_value=(True, "")) as trash,
        ):
            w.install([good, empty, twin])
            self.assertEqual([title for title, _ in review.call_args.args[4]], ["empty.zip", "twin.zip"])
            trash.assert_called_once_with(str(good))
            self.assertIn("New", w.lib.enabled)
            with self.assertRaisesRegex(ValueError, "(?s)empty.zip.*empty.zip"):
                w.install([empty, empty])

    def test_manual_update_replaces_the_recorded_version(self):
        w = self.window()
        w.api_key, w.premium = "demo", True
        with (
            self.fake_download({}),
            patch("online.api", side_effect=ValueError("Unavailable")),
            patch.object(w, "review_install", return_value=True),
        ):
            w.batch(self.nexus_items((5, 55)))
            self.wait_request(w)
        self.assertEqual(Library(self.cfg).version("M55"), "1")
        (self.mods / "M55/M55.mod").write_text('return {\n version = "3.0",\n}\n')
        self.assertEqual(Library(self.cfg).version("M55"), "3.0")

    def test_profile_code_names_the_installed_file(self):
        import profilecode

        w = self.window()
        w.api_key, w.premium = "demo", True
        with (
            self.fake_download({}),
            patch("online.api", side_effect=ValueError("Unavailable")),
            patch.object(w, "review_install", return_value=True),
        ):
            w.batch(self.nexus_items((5, 55)))
            self.wait_request(w)
        mods = {m[0]: m for m in profilecode.from_library(w.lib)}
        self.assertEqual(mods["M55"], ("M55", 5, "1", True, 55))
        storage.pack(w.lib, w.profile_path("Old"))
        w.lib.meta["M55"]["file_id"] = 56
        self.assertIn(("M55", 5, "1", True, 55), profilecode.from_snapshot(w.lib, w.profile_path("Old")))
        legacy = w.profile_path("Legacy")
        with zipfile.ZipFile(legacy, "w") as z:
            z.writestr("mods/M55/M55.mod", "return {}")
            z.writestr("mods/" + ORDER, "M55")
            z.writestr("hammer-versions.json", '{"M55": "1"}')
        self.assertEqual(profilecode.from_snapshot(w.lib, legacy), [("M55", 5, "1", True, 0)])
        w.lib.meta["M55"].update(version="2", file_id=56)
        saved = {m[0]: m for m in profilecode.from_snapshot(w.lib, w.profile_path("Old"))}
        self.assertEqual(saved["M55"][2:], ("1", True, 55))
        long = [("M55", 5, "1" * 80, True, 55)]
        self.assertEqual(profilecode.decode(profilecode.encode("Long", long))[1], long)

    def test_overlap_after_a_folder_disappears(self):
        w = self.window()
        w.go("Issues")
        shutil.rmtree(self.mods / "Third")
        w.after_game()
        self.assertEqual(w.overlaps(), [])

    def test_overlap_follows_edited_scripts(self):
        for n in ("First", "Third"):
            (self.mods / n / "scripts").mkdir()
            (self.mods / n / "scripts/a.lua").write_text('mod:hook("Foo", "bar", x)')
        w = self.window()
        self.assertEqual(len(w.overlaps()), 1)
        (self.mods / "Third/scripts/a.lua").write_text("-- fixed")
        w.reload()
        self.assertEqual(w.overlaps(), [])

    def test_finished_logs_are_read_once(self):
        path = self.log(self.MOD_CRASH)
        config = json.loads((self.cfg / "settings.json").read_text())
        config["settings_path"] = str(path.parent.parent / "user_settings.config")
        dump(self.cfg / "settings.json", config)
        saved = self.cfg / "sessions.json"

        def restart():
            crashes.cached.cache_clear()
            crashes.stored.clear()
            crashes.on_disk.clear()
            return self.window().sessions()

        first = restart()
        self.assertEqual(first[0].crash.mods, ("First", "Third"))
        with patch("crashes.read_log", side_effect=AssertionError("Read again")):
            self.assertEqual(restart(), first)
        # A changed log, another version of Hammer and a damaged file all mean reading again.
        path.write_text(path.read_text() + "more\n")
        with patch("crashes.read_log", wraps=crashes.read_log) as read:
            restart()
            saved.write_text(saved.read_text().replace(library.VERSION, "0.1"))
            restart()
            for text in ("{", "[]", json.dumps({"version": library.VERSION})):
                saved.write_text(text)
                self.assertEqual(restart()[0].crash.mods, ("First", "Third"))
            self.assertEqual(read.call_count, 5)

    def test_folder_digest_matches_saved_ones(self):
        """Digests from earlier versions are in metadata.json, so the order of the files must stay the same."""
        from hashlib import sha256

        folder = self.root / "digest"
        for name in (
            "b.lua",
            "a/z.lua",
            "a-b.lua",
            "a.lua",
            "a/b/c.lua",
            "B.lua",
            "é.lua",
            ".x/y",
            "a/.git/in",
        ):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(name)
        expected = sha256()
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            relative = str(path.relative_to(folder))
            expected.update(relative.encode() + b"\0" + sha256(relative.encode()).digest())
        (folder / ".git").mkdir()
        (folder / ".git/HEAD").write_text("ignored")
        self.assertEqual(library.folder_digest(folder), expected.hexdigest())
        (folder / "a/link").symlink_to(folder / "b.lua")
        self.assertIsNone(library.folder_digest(folder))
        self.assertIsNone(library.folder_digest(folder / "missing"))

    def test_patch_is_found_anywhere_in_the_database(self):
        name, part = library.PATCH.encode(), 1024 * 1024
        path = self.root / "database"
        for before in (0, part - len(name), part - 5, part - 1, part, 2 * part + 7):
            path.write_bytes(b"x" * before + name + b"x" * 50)
            self.assertTrue(library.contains_patch(path, before, 0, 0), before)
        path.write_bytes(b"x" * part + name[:-1])
        self.assertFalse(library.contains_patch(path, -1, 0, 0))

    def test_version_sentences(self):
        say = self.window().version_status
        self.assertEqual(say("1.0", {"version": "1.0"}), "Version 1.0, up to date")
        self.assertEqual(say("1.0", {}), "Version 1.0, not checked yet")
        self.assertEqual(say("2.0", {"version": "1.0"}), "Version 2.0, newer than 1.0 on Nexus")
        self.assertEqual(say("", {"version": "1.0"}), "Installed version unknown. Nexus has 1.0.")
        self.assertIn("last check failed", say("1.0", {"version": "1.0", "failed": True}))
        self.assertIn("several files", say("1.0", {"version": "2.0", "ambiguous": True}))

    def test_repair_asks_before_it_replaces_another_mod(self):
        w = self.window()
        w.config("backup_remove", False)
        (self.mods / "First/mine.lua").write_text("my edits")
        (self.mods / "bad").mkdir()
        (self.mods / "bad/First.mod").write_text('return {\n version = "9",\n}\n')
        w.reload()
        with patch.object(w, "confirm", return_value=False) as confirm:
            w.repair("bad", "First")
        self.assertIn("First Mod is already installed", confirm.call_args[0][1])
        self.assertTrue((self.mods / "First/mine.lua").exists() and (self.mods / "bad").exists())
        with (
            patch.object(w, "confirm", return_value=True),
            patch.object(w, "game_closed", return_value=False),
        ):
            w.repair("bad", "First")
        self.assertTrue((self.mods / "First/mine.lua").exists(), "the game was running")
        with patch.object(w, "confirm", return_value=True):
            w.repair("bad", "First")
        self.assertEqual((w.lib.version("First"), (self.mods / "bad").exists()), ("9", False))
        with zipfile.ZipFile(next((self.cfg / "backups").glob("*.zip"))) as z:
            self.assertEqual(z.read("mods/First/mine.lua"), b"my edits")
            self.assertIn("mods/bad/First.mod", z.namelist())

    def test_repair_without_a_second_mod_keeps_the_backup_setting(self):
        w = self.window()
        w.config("backup_remove", False)
        (self.mods / "bad").mkdir()
        (self.mods / "bad/Fresh.mod").write_text("return {}")
        w.reload()
        with patch.object(w, "confirm", return_value=True) as confirm:
            w.repair("bad", "Fresh")
        self.assertEqual(confirm.call_args[0][1], "Replace bad and reinstall as Fresh?")
        self.assertIn("Fresh", w.lib.folders)
        self.assertEqual(self.snapshots(), [])

    def test_a_removed_broken_folder_comes_back(self):
        w = self.window()
        (self.mods / "bad").mkdir()
        (self.mods / "bad/Wrong.mod").write_text("return {}")
        (self.mods / "hollow").mkdir()
        w.reload()
        before = self.order.read_bytes()
        with patch.object(w, "confirm", return_value=True):
            w.remove(["bad", "hollow"])
        self.assertFalse((self.mods / "bad").exists() or (self.mods / "hollow").exists())
        backup = next((self.cfg / "backups").glob("*.zip"))
        self.assertEqual(storage.broken_in(backup), {"bad", "hollow"})
        w.status.action.click()
        self.assertTrue((self.mods / "bad/Wrong.mod").is_file() and (self.mods / "hollow").is_dir())
        self.assertEqual(self.order.read_bytes(), before)
        self.assertEqual(w.lib.broken, {"bad": "Wrong", "hollow": ""})
        # The Backups page offers the same folders, also while a broken one is in the way.
        (self.mods / "bad/Wrong.mod").write_text("changed")
        storage.restore(w.lib, backup)
        self.assertEqual((self.mods / "bad/Wrong.mod").read_text(), "return {}")
        shutil.rmtree(self.mods / "bad")
        w.reload()
        storage.restore(w.lib, backup, "bad")
        self.assertEqual((self.mods / "bad/Wrong.mod").read_text(), "return {}")
        self.assertNotIn("bad", w.lib.order + self.order.read_text().splitlines())
        names = []

        def look(sheet):
            items = sheet.inner.findChild(QListWidget)
            names.extend(items.item(i).text() for i in range(items.count()))
            return 0

        with patch("panels.Sheet.exec", look):
            w.snapshot_mods(backup)
        self.assertIn("bad", names)

    def test_a_backup_without_mods_restores_an_empty_setup(self):
        w = self.window()
        for n in ("First", "Second", "Third"):
            shutil.rmtree(self.mods / n)
        self.order.write_text("-- nothing yet\n")
        w.reload()
        path = storage.backup(w.lib, "Install First")
        plan = storage.Plan()
        plan.add(self.archive({"First/First.mod": "return {}"}))
        plan.install(w.lib)
        self.assertEqual(w.lib.order, ["First"])
        with patch.object(w, "decision", return_value=1) as ask:
            w.restore(path)
        self.assertIn("holds no mods", ask.call_args[0][1])
        self.assertEqual((w.lib.order, self.order.read_text()), ([], "-- nothing yet\n"))
        self.assertTrue((self.mods / "dmf").is_dir())

    def test_a_setup_too_large_to_back_up_says_what_to_do(self):
        plan = storage.Plan()
        plan.add(self.archive({"Fresh/Fresh.mod": "return {}"}))
        with patch("storage.MAX_FILES", 3):
            with self.assertRaisesRegex(ValueError, "too large to back up.*turn off this automatic backup"):
                plan.install(self.l)
            self.assertFalse((self.mods / "Fresh").exists())
            with self.assertRaises(ValueError) as failed:
                storage.pack(self.l, self.root / "profile.zip")
            self.assertNotIn("turn off", str(failed.exception))
            self.assertFalse((self.root / "profile.zip").exists())
            self.l.config["backup_install"] = False
            plan.install(self.l)
        self.assertTrue((self.mods / "Fresh").is_dir())

    def test_removal_says_how_many_mods_it_covers(self):
        w = self.window()
        for i in range(30):
            (self.mods / f"Mod{i:02}").mkdir()
            (self.mods / f"Mod{i:02}/Mod{i:02}.mod").write_text("return {}")
        w.reload()
        asked = []
        with patch.object(w, "confirm", lambda title, text, *a: asked.append(text)):
            w.remove([f"Mod{i:02}" for i in range(30)])
            w.config("backup_remove", False)
            w.remove([f"Mod{i:02}" for i in range(30)])
            w.remove(["Mod01"])
        self.assertIn("remove these 30 folders?", asked[0])
        self.assertTrue(asked[0].endswith("Mod24\nand 5 more"), asked[0])
        self.assertIn("Permanently delete these 30 folders?", asked[1])
        self.assertIn("Permanently delete this folder?", asked[2])
        self.assertNotIn("more", asked[2])

    def test_failed_install_leaves_the_sort_order_alone(self):
        self.l.set_sort_file("Third\nFirst\n", "mine.txt")
        (self.mods / "Taken").mkdir()
        self.l.scan()
        plan = storage.Plan()
        plan.add(self.archive({"Taken/Taken.mod": "return {}", "english_sort_order.txt": "First\nThird\n"}))
        with self.assertRaisesRegex(ValueError, "Unmanaged folder"):
            plan.install(self.l)
        self.assertEqual((self.l.sort_list, self.l.config["sort_name"]), (["Third", "First"], "mine.txt"))
        self.assertEqual(Library(self.cfg).sort_list, ["Third", "First"])
        (self.mods / "Taken").rmdir()
        self.l.scan()
        plan.install(self.l)
        self.assertEqual(self.l.sort_list, ["First", "Third"])

    def test_late_sort_save_failure_rolls_back_the_install(self):
        plan = storage.Plan()
        plan.add(self.archive({"New/New.mod": "return {}", "english_sort_order.txt": "First\nThird\n"}))
        old_order = self.order.read_bytes()
        old_metadata = (self.cfg / "metadata.json").read_bytes()
        for previous in (False, True):
            if previous:
                self.l.set_sort_file("Third\nFirst\n", "mine.txt")
            with (
                self.subTest(previous=previous),
                patch.object(self.l, "save", side_effect=OSError("disk full")),
                self.assertRaisesRegex(OSError, "disk full"),
            ):
                plan.install(self.l)
            self.assertFalse((self.mods / "New").exists())
            self.assertEqual(self.order.read_bytes(), old_order)
            self.assertEqual((self.cfg / "metadata.json").read_bytes(), old_metadata)
            for lib in (self.l, Library(self.cfg)):
                self.assertEqual(lib.sort_list, ["Third", "First"] if previous else [])
                self.assertEqual(lib.config.get("sort_name"), "mine.txt" if previous else None)
                self.assertNotIn("New", lib.folders)
        plan.install(self.l)
        self.assertIn("New", self.l.enabled)
        self.assertEqual(Library(self.cfg).sort_list, ["First", "Third"])
        with patch.object(self.l, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.l.clear_sort_file()
        self.assertEqual(self.l.config["sort_name"], "english_sort_order.txt")
        self.assertEqual(Library(self.cfg).sort_list, ["First", "Third"])

    def test_profile_preview_names_game_files(self):
        w = self.window()
        tool = self.game / "tools/dtkit-patch"
        tool.parent.mkdir()
        tool.write_bytes(b"saved")
        other = w.profile_path("Other")
        w.pack_profile(other)
        self.assertEqual(dict(w.profile_changes(other))["Game files"], [])
        tool.write_bytes(b"newer")  # The same size, so only the checksum differs.
        self.assertEqual(dict(w.profile_changes(other))["Game files"], ["tools/dtkit-patch"])
        tool.unlink()
        (self.game / "binaries/mod_loader").unlink()
        self.assertEqual(
            dict(w.profile_changes(other))["Game files"], ["binaries/mod_loader, tools/dtkit-patch"]
        )

    def test_declined_order_keeps_the_active_profile(self):
        import profilecode

        w = self.window()
        (self.mods / "AML").mkdir()
        (self.mods / "AML/AML.mod").write_text("return {}")
        w.reload()
        w.go("Profiles")
        before, order, on = self.order.read_bytes(), w.lib.order.copy(), w.lib.enabled.copy()
        shared = profilecode.encode("Friends", [("Third", 0, "", True, 0), ("Gone", 9, "", True, 5)])
        with (
            patch("panels.Sheet.exec", return_value=1),
            patch.object(w, "confirm", return_value=False) as asked,
            patch.object(w, "download_code") as fetch,
        ):
            w.import_code(shared)
            asked.assert_called_once()
            fetch.assert_not_called()
        self.assertEqual(w.lib.config.get("profile", "Default"), "Default")
        self.assertFalse(w.profile_path("Friends").exists() or w.pending_code)
        self.assertEqual((self.order.read_bytes(), w.lib.order, w.lib.enabled), (before, order, on))
        self.app.processEvents()
        self.assertFalse(any(x.text() == "Friends" and x.isVisible() for x in w.findChildren(QLabel)))
        with patch.object(w, "share_profile") as share:
            next(
                b for b in w.findChildren(QPushButton) if b.isVisible() and b.text().strip() == "Share"
            ).click()
            share.assert_called_once_with(w.profile_path("Default"), True)
        with (
            patch("panels.Sheet.exec", return_value=1),
            patch.object(w, "confirm", return_value=True),
            patch.object(w, "download_code") as fetch,
        ):
            w.import_code(shared)
            fetch.assert_called_once()
        self.assertEqual((w.lib.config["profile"], Library(self.cfg).enabled), ("Friends", {"Third"}))

    def test_restores_wait_for_the_problem_finder(self):
        w = self.window()
        w.lib.rules = {}
        path = storage.backup(w.lib, "Manual")
        with patch.object(w, "confirm", return_value=True), patch.object(w, "fail") as fail:
            w.start_finder()
            testing = w.lib.enabled.copy()
            for action in (
                lambda: w.restore(path),
                w.restore_order,
                lambda: w.take_back(path, {"First": {}}),
            ):
                fail.reset_mock()
                action()
                fail.assert_called_once()
            self.assertEqual(w.lib.enabled, testing)
            fail.reset_mock()
            # One mod's files do not change which mods are on.
            with patch.object(w, "decision", return_value=1):
                w.restore(path, "First")
            fail.assert_not_called()
            self.assertEqual(w.lib.enabled, testing)
            w.stop_finder()
        with patch.object(w, "decision", return_value=1):
            w.restore(path)
        self.assertEqual(w.lib.enabled, {"First", "Third"})

    def test_reset_to_last_sync_includes_mod_settings(self):
        config = self.root / "user_settings.config"
        saved = 'mods_settings = {\n\tFirst = {\n\t\ttext = "a"\n\t}\n}\n'
        config.write_text("fullscreen = true\n" + saved)
        w = self.window()
        w.lib.settings = config
        w.sync_profile()
        path = w.profile_path("Default")
        config.write_text("fullscreen = false\n" + saved.replace('"a"', '"b"'))
        shutil.rmtree(self.mods / "Third")
        w.reload()
        w.lib.settings = config
        with patch.object(w, "confirm", return_value=False):
            w.reset_profile(path)
        self.assertNotIn("Third", w.lib.folders)
        with patch.object(w, "confirm", return_value=True):
            w.reset_profile(path)
        self.assertIn("Third", w.lib.folders)
        self.assertEqual(config.read_text(), "fullscreen = false\n" + saved)
        self.assertTrue(list((self.cfg / "settings-backups").glob("*.config")))

    def test_export_includes_the_same_for_every_profile(self):
        config = self.root / "user_settings.config"
        config.write_text('mods_settings = {\n\tFirst = {\n\t\ttext = "a"\n\t}\n}\n')
        w = self.window()
        w.lib.settings = config
        other, out = w.profile_path("Other"), self.root / "out.zip"
        w.pack_profile(other)
        with (
            patch.object(w, "confirm", return_value=True) as asked,
            patch.object(w, "pick_path", return_value=str(out)),
        ):
            for path, active in ((w.profile_path("Default"), True), (other, False)):
                w.export_profile(path, active)
                self.assertIn('"a"', storage.saved_mod_settings(out))
                self.assertIn("and your mod settings", asked.call_args[0][1])
            w.config("profile_settings", False)
            w.export_profile(w.profile_path("Default"), True)
        self.assertIsNone(storage.saved_mod_settings(out))
        self.assertNotIn("mod settings", asked.call_args[0][1])

    def test_cancelled_login_stays_logged_out(self):
        import threading

        w = self.window()
        w.account()
        for late in ("validate", "store"):
            reached, go_on, calls = threading.Event(), threading.Event(), []

            def wait_at(step, late=late, reached=reached, go_on=go_on):
                if step == late:
                    reached.set()
                    go_on.wait(5)

            def validate(*_, wait_at=wait_at):
                wait_at("validate")
                return {"name": "Tester"}

            def keyring(operation, key=None, calls=calls, wait_at=wait_at):
                calls.append(operation)
                wait_at(operation)
                return ""

            with patch("online.api", validate), patch("account.keyring", keyring):
                w.authenticate("dummy-token", remember=True)
                self.assertTrue(reached.wait(5))
                w.cancel_job()
                go_on.set()
                self.wait_request(w)
            self.assertEqual(calls, [] if late == "validate" else ["store", "clear"])
            self.assertEqual((w.api_key, w.username, w.verifying), ("", "", False))
            self.assertEqual(w.auth_state, "Logged out")
            self.assertFalse(w.lib.config.get("remember_key"))
            self.assertEqual(w.status.text(), "Cancelled the Nexus request")
            self.app.processEvents()
            self.assertTrue(w.key_edit.isVisible())

    def test_cancelled_list_does_not_bring_browse_back(self):
        import threading

        w = self.window()
        reached, go_on = threading.Event(), threading.Event()

        def search(*_):
            reached.set()
            go_on.wait(5)
            return 1, [{"modId": 5, "name": "Late"}]

        with patch("public.search", search):
            w.go("Browse")
            if not w.job:
                w.load_feed("Trending")
            self.assertTrue(reached.wait(5))
            w.go("Installed")
            w.cancel_job()
            go_on.set()
            self.wait_request(w)
        self.assertEqual((w.page, w.remote), ("Installed", {}))

    def test_an_update_belongs_to_the_page_it_was_found_on(self):
        w = self.window()
        w.api_key = "demo"
        files = {"files": [{"category_id": 1, "file_id": 455, "version": "3.0"}]}
        with patch("online.api", return_value=files):
            w.check_updates(["First"])
            self.wait_request(w)
        self.assertTrue(w.lib.update("First"))
        self.assertEqual(w.update_item("First")[:3], ("First", 123, 455))
        w.lib.meta["First"]["url"] = NEXUS + "456"
        self.assertFalse(w.lib.update("First"))
        self.assertEqual(w.lib.on_nexus("First"), {})
        w.go("Updates")
        w.details("First")
        w.lib.meta["First"]["url"] = NEXUS + "123"
        self.assertTrue(w.lib.update("First"))
        # Results from before 1.19.2 do not name their page, so they are for no page until they are checked again.
        del w.lib.latest["First"]["page"]
        dump(self.cfg / "updates.json", w.lib.latest)
        w.reload()
        self.assertEqual((w.lib.on_nexus("First"), w.lib.update("First")), ({}, False))
        w.config("last_check", time.time())
        w.config("check", "Daily")
        with patch("online.api", return_value=files) as asked:
            w.recheck()
            self.wait_request(w)
            self.assertIn("mods/123", asked.call_args.args[1])
            before = asked.call_count
            w.recheck()
            self.wait_request(w)
            self.assertEqual(asked.call_count, before, "once is enough")
        self.assertTrue(w.lib.update("First"))

    def test_restored_files_keep_the_page_they_came_from(self):
        self.l.meta["First"].update(url=NEXUS + "55", file_id=5)
        saved = storage.pack(self.l, self.root / "saved.zip")
        self.l.meta["First"].update(url=NEXUS + "77", file_id=7, notes="mine")
        self.l.meta["Third"] = {"url": NEXUS + "88"}
        storage.restore(self.l, saved)
        first = Library(self.cfg).meta["First"]
        self.assertEqual((first["url"], first["file_id"], first["notes"]), (NEXUS + "55", 5, "mine"))
        self.assertEqual(self.l.meta["Third"]["url"], NEXUS + "88", "no file is known, so the link stays")

    def test_profile_code_has_mods_the_order_does_not_name(self):
        import profilecode

        self.order.write_text("Third\nFirst\n")
        for n in ("zeta", "Alpha"):
            (self.mods / n).mkdir()
            (self.mods / n / (n + ".mod")).write_text("return {}")
        self.l.scan()
        saved = storage.pack(self.l, self.root / "saved.zip")
        mods = profilecode.from_snapshot(self.l, saved)
        self.assertEqual([m[0] for m in mods], ["Third", "First", "Alpha", "Second", "zeta"])
        self.assertEqual([m[3] for m in mods], [True, True, False, False, False])
        self.assertEqual(mods, profilecode.from_library(self.l))

    def opens_with(self, name, value):
        """Open every page with these values in one of Hammer's own files."""
        dump(self.cfg / name, value)
        w = self.window()
        for page, _ in PAGES:
            if page != "Browse":
                w.go(page)
        w.switch_preferences("Nexus Mods")
        self.assertEqual(len(w.lib.errors), 1, value)
        self.assertIn(name + " had values Hammer cannot use. Kept as ", w.lib.errors[0])
        kept = next(self.cfg.glob(name.split(".")[0] + " damaged *"))
        self.assertEqual(json.loads(kept.read_text()), value)
        self.assertEqual(Library(self.cfg).errors, [], "it is only reported once")
        return w.lib

    def test_odd_mod_records(self):
        lib = self.opens_with("metadata.json", {"First": None, "Third": {"notes": "mine"}})
        self.assertEqual(lib.info("Third")["notes"], "mine")

    def test_odd_values_in_a_mod_record(self):
        lib = self.opens_with(
            "metadata.json",
            {"First": {"name": 5, "url": ["x"], "timestamp": "new"}, "Third": {"notes": "mine"}},
        )
        self.assertEqual(lib.info("Third")["notes"], "mine")

    def odd_settings(self, **values):
        settings = json.loads((self.cfg / "settings.json").read_text())
        self.assertEqual(self.opens_with("settings.json", settings | values).game, self.game)

    def test_odd_setting_without_a_list(self):
        self.odd_settings(dismissed_crashes=None)

    def test_odd_lists_in_the_settings(self):
        self.odd_settings(dismissed_crashes=[["a"]], ignored_issues=3, stops="x")

    def test_odd_times_and_pages_in_the_settings(self):
        self.odd_settings(last_check="today", crash_seen={}, last_page=[])

    def test_odd_names_and_switches_in_the_settings(self):
        self.odd_settings(profile=5, remember_key="yes", start_page="Last used")

    def test_odd_game_folder_and_update_results(self):
        settings = json.loads((self.cfg / "settings.json").read_text())
        dump(self.cfg / "settings.json", settings | {"game": 5})
        with patch("library.detect", return_value=str(self.game)):
            self.assertEqual(self.window().lib.game, self.game)
        # Update results can be fetched again, so nobody needs to hear about those.
        dump(
            self.cfg / "updates.json",
            {"First": None, "Second": {"version": 5}, "Third": {"version": "2", "uploaded_timestamp": "x"}},
        )
        dump(self.cfg / "imported-versions.json", {"First": None})
        w = self.window()
        w.go("Updates")
        self.assertEqual((w.lib.errors, w.lib.latest), ([], {"Third": {"version": "2"}}))

    def test_unexpected_errors_leave_their_details(self):
        import app

        w = self.window()

        def raised(error):
            try:
                raise error
            except type(error):
                return sys.exc_info()

        with patch("sys.stderr"), patch.object(w, "message") as shown:
            app.report(w, *raised(KeyError("fatshark")))
            app.report(w, *raised(ValueError("No mods in this backup.")))
        self.assertEqual(
            [c.args[1] for c in shown.call_args_list],
            [
                "Unexpected error, KeyError: 'fatshark'. The activity log has the details.",
                "No mods in this backup.",
            ],
        )
        text = (self.cfg / "activity.log").read_text()
        self.assertRegex(
            text, r"KeyError: 'fatshark'\..*\n    Traceback [^\0]*test_hammer\.py[^\0]*\n    KeyError"
        )
        kinds = [entry[2:] for entry in log_entries(text)][:2]
        self.assertEqual(kinds[0], ("Problems", "No mods in this backup."))
        self.assertEqual(len([e for e in log_entries(text) if "Traceback" in e[3]]), 0)
        with patch("sys.stderr"), patch("app.ROOT", self.cfg):
            app.report(None, *raised(RuntimeError("no window")))
        self.assertIn(
            "Hammer could not start. Unexpected error, RuntimeError", (self.cfg / "activity.log").read_text()
        )

    def test_an_incomplete_loader_is_not_ready(self):
        patch_file = self.game / library.LOADER_FILES[1]
        patch_file.unlink()
        w = self.window()
        w.go("Installed")
        self.app.processEvents()
        heads = [x.text() for x in w.banners.findChildren(QLabel)]
        self.assertIn("Darktide Mod Loader is missing", heads)
        self.assertEqual(
            [i.message for i in w.lib.issues() if i.kind == "Core"],
            [f"No {library.LOADER_FILES[1]}. Install the loader again in Game tools."],
        )
        with self.assertRaisesRegex(ValueError, "Missing: bundle/9ba626afa44a3aa3.patch_999"):
            storage.patch(w.lib, True)
        seen = []

        def look(sheet):
            seen.append([x.text().replace("\u200b", "") for x in sheet.inner.findChildren(QLabel)])
            return 0

        with patch("panels.Sheet.exec", look):
            w.setup_guide()
            patch_file.touch()
            w.setup_guide()
        self.assertIn(f"Install the archive again. Missing: {library.LOADER_FILES[1]}.", seen[0])
        self.assertEqual([s[s.index("2    Darktide Mod Loader") + 1] for s in seen], ["Pending", "Ready"])
        shutil.rmtree(self.mods / "dmf")
        w.reload()
        with self.assertRaisesRegex(ValueError, "Missing: Darktide Mod Framework"):
            storage.patch(w.lib, True)

    def test_without_a_game_folder_that_is_what_hammer_says(self):
        dump(self.cfg / "settings.json", {"game": str(self.root / "gone"), "thumbnails": False})
        with patch("library.detect", return_value=""):
            w = self.window()
        self.assertFalse(w.lib.ready)
        # Nothing was looked at, so no component counts as missing.
        self.assertEqual(w.lib.active_issues(), [])
        archive = self.archive({"New/New.mod": "return {}"})
        actions = [
            lambda: w.launch(True),
            lambda: w.launch(False),
            w.manual_backup,
            w.create_profile,
            w.sync_profile,
            w.files,
            w.folder,
            lambda: w.install([archive]),
            lambda: w.get_files("base", 19),
            lambda: w.batch([("New", 1, 2, {}, {})]),
            w.shortcut_actions()["mods_folder"],
        ]
        asked = ("confirm", "ask_text", "pick_path", "need_key", "dialog")
        for action in actions:
            with patch.object(w, "message") as said, patch("desktop.open_target") as opened:
                with contextlib.ExitStack() as stack:
                    spies = [stack.enter_context(patch.object(w, name)) for name in asked]
                    action()
                said.assert_called_once_with("Hammer", library.NO_GAME)
                opened.assert_not_called()
                self.assertFalse(any(s.called for s in spies))
        grey = {
            "Game tools": ["Game folder", "Install archive", "Enable", "Install", "Install", "Files"],
            "Backups": ["Back up mods"],
            "Profiles": ["New profile", "Sync"],
        }
        for page, names in grey.items():
            w.go(page)
            self.app.processEvents()
            off = [
                b
                for b in w.findChildren(QPushButton)
                if b.isVisible() and b.toolTip() == "Choose the game folder first"
            ]
            self.assertEqual(sorted(b.text().strip() for b in off), sorted(names))
            self.assertFalse(any(b.isEnabled() for b in off))
        w.go("Issues")
        self.app.processEvents()
        shown = [x.text() for x in w.findChildren(QLabel) if x.isVisible()]
        self.assertIn("Game folder not found", shown)
        self.assertNotIn("No setup problems", shown)

    def test_the_shortcut_goes_to_the_translated_desktop_folder(self):
        w = self.window()
        desk = self.root / "Schreibtisch"
        with (
            patch("pages.QStandardPaths.writableLocation", return_value=str(desk)),
            patch.object(w, "confirm", return_value=True) as confirm,
        ):
            w.shortcut()
        self.assertIn(str(desk / "hammer.desktop"), confirm.call_args[0][1])
        shortcut = (desk / "hammer.desktop").read_text()
        self.assertIn("Name=Hammer", shortcut)
        self.assertIn(f"Icon={self.cfg / 'hammer.svg'}", shortcut)
        w.change_accent("#bd94fb")
        self.assertIn('fill="#bd94fb"', (self.cfg / "hammer.svg").read_text())

    def test_a_desktop_that_refuses_the_link_handler(self):
        w = self.window()
        ran = []

        def run(command, **kw):
            ran.append(command[0])
            if kw.get("check"):
                raise subprocess.CalledProcessError(4, command)

        with (
            patch("pages.Path.home", return_value=self.root),
            patch("pages.shutil.which", side_effect=lambda name: "/usr/bin/" + name),
            patch("pages.subprocess.run", side_effect=run),
            patch.object(w, "confirm", return_value=True),
            self.assertRaisesRegex(ValueError, "^Your desktop did not accept Hammer for Nexus links"),
        ):
            w.shortcut(True)
        self.assertEqual(ran, ["update-desktop-database", "gio"])

    def test_a_game_that_restarts_itself_does_not_restart_hammer(self):
        w = self.window()
        w.follow_game("running", time.time())
        w.follow_game("starting", time.time())  # The first copy ended after a moment.
        self.assertTrue(w.second_copy)
        self.assertFalse(w.restarting)  # Read after closing, to open Hammer again.

    def test_a_folder_hammer_cannot_manage_does_not_block_changes(self):
        odd = self.mods / "#old"
        odd.mkdir()
        (odd / "#old.mod").write_text("return {}")
        self.l.scan()
        self.assertIn("Unmanaged", [i.kind for i in self.l.issues()])
        self.l.enabled.add("Second")
        self.l.apply()
        self.assertIn(b"\r\nSecond", self.order.read_bytes())
        self.assertTrue((odd / "#old.mod").is_file())

    def test_library_shows_while_a_mod_folder_is_gone(self):
        w = self.window()
        w.config("layout", "list")
        w.go("Installed")
        shutil.rmtree(self.mods / "Third")  # Deleted in a file manager, before Hammer looks again.
        w.sort = "Recently modified"
        w.redraw()
        self.assertEqual(w.visible[-1], "Third")

    def test_autopatcher_in_both_places_turns_off_together(self):
        plugins = [self.game / rel for rel in library.PLUGIN_PATHS]
        for p in plugins:
            p.parent.mkdir(exist_ok=True)
            p.write_text("dll")
        w = self.window()

        def press(name):
            w.go("Game tools")
            self.app.processEvents()
            panel = next(
                f
                for f in w.content.findChildren(QWidget, "panel")
                if any(x.text() == "Autopatcher" for x in f.findChildren(QLabel))
            )
            next(b for b in panel.findChildren(QPushButton) if b.text() == name).click()

        with patch.object(w, "confirm", return_value=True):
            press("Disable")
            self.assertFalse(any(p.exists() for p in plugins))
            w.change_patch(False)  # Nothing is in the way of a vanilla launch now.
            press("Enable")
        self.assertTrue(all(p.exists() for p in plugins))

    def test_a_requirement_installed_later_loads_first(self):
        (self.mods / "Third/Third.mod").write_text('return {\n require = {\n  "Needed",\n },\n}\n')
        self.l.scan()
        plan = storage.Plan()
        plan.add(self.archive({"Needed/Needed.mod": "return {}", "Other/Other.mod": "return {}"}))
        plan.install(self.l, activate=True)
        self.assertEqual(self.l.order, ["First", "Second", "Needed", "Third", "Other"])
        self.assertEqual([i for i in self.l.issues() if i.kind == "Priority" and i.target == "Needed"], [])
        self.assertTrue(self.order.read_bytes().startswith(b"-- my order\r\nFirst\r\n"))
        plan = storage.Plan()
        plan.add(
            self.archive(
                {
                    "Able/Able.mod": 'return {\n require = {\n  "Zeal",\n },\n}\n',
                    "Zeal/Zeal.mod": 'return {\n load_before = {\n  "Second",\n },\n}\n',
                }
            )
        )
        plan.install(self.l, activate=True)
        self.assertEqual(self.l.order, ["First", "Zeal", "Second", "Needed", "Third", "Other", "Able"])
        self.assertEqual([i for i in self.l.issues() if i.kind == "Priority" and i.target == "Zeal"], [])

    def test_long_names_stay_inside_a_small_window(self):
        group = "Loadout and weapon customization tools"
        dump(
            self.cfg / "metadata.json",
            {
                "First": {"name": "First Mod", "group": group},
                "Second": {"name": "NoSpacesInThisName" * 6, "url": NEXUS + "2", "version": "1"},
            },
        )
        dump(self.cfg / "updates.json", {"Second": {"version": "2", "file_id": 5, "page": 2}})
        w = self.window()
        w.resize(930, 610)
        w.go("Installed")
        w.details("First")
        for _ in range(3):
            self.app.processEvents()
        heading = next(b for b in w.content.findChildren(design.Heading) if b.text().strip() == group)
        self.assertLessEqual(w.content.width(), w.area.viewport().width())
        self.assertEqual(heading.minimumSizeHint().width(), 90)
        w.close_inspector()
        for page in ("Updates", "Issues"):
            w.go(page)
            self.app.processEvents()
            self.assertLessEqual(w.content.width(), w.area.viewport().width(), page)

    def test_a_check_that_could_not_compare_is_not_up_to_date(self):
        w = self.window()
        w.api_key = "demo"
        w.lib.meta["First"]["version"] = "1.0"

        def check(files):
            with patch("online.api", return_value={"files": files, "picture_url": None}):
                w.check_updates(["First"])
                self.wait_request(w)
            return w.status.text()

        main = {"category_name": "MAIN", "name": "First", "uploaded_timestamp": 5}
        self.assertIn("Up to date", check([{**main, "file_id": 1, "version": "1.0"}]))
        several = [{**main, "name": f"Part {i}", "file_id": i, "version": "2"} for i in (1, 2)]
        text = check(several)
        self.assertNotIn("Up to date", text)
        self.assertIn("No updates found   ·   1 could not be compared", text)

    def test_a_first_list_without_results_stops_loading(self):
        w = self.window()
        w.go("Browse")
        self.wait_request(w)
        with patch("public.search", return_value=(0, [])):
            w.load_feed("New")
            self.assertIn("Loading", w.empty_labels[0].text())
            self.wait_request(w)
        self.assertEqual(w.pending_feed, "")
        self.assertEqual(w.empty_labels[0].text(), "Nothing loaded yet")
        self.assertIn("No results on Nexus", w.status.text())

    def test_several_mods_in_the_load_order_are_one_undo_step(self):
        w = self.window()
        w.go("Load order")
        for i in range(w.orderlist.count()):
            w.orderlist.item(i).setSelected(True)
        w.order_enable(False)
        self.app.processEvents()
        self.assertEqual(w.lib.enabled, set())
        self.assertEqual({w.orderlist.item(i).checkState() for i in range(3)}, {Qt.Unchecked})
        self.assertTrue(w.bar.isVisible())
        w.undo()
        self.assertEqual(w.lib.enabled, {"First", "Third"})
        self.assertFalse(w.lib.dirty)
        w.redo()
        self.assertEqual(w.lib.enabled, set())
        w.discard()

    def test_undo_keys_do_what_the_notice_offers(self):
        w = self.window()
        w.go("Installed")
        with patch.object(w, "confirm", return_value=True):
            w.remove(["Third"])
        self.assertNotIn("Third", w.lib.folders)
        self.assertFalse(w.status.action.isHidden())
        w.undo()
        self.assertIn("Third", w.lib.folders)
        w.undo()  # Only once.
        self.assertEqual(w.status.text(), "No pending change to undo")

    def test_notices_name_mods_by_their_title(self):
        w = self.window()
        w.go("Installed")
        self.assertEqual(w.lib.title("First"), "First Mod")
        with patch.object(w, "confirm", return_value=True) as confirm:
            w.remove(["First"])
        self.assertIn("\n\nFirst Mod", confirm.call_args[0][1])
        self.assertIn("Removed First Mod.", w.status.text())
        archive = self.archive({"FpsTool/FpsTool.mod": "return {}", "tools/dtkit-patch": "x"})
        with patch.object(w, "review_install", return_value=True):
            w.install([archive])
        self.assertEqual(w.status.text(), "Installed Fps Tool, 1 game file")

    def test_notifications_without_actions(self):
        """notify-send before libnotify 0.8 refuses --action, and used to show nothing at all."""
        tool = self.root / "bin/notify-send"
        tool.parent.mkdir()
        tool.write_text(
            f'#!/bin/sh\ncase "$*" in *--action*) exit 1;; esac\nprintf "%s\\n" "$@" >> "{self.root}/sent"\n'
        )
        tool.chmod(0o755)
        w = self.window()
        with (
            patch.dict(os.environ, {"PATH": f"{tool.parent}:{os.environ['PATH']}"}),
            patch("health.QApplication.platformName", return_value="wayland"),
            patch.object(w, "isActiveWindow", return_value=False),
        ):
            w.alert("notify_game", "Title", "Body")
            for _ in range(60):
                QTest.qWait(20)
                if not w.notices:
                    break
        self.assertEqual((self.root / "sent").read_text().splitlines()[-3:], ["--", "Title", "Body"])
        self.assertEqual((self.root / "sent").read_text().count("--app-name"), 1)

    def test_shortcuts_come_last_in_a_settings_search(self):
        w = self.window()
        w.queries["Settings"] = "backup"
        w.go("Settings")
        self.app.processEvents()
        heads = [x.property("plain") for x in w.content.findChildren(QLabel, "label") if x.isVisible()]
        self.assertTrue(heads[0].endswith("Backups"), heads)
        self.assertTrue(heads[-1].endswith("Shortcuts"), heads)

    def test_the_game_is_looked_for_where_steam_keeps_it(self):
        games = self.root / "Steam/steamapps/common"
        games.mkdir(parents=True)
        dump(self.cfg / "settings.json", {"game": str(self.root / "gone"), "thumbnails": False})
        with patch("library.detect", return_value=""):
            w = self.window()
        with (
            patch("library.STEAM", [self.root / "none", self.root / "Steam"]),
            patch.object(w, "pick_path", return_value="") as pick,
        ):
            w.choose_path("game")
            self.assertEqual(pick.call_args[0][1], str(games))
            w.choose_path("settings_path")
            self.assertTrue(Path(pick.call_args[0][1]).is_dir())

    def test_set_up_returns_to_the_steps(self):
        w = self.window()
        seen = []

        def press(sheet):
            buttons = [b for b in sheet.inner.findChildren(QPushButton) if b.text().strip()]
            seen.append(len(seen))
            if len(seen) == 1:
                next(b for b in buttons if b.text() == "Nexus files").click()  # Leaves the panel open.
                self.assertTrue(opened.called)
                next(b for b in buttons if b.text() == "Choose").click()
            return 0

        with (
            patch("panels.Sheet.exec", press),
            patch.object(w, "web") as opened,
            patch.object(w, "choose_path") as choose,
        ):
            w.setup_guide()
        choose.assert_called_once_with("game")
        self.assertEqual(len(seen), 2, "the steps are shown again")

    def test_backup_messages_use_the_name_on_the_page(self):
        w = self.window()
        path = storage.backup(w.lib, "Update First")
        title = f"“Before updating First Mod” of {w.saved_at(path)}"
        with (
            patch.object(w, "ask_item", side_effect=lambda title, prompt, items: (items[0], True)) as offered,
            patch.object(w, "decision", return_value=1) as question,
        ):
            w.single_restore("First")
        self.assertEqual(offered.call_args[0][0], "Restore First Mod")
        self.assertTrue(offered.call_args[0][2][0].endswith("   Before updating First Mod"))
        self.assertIn(f"Replace First Mod with the copy in {title}?", question.call_args[0][1])
        self.assertEqual(w.status.text(), f"Restored First Mod from {title}")
        w.lib.meta["First"]["name"] = 'First: "A/B"'
        with patch.object(w, "ask_text", return_value=("", False)) as named:
            w.name_backup(path)
        self.assertEqual(
            storage.manual_reason(named.call_args[1]["text"]), "Manual Before updating First A B"
        )
        w.lib.meta["First"]["name"] = "First Mod"
        with patch.object(w, "confirm", return_value=True) as asked:
            w.delete_backup(path)
        self.assertEqual(asked.call_args[0][1], f"Permanently delete {title}?")
        self.assertFalse(path.exists())

    def test_failed_restore_keeps_the_chosen_backup(self):
        w = self.window()
        real = Path.rename
        for limits in ({"limit": 3, "limit_backups": True}, {"limit_backups": False, "backup_size": 1}):
            with self.subTest(limits), patch.dict(options.PREFS, backup_size=(0, (0, 1))):
                shutil.rmtree(self.cfg / "backups", ignore_errors=True)
                for key, value in limits.items():
                    w.config(key, value)
                (self.mods / "First/data").write_bytes(os.urandom(400_000))
                w.reload()
                chosen = storage.backup(w.lib, "Update First")
                saved = chosen.read_bytes()
                (self.mods / "First/data").write_bytes(os.urandom(400_000))
                for _ in range(2 if "limit" in limits else 1):
                    storage.backup(w.lib, "Update Second")
                self.assertTrue(chosen.exists())

                def rename(path, target):
                    if (
                        Path(target).name == "First"
                        and path.parent.name.startswith(".hammer-")
                        and path.name.isdigit()
                    ):
                        raise OSError("disk trouble")
                    return real(path, target)

                with (
                    patch.object(w, "decision", return_value=1),
                    patch.object(Path, "rename", rename),
                    self.assertRaisesRegex(OSError, "disk trouble"),
                ):
                    w.restore(chosen)
                self.assertTrue(chosen.exists(), "the backup is still there for another try")
                self.assertEqual(chosen.read_bytes(), saved)
                with patch.object(w, "decision", return_value=1):
                    w.restore(chosen)
                left = list((self.cfg / "backups").glob("*.zip"))
                if "limit" in limits:
                    self.assertEqual(len(left), 3, "the limit counts again after a success")
                else:
                    self.assertLessEqual(sum(p.stat().st_size for p in left), 1024**2)

    def test_backup_with_both_autopatcher_states_can_be_restored(self):
        plugin = self.game / "binaries/_dt_mod_autopatch.dll"
        disabled = plugin.with_name(plugin.name + ".disabled")
        plugin.write_bytes(b"on")
        disabled.write_bytes(b"off")
        saved = storage.backup(self.l, "Update First")
        disabled.unlink()
        plugin.write_bytes(b"new")
        (self.mods / "First/First.mod").write_text("changed")
        self.l.scan()
        storage.restore(self.l, saved)
        self.assertIn('version = "1.0"', (self.mods / "First/First.mod").read_text())
        self.assertEqual((plugin.read_bytes(), disabled.read_bytes()), (b"on", b"off"))

    def test_failed_switch_leaves_the_old_profile_whole(self):
        """Every file a switch writes can fail. The old profile must still fit its files then."""
        from hashlib import sha256

        settings = self.root / "user_settings.config"
        w = self.window()
        w.config("settings_path", str(settings))
        w.lib.settings = settings
        first = self.mods / "First/First.mod"

        def block(n):
            return "fullscreen = true\nmods_settings = {\n\tFirst = {\n\t\tvalue = " + str(n) + "\n\t}\n}\n"

        settings.write_text(block(1))
        w.pack_profile(w.profile_path("Other"))
        first.write_text('return {\n version = "9.0",\n}\n')
        settings.write_text(block(2))
        w.reload()
        w.lib.settings = settings
        w.lib.meta["First"]["notes"] = "mine"
        dump(self.cfg / "metadata.json", w.lib.meta)

        def state():
            kept = [first, settings, self.order, self.cfg / "metadata.json"]
            return [sha256(p.read_bytes()).hexdigest() for p in kept]

        before, meta = state(), json.loads(json.dumps(w.lib.meta))
        real = library.atomic
        for name in ("metadata.json", "user_settings.config", "settings.json"):
            with self.subTest(name):

                def fail(path, data, name=name):
                    if path.name == name:
                        raise OSError("disk full")
                    return real(path, data)

                with (
                    patch("library.atomic", fail),
                    patch("storage.atomic", fail),
                    patch("profileshare.atomic", fail),
                    patch.object(w, "approve_switch", return_value=True),
                    self.assertRaisesRegex(OSError, "disk full"),
                ):
                    w.switch(w.profile_path("Other"))
                self.assertEqual(w.lib.config.get("profile", "Default"), "Default")
                self.assertEqual(state(), before)
                self.assertEqual(w.lib.meta, meta)
                again = Library(self.cfg)
                self.assertEqual(
                    (again.config.get("profile", "Default"), again.version("First")), ("Default", "9.0")
                )
        with patch.object(w, "approve_switch", return_value=True):
            w.switch(w.profile_path("Other"))
        self.assertEqual(w.lib.config["profile"], "Other")
        self.assertIn("value = 1", settings.read_text())
        self.assertIn("1.0", first.read_text())

    def test_code_profile_that_cannot_be_saved(self):
        """The order must not change under the name of the profile it does not belong to."""
        w = self.window()
        before = self.order.read_bytes()
        mods = [("Third", 0, "", True, 0), ("First", 123, "", False, 0)]
        real = library.atomic

        def fail(path, data):
            if path.name == "settings.json":
                raise OSError("disk full")
            return real(path, data)

        with patch("library.atomic", fail), self.assertRaisesRegex(OSError, "disk full"):
            w.apply_code("Shared", mods)
        self.assertEqual(self.order.read_bytes(), before)
        self.assertEqual(w.lib.config.get("profile", "Default"), "Default")
        self.assertFalse(w.profile_path("Shared").exists())
        self.assertFalse(w.lib.dirty)

    def test_failed_import_zip_keeps_the_previous_profile_and_order(self):
        import profilecode

        w = self.window()
        shared = profilecode.encode("Friends", [("Third", 0, "", True, 0), ("Gone", 9, "", True, 5)])
        pack = w.pack_profile

        def fail_new(path):
            if path.stem == "Friends":
                raise OSError("disk full")
            pack(path)

        for before in (self.order.read_bytes(), None):
            if before is None:
                self.order.unlink()
                w.reload()
            with (
                self.subTest(before=before),
                patch("panels.Sheet.exec", return_value=1),
                patch.object(w, "pack_profile", fail_new),
                patch.object(w, "download_code") as fetch,
                self.assertRaisesRegex(OSError, "disk full"),
            ):
                w.import_code(shared)
            fetch.assert_not_called()
            self.assertTrue(w.profile_path("Default").is_file())
            self.assertFalse(w.profile_path("Friends").exists())
            for lib in (w.lib, Library(self.cfg)):
                self.assertEqual(lib.config.get("profile", "Default"), "Default")
                self.assertEqual(lib.raw, before)
                self.assertFalse(lib.dirty)

    def test_no_undo_for_a_new_framework(self):
        shutil.rmtree(self.mods / "dmf")
        w = self.window()
        for extra in ({}, {"New/New.mod": "return {}"}):
            with self.subTest(extra), patch.object(w, "review_install", return_value=True):
                shutil.rmtree(self.mods / "dmf", ignore_errors=True)
                w.reload()
                w.install([self.zipped({"dmf/dmf.mod": "return {}", **extra})])
                self.assertIn("dmf", w.lib.folders)
                self.assertTrue(w.status.action.isHidden())
        # Replacing the framework can be undone.
        with patch.object(w, "review_install", return_value=True):
            w.install([self.zipped({"dmf/dmf.mod": "return { }"})])
        self.assertFalse(w.status.action.isHidden())
        w.undo()
        self.assertEqual((self.mods / "dmf/dmf.mod").read_text(), "return {}")

    def test_new_dependencies_follow_the_incoming_version_of_an_installed_mod(self):
        needs = 'return {\n require = {\n  "Common",\n },\n}\n'
        w = self.window()
        for old, incoming, expected in (
            ("return {}", needs, ["Common", "First", "Second", "Third"]),
            (needs, "return {}", ["First", "Second", "Third", "Common"]),
        ):
            with self.subTest(incoming=incoming), patch.object(w, "review_install", return_value=True):
                (self.mods / "First/First.mod").write_text(old)
                w.reload()
                w.install([self.zipped({"First/First.mod": incoming, "Common/Common.mod": "return {}"})])
                self.assertEqual(w.lib.order, expected)
                self.assertEqual(Library(self.cfg).order, expected)
                self.assertIn("Common", w.lib.enabled)
                w.undo()
                self.assertEqual(w.lib.order, ["First", "Second", "Third"])

    def test_a_chain_of_new_requirements_loads_in_order(self):
        def needs(*names):
            return "return {\n require = {\n" + "".join(f'  "{n}",\n' for n in names) + " },\n}\n"

        (self.mods / "First/First.mod").write_text(needs("Bridge"))
        start = self.order.read_bytes()
        mods = {"Common": "return {}", "Bridge": needs("Common")}

        def install(*batches):
            for n in mods:
                shutil.rmtree(self.mods / n, ignore_errors=True)
            self.order.write_bytes(start)
            self.l.scan()
            for batch in batches:
                plan = storage.Plan()
                for n in batch:
                    folder = self.root / "new" / n
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / (n + ".mod")).write_text(mods[n])
                    plan.mods[n] = folder
                plan.install(self.l, activate=True)
            return self.l.order

        for batches in (
            (["Common", "Bridge"],),
            (["Bridge", "Common"],),
            (["Common"], ["Bridge"]),
            (["Bridge"], ["Common"]),
        ):
            with self.subTest(batches):
                self.assertEqual(install(*batches), ["Common", "Bridge", "First", "Second", "Third"])
                chain = {"First", "Bridge", "Common"}
                self.assertEqual([i for i in self.l.issues() if i.kind == "Priority" and i.name in chain], [])
        # Mods that need each other cannot be ordered, and do not stop the installation.
        mods["Common"] = needs("Bridge")
        self.assertEqual(
            sorted(install(["Common", "Bridge"])), ["Bridge", "Common", "First", "Second", "Third"]
        )
        # A requirement of two others goes in front of both. The rest stays in the order it had.
        mods.update(Common="return {}", Shared="return {}", Bridge=needs("Common", "Shared"))
        mods["Common"] = needs("Shared")
        self.assertEqual(
            install(["Common"], ["Shared"], ["Bridge"]),
            ["Shared", "Common", "Bridge", "First", "Second", "Third"],
        )
        mods["Common"] = "return {}"
        self.order.write_text("Third\nSecond\nFirst\n")
        start = self.order.read_bytes()
        self.assertEqual(install(["Common"], ["Bridge"]), ["Third", "Second", "Common", "Bridge", "First"])
        self.assertIn(
            "Moved Common in front of the mods that need them", (self.cfg / "activity.log").read_text()
        )

    def test_a_profile_without_mods(self):
        """A fresh setup can be saved and switched to. A ZIP that lost its mods is still refused."""
        for n in ("base", "dmf"):
            shutil.rmtree(self.mods / n)
        w = self.window()
        for n in ("First", "Second", "Third"):
            storage.Plan().install(w.lib, remove={n}, reason="Removal")
        w.pack_profile(w.profile_path("Clean"))
        plan = storage.Plan()
        plan.add(self.archive({"New/New.mod": "return {}"}))
        plan.install(w.lib)
        with patch.object(w, "approve_switch", return_value=True):
            w.switch(w.profile_path("Clean"))
        self.assertEqual((w.lib.order, w.lib.config["profile"]), ([], "Clean"))
        with patch.object(w, "approve_switch", return_value=True):
            w.switch(w.profile_path("Default"))
        self.assertEqual(w.lib.order, ["New"])
        for files in (
            {"mods/" + ORDER: "New\n"},
            {"mods/" + ORDER: "", "hammer-versions.json": '{"New": "1.0"}'},
            {"mods/" + ORDER: ""},
        ):
            with self.subTest(files), self.assertRaisesRegex(ValueError, "no restorable mod folders"):
                storage.restore(w.lib, self.zipped(files))
        self.assertEqual(w.lib.order, ["New"])

    def test_a_profile_zip_inside_another_folder(self):
        import profilecode

        w = self.window()
        mod = 'return {\n version = "5.0",\n}\n'
        for folder in ("group/mods/", "a/b/mods/", "First pack/", "./mods/", ""):
            with self.subTest(folder):
                path = self.zipped(
                    {
                        folder + ORDER: "First\n-- Third\n",
                        folder + "First/First.mod": mod,
                        folder + "Third/Third.mod": mod,
                    }
                )
                changes = dict(w.profile_changes(path))
                self.assertEqual(changes["Turns off"], ["Third"])
                self.assertEqual(changes["Not in this profile"], ["Second"])
                self.assertEqual(changes["Other files"], ["First Mod, Third"])
                self.assertEqual(
                    [(n, on) for n, _, _, on, _ in profilecode.from_snapshot(w.lib, path)],
                    [("First", True), ("Third", False)],
                )
                before = {p: p.read_bytes() for p in self.mods.rglob("*") if p.is_file()}
                kept = storage.pack(w.lib, self.root / "kept.zip")
                storage.restore(w.lib, path)
                self.assertEqual((w.lib.order, w.lib.enabled), (["First", "Third"], {"First"}))
                self.assertEqual((self.mods / "First/First.mod").read_text(), mod)
                storage.restore(w.lib, kept)
                self.assertEqual({p: p.read_bytes() for p in self.mods.rglob("*") if p.is_file()}, before)
        two = self.zipped({f"{n}/mods/{f}": mod for n in "ab" for f in (ORDER, "First/First.mod")})
        with (
            patch.object(w, "pick_path", return_value=str(two)),
            patch.object(w, "name_dialog", return_value=w.profile_path("Two")),
            self.assertRaisesRegex(ValueError, "mod_load_order.txt"),
        ):
            w.import_profile()
        self.assertFalse(w.profile_path("Two").exists())
        with patch.object(w, "fail") as fail, patch.object(w, "dialog") as dialog:
            w.share_profile(self.zipped({"readme.txt": "x"}), False)
        fail.assert_called_once()
        dialog.assert_not_called()

    def test_an_empty_broken_folder_comes_back(self):
        (self.mods / "Hollow").mkdir()
        self.l.scan()
        saved = storage.Plan().install(self.l, remove={"Hollow"}, reason="Removal")
        self.assertFalse((self.mods / "Hollow").exists())
        storage.restore(self.l, saved, "Hollow")
        self.assertTrue((self.mods / "Hollow").is_dir())
        (self.mods / "Hollow").rmdir()
        self.l.scan()
        storage.restore(self.l, saved)
        self.assertTrue((self.mods / "Hollow").is_dir())
        self.assertEqual(self.l.order, ["First", "Second", "Third"])

    def test_the_limits_count_everything_in_a_backup(self):
        (self.mods / "Hollow").mkdir()
        self.l.scan()

        def entries(path):
            with zipfile.ZipFile(path) as z:
                return len(z.infolist()), sum(e.file_size for e in z.infolist())

        full = storage.pack(self.l, self.root / "full.zip", ["Hollow"])
        count, size = entries(full)
        for limit, most in (("MAX_FILES", count), ("MAX_BYTES", size - 1)):
            with (
                self.subTest(limit),
                patch("storage." + limit, most),
                self.assertRaises(storage.TooLarge),
            ):
                storage.pack(self.l, self.root / "over.zip", ["Hollow"])
            self.assertFalse((self.root / "over.zip").exists())
        for limit, most in (("MAX_FILES", count + 1), ("MAX_BYTES", size)):
            with self.subTest(limit), patch("storage." + limit, most):
                storage.extract(
                    storage.pack(self.l, self.root / f"{limit}.zip", ["Hollow"]), self.root / limit
                )

    def test_menu_titles_are_not_cut_off(self):
        w = self.window()
        title = "Remove group, keep its mods"
        w.menu([(title, print, "close")])
        self.app.processEvents()
        (text,) = [x for x in w.actions.findChildren(QLabel) if x.text() == title]
        self.assertGreaterEqual(text.width(), text.sizeHint().width())
        w.dismiss_menu()

    def test_a_mixed_group_fits_a_small_window(self):
        for group in ("HUD", "Loadout and weapon customization tools"):
            dump(self.cfg / "metadata.json", {n: {"group": group} for n in ("First", "Second", "Third")})
            for layout in ("grid", "list"):
                with self.subTest(group=group, layout=layout):
                    w = self.window()
                    w.resize(930, 610)
                    w.lib.config["layout"] = layout
                    w.go("Installed")
                    w.redraw()
                    w.details("First")
                    for _ in range(5):
                        self.app.processEvents()
                    self.assertLessEqual(w.content.width(), w.area.viewport().width())
                    with patch.object(w, "menu") as menu:
                        w.group_menu(group)
                    offered = {item[0] for item in menu.call_args[0][0] if item}
                    self.assertLessEqual({"Enable all", "Disable all"}, offered)
                    w.close_inspector()
                    w.resize(1280, 800)
                    w.redraw()
                    for _ in range(5):
                        self.app.processEvents()
                    shown = [b.text() for b in w.content.findChildren(QPushButton) if b.isVisible()]
                    self.assertIn("Enable all", shown)
                    self.assertIn("Disable all", shown)

    def test_long_names_stay_inside_the_details(self):
        name = "NoSpacesInThisName" * 4
        (self.mods / name).mkdir()
        (self.mods / name / (name + ".mod")).write_text("return {}")
        dump(
            self.cfg / "metadata.json",
            {
                name: {
                    "name": name,
                    "author": name,
                    "description": name,
                    "notes": name,
                    "category": name,
                    "group": name[:40],
                }
            },
        )
        w = self.window()
        w.resize(930, 610)
        w.go("Installed")
        for tab in (w.details, w.mod_menu):
            tab(name)
            for _ in range(5):
                self.app.processEvents()
            area = w.inspector.findChild(QScrollArea)
            self.assertLessEqual(area.widget().width(), area.viewport().width())
        w.details(name)
        (folder,) = [
            v for v in w.inspector.findChildren(design.Value) if v.text().replace("\u200b", "") == name
        ][:1]
        folder.setSelection(0, len(folder.text()))
        QTest.keyClick(folder, Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(QApplication.clipboard().text(), name, "copied in one piece")
        fits = []

        def look():
            sheet = w.steps[-1]
            fits.append(sheet.inner.width() <= sheet.scroll.viewport().width())
            sheet.reject()

        for ask in (lambda: w.remove([name]), lambda: w.message("Hammer", name)):
            QTimer.singleShot(100, look)
            ask()
        self.assertEqual(fits, [True, True])

    def test_the_window_fits_a_small_screen(self):
        """At 150 % a 1280 x 800 screen has room for 853 x 533."""
        for size in ((853, 533), (853, 480), (960, 540)):
            with (
                self.subTest(size),
                patch("PySide6.QtGui.QScreen.availableSize", lambda _, s=size: QSize(*s)),
            ):
                w = self.window()
                w.lib.config.pop("window", None)
                w.resize(w.minimumSize())
                self.assertLessEqual(w.width(), size[0])
                self.assertLess(w.height(), size[1], "the title bar needs room as well")
                self.assertEqual(w.small, size[0] < 930)
                self.assertFalse(w.lib.pref("collapsed"), "the setting itself stays as it was")
                for page in ("Installed", "Load order", "Profiles", "Settings"):
                    w.go(page)
                    for _ in range(5):
                        self.app.processEvents()
                    self.assertLessEqual(w.main.minimumSizeHint().width(), w.main.width(), page)
                    if w.small:
                        self.assertLessEqual(w.sidebar.minimumSizeHint().height(), w.sidebar.height())
        self.assertEqual(self.window().minimumSize(), QSize(930, 610))

    def test_a_blank_locals_frame_does_not_break_a_crash_report(self):
        self.MOD_CRASH += "\n<<Lua Locals>>  [1]  \n  [2] dt = 0.012\n<</Lua Locals>>\n"
        w = self.crash_window()
        report = w.report_text(w.crash)
        self.assertIn("First.lua:88", report)
        self.assertIn("[2] dt = 0.012", report)
        self.assertNotIn("[1]", report.split("Values at the time:")[1])

    def test_report_filters_home_folder_names_with_spaces(self):
        paths = r"/home/Delta Test/mods/First.lua and C:\Users\River West\AppData\Darktide"
        self.MOD_CRASH += f"\n<<Script Error>>Failed to load {paths}<</Script Error>>\n"
        w = self.crash_window()
        report = w.report_text(w.crash)
        self.assertIn(r"/home/…/mods/First.lua and C:\Users\…\AppData\Darktide", report)
        self.assertIn(paths, dict(evidence.technical(w.case(w.crash)[0]))["Error"])

    def test_a_shared_crash_report_names_nobody(self):
        account = "0a1b2c3d-1111-2222-3333-444455556666"
        self.MOD_CRASH = (
            (
                "23:30:41.000 [Lua] <<crashify-property>>steam_user_name = Some.Body<</crashify-property>>\n"
                "23:30:41.000 [Lua] <<crashify-property>>steam_id = 110000abcdef123<</crashify-property>>\n"
                "23:30:41.000 [Lua] [MOD][First][INFO] hello Friend One\n"
            )
            + self.MOD_CRASH
            + (
                f"\n23:30:42.000 [Lua] <<Script Error>>no unit for Some.Body in /home/somebody/x or {account}<</Script Error>>\n"
                '<<Lua Locals>>  [1] nickname = "Friend One; x = 1"; widget = nil; field_name = "cooldown"; '
                f'target = table: 0000000089F54AF8; dt = 0.0166; owner = "{account}"; own_id = 76561190000000001\n'
                "  [2] self = [Unit '#ID[f0cbd0f0a0]']; path = \"/home/somebody/mods\"; t = 88.062978383935416\n"
                "<</Lua Locals>>\n"
            )
        )
        w = self.crash_window()
        report = w.report_text(w.crash)
        for private in ("Some.Body", "somebody", "Friend", "110000abcdef123", "444455556666", "7656119"):
            self.assertNotIn(private, report)
        for useful in (
            "nickname = …",
            "widget = nil",
            'field_name = "cooldown"',
            "target = table: 0000000089F54AF8",
            "dt = 0.0166",
            "First.lua:88",
        ):
            self.assertIn(useful, report)
        # The details in Hammer itself stay complete.
        self.assertIn("Friend One", str(evidence.technical(w.case(w.crash)[0])))
