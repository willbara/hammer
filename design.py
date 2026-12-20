from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,  # noqa: F401 - used through this module
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from icons import ICONS
from thumbs import source

ASSETS = Path(__file__).parent / "assets"
ACCENT = "#ff8138"
INK = "#100e0c"
MUTED = "#aba9a8"
SURFACE = "#151518"
# Grey backgrounds and what they become on a true black theme.
BLACK = {
    "#0b0b0d": "#000000",
    "#101012": "#000000",
    "#141416": "#060607",
    "#151518": "#0a0a0c",
    "#17171a": "#0c0c0e",
    "#18181b": "#0a0a0c",
    "#1a1a1e": "#0f0f12",
}
ICON_SIZES = (14, 16, 18, 20, 24, 28, 32, 36, 40, 48)


@lru_cache(512)
def icon(key, color="#d6d4d3"):
    """Draw each size from the vector so that icons stay crisp and centred."""
    if not key:
        return QIcon()
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">{ICONS[key].replace("currentColor", color)}</svg>'
    )
    renderer = QSvgRenderer(svg.encode())
    result = QIcon()
    for size in ICON_SIZES:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        renderer.render(p)
        p.end()
        result.addPixmap(pm)
    return result


def glyph(key, color="#d6d4d3", size=18):
    """An icon on its own, centred in a fixed square."""
    w = QLabel()
    w.setFixedSize(size + 2, size + 2)
    w.setAlignment(Qt.AlignCenter)
    w.setPixmap(icon(key, color).pixmap(QSize(size, size), QApplication.instance().devicePixelRatio()))
    w.setAttribute(Qt.WA_TransparentForMouseEvents)
    return w


