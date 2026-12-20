from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from thumbs import source

ASSETS = Path(__file__).parent / "assets"
ACCENT = "#ff8138"
INK = "#100e0c"
MUTED = "#aba9a8"
ICONS = {
    "panelLeft": "M5 3h14a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3zM9 3v18",
    "panelRight": "M4 3h16a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM15 3v18M7 9l3 3-3 3",
    "info": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v6M12 7v.4",
    "code": "M7 7l-5 5 5 5M17 7l5 5-5 5M14 4l-4 16",
    "branch": "M6 3v12M9 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0M21 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M18 9c0 7-7 3-10 7",
    "photo": "M3 4h18v16H3zM3 17l5-6 4 4 4-5 5 6M11 8h.1",
    "login": "M13 3h6q2 0 2 2v14q0 2-2 2h-6M3 12h12M10 7l5 5-5 5",
    "logout": "M11 3H5q-2 0-2 2v14q0 2 2 2h6M9 12h12M16 7l5 5-5 5",
    "updates": "M12 16V3M7 8l5-5 5 5M3 15v5h18v-5",
    "brush": "M11 14l9-12 2 2-10 12M5 16q2-4 6-1 3 5-8 6z",
    "history": "M3 4v6h6M3 10a9 9 0 1 1 1.5 7M12 7v6l4 2",
    "archive": "M3 3h18v5H3zM5 8v13h14V8M10 12h4",
    "book": "M4 18V5q0-2 2-2h14v18H6a2 2 0 0 1 0-4h14M8 8h8M8 12h5",
    "wand": "M3 18 15 6l3 3L6 21zM12 9l3 3M6 3v6M3 6h6M19 14v6M16 17h6M19 2v3M17.5 3.5h3",
    "copy": "M9 9h12v12H9zM5 15H3V3h12v2",
    "clock": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2",
    "grid": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    "box": "M12 2 22 7.5v10L12 23 2 17.5v-10z M2 7.5 12 13l10-5.5M12 13v10M7 5l10 5.5",
    "list": "M8 5h13M8 12h13M8 19h13M3 5h.2M3 12h.2M3 19h.2",
    "settings": "M3 6h5m4 0h9M3 18h9m4 0h5M8 4v4h4V4zM12 16v4h4v-4zM3 12h11m4 0h3m-7-2v4h4v-4z",
    "gear": "M9.5 2 9 4.5 7 5.6 4.5 5 2 9l2 2v2l-2 2 2.5 4 2.5-.6 2 1.1.5 2.5h5l.5-2.5 2-1.1 2.5.6 2.5-4-2-2v-2l2-2-2.5-4-2.5.6-2-1.1-.5-2.5z M15.4 12a3.4 3.4 0 1 1-6.8 0 3.4 3.4 0 0 1 6.8 0",
    "order": "M3 5h10M3 10h8M3 15h6M3 20h4M17 4v16m-4-4 4 4 4-4",
    "compass": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M16.5 7.5 14 14l-6.5 2.5L10 10Z",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
    "filter": "M2 4h20l-8 9v6l-4 2v-8Z",
    "play": "M6 4q0-2 2-1l13 8q1 1 0 2l-13 8q-2 1-2-1z",
    "down": "M6 9l6 6 6-6",
    "up": "M6 15l6-6 6 6",
    "right": "M9 6l6 6-6 6",
    "more": "M4 12h1M12 12h1M20 12h1",
    "refresh": "M21 4v6h-6M3 20v-6h6M21 10a9 9 0 0 0-17-2M3 14a9 9 0 0 0 17 2",
    "save": "M3 3h14l4 4v14H3zM7 3v6h9V3M7 21v-8h10v8",
    "backup": "M3 4v6h6M3 10a9 9 0 1 1 1.5 7M12 7v6l4 2",
    "plus": "M12 4v16M4 12h16",
    "close": "M5 5l14 14M19 5 5 19",
    "folder": "M2 5q0-1 1-1h6l2 3h9q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z M2 11h20",
    "tools": "M21 5a6 6 0 0 1-7 8L6 21a2.5 2.5 0 0 1-3-3l8-8a6 6 0 0 1 8-7l-4 4 2 2Z",
    "issues": "M10.4 4a2 2 0 0 1 3.2 0l8.5 14a2 2 0 0 1-2 3H4a2 2 0 0 1-2-3z M12 9v4M12 17h.1",
    "check": "M4 12l5 5L20 6",
    "select": "M21 12v8H3V4h12M8 11l4 4L22 5",
    "download": "M12 3v12M7 10l5 5 5-5M3 16v5h18v-5",
    "profile": "M20 21v-2a6 6 0 0 0-6-6h-4a6 6 0 0 0-6 6v2z M16 6a4 4 0 1 1-8 0 4 4 0 0 1 8 0",
    "layers": "M12 2 2 7l10 5 10-5z M2 12l10 5 10-5M2 17l10 5 10-5",
    "tag": "M3 3h9l10 10-9 9L3 12zM8 8h.5",
    "bolt": "M14 2 4 14h7l-1 8 10-12h-7z",
    "trash": "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7",
    "link": "M13 3h8v8M21 3 10 14M10 5H3v16h16v-7",
    "edit": "M3 21l5-1L21 7l-4-4L4 16zM14 6l4 4",
    "star": "M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1Z",
    "menu": "M3 5h18M3 12h18M3 19h18",
    "terminal": "M3 4h18v16H3zM7 9l3 3-3 3M13 15h4",
}


