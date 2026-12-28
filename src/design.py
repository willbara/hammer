# SPDX-License-Identifier: GPL-3.0-or-later
import re
from functools import lru_cache
from html import escape
from math import ceil
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QClipboard,
    QColor,
    QDrag,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,  # noqa: F401 - used through this module
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from icons import ICONS
from thumbs import source

ASSETS = Path(__file__).parent / "assets"
ACCENT = "#ff8138"
MOD_MIME = "application/x-hammer-mod"
INK = "#100e0c"
MUTED = "#aba9a8"
SURFACE = "#151518"
# Status colours. Orange is kept for actions and for what needs a look, so the rest can stay quiet.
QUIET = "#9c9ba3"
GOOD = "#73d6a4"
BAD = "#ff6f61"
# Icons that carry a status on their own, wherever a row uses them.
TONES = {"check": "good", "issues": "warn", "updates": "warn", "bug": "bad"}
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
    return svg_icon(svg, ICON_SIZES)


def svg_icon(svg, sizes):
    renderer = QSvgRenderer(svg.encode())
    result = QIcon()
    for size in sizes:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        renderer.render(p)
        p.end()
        result.addPixmap(pm)
    return result


def tone(name, key=""):
    """The colour for a status: good, warn, bad, or quiet when the row has none. Accent only marks a row."""
    name = name or TONES.get(key, "")
    return {"good": GOOD, "warn": ACCENT, "bad": BAD, "accent": ACCENT}.get(name, QUIET)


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
    QLabel#label {color:#c9c8ce;font-weight:600;font-size:13px;}
    QLabel#badge {color:@;background:%;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:600;}
    QLabel#badgeBad {color:#ff8a7e;background:#2eff6f61;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:600;}
    QLabel#badgeQuiet {color:#c9c8ce;background:#222226;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:600;}
    QLabel#brand {font-size:19px;font-weight:800;letter-spacing:-0.3px;}
    QPushButton,QToolButton,QComboBox,QSpinBox {background:#1b1b1f;border:1px solid #2b2b30;padding:7px 12px;border-radius:9px;font-weight:500;}
    QPushButton:hover,QComboBox:hover {background:#26262b;border-color:#404047;}
    QPushButton:pressed {background:#353538;}
    QPushButton:focus,QComboBox:focus {border-color:@;}
    QPushButton:disabled {color:#727278;background:#17171a;}
    QPushButton#primary {background:@;color:&;border-color:@;font-weight:650;}
    QPushButton#primary:hover {background:^;}
    QPushButton#primary:focus {border-color:#ffffff;}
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
    QPushButton#railStop {border:1px solid #2f6b4f;background:#173326;border-radius:8px;padding:0;}
    QPushButton#railStop:hover {background:#21503a;}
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


def breakable(s):
    """Let very long words, such as some folder names, break onto the next line instead of widening the page."""
    return re.sub(r"\S{28,}", lambda m: re.sub(r"(.{14})(?=.)", "\\1\u200b", m[0]), str(s))


def rich(head, detail):
    """One label with a main part and a quieter one after it."""
    w = label("", "", True)
    w.setTextFormat(Qt.RichText)
    w.setText(
        f"{escape(head)}<span style='color:{MUTED};font-size:12px;font-weight:400'>&nbsp;&nbsp; {escape(detail)}</span>"
        if detail
        else escape(head)
    )
    w.setProperty("plain", f"{head} {detail}".strip())
    return w


def split(text):
    """A notice as its main part and the rest. Notices and the activity log keep them apart with dots."""
    head, *rest = re.split(r" +· +", text)
    return head, ". ".join(rest)


def badge(text, style="badge"):
    w = label(text, style)
    w.setFixedHeight(24)
    w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return w


def facts(pairs):
    """Short facts side by side, each below its name."""
    w = QWidget()
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
    grid = box(QGridLayout, w)
    grid.setHorizontalSpacing(18)
    grid.setVerticalSpacing(3)
    for i, (name, value) in enumerate(p for p in pairs if p[1]):
        grid.addWidget(label(name, "muted"), 0, i)
        grid.addWidget(label(value, "", True), 1, i, Qt.AlignTop)
        grid.setColumnStretch(i, 1)
    return w


class Columns(QStyledItemDelegate):
    """List rows with a quieter second text, at the right or below."""

    ROLE = Qt.UserRole + 7

    def __init__(self, parent, below=False):
        super().__init__(parent)
        self.below = below
        parent.setItemDelegate(self)

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if self.below and index.data(self.ROLE):
            size.setHeight(54)
        return size

    def paint(self, p, option, index):
        detail = index.data(self.ROLE)
        if not detail:
            return super().paint(p, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style()
        area = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget).adjusted(4, 0, -12, 0)
        title, opt.text = opt.text, ""
        style.drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        small = QFont(opt.font)
        small.setPixelSize(12)
        p.save()
        if self.below:
            middle = option.rect.center().y()
            top = QRect(area.left(), middle - 20, area.width(), 20)
            bottom = top.translated(0, 21)
            side = Qt.AlignLeft
        else:
            width = min(QFontMetrics(small).horizontalAdvance(detail) + 4, area.width() // 2)
            top, bottom = area.adjusted(0, 0, -width - 12, 0), area.adjusted(area.width() - width, 0, 0, 0)
            side = Qt.AlignRight
        p.setFont(opt.font)
        colour = index.data(Qt.ForegroundRole)
        p.setPen(colour.color() if colour else QColor("#f3f2f1"))
        p.drawText(
            top, Qt.AlignLeft | Qt.AlignVCenter, opt.fontMetrics.elidedText(title, Qt.ElideRight, top.width())
        )
        p.setFont(small)
        p.setPen(QColor(MUTED))
        p.drawText(
            bottom,
            side | Qt.AlignVCenter,
            QFontMetrics(small).elidedText(detail, Qt.ElideRight, bottom.width()),
        )
        p.restore()


class Heading(QPushButton):
    """The name of a group, which folds it. Shortens to the available width."""

    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def minimumSizeHint(self):
        full = super().minimumSizeHint()
        return QSize(min(90, full.width()), full.height())

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        room = self.width() - self.iconSize().width() - 4
        option.text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, room, Qt.TextShowMnemonic)
        self.setToolTip("" if option.text == self.text() else self.text().strip().replace("&&", "&"))
        QStylePainter(self).drawControl(QStyle.CE_PushButton, option)


def btn(s, fn=None, key="", style="", tip=""):
    kind = Heading if style == "section" else QPushButton
    b = kind(("  " if key and s else "") + s.replace("&", "&&"))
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


class Value(QLabel):
    """Text to select, such as a folder name. Long words break, but are copied in one piece."""

    def __init__(self, text):
        super().__init__(breakable(text))
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)

    def copy(self, mode=QClipboard.Clipboard):
        if text := self.selectedText().replace("\u200b", ""):
            QApplication.clipboard().setText(text, mode)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            self.copy()
        else:
            super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if QApplication.clipboard().supportsSelection():
            self.copy(QClipboard.Selection)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.addAction("Copy", self.copy).setEnabled(self.hasSelectedText())
        menu.addAction("Select all", lambda: self.setSelection(0, len(self.text())))
        menu.popup(event.globalPos())


class Folding(QLabel):
    """One line of text that takes a second one when it runs out of space."""

    def __init__(self, text, style="head"):
        super().__init__(text)
        self.setObjectName(style)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

    def sizeHint(self):
        self.ensurePolished()
        width = self.fontMetrics().horizontalAdvance(self.text()) + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        full = self.sizeHint()
        return QSize(int(full.width() * 0.5), full.height())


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
        self.message = rich("", "")
        self.notice = ""
        self.cancel = btn("Cancel", cancel, "close", "flat")
        self.action = btn("Undo", lambda: self.answer(), "undo", "flat")
        self.answer = lambda: None
        layout = box(QHBoxLayout, self, (22, 6, 16, 6))
        layout.addWidget(self.message, 1)
        layout.addWidget(self.action)
        layout.addWidget(self.cancel)
        self.action.hide()
        self.cancel.hide()

    def text(self):
        return self.notice

    def offer(self, fn):
        """Show Undo beside the notice, or hide it again."""
        self.answer = fn or (lambda: None)
        self.action.setVisible(bool(fn))

    def setText(self, text):
        self.notice = text
        self.message.setText(rich(*split(text)).text())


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


def artwork(ui, n, info, target=None):
    path = ui.lib.root / "covers" / (n + ".jpg")
    if not path.is_file():
        path = ui.thumbs.get(info, ui.lib.pref("thumbnails"))
    if path:
        pm = QPixmap(str(path)) if target is None else ui.thumbs.card_pixmap(path, target)
        if not pm.isNull():
            return pm
    return pattern()


class Card(QPushButton):
    def __init__(self, ui, n, position, compact=False):
        super().__init__()
        self.ui, self.n, self.compact = ui, n, compact
        lib = ui.lib
        self.art = None
        self.art_size = None
        self.press = None
        self.drop = None
        ui.thumbs.ready.connect(self.thumbnail)
        self.name = lib.title(n)
        self.setAccessibleName(self.name)
        self.tag = lib.category(n)
        if compact:
            from datetime import datetime

            self.author = lib.info(n).get("author") or "Local mod"
            self.note = lib.info(n).get("notes") or n
            when = lib.modified(n)
            self.date = datetime.fromtimestamp(when).astimezone().strftime(lib.pref("date")) if when else ""
        self.pos = position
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
            self.art = None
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

    def mousePressEvent(self, event):
        self.press = event.position().toPoint() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self.press is not None
            and event.buttons() & Qt.LeftButton
            and (event.position().toPoint() - self.press).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            press, self.press = self.press, None
            if self.release_area(press) == "detail":
                return self.drag(press)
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

    def drag(self, press):
        """Carry this card to a new place in the load order. Tiles decides where it lands."""
        if self.ui.sort != "Load order":
            return self.ui.hint("Sort by load order to drag mods into a new position")
        self.setDown(False)
        data = QMimeData()
        data.setData(MOD_MIME, self.n.encode())
        scale = min(1.0, 220 / max(1, self.width()))
        grab = self.grab()
        image = grab.scaled(grab.size() * scale, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        ghost = QPixmap(image.size())
        ghost.setDevicePixelRatio(image.devicePixelRatio())
        ghost.fill(Qt.transparent)
        p = QPainter(ghost)
        p.setOpacity(0.85)
        p.drawPixmap(0, 0, image)
        p.end()
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(ghost)
        drag.setHotSpot(QPoint(int(press.x() * scale), int(press.y() * scale)))
        faded = QGraphicsOpacityEffect(self)
        faded.setOpacity(0.35)
        self.setGraphicsEffect(faded)
        self.drop = None
        drag.exec(Qt.MoveAction)
        self.setGraphicsEffect(None)
        if self.drop:
            # After exec returns, so the page rebuild cannot delete this card mid-drag.
            self.ui.move_mod(self.n, *self.drop)

    def mouseReleaseEvent(self, event):
        self.press = None
        if event.button() != Qt.LeftButton or not self.rect().contains(event.position().toPoint()):
            return super().mouseReleaseEvent(event)
        if event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier):
            self.setDown(False)
            return self.ui.pick_more(self.n, bool(event.modifiers() & Qt.ShiftModifier))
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
        # Reuse one decode across small resizes, rounding up in physical pixels.
        dpr = self.devicePixelRatioF()
        target = QSize(64 * ceil(thumb.width() * dpr / 64), 64 * ceil(thumb.height() * dpr / 64))
        if self.art is None or self.art_size != target:
            # Release the card's reference before allocating the replacement.
            self.art = None
            self.art = artwork(self.ui, self.n, self.ui.lib.info(self.n), target)
            self.art_size = target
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

        # The position only means something while the cards follow the load order.
        numbered = self.ui.selecting or self.ui.sort == "Load order"
        if numbered:
            pill(10, 10, 30, 22, ACCENT if picked else "#da0c0c0f")
            text(
                10,
                10,
                30,
                22,
                "✓" if picked else "□" if self.ui.selecting else f"{self.pos:02}",
                11,
                INK if picked else "#c9c8ce",
                600,
                Qt.AlignCenter,
            )
        if self.mark:
            mx = 44 if numbered else 10
            pill(mx, 10, 52, 22, "#ea141416")
            text(mx, 10, 52, 22, self.mark, 10, ACCENT, 600, Qt.AlignCenter)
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
        v = self.ui.lib.version(self.n)
        room = w - x - right if self.compact else w - 71
        small = QFont("Noto Sans")
        small.setPixelSize(12)
        left = x
        metrics = QFontMetrics(small)
        # The version matters more than the category: a long version shortens the category, so both keep their place.
        natural = metrics.horizontalAdvance(self.tag) + 34
        free = room - (metrics.horizontalAdvance(v) + 4 if v else 0)
        if self.tag and (natural <= free or free >= 68):
            tag = min(natural, free)
            icon("tag", MUTED).paint(p, x, h - 30, 14, 14)
            # A little spare width, so a name that fits is never shortened by rounding.
            text(left + 20, h - 35, tag - 34 + (8 if natural <= free else 0), 24, self.tag, 12, MUTED, 400)
            left, room = left + tag, room - tag
        if v:
            text(left, h - 35, room, 24, v, 12, "#dedee2", 400)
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


class DropMarker(QWidget):
    """The bar that shows where a dragged mod will land."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawRoundedRect(QRectF(self.rect()), 2, 2)


class Tiles(QWidget):
    def __init__(self, cards, compact, size="Medium"):
        super().__init__()
        self.size_limits = CARD_SIZES[size]
        self.cards = cards
        self.compact = compact
        self.grid = box(QGridLayout, self, space=14)
        self.cols = 0
        self.arrange(950)
        self.setAcceptDrops(True)
        self.marker = DropMarker(self)
        self.view_pos = QPoint()
        self.source = None
        self.scroller = QTimer(self)
        self.scroller.setInterval(16)
        self.scroller.timeout.connect(self.autoscroll)

    def resizeEvent(self, event):
        self.arrange(self.stable_width())

    def area(self):
        parent = self.parentWidget()
        while parent and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        return parent

    def stable_width(self):
        """The width does not depend on the scroll bar. Otherwise the bar changes the card height, which
        changes whether the bar is needed, without end."""
        parent = self.area()
        return parent.width() - 2 * PAGE_MARGIN if parent else self.width()

    def drop_spot(self, pos):
        """The card nearest to pos, and whether a dragged card lands after it."""

        def distance(c):
            g = c.geometry()
            dx = max(g.left() - pos.x(), 0, pos.x() - g.right())
            dy = max(g.top() - pos.y(), 0, pos.y() - g.bottom())
            return dx * dx + dy * dy

        card = min(self.cards, key=distance)
        centre = card.geometry().center()
        return card, (pos.y() > centre.y()) if self.compact else (pos.x() > centre.x())

    def dragged(self, event):
        source = event.source()
        if event.mimeData().hasFormat(MOD_MIME) and any(source is c for c in self.cards):
            return source
        return None

    def track(self, event):
        area = self.area()
        pos = event.position().toPoint()
        self.view_pos = self.mapTo(area.viewport(), pos) if area else pos
        self.source = self.dragged(event)
        self.show_marker(pos)

    def show_marker(self, pos):
        card, after = self.drop_spot(pos)
        if card is self.source:
            self.marker.hide()
            return
        g = card.geometry()
        if self.compact:
            y = g.bottom() + 6 if after else g.top() - 9
            self.marker.setGeometry(g.left(), max(0, min(y, self.height() - 4)), g.width(), 4)
        else:
            x = g.right() + 6 if after else g.left() - 9
            self.marker.setGeometry(max(0, min(x, self.width() - 4)), g.top(), 4, g.height())
        self.marker.raise_()
        self.marker.show()

    def autoscroll(self):
        """Scroll while a dragged card is held near the top or bottom of the page."""
        area = self.area()
        if not area:
            return
        y, height, edge = self.view_pos.y(), area.viewport().height(), 56
        step = (
            -int((edge - y) / 3 + 2)
            if y < edge
            else int((y - height + edge) / 3 + 2)
            if y > height - edge
            else 0
        )
        bar = area.verticalScrollBar()
        old = bar.value()
        bar.setValue(old + step)
        if bar.value() != old:
            self.show_marker(self.mapFrom(area.viewport(), self.view_pos))

    def dragEnterEvent(self, event):
        if not self.dragged(event):
            return event.ignore()
        event.acceptProposedAction()
        self.track(event)
        self.scroller.start()

    def dragMoveEvent(self, event):
        if not self.dragged(event):
            return event.ignore()
        event.acceptProposedAction()
        self.track(event)

    def dragLeaveEvent(self, event):
        self.marker.hide()
        self.scroller.stop()

    def dropEvent(self, event):
        self.marker.hide()
        self.scroller.stop()
        source = self.dragged(event)
        if not source:
            return event.ignore()
        card, after = self.drop_spot(event.position().toPoint())
        if card is not source:
            source.drop = card.n, after
        event.acceptProposedAction()

    def arrange(self, width):
        narrow, wide, low, high = self.size_limits
        cols = 1 if self.compact else max(1, (width + 14) // (narrow if width < 720 else wide))
        if cols != self.cols:
            for i in range(max(cols, self.cols)):
                self.grid.setColumnStretch(i, int(i < cols))
            for i, c in enumerate(self.cards):
                self.grid.addWidget(c, i // cols, i % cols)
            self.cols = cols
            # The layout leaves out the gaps of empty columns, which would make the cards of a short row wider.
            self.grid.setContentsMargins(0, 0, 14 * max(0, cols - len(self.cards)), 0)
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
