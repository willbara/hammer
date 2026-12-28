# SPDX-License-Identifier: GPL-3.0-or-later
"""In-window forms, file selection and action lists for the launcher."""

import re
from pathlib import Path

from PySide6.QtCore import QDir, QEventLoop, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QCheckBox,
    QFileSystemModel,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

import design as d
from design import box, btn, icon, label, line, row
from nexus_downloads import downloads_dir


class Sheet(QWidget):
    """A right-side editing step, owned by the launcher's central widget."""

    def __init__(self, ui, title, width):
        super().__init__(ui.stage)
        self.ui = ui
        self.setObjectName("sheet")
        self.setAttribute(Qt.WA_StyledBackground)
        self.requested = width
        self.loop = QEventLoop(self)
        self.result = 0
        self.surface = QWidget(self)
        self.surface.setObjectName("sheetSurface")
        self.surface.setAttribute(Qt.WA_StyledBackground)
        outer = box(QVBoxLayout, self.surface, space=0)
        header = box(QHBoxLayout, margin=(22, 15, 16, 14))
        header.addWidget(label(d.breakable(title), "sheetTitle", True), 1)
        header.addWidget(btn("", self.reject, "close", "flat", "Close panel"))
        outer.addLayout(header)
        outer.addWidget(line())
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        self.inner = QWidget()
        self.inner.setObjectName("sheetBody")
        self.body = box(QVBoxLayout, self.inner, (22, 20, 22, 22), 14)
        sc.setWidget(self.inner)
        outer.addWidget(sc)
        self.scroll = sc
        self.hide()

    def resizeEvent(self, event):
        w = min(self.requested, max(300, self.width() - 72))
        self.surface.setGeometry(self.width() - w, 0, w, self.height())

    def fit(self):
        """Lists, tables and editors take the height that is left, rather than the height of all their
        content, so the panel's own buttons stay in view. They scroll inside instead."""
        grow = []
        for i in range(self.body.count()):
            w = self.body.itemAt(i).widget()
            # A hidden list takes no room, so it must not stop the sheet from pushing its content up.
            scroll = isinstance(w, QAbstractScrollArea) and not w.isHidden()
            if scroll and w.minimumHeight() != w.maximumHeight():
                policy = w.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Ignored)
                w.setSizePolicy(policy)
                w.setMinimumHeight(max(w.minimumHeight(), 120))
                if not self.body.stretch(i):
                    self.body.setStretch(i, 1)
                grow.append(w)
        return grow

    def exec(self):
        ui = self.ui
        if (
            not self.fit()
            and not self.inner.findChild(QListWidget)
            and not self.inner.findChild(QWidget, "expand")
            and not any(self.body.stretch(i) for i in range(self.body.count()))
        ):
            self.body.addStretch()
        ui.dismiss_menu()
        first = not ui.steps
        self.previous = QApplication.focusWidget()
        if first:
            ui.workspace.setEnabled(False)
            for key in ui.shortcuts:
                key.setEnabled(False)
        else:
            ui.steps[-1].setEnabled(False)
        ui.steps.append(self)
        self.setGeometry(ui.stage.rect())
        self.show()
        self.raise_()
        if ui.summon:
            ui.show_window()
        # Start on the field to fill in, or on the main action, so the focus ring marks what Enter would do.
        focus = self.inner.findChild(QLineEdit) or self.inner.findChild(QPushButton, "primary")
        focus = focus or self.inner.findChild(QPushButton)
        if focus:
            focus.setFocus()
        self.loop.exec()
        ui.steps.pop()
        self.hide()
        if ui.steps:
            ui.steps[-1].setEnabled(True)
        else:
            ui.workspace.setEnabled(True)
            for key in ui.shortcuts:
                key.setEnabled(True)
        from shiboken6 import isValid

        if self.previous is not None and isValid(self.previous):
            self.previous.setFocus()
        self.deleteLater()
        return self.result

    def finish(self, result):
        self.result = result
        self.loop.quit()

    def accept(self):
        self.finish(1)

    def reject(self):
        self.finish(0)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)