@lru_cache(256)
def icon(key, color="#d6d4d3"):
    from PySide6.QtSvg import QSvgRenderer

    if not key:
        return QIcon()
    width = 3 if key == "more" else 1.75
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" d="{ICONS[key]}"/></svg>'
    pm = QPixmap(48, 48)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    return QIcon(pm)


def theme(accent):
    global ACCENT, INK
    c = QColor(accent)
    if not c.isValid():
        c = QColor("#ff8138")
    ACCENT = c.name()
    INK = "#101010" if c.lightnessF() > 0.5 or c.green() > 140 else "#ffffff"
    QApplication.instance().setStyleSheet(
        """
    QWidget {color:#f3f2f1; font-family:'Noto Sans';font-size:13px; background:transparent;outline:none;}
    QMainWindow,QAbstractItemView {background:#101012;}
    QWidget#base,QScrollArea,QScrollArea>QWidget>QWidget {background:#0b0b0d;border:0;}
    QWidget#rail {background:#131315;border-right:1px solid #29292c;}
    QFrame#panel,QWidget#panel {background:#171719;border:1px solid #2d2d30;border-radius:10px;}
    QFrame#line {background:#303034;max-height:1px;}
    QWidget#bar {background:#201d1c;border-top:1px solid @;}
    QLabel#title {font-size:25px;font-weight:700;}
    QLabel#head {font-size:15px;font-weight:600;}
    QLabel#muted {color:#aaa9ad;font-size:12px;}
    QLabel#label {color:#96959c;font-weight:600;font-size:10px;letter-spacing:1.2px;}
    QLabel#badge {color:@;background:%;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:600;}
    QLabel#brand {font-family:'Noto Serif';font-size:23px;font-weight:700;}
    QPushButton,QToolButton,QComboBox,QSpinBox {background:#1a1a1d;border:1px solid #323236;padding:7px 12px;border-radius:7px;font-weight:500;}
    QPushButton:hover,QComboBox:hover {background:#28282b;border-color:#545459;}
    QPushButton:pressed {background:#353538;}
    QPushButton:focus,QComboBox:focus {border-color:@;}
    QPushButton:disabled {color:#727278;background:#17171a;}
    QPushButton#primary {background:@;color:&;border-color:@;font-weight:650;}
    QPushButton#primary:hover {background:^;}
    QPushButton#primary:disabled {background:#1d1d20;color:#77777d;border-color:#303034;}
    QPushButton#danger {color:#ff9485;}
    QPushButton#danger:disabled {color:#7d5953;}
    QSpinBox {padding-right:26px;}
    QSpinBox::up-button,QSpinBox::down-button {subcontrol-origin:border;width:24px;border:none;background:transparent;}
    QSpinBox::up-button {subcontrol-position:top right;margin-top:3px;}
    QSpinBox::down-button {subcontrol-position:bottom right;margin-bottom:3px;}
    QSpinBox::up-arrow {image:url($/up.svg);width:10px;height:10px;}
    QSpinBox::down-arrow {image:url($/down.svg);width:10px;height:10px;}
    QPushButton#tab,QPushButton#active {font-size:14px;text-align:left;padding:10px 12px;color:#c8c7ca;border:1px solid transparent;background:transparent;}
    QPushButton#active,QPushButton#selected {background:%;color:@;border:1px solid ~;font-weight:600;}
    QPushButton#flat,QPushButton#section {background:transparent;border:none;padding:4px;color:#bfbfc5;}
    QPushButton#section {font-size:15px;font-weight:600;color:white;padding:0px;}
    QPushButton#tab:hover,QPushButton#flat:hover {background:#242427;color:white;}
    QLineEdit,QPlainTextEdit,QTextEdit,QListWidget,QTableWidget,QTreeWidget {background:#151518;border:1px solid #303035;border-radius:7px;padding:7px;selection-background-color:%;selection-color:white;}
    QLineEdit {min-height:21px;padding:7px 10px;}
    QLineEdit:focus,QPlainTextEdit:focus {border-color:@;}
    QPlainTextEdit {font-family:monospace;}
    QCheckBox {spacing:8px;padding:4px;}
    QCheckBox::indicator {width:15px;height:15px;background:#141416;border:1px solid #626265;border-radius:4px;}
    QCheckBox::indicator:checked {background:@;border:1px solid @;image:url(!);}
    QWidget#sheet {background:#73000000;}
    QWidget#sheetSurface,QWidget#inspector {background:#141416;border-left:1px solid #333336;}
    QWidget#sheetBody,QWidget#actionsBody {background:#141416;}
    QWidget#actions {background:#141416;border:1px solid #414145;border-radius:10px;}
    QWidget#group {background:#1c1c20;border:1px solid #303034;border-radius:10px;}
    QLabel#sheetTitle {font-size:19px;font-weight:700;}
    QLabel#description {font-size:13px;color:#cccbd1;}
    QPushButton#actionRow {border:none;background:transparent;padding:0;}
    QPushButton#actionRow:hover,QPushButton#actionRow:focus {background:#303034;}
    QTreeView {background:#18181b;border:1px solid #333337;border-radius:7px;padding:5px;}
    QTreeView::item {height:31px;}
    QTreeView::item:selected {background:%;color:white;}
    QTreeView::item:hover {background:#29292e;}
    QPushButton#railItem,QPushButton#railOn,QPushButton#railLaunch,QPushButton#railPlain {
        padding:0;border:1px solid transparent;background:transparent;border-radius:7px;}
    QPushButton#railToggle {padding:0;border:none;background:transparent;}
    QPushButton#railItem:hover,QPushButton#railPlain:hover {background:#242429;}
    QPushButton#railOn {background:%;border-color:~;}
    QPushButton#railPlain {border-color:#353539;background:#19191c;}
    QPushButton#railLaunch {background:@;}
    QPushButton#railLaunch:hover {background:^;}
    QPushButton#railItem:focus,QPushButton#railOn:focus {border-color:~;}
    QPushButton#railItem QLabel {color:#cdccd0;}
    QPushButton#railOn QLabel {color:@;font-weight:600;}
    QPushButton#railLaunch QLabel {color:&;font-weight:650;}
    QPushButton#railPlain QLabel {font-weight:550;}
        QScrollBar:vertical {background:transparent;width:9px;}
    QScrollBar::handle:vertical {background:#434348;min-height:35px;border-radius:4px;}
    QScrollBar::sub-line:vertical,QScrollBar::add-line:vertical {height:0;}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
    QScrollBar:horizontal {background:transparent;height:9px;}
    QScrollBar::handle:horizontal {background:#434348;min-width:35px;border-radius:4px;}
    QScrollBar::sub-line:horizontal,QScrollBar::add-line:horizontal {width:0;}
    QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {background:transparent;}
    QToolTip {color:#fff;background:#262629;border:1px solid #444;padding:5px;}
    QHeaderView::section {background:#1a1a1e;color:#b7b7bb;border:none;padding:8px;text-align:left;}
    QListWidget::indicator {width:15px;height:15px;border:1px solid #59595c;border-radius:4px;}
    QListWidget::indicator:checked {background:@;border-color:@;image:url(!);}
    QListWidget::item,QTreeWidget::item {padding:7px 5px;border-bottom:1px solid #28282b;}
    QListWidget::item:selected,QTreeWidget::item:selected,QTableWidget::item:selected {background:%;color:white;}
    QListWidget::item:hover,QTreeWidget::item:hover {background:#262629;}
    QProgressBar {border:0;background:#222;}
    QProgressBar::chunk {background:@;}
    """.replace("@", ACCENT)
        .replace("&", INK)
        .replace("%", "#22" + ACCENT[1:])
        .replace("~", "#52" + ACCENT[1:])
        .replace("^", c.lighter(115).name())
        .replace("!", str(ASSETS / "check.svg"))
        .replace("$", str(ASSETS))
    )