def theme(accent, black=False):
    global ACCENT, INK, SURFACE
    c = QColor(accent)
    if not c.isValid():
        c = QColor("#ff8138")
    ACCENT = c.name()
    INK = "#101010" if c.lightnessF() > 0.5 or c.green() > 140 else "#ffffff"
    SURFACE = BLACK["#151518"] if black else "#151518"
    sheet = (
        """
    QWidget {color:#f3f2f1; font-family:'Noto Sans';font-size:13px; background:transparent;outline:none;}
    QMainWindow,QAbstractItemView {background:#101012;}
    QWidget#base,QScrollArea,QScrollArea>QWidget>QWidget {background:#0b0b0d;border:0;}
    QWidget#rail {background:#101012;border-right:1px solid #1f1f23;}
    QFrame#panel,QWidget#panel {background:#151518;border:1px solid #242428;border-radius:12px;}
    QFrame#line {background:#26262a;max-height:1px;}
    QWidget#banner {background:#1b1815;border:1px solid ~;border-radius:12px;}
    QWidget#bar {background:#201d1c;border-top:1px solid @;}
    QLabel#title {font-size:23px;font-weight:700;letter-spacing:-0.3px;}
    QLabel#head {font-size:15px;font-weight:600;}
    QLabel#muted {color:#aaa9ad;font-size:12px;}
    QLabel#label {color:#96959c;font-weight:600;font-size:10px;letter-spacing:1.2px;}
    QLabel#badge {color:@;background:%;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:600;}
    QLabel#brand {font-size:19px;font-weight:800;letter-spacing:-0.3px;}
    QPushButton,QToolButton,QComboBox,QSpinBox {background:#1b1b1f;border:1px solid #2b2b30;padding:7px 12px;border-radius:9px;font-weight:500;}
    QPushButton:hover,QComboBox:hover {background:#26262b;border-color:#404047;}
    QPushButton:pressed {background:#353538;}
    QPushButton:focus,QComboBox:focus {border-color:@;}
    QPushButton:disabled {color:#727278;background:#17171a;}
    QPushButton#primary {background:@;color:&;border-color:@;font-weight:650;}
    QPushButton#primary:hover {background:^;}
    QPushButton#primary:disabled {background:#1d1d20;color:#77777d;border-color:#303034;}
    QPushButton#danger {color:#ff9485;}
    QPushButton#danger:disabled {color:#7d5953;}
    QSpinBox {padding-right:26px;}
    QSpinBox:disabled {background:#141416;border-color:#1f1f23;color:#5c5b63;}
    QSpinBox::up-button,QSpinBox::down-button {subcontrol-origin:border;width:24px;border:none;background:transparent;}
    QSpinBox::up-button {subcontrol-position:top right;margin-top:3px;}
    QSpinBox::down-button {subcontrol-position:bottom right;margin-bottom:3px;}
    QSpinBox::up-arrow {image:url($/up.svg);width:10px;height:10px;}
    QSpinBox::down-arrow {image:url($/down.svg);width:10px;height:10px;}
    QPushButton#selected {background:%;color:@;border:1px solid ~;font-weight:600;}
    QPushButton#chip,QPushButton#chipOn {border-radius:17px;padding:6px 14px;background:transparent;border-color:#2b2b30;color:#c8c7ca;}
    QPushButton#chip:hover {background:#222226;color:white;}
    QPushButton#chipOn {background:%;color:@;border-color:~;font-weight:600;}
    QWidget#segment {background:#151518;border:1px solid #2b2b30;border-radius:9px;}
    QPushButton#segment,QPushButton#segmentOn {background:transparent;border:none;border-radius:7px;padding:0;}
    QPushButton#segment:hover {background:#232327;}
    QPushButton#segmentOn {background:%;}
    QPushButton#flat,QPushButton#section {background:transparent;border:none;padding:4px;color:#bfbfc5;}
    QPushButton#section {font-size:15px;font-weight:600;color:white;padding:0px;}
    QPushButton#flat:hover {background:#242427;color:white;}
    QLineEdit,QPlainTextEdit,QTextEdit,QListWidget,QTableWidget,QTreeWidget {background:#151518;border:1px solid #2b2b30;border-radius:9px;padding:7px;selection-background-color:%;selection-color:white;}
    QLineEdit {min-height:21px;padding:7px 10px;}
    QLineEdit#search {min-height:34px;padding:0;}
    QLineEdit:focus,QPlainTextEdit:focus {border-color:@;}
    QPlainTextEdit {font-family:monospace;}
    QCheckBox {spacing:8px;padding:4px;}
    QCheckBox::indicator {width:15px;height:15px;background:#141416;border:1px solid #626265;border-radius:4px;}
    QCheckBox::indicator:checked {background:@;border:1px solid @;image:url(!);}
    QWidget#sheet {background:#73000000;}
    QWidget#sheetSurface,QWidget#inspector {background:#141416;border-left:1px solid #333336;}
    QWidget#sheetBody,QWidget#actionsBody {background:#141416;}
    QWidget#actions,QWidget#command {background:#141416;border:1px solid #36363c;border-radius:12px;}
    QWidget#group {background:#1a1a1e;border:1px solid #28282d;border-radius:12px;}
    QLabel#sheetTitle {font-size:19px;font-weight:700;}
    QLabel#description {font-size:13px;color:#cccbd1;}
    QPushButton#actionRow {border:none;background:transparent;padding:0;}
    QPushButton#actionRow:hover,QPushButton#actionRow:focus {background:#303034;}
    QTreeView {background:#18181b;border:1px solid #333337;border-radius:7px;padding:5px;}
    QTreeView::item {height:31px;}
    QTreeView::item:selected {background:%;color:white;}
    QTreeView::item:hover {background:#29292e;}
    QPushButton#railItem,QPushButton#railOn,QPushButton#railLaunch,QPushButton#railMore,QPushButton#railPlain {
        padding:0;border:1px solid transparent;background:transparent;border-radius:9px;}
    QPushButton#railToggle {padding:0;border:none;background:transparent;}
    QPushButton#railItem:hover,QPushButton#railPlain:hover {background:#1e1e22;}
    QPushButton#railOn {background:%;}
    QPushButton#railPlain,QPushButton#railPlain:disabled {border-color:#2b2b30;background:#17171a;}
    QPushButton#railLaunch,QPushButton#railMore {background:@;}
    QPushButton#railLaunch:hover,QPushButton#railMore:hover {background:^;}
    QPushButton#railLaunch[split="true"] {border-top-right-radius:0;border-bottom-right-radius:0;}
    QPushButton#railMore {border-top-left-radius:0;border-bottom-left-radius:0;}
    QPushButton#railItem:focus,QPushButton#railOn:focus {border-color:~;}
    QPushButton#railItem QLabel {color:#cdccd0;}
    QPushButton#railOn QLabel {color:#ffffff;font-weight:600;}
    QPushButton#railLaunch QLabel {color:&;font-weight:650;}
    QPushButton#railPlain QLabel {font-weight:550;}
    QPushButton#railLive {padding:0;border:1px solid #2f6b4f;background:#12231b;border-radius:9px;}
    QPushButton#railWait {padding:0;border:1px solid ~;background:%;border-radius:9px;}
    QPushButton#railLive QLabel,QPushButton#railWait QLabel {font-weight:600;}
    QPushButton#railLive QLabel#gameDetail {color:#9fd9bd;font-size:11px;font-weight:400;}
    QPushButton#railWait QLabel#gameDetail {color:#c9c7c6;font-size:11px;font-weight:400;}
        QScrollBar:vertical {background:transparent;width:9px;}
    QScrollBar::handle:vertical {background:#434348;min-height:35px;border-radius:4px;}
    QScrollBar::sub-line:vertical,QScrollBar::add-line:vertical {height:0;}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
    QScrollBar:horizontal {background:transparent;height:9px;}
    QScrollBar::handle:horizontal {background:#434348;min-width:35px;border-radius:4px;}
    QScrollBar::sub-line:horizontal,QScrollBar::add-line:horizontal {width:0;}
    QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {background:transparent;}
    QMenu {background:#1b1b1f;border:1px solid #36363c;padding:5px;}
    QMenu::item {padding:7px 22px;border-radius:6px;}
    QMenu::item:selected {background:#303034;}
    QMenu::separator {height:1px;background:#2b2b30;margin:4px;}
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
    for grey, dark in BLACK.items() if black else ():
        sheet = sheet.replace(grey, dark)
    QApplication.instance().setStyleSheet(sheet)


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
        b.setMinimumHeight(36)
    if key:
        b.setIcon(
            icon(
                key,
                INK
                if style == "primary"
                else ACCENT
                if style in ("selected", "chipOn", "segmentOn")
                else "#ff9485"
                if style == "danger"
                else "#d3d2d6",
            )
        )
    b.setIconSize(QSize(18, 18))
    if not s:
        b.setFixedSize(36, 36)
        b.setStyleSheet("QPushButton {padding:0;}")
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


class Search(QLineEdit):
    """A search field with its icon and clear button centred inside the frame."""

    def __init__(self, text="", hint=""):
        super().__init__(text)
        self.setObjectName("search")
        self.setFixedHeight(36)
        self.setTextMargins(37, 0, 32, 0)
        self.setPlaceholderText(hint)
        self.glass = glyph("search", "#8e8d94", 16)
        self.glass.setParent(self)
        self.wipe = btn("", self.clear, "close", "flat", "Clear search")
        self.wipe.setParent(self)
        self.wipe.setFixedSize(24, 24)
        self.wipe.setIconSize(QSize(14, 14))
        self.wipe.setFocusPolicy(Qt.NoFocus)
        self.wipe.setVisible(bool(text))
        self.textChanged.connect(lambda value: self.wipe.setVisible(bool(value)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.glass.move(12, (self.height() - self.glass.height()) // 2)
        self.wipe.move(self.width() - 30, (self.height() - 24) // 2)


def segment(items):
    """Joined icon buttons for choices where one is always active."""
    frame = QWidget()
    frame.setObjectName("segment")
    frame.setAttribute(Qt.WA_StyledBackground)
    frame.setFixedHeight(36)
    layout = box(QHBoxLayout, frame, 3, 2)
    for key, tip, on, fn in items:
        b = btn("", fn, key, "segmentOn" if on else "segment", tip)
        b.setMinimumHeight(0)
        b.setFixedSize(32, 28)
        b.setIconSize(QSize(16, 16))
        layout.addWidget(b)
    return frame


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
        path = ui.thumbs.get(info, ui.lib.pref("thumbnails"))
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
                datetime.fromtimestamp(lib.folders[n].stat().st_mtime).astimezone().strftime(lib.pref("date"))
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
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)
        p.setClipPath(path)
        p.fillPath(path, QColor("#1f1f23" if self.underMouse() else SURFACE))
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
        icon("more", "#fff").paint(p, w - 32, my + 4, 18, 18)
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
        room = w - x - right - 20 if self.compact else w - 91
        facts = self.tag + ("   ·   " + v if v else "")
        small = QFont("Noto Sans")
        small.setPixelSize(12)
        if v and QFontMetrics(small).horizontalAdvance(facts) > room:
            facts = v  # The version matters more than the category on a narrow card.
        text(
            x + 20,
            h - 35,
            room,
            24,
            facts,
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
                else "#4a4a51"
                if self.underMouse()
                else "#26262b"
            )
        )
        p.drawPath(path)
        p.end()


PAGE_MARGIN = 24


class Number(QSpinBox):
    """A number field that leaves the mouse wheel to the page around it."""

    def wheelEvent(self, event):
        event.ignore()


# Narrowest card in a small and a wide window, then the lowest and highest card.
CARD_SIZES = {"Small": (164, 176, 142, 190), "Medium": (206, 228, 158, 218), "Large": (290, 330, 200, 320)}


class Tiles(QWidget):
    def __init__(self, cards, compact, size="Medium"):
        super().__init__()
        self.size_limits = CARD_SIZES[size]
        self.cards = cards
        self.compact = compact
        self.grid = box(QGridLayout, self, space=14)
        self.cols = 0
        self.arrange(950)

    def resizeEvent(self, event):
        self.arrange(self.stable_width())

    def stable_width(self):
        """The width does not depend on the scroll bar. Otherwise the bar changes the card height, which
        changes whether the bar is needed, without end."""
        parent = self.parentWidget()
        while parent and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        return parent.width() - 2 * PAGE_MARGIN if parent else self.width()

    def arrange(self, width):
        narrow, wide, low, high = self.size_limits
        cols = 1 if self.compact else max(1, (width + 14) // (narrow if width < 720 else wide))
        if cols != self.cols:
            for i in range(max(cols, self.cols)):
                self.grid.setColumnStretch(i, int(i < cols))
            for i, c in enumerate(self.cards):
                self.grid.addWidget(c, i // cols, i % cols)
            self.cols = cols
        h = 70 if self.compact else min(high, max(low, int(((width + 14) / cols - 14) * 0.465) + 71))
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
        p.setOpacity(1 if self.isEnabled() else 0.4)
        p.setBrush(QColor(ACCENT if self.isChecked() else "#48484e"))
        p.drawRoundedRect(2, 3, 44, 24, 12, 12)
        p.setBrush(QColor("white"))
        p.drawEllipse(25 if self.isChecked() else 5, 6, 18, 18)
        if self.hasFocus():
            p.setPen(QColor(ACCENT))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(0, 1, 47, 28, 14, 14)
        p.end()