class ActionList(QWidget):
    def __init__(self, ui, items, point):
        super().__init__(ui.stage)
        self.ui = ui
        self.setGeometry(ui.stage.rect())
        self.panel = QWidget(self)
        self.panel.setObjectName("actions")
        self.panel.setAttribute(Qt.WA_StyledBackground)
        shell = box(QVBoxLayout, self.panel, 5)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        shell.addWidget(scroll)
        content = QWidget()
        content.setObjectName("actionsBody")
        scroll.setWidget(content)
        layout = box(QVBoxLayout, content, space=2)
        height = 12
        self.buttons = []
        width = 206
        for item in items:
            if not item:
                layout.addWidget(line())
                height += 3
                continue
            name, fn, *rest = item
            b = action_row(name, rest[0] if rest else "", lambda f=fn: self.choose(f))
            self.buttons.append(b)
            layout.addWidget(b)
            height += 38
        layout.addStretch()
        # Measured with the final style, so the longest title is not cut off.
        width = max([width, *(b.layout().sizeHint().width() + 14 for b in self.buttons)])
        anchor = ui.stage.mapFromGlobal(point or QCursor.pos())
        from shiboken6 import isValid

        origin = getattr(ui, "last_button", None) if point is None else None
        if origin is not None and (not isValid(origin) or not origin.isVisible()):
            origin = None
        if not isinstance(origin, QPushButton) or not ui.isAncestorOf(origin):
            origin = QApplication.widgetAt(point or QCursor.pos())
        if isinstance(origin, QPushButton) and ui.isAncestorOf(origin):
            anchor = origin.mapTo(ui.stage, QPoint(0, origin.height() + 5))
        height = min(height, self.height() - 28)
        x = max(10, min(anchor.x(), self.width() - width - 10))
        y = max(10, min(anchor.y(), self.height() - height - 10))
        self.panel.setGeometry(x, y, width, height)
        self.show()
        self.raise_()
        self.setFocus()

    def choose(self, fn):
        self.ui.dismiss_menu()
        fn()

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.ui.dismiss_menu()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            current = QApplication.focusWidget()
            i = self.buttons.index(current) if current in self.buttons else -1
            self.buttons[(i + (1 if event.key() == Qt.Key_Down else -1)) % len(self.buttons)].setFocus()
        elif event.key() in (Qt.Key_Enter, Qt.Key_Return) and QApplication.focusWidget() in self.buttons:
            QApplication.focusWidget().click()
        else:
            super().keyPressEvent(event)


def action_row(title, key, fn, danger=False, arrow=False):
    b = btn("", fn)
    b.setStyleSheet("")
    b.setMinimumWidth(0)
    b.setMaximumWidth(16777215)
    b.setObjectName("actionRow")
    b.setAccessibleName(title)
    b.setFixedHeight(36)
    content = box(QHBoxLayout, b, (11, 0, 11, 0), 11)
    for kind in (key, "text", "right" if arrow else None):
        if kind is None:
            continue
        w = d.Elided(title, "") if kind == "text" else label("")
        w.setAttribute(Qt.WA_TransparentForMouseEvents)
        if kind == "text":
            if danger:
                w.setStyleSheet("color:#ff9289")
            w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            w.setMinimumWidth(1)
            content.addWidget(w, 1)
        else:
            w.setFixedWidth(20)
            if kind:
                w.setPixmap(
                    icon(kind, "#ff9289" if danger else "#adadb5").pixmap(16 if kind == "right" else 18)
                )
            w.setAlignment(Qt.AlignCenter)
            content.addWidget(w)
    return b