def box(layout, parent=None, margin=0, space=8):
    l = layout(parent)
    l.setContentsMargins(*((margin,) * 4 if type(margin) == int else margin))
    l.setSpacing(space)
    return l


def row(*items, space=8):
    l = box(QHBoxLayout, space=space)
    for w in items:
        if w is None:
            l.addStretch()
        elif isinstance(w, (QHBoxLayout, QVBoxLayout)):
            l.addLayout(w)
        else:
            l.addWidget(w)
    return l


def label(s, style="", wrap=False):
    w = QLabel(str(s))
    w.setObjectName(style)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    if wrap:
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return w


def btn(s, fn=None, key="", style="", tip=""):
    b = QPushButton(("  " if key and s else "") + s.replace("&", "&&"))
    b.setObjectName(style)
    if style not in ("section", "flat"):
        b.setMinimumHeight(35)
    if key:
        b.setIcon(
            icon(key, INK if style == "primary" else ACCENT if style in ("selected", "active") else "#d3d2d6")
        )
    b.setIconSize(QSize(17, 17))
    if not s:
        b.setFixedWidth(35)
        b.setStyleSheet("QPushButton {padding:6px;}")
    if fn:

        def clicked(checked=False):
            # Menus open below the control that was used, whichever widget has focus.
            if b.objectName() != "actionRow":
                b.window().last_button = b
            fn()

        b.clicked.connect(clicked)
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class Elided(QLabel):
    """One line of text that shortens to the available width."""

    def __init__(self, text, style="muted"):
        super().__init__()
        self.full = " ".join(text.split())
        self.setObjectName(style)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(self.full)

    def resizeEvent(self, event):
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, self.width()))


