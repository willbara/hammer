import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import design as d
import storage
from design import box, btn, icon, label, line, row
from library import NEXUS, ROOT, SYSTEM, Library, atomic, dump, read, stamp
from online import Online
from pages import Pages
from thumbs import Thumbnails

PAGES = [
    ("Installed", "box"),
    ("Browse", "compass"),
    ("Load order", "order"),
    ("Updates", "download"),
    ("Issues", "issues"),
    ("Profiles", "layers"),
    ("Backups", "backup"),
    ("Game tools", "tools"),
    ("Activity", "terminal"),
    ("Settings", "gear"),
]


class Hammer(QMainWindow, Pages, Online):
    def __init__(self, root=ROOT):
        super().__init__()
        self.setWindowTitle("Hammer")
        self.setWindowIcon(QIcon(str(d.ASSETS / "hammer.svg")))
        self.setAcceptDrops(True)
        self.setMinimumSize(930, 610)
        self.resize(1280, 800)
        self.lib = Library(root)
        self.thumbs = Thumbnails(self.lib)
        if "--self-test" not in sys.argv:
            self.lib.remember_catalogue()
        if "--self-test" in sys.argv:
            self.lib.config.update(thumbnails=False, check="Manual")
        self.page = ("Installed" if self.lib.folders else "Game tools") if self.lib.ready else "Settings"
        self.queries = {}
        self.category = ""
        self.filter = ""
        self.sort = "Load order"
        self.collapsed = set()
        self.selecting = False
        self.selection = set()
        self.small = False
        self.job = None
        self.api_key = ""
        self.remote = {}
        self.browse_offset = 0
        self.shortcuts = []
        self.show_page()
        for key, fn in [
            ("Ctrl+F", self.focus_search),
            ("Ctrl+S", self.apply),
            ("F5", self.reload),
            ("Ctrl+O", self.files),
            ("Ctrl+Z", self.undo),
            ("Escape", self.escape),
        ]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
            self.shortcuts.append(shortcut)
        self.schedule_updates()

    def focus_search(self):
        if self.page in ("Installed", "Browse"):
            self.search.setFocus()
            self.search.selectAll()

    def escape(self):
        if self.selecting:
            self.select_mode()
        elif self.page in ("Installed", "Browse"):
            self.search.clear()

    def log(self, s):
        path = self.lib.root / "activity.log"
        atomic(path, (read(path) + stamp()[:19] + "   " + s + "\n")[-200000:])

    def notify(self, s):
        self.log(s)
        self.status.setText(s)
        self.status.setVisible(True)
        QTimer.singleShot(4200, self.status.hide)

    def message(self, title, s):
        m = QMessageBox(self)
        m.setWindowTitle(title)
        m.setTextFormat(Qt.PlainText)
        m.setText(str(s))
        m.exec()

    def fail(self, e):
        self.message("Hammer", str(e))

    def confirm(self, title, text):
        m = QMessageBox(self)
        m.setTextFormat(Qt.PlainText)
        m.setWindowTitle(title)
        m.setText(text)
        m.setStandardButtons(QMessageBox.Cancel | QMessageBox.Ok)
        m.setDefaultButton(QMessageBox.Cancel)
        return m.exec() == QMessageBox.Ok

    def open_path(self, path):
        if not Path(path).exists():
            return self.fail(f"Path not found\n{path}")
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.fail("Could not open " + str(path))

    def web(self, url):
        if url.startswith("https://"):
            QDesktopServices.openUrl(QUrl(url))

    def dialog(self, title, width=520):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(width, 180)
        l = box(QVBoxLayout, dlg, 20, 14)
        l.addWidget(label(title, "title"))
        return dlg, l

    def menu(self, items, pt=None):
        from PySide6.QtGui import QCursor

        m = QMenu(self)
        for pair in items:
            if not pair:
                m.addSeparator()
                continue
            name, fn, *rest = pair
            act = m.addAction(icon(rest[0]) if rest else QIcon(), name)
            act.triggered.connect(lambda checked=False, f=fn: f())
        m.exec(pt or QCursor.pos())
        m.deleteLater()

    def clean(self):
        if not self.lib.dirty:
            return True
        answer = QMessageBox.question(
            self,
            "Pending changes",
            "Apply changes to the load order first?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer == QMessageBox.Save:
            return self.apply()
        if answer == QMessageBox.Discard:
            self.undo()
            return True
        return False

    def closeEvent(self, event):
        if self.job or not self.clean():
            if self.job:
                self.fail("Wait for the active download or check to finish.")
            event.ignore()
        else:
            self.thumbs.pool.clear()

    def reload(self):
        if not self.clean():
            return
        self.lib = Library(self.lib.root)
        self.lib.remember_catalogue()
        self.selection.clear()
        self.show_page()

    def go(self, page):
        if self.page != page:
            if page != "Browse":
                self.remote = {}
            self.category = ""
            self.filter = ""
            self.selection.clear()
            self.selecting = False
        self.page = page
        self.show_page()

    def compact_rail(self):
        self.small = not self.small
        self.show_page()

    def show_page(self, scroll=0, focus=False):
        lib = self.lib
        if self.centralWidget():
            old = self.takeCentralWidget()
            old.hide()
            old.deleteLater()
        accent = lib.config.get("accent", "#ff8138")
        if getattr(self, "last_accent", None) != accent:
            d.theme(accent)
            self.last_accent = accent
        base = QWidget()
        base.setObjectName("base")
        self.setCentralWidget(base)
        layout = box(QHBoxLayout, base, space=0)
        sidebar = QWidget()
        sidebar.setObjectName("rail")
        sidebar.setFixedWidth(68 if self.small else 218)
        rail = box(QVBoxLayout, sidebar, (12, 16, 12, 14), 5)
        layout.addWidget(sidebar)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(36))
        logo.setContentsMargins(4, 0, 0, 0)
        rail.addLayout(
            row(
                *([] if self.small else [logo, label("Hammer", "brand"), None]),
                btn("", self.compact_rail, "menu", "flat", "Toggle sidebar"),
            )
        )
        rail.addSpacing(12)
        self.problems = lib.issues()
        self.problem_names = {i.name for i in self.problems}
        counts = {
            "Installed": len(lib.order),
            "Issues": len(self.problems),
            "Updates": sum(lib.update(n) for n in lib.folders),
        }

        def nav(name, key, fn=None, style=None):
            active = name == self.page
            b = btn(
                "" if self.small else " " + name,
                fn or (lambda: self.go(name)),
                key,
                style or ("active" if active else "tab"),
                name,
            )
            b.setIconSize(d.QSize(19, 19))
            b.setFixedHeight(40)
            if self.small:
                b.setFixedWidth(42)
            if not self.small and counts.get(name):
                badge = label(counts[name])
                badge.setStyleSheet(
                    f"font-size:12px;color:{d.ACCENT if active else '#bbb'};background:{'#28' + d.ACCENT[1:] if active else '#29292c'};border-radius:5px;padding:1px 6px;"
                )
                badge.setAttribute(Qt.WA_TransparentForMouseEvents)
                l = box(QHBoxLayout, b, (0, 8, 8, 8))
                l.addStretch()
                l.addWidget(badge)
            rail.addWidget(b)

        for i, (name, key) in enumerate(PAGES[:-1]):
            if i in (0, 5) and not self.small:
                section = label("LIBRARY" if i == 0 else "MANAGEMENT", "label")
                section.setContentsMargins(12, 6, 0, 5)
                rail.addWidget(section)
            if i == 5:
                rail.insertSpacing(rail.count() - (0 if self.small else 1), 8)
            nav(name, key)
        rail.addStretch()
        if not self.small:
            profile = lib.config.get("profile", "Default")
            b = btn(
                " " + (profile if len(profile) < 17 else profile[:14] + "…"),
                lambda: self.go("Profiles"),
                "profile",
                "tab",
                "Current profile · " + profile,
            )
            b.setIconSize(d.QSize(18, 18))
            arrow = QLabel()
            arrow.setPixmap(icon("right").pixmap(14))
            arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
            l = box(QHBoxLayout, b, (0, 0, 12, 0))
            l.addStretch()
            l.addWidget(arrow)
            rail.addWidget(b)
        rail.addWidget(line())
        rail.addSpacing(6)
        nav("Launch modded", "bolt", lambda: self.launch(True), "primary")
        nav("Launch vanilla", "play", lambda: self.launch(False), "ghost")
        nav("Settings", "gear")
        body = box(QVBoxLayout, space=0)
        layout.addLayout(body, 1)
        top = QWidget()
        self.head = box(QVBoxLayout, top, (24, 18, 24, 13), 14)
        body.addWidget(top)
        self.title = row(label(self.page, "title"), None)
        self.head.addLayout(self.title)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.stack = box(QVBoxLayout, self.content, (24, 3, 24, 24), 12)
        self.area.setWidget(self.content)
        body.addWidget(self.area, 1)
        self.status = label("", "muted", True)
        self.status.setStyleSheet("padding:8px 22px;background:#212124;")
        self.status.setVisible(False)
        body.addWidget(self.status)
        if self.job:
            self.status.setText("Working on Nexus request…")
            self.status.show()
        self.bar = QWidget()
        self.bar.setObjectName("bar")
        bottom = box(QHBoxLayout, self.bar, (24, 10, 24, 10))
        bottom.addLayout(
            row(
                label("Unsaved load order", "head"),
                None,
                btn("Discard", self.undo),
                btn("Apply changes", self.apply, "check", "primary"),
            )
        )
        self.bar.setVisible(lib.dirty)
        body.addWidget(self.bar)
        if self.page in ("Installed", "Browse"):
            self.library_page()
        elif self.page == "Load order":
            self.order_page()
        elif self.page == "Issues":
            self.issues_page()
        elif self.page == "Profiles":
            self.profiles_page()
        elif self.page == "Backups":
            self.backups_page()
        elif self.page == "Game tools":
            self.tools_page()
        elif self.page == "Settings":
            self.settings_page()
        elif self.page == "Activity":
            self.activity_page()
        elif self.page == "Updates":
            self.updates_page()
        if self.page not in ("Activity", "Load order"):
            self.stack.addStretch()
        if scroll:
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(scroll))
        if focus:
            self.focus_search()

    def library_page(self):
        lib = self.lib
        installed = self.page == "Installed"
        self.title.insertWidget(
            1,
            label(len(lib.order) if installed else len(self.remote or lib.catalog), "badge"),
            0,
            Qt.AlignVCenter,
        )
        if installed:
            for key, tip in [("grid", "Grid view"), ("list", "List view")]:
                self.title.addWidget(
                    btn(
                        "",
                        lambda k=key: self.set_layout(k),
                        key,
                        "selected" if lib.config.get("layout", "grid") == key else "flat",
                        tip,
                    )
                )
            self.title.addSpacing(5)
            self.title.addWidget(btn("Add mods", self.add_menu, "plus", "primary"))
        else:
            self.title.addWidget(btn("Collection", self.collection, "layers"))
            self.title.addWidget(btn("Search Nexus", self.search_online, "compass", "primary"))
        self.search = QLineEdit(self.queries.get(self.page, ""))
        self.search.setPlaceholderText(
            "Search installed mods…" if installed else "Search by name, author, folder or Nexus ID…"
        )
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search", d.MUTED), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.search_changed)
        toolbar = row(
            self.search,
            btn("Filters" + ("  •" if self.filter or self.category else ""), self.filters, "filter"),
            btn(
                self.sort if installed else "Category",
                self.sorts if installed else self.categories,
                "order" if installed else "tag",
            ),
        )
        if installed:
            toolbar.addWidget(
                btn("", self.select_mode, "select", "selected" if self.selecting else "", "Select mods")
            )
            toolbar.addWidget(btn("", lambda: self.open_path(lib.mods), "folder", "", "Open mods folder"))
            toolbar.addWidget(btn("", self.reload, "refresh", "", "Refresh library"))
        else:
            if self.remote:
                toolbar.addWidget(btn("Local catalogue", self.clear_online, "close"))
            else:
                toolbar.addWidget(btn("Nexus Mods", lambda: self.web(NEXUS[:-1]), "link"))
        self.head.addLayout(toolbar)
        if self.selecting:
            self.picklabel = label(f"{len(self.selection)} selected", "head")
            self.head.addLayout(
                row(
                    self.picklabel,
                    btn("All shown", self.select_all),
                    btn("Clear", lambda: self.pick(None)),
                    None,
                    btn("Enable", lambda: self.toggle(self.selection, True)),
                    btn("Disable", lambda: self.toggle(self.selection, False)),
                    btn("Remove", lambda: self.remove(self.selection), "trash", "danger"),
                    btn("", self.select_mode, "close", "", "Done"),
                )
            )
        self.fill_library()

    def search_changed(self, value):
        self.queries[self.page] = value
        self.browse_offset = 0
        if not hasattr(self, "debounce"):
            self.debounce = QTimer(self)
            self.debounce.setSingleShot(True)
            self.debounce.timeout.connect(self.refill)
        self.debounce.start(100)

    def refill(self):
        if self.page not in ("Installed", "Browse"):
            return
        old = self.area.takeWidget()
        old.deleteLater()
        self.content = QWidget()
        self.stack = box(QVBoxLayout, self.content, (24, 3, 24, 24), 12)
        self.area.setWidget(self.content)
        self.fill_library()
        self.stack.addStretch()

    def fill_library(self):
        l = self.lib
        installed = self.page == "Installed"
        names = l.order.copy() if installed else list(self.remote or l.catalog)
        if not installed and not self.remote:
            names.sort(key=lambda n: l.title(n).casefold())
        if installed and self.sort == "Name":
            names.sort(key=lambda n: l.title(n).casefold())
        if installed and self.sort == "Recently modified":
            names.sort(key=lambda n: l.folders[n].stat().st_mtime, reverse=True)
        if installed and self.sort == "Category":
            names.sort(key=l.category)
        q = self.queries.get(self.page, "").casefold().strip()

        def match(n):
            i = self.remote.get(n, {}) if not installed and self.remote else l.info(n)
            cat = i.get("category") or l.category(n)
            if self.category and cat != self.category:
                return False
            if self.filter and not {
                "Enabled": n in l.enabled,
                "Disabled": n not in l.enabled,
                "Issues": n in self.problem_names,
                "Updates": l.update(n),
                "Favourites": i.get("favorite"),
                "Local": not i.get("url"),
                "Installed": n in l.folders,
                "Available": n not in l.folders,
                "Notes": i.get("notes"),
                "AML": n in l.constraints,
            }.get(self.filter):
                return False
            fields = [i.get("name") or l.title(n), n]
            if not l.config.get("name_only"):
                fields += [i.get(k, "") for k in ("author", "notes", "url")] + [cat]
            return not q or q in " ".join(fields).casefold()

        names = [n for n in names if match(n)]
        self.visible = names
        self.cards = []
        if self.filter or self.category:
            self.stack.addLayout(
                row(
                    label("   ·   ".join(filter(None, [self.filter, self.category])), "head"),
                    btn("Clear filters", self.reset_filters, "close", "flat"),
                    None,
                )
            )
        if not names:
            self.stack.addSpacing(36)
            self.stack.addWidget(
                label("No matching mods" if q or self.filter or self.category else "No mods yet", "head")
            )
            self.stack.addWidget(
                label(
                    "Try another search or clear the filters."
                    if q or self.filter or self.category
                    else "Drop archives or a mod folder here, or use Add mods.",
                    "muted",
                )
            )
        elif not installed:
            self.catalog_rows(names)
        else:
            compact = l.config.get("layout") == "list"
            for title, state in [("Enabled", True), ("Disabled", False)]:
                group = [n for n in names if (n in l.enabled) == state]
                if not group:
                    continue
                collapsed = title in self.collapsed
                self.stack.addLayout(
                    row(
                        btn(
                            title,
                            lambda t=title: self.collapse(t),
                            "right" if collapsed else "down",
                            "section",
                        ),
                        label(str(len(group)), "muted"),
                        None,
                        btn(
                            "Disable all" if state else "Enable all",
                            lambda ns=group, s=state: self.toggle(ns, not s),
                            "",
                            "flat",
                        ),
                    )
                )
                if not collapsed:
                    cards = [d.Card(self, n, compact) for n in group]
                    self.cards.extend(cards)
                    self.stack.addWidget(d.Tiles(cards, compact))
                    self.stack.addSpacing(3)

    def collapse(self, title):
        self.collapsed.symmetric_difference_update({title})
        self.redraw()

    def redraw(self):
        self.show_page(self.area.verticalScrollBar().value())

    def set_layout(self, key):
        self.lib.config["layout"] = key
        self.lib.save()
        self.redraw()

    def reset_filters(self):
        self.category = self.filter = ""
        self.browse_offset = 0
        self.show_page()

    def set_filter(self, k, v):
        setattr(self, k, v)
        self.browse_offset = 0
        self.show_page()

    def sorts(self):
        self.menu(
            [
                (k, lambda v=k: self.set_filter("sort", v))
                for k in ("Load order", "Name", "Category", "Recently modified")
            ]
        )

    def categories(self):
        cats = sorted(
            {self.lib.category(n) for n in (self.lib.order if self.page == "Installed" else self.lib.catalog)}
        )
        self.menu(
            [("All categories", lambda: self.set_filter("category", ""))]
            + [(k, lambda v=k: self.set_filter("category", v)) for k in cats]
        )

    def filters(self):
        states = (
            ["Enabled", "Disabled", "Issues", "Updates", "Local", "Notes", "AML"]
            if self.page == "Installed"
            else ["Installed", "Available"]
        )
        self.menu(
            [("All mods", self.reset_filters), ("Category…", self.categories, "tag"), None]
            + [(k, lambda v=k: self.set_filter("filter", v)) for k in states + ["Favourites"]]
        )

    def select_mode(self):
        self.selecting = not self.selecting
        self.selection.clear()
        self.redraw()

    def select_all(self):
        self.selection.update(self.visible)
        self.update_selection()

    def pick(self, n):
        if n:
            self.selection.symmetric_difference_update({n})
        else:
            self.selection.clear()
        self.update_selection()

    def update_selection(self):
        self.picklabel.setText(f"{len(self.selection)} selected")
        for c in self.cards:
            c.update()

    def toggle(self, names, state):
        if state:
            self.lib.enabled.update(names)
        else:
            self.lib.enabled.difference_update(names)
        self.redraw()

    def undo(self):
        if self.lib.dirty:
            self.lib.order, self.lib.enabled = (v.copy() for v in self.lib.initial)
            self.redraw()

    def apply(self, force=False):
        if not (self.lib.dirty or force):
            return True
        if self.lib.aml and not self.confirm(
            "Auto Mod Loading", "AML may override this list. Write it anyway?"
        ):
            return False
        if any(i.kind in ("Missing", "Order") for i in self.lib.problems) and not self.confirm(
            "Clean order", "Omit missing and duplicate entries? The original order will be backed up."
        ):
            return False
        try:
            self.lib.apply()
        except (OSError, ValueError) as e:
            self.fail(e)
            return False
        self.redraw()
        self.notify("Saved load order   ·   " + str(len(self.lib.enabled)) + " enabled")
        return True

    def order_page(self):
        l = self.lib
        self.title.addWidget(btn("Sorting rules", self.rules_editor, "settings"))
        self.title.addWidget(btn("Auto-sort", self.autosort, "order", "primary"))
        self.head.addWidget(
            label(
                "Drag to reorder. Use Ctrl or Shift to select several mods. Later entries have higher priority.",
                "muted",
                True,
            )
        )
        self.orderlist = QListWidget()
        w = self.orderlist
        w.setSelectionMode(QAbstractItemView.ExtendedSelection)
        w.setDragDropMode(QAbstractItemView.InternalMove)
        w.setDefaultDropAction(Qt.MoveAction)
        for n in l.order:
            i = QListWidgetItem(w)
            i.setData(Qt.UserRole, n)
            i.setSizeHint(d.QSize(0, 40))
            i.setCheckState(Qt.Checked if n in l.enabled else Qt.Unchecked)
            i.setToolTip(n)
        self.renumber()
        w.itemChanged.connect(self.order_toggle)
        w.model().rowsMoved.connect(self.reordered)
        w.itemDoubleClicked.connect(lambda i: self.details(i.data(Qt.UserRole)))
        self.stack.addWidget(w, 1)
        self.stack.addLayout(
            row(
                *[
                    btn(s, lambda v=s: self.move_selected(v))
                    for s in ("Top", "Up", "Down", "Bottom", "Move to…")
                ],
                None,
                btn("Enable", lambda: self.order_enable(True)),
                btn("Disable", lambda: self.order_enable(False)),
            )
        )

    def renumber(self):
        w = self.orderlist
        w.blockSignals(True)
        for j in range(w.count()):
            i = w.item(j)
            n = i.data(Qt.UserRole)
            i.setText(f"    {j + 1:02}       {self.lib.title(n)}     ·     {n}")
            i.setForeground(d.QColor("#f2f2f3" if n in self.lib.enabled else "#87878c"))
        w.blockSignals(False)

    def order_toggle(self, i):
        n = i.data(Qt.UserRole)
        if i.checkState() == Qt.Checked:
            self.lib.enabled.add(n)
        else:
            self.lib.enabled.discard(n)
        self.bar.setVisible(self.lib.dirty)
        self.renumber()

    def order_enable(self, state):
        for i in self.orderlist.selectedItems():
            i.setCheckState(Qt.Checked if state else Qt.Unchecked)

    def reordered(self, *args):
        w = self.orderlist
        self.lib.order = [w.item(i).data(Qt.UserRole) for i in range(w.count())]
        self.renumber()
        self.bar.setVisible(self.lib.dirty)

    def move_selected(self, v):
        w = self.orderlist
        sel = sorted(w.row(i) for i in w.selectedItems())
        if not sel:
            return
        offset = {
            "Up": max(0, sel[0] - 1),
            "Down": min(w.count() - len(sel), sel[-1] - len(sel) + 2),
            "Top": 0,
            "Bottom": w.count() - len(sel),
        }.get(v)
        if offset is None:
            pos, ok = QInputDialog.getInt(self, "Move mods", "First position", 1, 1, w.count() - len(sel) + 1)
            if not ok:
                return
            offset = pos - 1
        items = [w.takeItem(i) for i in reversed(sel)]
        for i in items:
            w.insertItem(offset, i)
            i.setSelected(True)
        self.reordered()
        w.scrollToItem(w.item(offset))

    def autosort(self):
        self.lib.order = self.lib.sorted_order()
        self.go("Load order")
        self.notify("Sorted using mandatory, custom and dependency rules. Review before applying.")

    def fix_dependencies(self):
        enabled = self.lib.enabled.copy()
        while True:
            new = {
                a
                for a, b, url in self.lib.edges()
                if url is not None and b in enabled and a in self.lib.order
            } - enabled
            if not new:
                break
            enabled.update(new)
        order = self.lib.sorted_order()
        self.lib.enabled = enabled
        self.lib.order = order
        self.redraw()
        self.notify(
            "Enabled installed requirements and sorted the order. Review remaining issues before applying."
        )

    def issues_page(self):
        self.title.addWidget(btn("Refresh", self.reload, "refresh"))
        if any(i.kind == "Dependency" and i.target in self.lib.order for i in self.problems):
            self.title.addWidget(btn("Enable requirements", self.fix_dependencies, "layers"))
        self.title.addWidget(btn("Auto-sort", self.autosort, "order", "primary"))
        if not self.problems:
            self.panel(
                "No issues detected",
                f"Checked {len(self.lib.order)} mods against local rules. Runtime compatibility still depends on the game build.",
                [],
                key="check",
            )
        for issue in self.problems:
            n = issue.name
            k = issue.kind
            t = issue.target
            actions = []
            if k == "Folder" and t:
                actions = [btn("Repair", lambda n=n, t=t: self.repair(n, t))]
            elif k in ("Missing", "Order"):
                actions = [btn("Clean order", lambda: self.apply(True))]
            elif k == "Dependency":
                if t in self.lib.order:
                    actions = [btn("Enable", lambda t=t: self.toggle([t], True))]
                elif issue.url:
                    actions = [btn("Nexus", lambda url=issue.url: self.web(url), "link")]
            elif k == "Core":
                actions = [btn("Game tools", lambda: self.go("Game tools"))]
            if k in ("Obsolete", "Conflict", "Dependency") and n in self.lib.enabled:
                actions.append(btn("Disable", lambda n=n: self.toggle([n], False)))
            if n in self.lib.broken:
                actions.append(btn("Remove", lambda n=n: self.remove([n]), "trash", "danger"))
            if n in self.lib.order:
                actions.append(btn("Details", lambda n=n: self.details(n)))
            self.panel(k + ("   ·   " + self.lib.title(n) if n else ""), issue.message, actions, key="issues")

    def mod_menu(self, n, pt=None):
        info = self.lib.info(n)
        items = [
            ("Mod details", lambda: self.details(n), "box"),
            ("Mod settings", lambda: self.mod_settings(n), "settings"),
            ("Notes & metadata", lambda: self.metadata(n), "edit"),
            ("Dependencies & AML", lambda: self.aml_settings(n), "order"),
            ("Edit .mod file", lambda: self.edit_manifest(n), "edit"),
            (
                "Remove favourite" if info.get("favorite") else "Add favourite",
                lambda: self.favorite(n),
                "star",
            ),
            None,
            ("Open folder", lambda: self.open_path(self.lib.folders[n]), "folder"),
        ]
        if info.get("url"):
            items += [
                None,
                ("Nexus page", lambda: self.web(info["url"]), "link"),
                ("Check for updates", lambda: self.check_updates([n]), "refresh"),
                ("Download files…", lambda: self.get_files(n), "download"),
            ]
        if info.get("url") and self.lib.config.get("thumbnails", True):
            items.append(("Refresh Nexus thumbnail", lambda: self.refresh_thumb(n), "refresh"))
        if (self.lib.root / "covers" / (n + ".jpg")).exists():
            items.append(("Reset artwork", lambda: self.reset_cover(n), "backup"))
        items += [
            None,
            ("Change artwork", lambda: self.artwork(n), "edit"),
            ("Restore from backup", lambda: self.single_restore(n), "backup"),
            None,
            ("Remove mod", lambda: self.remove([n]), "trash"),
        ]
        self.menu(items, pt)

    def refresh_thumb(self, n):
        self.thumbs.refresh(self.lib.info(n))
        self.notify("Requested Nexus thumbnail for " + self.lib.title(n))

    def reset_cover(self, n):
        (self.lib.root / "covers" / (n + ".jpg")).unlink(missing_ok=True)
        self.redraw()

    def favorite(self, n):
        self.lib.meta.setdefault(n, {})["favorite"] = not self.lib.info(n).get("favorite")
        self.write_meta()

    def write_meta(self):
        dump(self.lib.root / "metadata.json", self.lib.meta)
        self.redraw()

    def metadata(self, n):
        dlg, l = self.dialog("Notes & metadata")
        info = self.lib.info(n)
        form = QFormLayout()
        l.addLayout(form)
        fields = {}
        for k in ("name", "version", "author", "category", "url", "source_code_url", "description", "notes"):
            val = self.lib.version(n) if k == "version" else info.get(k, "")
            w = QLineEdit(val) if k not in ("description", "notes") else QPlainTextEdit(val)
            if isinstance(w, QPlainTextEdit):
                w.setFixedHeight(90)
            fields[k] = w
            form.addRow(k.replace("_", " ").capitalize(), w)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Save", dlg.accept, "save", "primary")))
        if dlg.exec():
            if fields["url"].text().strip() != info.get("url", ""):
                self.lib.meta.setdefault(n, {}).pop("nexus_picture_url", None)
                self.lib.latest.pop(n, None)
                dump(self.lib.root / "updates.json", self.lib.latest)
            for k, w in fields.items():
                val = w.text() if isinstance(w, QLineEdit) else w.toPlainText()
                if val != (self.lib.version(n) if k == "version" else info.get(k, "")):
                    self.lib.meta.setdefault(n, {})[k] = val.strip()
            self.write_meta()

    def details(self, n):
        lib = self.lib
        info = self.remote.get(n) or lib.info(n)
        dlg, l = self.dialog(info.get("name") or lib.title(n), 590)
        installed = n in lib.folders
        pic = d.artwork(self, n, info)
        if pic:
            view = QLabel()
            view.setPixmap(pic.scaled(550, 190, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
            view.setFixedSize(550, 190)
            view.setAlignment(Qt.AlignCenter)
            l.addWidget(view)
            view.setCursor(Qt.PointingHandCursor)

            def enlarge(event):
                large = QDialog(dlg)
                display = label("")
                display.setPixmap(pic.scaled(880, 540, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                box(QVBoxLayout, large).addWidget(display)
                large.exec()

            view.mousePressEvent = enlarge
            l.addSpacing(8)
        l.addWidget(
            label(
                "    ·    ".join(
                    filter(
                        None,
                        [
                            info.get("category") or lib.category(n),
                            info.get("author"),
                            lib.version(n) or info.get("version"),
                        ],
                    )
                ),
                "muted",
                True,
            )
        )
        l.addWidget(label(n, "head", True))
        for key in ("description", "note", "notes"):
            if info.get(key):
                l.addWidget(
                    label(
                        ("Catalogue   ·   " if key == "note" else "") + info[key][:580],
                        "muted" if key == "note" else "",
                        True,
                    )
                )
        actions = []

        def action(title, fn, key, style=""):
            actions.append(btn(title, lambda: (dlg.accept(), fn()), key, style))

        if installed:
            action("Settings", lambda: self.mod_settings(n), "settings")
            action("Folder", lambda: self.open_path(lib.folders[n]), "folder")
        action("Edit", lambda: self.metadata(n), "edit")
        if info.get("url"):
            action("Nexus", lambda: self.web(info["url"]), "link")
        if info.get("source_code_url"):
            action("Source", lambda: self.web(info["source_code_url"]), "link")
        l.addLayout(row(*actions, None))
        if info.get("url"):
            l.addLayout(
                row(
                    None,
                    btn("Download files", lambda: (dlg.accept(), self.get_files(n)), "download", "primary"),
                )
            )
        dlg.exec()

    def add_menu(self):
        self.menu(
            [
                ("Install archives…", self.files, "download"),
                ("Install folder…", self.folder, "folder"),
                ("Paste NXM link…", self.paste_link, "link"),
                ("Import Vortex staging folder…", self.folder, "layers"),
                ("Browse mods", lambda: self.go("Browse"), "compass"),
            ]
        )

    def files(self):
        paths = QFileDialog.getOpenFileNames(
            self,
            "Install mods",
            str(Path.home() / "Downloads"),
            "Archives (*.zip *.7z *.rar *.tar *.tar.gz *.tgz);;All files (*)",
        )[0]
        if paths:
            self.install(list(map(Path, paths)))

    def folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a mod or staging folder")
        if path:
            self.install([Path(path)])

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if len(urls) == 1 and urls[0].scheme() == "nxm":
            self.handle_link(urls[0].toString())
        else:
            self.install([Path(u.toLocalFile()) for u in urls if u.isLocalFile()])

    def review_install(self, plan):
        dlg, layout = self.dialog("Review installation", 630)
        layout.addWidget(
            label(
                "Only install files you trust. Hammer backs up your mods first. Replacing a folder overwrites any local edits.",
                "muted",
                True,
            )
        )
        items = QListWidget()
        items.setMinimumHeight(185)
        layout.addWidget(items)
        for n in plan.files:
            items.addItem(QListWidgetItem(icon("tools", d.ACCENT), "Game file    ·    " + n))
        for n in plan.rules:
            items.addItem(QListWidgetItem(icon("order"), "Sorting file    ·    " + n))
        rows = {}
        for n in plan.mods:
            action = "Replace" if n in self.lib.folders else "Install"
            item = QListWidgetItem(f"{action}    ·    {self.lib.title(n)}    ·    {n}", items)
            if n not in SYSTEM:
                item.setCheckState(Qt.Checked)
                rows[n] = item
            else:
                item.setIcon(icon("layers", d.ACCENT))
        active = QCheckBox("Enable newly installed mods")
        active.setChecked(self.lib.config.get("activate", True))
        if set(rows) - set(self.lib.folders):
            layout.addWidget(active)
        layout.addLayout(
            row(None, btn("Cancel", dlg.reject), btn("Install", dlg.accept, "download", "primary"))
        )
        if not dlg.exec():
            return None
        for n, item in rows.items():
            if item.checkState() != Qt.Checked:
                del plan.mods[n]
        if not (plan.mods or plan.files or plan.rules):
            return None
        return active.isChecked()

    def install(self, paths, versions=None):
        if not paths:
            return
        with tempfile.TemporaryDirectory() as tmp:
            plan = storage.Plan()
            mapped = {}
            for i, path in enumerate(paths):
                previous = set(plan.mods)
                if path.is_file():
                    dest = Path(tmp) / str(i)
                    storage.extract(path, dest)
                    path = dest
                plan.add(path)
                added = set(plan.mods) - previous
                if versions and len(paths) == len(versions) and len(added) == 1:
                    mapped[next(iter(added))] = list(versions.values())[i]
            activate = self.review_install(plan)
            if activate is None:
                return
            if not self.clean():
                return
            plan.install(self.lib, activate=activate)
            if versions:
                for n in plan.mods:
                    record = versions.get(n) or mapped.get(n)
                    if not record and len(versions) == 1 and len(plan.mods) == 1:
                        record = next(iter(versions.values()))
                    if record:
                        self.lib.meta.setdefault(n, {}).update(record)
                dump(self.lib.root / "metadata.json", self.lib.meta)
        self.reload()
        self.go("Installed")
        self.notify("Installed " + ", ".join(list(plan.mods) + list(plan.rules) + list(plan.files))[:130])

    def remove(self, names):
        names = set(names)
        if not names or not self.clean():
            return
        if self.confirm(
            "Remove mods", "Back up and remove these folders?\n\n" + "\n".join(sorted(names)[:25])
        ):
            storage.Plan().install(self.lib, remove=names, reason="Removal")
            self.selection.clear()
            self.selecting = False
            self.redraw()
            self.notify(f"Removed {len(names)} folders. Restore them from Backups.")

    def repair(self, n, t):
        if not self.clean():
            return
        plan = storage.Plan()
        plan.add(self.lib.mods / n)
        if set(plan.mods) != {t}:
            raise ValueError("Multiple mods found. Use Install folder.")
        if self.confirm("Repair folder", f"Back up {n} and reinstall as {t}?"):
            plan.install(self.lib, remove=[n], reason="Repair")
            self.redraw()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Hammer")
    app.setDesktopFileName("hammer")
    win = Hammer()

    def handler(typ, value, tb):
        import traceback

        traceback.print_exception(typ, value, tb)
        if "--self-test" in sys.argv:
            app.exit(1)
        else:
            win.fail(value)

    sys.excepthook = handler
    win.show()
    if "--self-test" in sys.argv:

        def test():
            import zipfile

            try:
                for name, _ in PAGES:
                    win.go(name)
                    app.processEvents()
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td)
                    with zipfile.ZipFile(tmp / "check.zip", "w") as z:
                        z.writestr("Demo/Demo.mod", "return {}")
                    storage.extract(tmp / "check.zip", tmp / "dest")
                    plan = storage.Plan()
                    plan.add(tmp / "dest")
                    if "Demo" not in plan.mods:
                        raise RuntimeError("Archive self-test failed")
                print(
                    f"Passed {len(PAGES)} views and archive import. Found {len(win.lib.order)} mods and {len(win.lib.catalog)} catalogue entries.",
                    flush=True,
                )
                app.quit()
            except Exception:  # noqa: BLE001 - the packaged smoke test must always return an exit code
                import traceback

                traceback.print_exc()
                app.exit(1)

        QTimer.singleShot(100, test)
    for arg in sys.argv[1:]:
        if arg.startswith("nxm://"):
            QTimer.singleShot(0, lambda a=arg: win.handle_link(a))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