class Panels:
    def init_stage(self):
        self.steps = []
        self.actions = None
        self.inspecting = None
        self.stage = QWidget()
        self.stage.setObjectName("base")
        self.setCentralWidget(self.stage)
        stage = box(QHBoxLayout, self.stage, space=0)
        self.workspace = QWidget()
        stage.addWidget(self.workspace)
        self.workspace_layout = box(QHBoxLayout, self.workspace, space=0)
        self.main = QWidget()
        self.workspace_layout.addWidget(self.main, 1)
        self.page_layout = box(QVBoxLayout, self.main, space=0)
        self.inspector = QWidget(self.workspace)
        self.inspector.setObjectName("inspector")
        self.inspector.setAttribute(Qt.WA_StyledBackground)
        self.inspector.hide()
        self.inspector_layout = box(QVBoxLayout, self.inspector, space=0)

    def dialog(self, title, width=520):
        step = Sheet(self, title, width)
        return step, step.body

    def message(self, title, s):
        dlg, l = self.dialog(title, 460)
        l.addWidget(d.Value(s))
        l.addLayout(row(None, btn("Done", dlg.accept, "check", "primary")))
        dlg.exec()

    def decision(self, title, text, choices):
        dlg, l = self.dialog(title, 485)
        l.addWidget(label(d.breakable(text), "", True))
        buttons = [btn("Cancel", dlg.reject)]
        for value, caption, style in choices:
            buttons.append(btn(caption, lambda v=value: dlg.finish(v), "", style))
        l.addLayout(row(None, *buttons))
        return dlg.exec()

    def confirm(self, title, text, action="Continue", style="primary"):
        return self.decision(title, text, [(1, action, style)]) == 1

    def menu(self, items, pt=None):
        self.dismiss_menu()
        self.actions = ActionList(self, items, pt)

    def dismiss_menu(self):
        if self.actions:
            self.actions.hide()
            self.actions.deleteLater()
            self.actions = None

    def ask_text(self, title, prompt, mode=QLineEdit.Normal, text=""):
        dlg, l = self.dialog(title, 475)
        l.addWidget(label(prompt, "muted", True))
        value = QLineEdit(text)
        value.setEchoMode(mode)
        value.selectAll()
        value.returnPressed.connect(dlg.accept)
        l.addWidget(value)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Continue", dlg.accept, "right", "primary")))
        ok = dlg.exec()
        return value.text(), ok

    def ask_number(self, title, prompt, initial, low, high):
        dlg, l = self.dialog(title, 380)
        number = d.Number()
        number.setRange(low, high)
        number.setValue(initial)
        l.addLayout(row(label(prompt), None, number))
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Move", dlg.accept, "order", "primary")))
        ok = dlg.exec()
        return number.value(), ok

    def ask_item(self, title, prompt, items):
        dlg, l = self.dialog(title, 495)
        l.addWidget(label(prompt, "muted", True))
        search = d.Search("", "Find")
        l.addWidget(search)
        choices = QListWidget()
        choices.addItems(items)
        choices.setCurrentRow(0)
        choices.itemDoubleClicked.connect(lambda _: dlg.accept())

        def find(text):
            selection = -1
            for j, s in enumerate(items):
                match = text.casefold() in s.casefold()
                choices.setRowHidden(j, not match)
                if match and selection == -1:
                    selection = j
            choices.setCurrentRow(selection)

        search.textChanged.connect(find)
        l.addWidget(choices, 1)
        l.addLayout(row(None, btn("Cancel", dlg.reject), btn("Choose", dlg.accept, "check", "primary")))
        if dlg.exec() and choices.currentItem():
            return choices.currentItem().text(), True
        return "", False

    def pick_path(self, title, start="", filters="", *, folder=False, multiple=False, save=False):
        dlg, l = self.dialog(title, 670)
        initial = Path(start or Path.home()).expanduser()
        filename = QLineEdit(initial.name if save else "")
        patterns = re.findall(r"\*\.[\w.]+", filters)
        suffix = patterns[0][1:] if patterns else ""
        location = QLineEdit()
        model = QFileSystemModel(dlg)
        model.setReadOnly(True)
        model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Dirs)
        if not folder:
            model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)
        view = QTreeView()
        view.setObjectName("expand")
        view.setModel(model)
        view.setRootIsDecorated(False)
        view.setItemsExpandable(False)
        view.setUniformRowHeights(True)
        view.setSortingEnabled(True)
        view.sortByColumn(0, Qt.AscendingOrder)
        view.setSelectionBehavior(QAbstractItemView.SelectRows)
        if multiple:
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.hideColumn(2)
        view.header().setStretchLastSection(False)
        view.header().setSectionResizeMode(0, QHeaderView.Stretch)
        view.setColumnWidth(1, 90)
        view.setColumnWidth(3, 152)
        error = label("", "muted", True)

        def navigate(path):
            path = Path(path).expanduser().absolute()
            if not path.is_dir():
                error.setText("Folder not found")
                return
            error.clear()
            view.clearSelection()
            location.setText(str(path))
            view.setRootIndex(model.setRootPath(str(path)))

        def selected():
            return [Path(model.filePath(idx)) for idx in view.selectionModel().selectedRows()]

        result = []

        def choose():
            paths = selected()
            root = Path(model.rootPath())
            if location.text() != str(root):
                entry = Path(location.text()).expanduser()
                if entry.is_file() and not folder:
                    paths = [entry]
                else:
                    navigate(entry)
                    return
            if save:
                name = filename.text().strip()
                if not name or Path(name).name != name:
                    return error.setText("Enter a filename.")
                path = root / (name if name.lower().endswith(suffix) else name + suffix)
                if path.exists() and not self.confirm("Replace export", f"Replace {path.name}?"):
                    return
                paths = [path]
            elif folder:
                paths = paths or [root]
            elif len(paths) == 1 and paths[0].is_dir():
                navigate(paths[0])
                return
            elif not paths or any(not x.is_file() for x in paths):
                error.setText("Select a file to continue.")
                return
            result.extend(str(x) for x in paths)
            dlg.accept()

        def enter(index):
            path = Path(model.filePath(index))
            if path.is_dir():
                navigate(path)
            elif save:
                filename.setText(path.name)
            else:
                choose()

        def enter_path():
            path = Path(location.text()).expanduser()
            if path.is_dir():
                navigate(path)
            else:
                choose()

        view.doubleClicked.connect(enter)
        location.returnPressed.connect(enter_path)
        l.addLayout(
            row(
                btn("", lambda: navigate(Path(model.rootPath()).parent), "up", "", "Parent folder"),
                location,
                btn("", enter_path, "right", "", "Go"),
            )
        )
        bar = row(btn("Home", lambda: navigate(Path.home()), "folder", "flat"))
        for text, path in [
            ("Downloads", downloads_dir(self.lib)),
            ("Game", self.lib.game),
            ("Hammer", self.lib.root),
        ]:
            if path.is_dir():
                bar.addWidget(btn(text, lambda p=path: navigate(p), "", "flat"))
        bar.addStretch()
        hidden = QCheckBox("Hidden")
        hidden.toggled.connect(
            lambda on: model.setFilter(
                (model.filter() | QDir.Hidden) if on else (model.filter() & ~QDir.Hidden)
            )
        )
        bar.addWidget(hidden)
        if patterns and not folder:

            def restrict(on):
                model.setNameFilterDisables(False)
                model.setNameFilters(patterns if on else ["*"])

            restrict(True)
            all_files = QCheckBox("All files")
            all_files.toggled.connect(lambda on: restrict(not on))
            bar.addWidget(all_files)
        l.addLayout(bar)
        l.addWidget(view, 1)
        if save:
            l.addWidget(filename)
        l.addWidget(error)
        l.addLayout(
            row(
                None,
                btn("Cancel", dlg.reject),
                btn("Save" if save else "Choose folder" if folder else "Open", choose, "check", "primary"),
            )
        )
        navigate(initial.parent if save else initial if initial.is_dir() else Path.home())
        if not initial.exists() and not save:
            error.setText(f"Folder unavailable: {initial}")
        dlg.exec()
        return result if multiple else next(iter(result), "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "stage"):
            return
        self.size_rail()
        self.dismiss_menu()
        if self.commands:
            self.commands.setGeometry(self.stage.rect())
        for step in self.steps:
            step.setGeometry(self.stage.rect())
        if self.inspecting:
            QTimer.singleShot(0, self.place_inspector)
        elif hasattr(self, "header_text"):
            self.fit_library()

    def place_inspector(self):
        """Show the side panel at once, beside the cards or over the page."""
        if not self.inspecting:
            return
        width = max(346, min(408, int(self.width() * 0.298)))
        inline = self.page in ("Installed", "Browse") and not self.selecting
        docked = self.workspace_layout.indexOf(self.inspector) >= 0
        if inline and not docked:
            self.workspace_layout.addWidget(self.inspector)
        elif not inline and docked:
            self.workspace_layout.removeWidget(self.inspector)
        self.inspector.setFixedWidth(width)
        if inline:
            self.fit_library()
        self.inspector.show()
        self.inspector.raise_()
        self.workspace_layout.activate()
        if not inline:
            self.inspector.setGeometry(self.workspace.width() - width, 0, width, self.workspace.height())

    def close_inspector(self):
        if self.inspecting:
            self.inspecting = None
            self.inspector.hide()
            self.workspace_layout.removeWidget(self.inspector)
            self.fit_library()
            for c in getattr(self, "cards", []) if self.page == "Installed" else []:
                c.update()

    def details(self, n):
        self.inspect(n, "Details", toggle=True)

    def mod_menu(self, n, pt=None):
        if self.selecting:
            self.select_mode()
        self.inspect(n, "Actions", toggle=True)

    def inspect(self, n, tab, toggle=False):
        if toggle and self.inspecting == (n, tab):
            self.close_inspector()
            return
        first = self.inspecting is None
        self.inspecting = n, tab
        while self.inspector_layout.count():
            old = self.inspector_layout.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        page = QWidget()
        layout = box(QVBoxLayout, page, space=0)
        self.inspector_layout.addWidget(page)
        lib = self.lib
        info = self.remote.get(n) or lib.info(n)
        installed = n in lib.folders
        tabs = box(QHBoxLayout, margin=(16, 14, 16, 14), space=6)
        for title, key in [("Details", "info"), ("Actions", "more")]:
            tabs.addWidget(
                btn(title, lambda t=title: self.inspect(n, t), key, "selected" if tab == title else "flat")
            )
        tabs.addStretch()
        tabs.addWidget(btn("", self.close_inspector, "panelRight", "flat", "Collapse details"))
        layout.addLayout(tabs)
        layout.addWidget(line())
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("sheetBody")
        area.setWidget(content)
        layout.addWidget(area, 1)
        body = box(QVBoxLayout, content, (19, 18, 19, 18), 11)
        title = info.get("name") or lib.title(n)
        if tab == "Details":
            cover = Cover(self, n, info)
            body.addWidget(cover)
        body.addWidget(label(d.breakable(title), "sheetTitle", True))
        if tab == "Details":
            if info.get("description"):
                body.addWidget(label(d.breakable(info["description"]), "description", True))
            body.addSpacing(3)
            body.addWidget(line())
            for key, value in [
                ("Version", lib.version(n) if installed else info.get("version")),
                ("Category", info.get("category") or lib.category(n)),
                ("Group", lib.group(n)),
                ("Author", info.get("author")),
                (
                    "Status",
                    ""
                    if not installed
                    else "Core component"
                    if n not in lib.order
                    else "Enabled"
                    if n in lib.enabled
                    else "Disabled",
                ),
                ("Folder", n if installed else ""),
                (
                    "Mod declares",
                    lib.declared.get(n) if installed and lib.declared.get(n) != lib.version(n) else "",
                ),
                ("Load order", str(lib.order.index(n) + 1) if n in lib.order else ""),
                ("Updates", lib.ignored(n) if installed else ""),
            ]:
                if not value:
                    continue
                k = label(key, "muted")
                k.setFixedWidth(88)
                v = d.Value(value)
                if key == "Version" and installed:
                    v.setToolTip("From: " + lib.version_source(n))
                body.addLayout(row(k, v))
            for key, caption in [("notes", "My notes")]:
                if info.get(key):
                    body.addWidget(label(caption, "label"))
                    body.addWidget(label(d.breakable(info[key]), "description", True))
            if facts := self.facts_box(n, info):
                body.addWidget(facts)
            body.addStretch()
            footer = box(QVBoxLayout, margin=(18, 14, 18, 18), space=8)
            layout.addWidget(line())
            if installed:
                footer.addLayout(
                    row(
                        btn("Settings", lambda: self.mod_settings(n), "settings"),
                        btn("Folder", lambda: self.open_path(lib.folders[n]), "folder"),
                        btn("", lambda: self.metadata(n), "edit", "", "Edit notes and metadata"),
                    )
                )
            if info.get("url"):
                update = installed and lib.update(n) and lib.on_nexus(n).get("file_id")
                footer.addLayout(
                    row(
                        btn("Nexus", lambda: self.web(info["url"]), "link"),
                        btn(
                            "Downloads",
                            lambda: self.get_files(n),
                            "download",
                            "" if installed else "primary",
                        ),
                    )
                )
                if update:
                    footer.addWidget(
                        btn(
                            "Update to " + lib.on_nexus(n)["version"],
                            lambda: self.batch([self.update_item(n)]),
                            "updates",
                            "primary",
                        )
                    )
            elif info.get("source_code_url"):
                footer.addWidget(btn("View source", lambda: self.web(info["source_code_url"]), "link"))
            layout.addLayout(footer)
        else:

            def group(name):
                body.addSpacing(4)
                body.addWidget(label(name, "label"))
                frame = QWidget()
                frame.setObjectName("group")
                body.addWidget(frame)
                return box(QVBoxLayout, frame, 4, 1)

            def add(section, title, key, fn, arrow=False):
                section.addWidget(action_row(title, key, fn, key == "trash", arrow))

            main = group("Manage")
            if installed:
                add(main, "Mod settings", "settings", lambda: self.mod_settings(n), True)
            add(main, "Notes & metadata", "edit", lambda: self.metadata(n), True)
            if installed:
                add(main, "Dependencies & AML", "branch", lambda: self.aml_settings(n), True)
                add(main, "Edit .mod file", "code", lambda: self.edit_manifest(n), True)
                add(main, "Open folder", "folder", lambda: self.open_path(lib.folders[n]))
            add(main, "Rules for this mod", "order", lambda: self.rules_editor(n), True)
            add(
                main,
                "Remove favourite" if lib.info(n).get("favorite") else "Add favourite",
                "star",
                lambda: self.favorite(n),
            )
            if n in lib.order:
                mine = lib.group(n)
                add(
                    main,
                    "Group: " + mine if mine else "Add to a group",
                    "layers",
                    lambda: self.choose_group([n]),
                )
            if info.get("url") or info.get("source_code_url"):
                links = group("Online")
                if info.get("url"):
                    add(links, "View Nexus page", "link", lambda: self.web(info["url"]))
                    if installed:
                        add(links, "Check for updates", "refresh", lambda: self.check_updates([n]))
                        for text, fn, key in self.ignore_actions(n):
                            add(links, text, key, fn)
                    add(links, "Download files", "download", lambda: self.get_files(n), True)
                    if lib.pref("thumbnails"):
                        add(links, "Refresh thumbnail", "photo", lambda: self.refresh_thumb(n))
                if info.get("source_code_url"):
                    add(links, "Source code", "code", lambda: self.web(info["source_code_url"]))
            if installed:
                files = group("Files")
                add(files, "Change artwork", "photo", lambda: self.artwork(n), True)
                if (lib.root / "covers" / (n + ".jpg")).exists():
                    add(files, "Reset artwork", "backup", lambda: self.reset_cover(n))
                add(files, "Restore from backup", "backup", lambda: self.single_restore(n), True)
                add(files, "Remove mod", "trash", lambda: self.remove([n]))
            body.addStretch()
        self.place_inspector()
        if self.page == "Installed":
            for c in self.cards:
                c.update()
            if first:
                QTimer.singleShot(50, self.keep_selection_visible)

    def keep_selection_visible(self):
        if self.page == "Installed" and self.inspecting:
            for c in self.cards:
                if c.n == self.inspecting[0]:
                    self.area.ensureWidgetVisible(c, 0, 8)
                    break


class Cover(QPushButton):
    def __init__(self, ui, n, info):
        super().__init__()
        self.ui, self.n, self.info = ui, n, info
        self.pic = d.artwork(ui, n, info)
        self.setFixedHeight(175)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Enlarge thumbnail")
        self.clicked.connect(self.enlarge)
        ui.thumbs.ready.connect(self.refresh)

    def refresh(self, url):
        from thumbs import source

        if source(self.info) == url:
            self.pic = d.artwork(self.ui, self.n, self.info)
            self.update()

    def paintEvent(self, event):
        p = d.QPainter(self)
        p.setRenderHints(d.QPainter.Antialiasing | d.QPainter.SmoothPixmapTransform)
        shape = d.QPainterPath()
        shape.addRoundedRect(d.QRectF(self.rect()), 9, 9)
        p.setClipPath(shape)
        size = self.pic.size().scaled(self.size(), Qt.KeepAspectRatioByExpanding)
        target = d.QRect(
            (self.width() - size.width()) // 2,
            (self.height() - size.height()) // 2,
            size.width(),
            size.height(),
        )
        p.drawPixmap(target, self.pic)
        p.end()

    def enlarge(self):
        dlg, l = self.ui.dialog("Artwork", 920)
        shown = label("")
        shown.setPixmap(
            self.pic.scaled(
                min(850, self.ui.width() - 136),
                self.ui.height() - 160,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )
        shown.setAlignment(Qt.AlignCenter)
        l.addWidget(shown)
        dlg.exec()