class Row(QWidget):
    """A panel that opens when any empty part of it is clicked."""

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.setObjectName("panel")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.fn()


class StatusBar(QWidget):
    """Progress and notices, with a way to stop the running request."""

    def __init__(self, cancel):
        super().__init__()
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("background:#212124;")
        self.message = label("", "muted", True)
        self.cancel = btn("Cancel", cancel, "close", "flat")
        layout = box(QHBoxLayout, self, (22, 6, 16, 6))
        layout.addWidget(self.message, 1)
        layout.addWidget(self.cancel)
        self.cancel.hide()

    def text(self):
        return self.message.text()

    def setText(self, text):
        self.message.setText(text)


def line():
    w = QFrame()
    w.setObjectName("line")
    w.setFixedHeight(1)
    return w


@lru_cache(1)
def pattern():
    pm = QPixmap(640, 300)
    pm.fill(QColor("#161619"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QColor("#333338"))
    for x in range(-336, 680, 32):
        for j in (0, 5):
            p.drawLine(x + j, 300, x + j + 300, 0)
            p.drawLine(x + j, 0, x + j + 300, 300)
    p.end()
    return pm


def artwork(ui, n, info):
    path = ui.lib.root / "covers" / (n + ".jpg")
    if not path.is_file():
        path = ui.thumbs.get(info, ui.lib.config.get("thumbnails", True))
    if path:
        pm = QPixmap(str(path))
        if not pm.isNull():
            return pm
    return pattern()


class Card(QPushButton):
    def __init__(self, ui, n, compact=False):
        super().__init__()
        self.ui, self.n, self.compact = ui, n, compact
        lib = ui.lib
        self.art = artwork(ui, n, lib.info(n))
        ui.thumbs.ready.connect(self.thumbnail)
        self.name = lib.title(n)
        self.setAccessibleName(self.name)
        self.tag = lib.category(n)
        if compact:
            from datetime import datetime

            self.author = lib.info(n).get("author") or "Local mod"
            self.note = lib.info(n).get("notes") or n
            self.date = (
                datetime.fromtimestamp(lib.folders[n].stat().st_mtime)
                .astimezone()
                .strftime(lib.config.get("date", "%Y-%m-%d"))
            )
        self.pos = lib.order.index(n) + 1
        self.mark = "Update" if lib.update(n) else "Issue" if n in ui.problem_names else ""
        self.on = n in lib.enabled
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pt: ui.mod_menu(n, self.mapToGlobal(pt)))
        self.clicked.connect(lambda: ui.details(n))
        self.setToolTip(
            self.name
            + "  •  "
            + n
            + "\n"
            + (lib.info(n).get("author") or "Local mod")
            + "  "
            + lib.version(n)
        )
        self.setMouseTracking(True)

    def thumbnail(self, url):
        if source(self.ui.lib.info(self.n)) == url:
            self.art = artwork(self.ui, self.n, self.ui.lib.info(self.n))
            self.update()

    def release_area(self, pt):
        x, y = pt.x(), pt.y()
        if self.ui.selecting:
            return "select"
        if x >= self.width() - 44 and (self.compact or y < 42):
            return "menu"
        if self.compact and self.width() - 142 <= x <= self.width() - 100:
            return "settings"
        if x >= self.width() - (99 if self.compact else 61) and (self.compact or y >= self.height() - 46):
            return "toggle"
        return "detail"

    def mouseMoveEvent(self, event):
        area = self.release_area(event.position())
        self.setToolTip(
            {
                "menu": "Mod settings and actions",
                "settings": "Open mod settings",
                "select": "Select mod",
                "toggle": "Disable" if self.on else "Enable",
            }.get(area, self.name + "  •  " + (self.ui.lib.info(self.n).get("author") or "Local mod"))
        )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or not self.rect().contains(event.position().toPoint()):
            return super().mouseReleaseEvent(event)
        area = self.release_area(event.position())
        if area == "detail":
            return super().mouseReleaseEvent(event)
        self.setDown(False)
        if area == "menu":
            self.ui.mod_menu(self.n, event.globalPosition().toPoint())
        if area == "settings":
            self.ui.mod_settings(self.n)
        if area == "toggle":
            self.ui.toggle([self.n], not self.on)
        if area == "select":
            self.ui.pick(self.n)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        picked = self.n in self.ui.selection
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 10, 10)
        p.setClipPath(path)
        p.fillPath(path, QColor("#252529" if self.underMouse() else "#18181b"))
        thumb = QRect(0, 0, 112 if self.compact else w, h if self.compact else h - 71)
        pic = self.art
        sw, sh = pic.width(), pic.height()
        ratio = min(sw / thumb.width(), sh / thumb.height())
        a, b = int(thumb.width() * ratio), int(thumb.height() * ratio)
        p.setOpacity(1 if self.on else 0.53)
        p.drawPixmap(thumb, pic, QRect((sw - a) // 2, (sh - b) // 2, a, b))
        p.setOpacity(1)
        grad = QLinearGradient(0, 0, 0, thumb.height())
        grad.setColorAt(0, QColor("#50000000"))
        grad.setColorAt(0.55, QColor("transparent"))
        grad.setColorAt(1, QColor("#44000000"))
        p.fillRect(thumb, grad)

        def text(x, y, width, height, s, sz, color, weight=500, align=Qt.AlignLeft):
            f = QFont("Noto Sans")
            f.setPixelSize(sz)
            f.setWeight(QFont.Weight(weight))
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(
                QRect(x, y, width, height),
                Qt.AlignVCenter | align,
                p.fontMetrics().elidedText(s, Qt.ElideRight, width),
            )

        def pill(x, y, a, b, color, r=5):
            p.setBrush(QColor(color))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(x, y, a, b), r, r)

        pill(10, 10, 30, 22, ACCENT if picked else "#da0c0c0f")
        text(
            10,
            10,
            30,
            22,
            "✓" if picked else "□" if self.ui.selecting else f"{self.pos:02}",
            11,
            INK if picked else "#eee",
            600,
            Qt.AlignCenter,
        )
        if self.mark:
            pill(44, 10, 52, 22, "#ea141416")
            text(44, 10, 52, 22, self.mark, 10, ACCENT, 600, Qt.AlignCenter)
        my = (h - 26) // 2 if self.compact else 9
        pill(w - 37, my, 27, 26, "#ce0c0c0e", 7)
        icon("more", "#fff").paint(p, w - 33, my + 3, 19, 19)
        x = 128 if self.compact else 13
        right = 12
        if self.compact:
            right = 149
            icon("settings", MUTED).paint(p, w - 130, h // 2 - 9, 18, 18)
            if w > 700:
                right = 264
                text(w - 248, h - 61, 100, 26, "Modified", 11, MUTED, 400)
                text(w - 248, h - 36, 100, 24, self.date, 12, "#dedee2", 400)
            if w > 830:
                left = 128 + int((w - right - 128) * 0.52)
                text(left, h - 62, w - right - left, 26, self.author, 13, "#dddde1", 500)
                text(left, h - 36, w - right - left, 24, self.note, 12, MUTED, 400)
                right = w - left + 18
        text(x, h - 64, w - x - right, 27, self.name, 14, "#fafafa", 600)
        icon("tag", MUTED).paint(p, x, h - 30, 14, 14)
        v = self.ui.lib.version(self.n)
        text(
            x + 20,
            h - 35,
            w - x - right - 20 if self.compact else w - 91,
            24,
            self.tag + ("   ·   " + v if v else ""),
            12,
            MUTED,
            400,
        )
        sx, sy = (w - 92, (h - 21) // 2) if self.compact else (w - 51, h - 34)
        pill(sx, sy, 38, 21, ACCENT if self.on else "#46464b", 11)
        pill(sx + (20 if self.on else 3), sy + 3, 15, 15, "#fff", 8)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(
            QColor(
                ACCENT
                if picked or (self.ui.inspecting and self.ui.inspecting[0] == self.n) or self.hasFocus()
                else "#68686e"
                if self.underMouse()
                else "#303034"
            )
        )
        p.drawPath(path)
        p.end()


class Tiles(QWidget):
    def __init__(self, cards, compact):
        super().__init__()
        self.cards = cards
        self.compact = compact
        self.grid = box(QGridLayout, self, space=14)
        self.cols = 0
        self.arrange(950)

    def resizeEvent(self, event):
        self.arrange(self.width())

    def arrange(self, width):
        cols = 1 if self.compact else max(1, (width + 14) // (206 if width < 720 else 228))
        if cols != self.cols:
            for i in range(max(cols, self.cols)):
                self.grid.setColumnStretch(i, int(i < cols))
            for i, c in enumerate(self.cards):
                self.grid.addWidget(c, i // cols, i % cols)
            self.cols = cols
        h = 70 if self.compact else min(218, max(158, int(((width + 14) / cols - 14) * 0.465) + 71))
        for c in self.cards:
            c.setFixedHeight(h)
        self.setFixedHeight((h + 14) * ((len(self.cards) + cols - 1) // cols) - 14)


class Switch(QPushButton):
    def __init__(self, checked):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(48, 30)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT if self.isChecked() else "#48484e"))
        p.drawRoundedRect(2, 3, 44, 24, 12, 12)
        p.setBrush(QColor("white"))
        p.drawEllipse(25 if self.isChecked() else 5, 6, 18, 18)
        if self.hasFocus():
            p.setPen(QColor(ACCENT))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(0, 1, 47, 28, 14, 14)
        p.end()
