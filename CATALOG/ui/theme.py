"""Colours, type and icons. Every widget takes its look from here."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QWidget

# The resting look: black and pink. follow() moves these towards the colour of the selected album.
_REST = dict(INK="#000000",        # window
             PANEL="#120f15",      # strips, dialogs, every other table row
             RAISED="#1f1a24",     # fields and hover
             LINE="#3a3141",       # borders and selected rows
             MUTED="#cdc3d1", LABEL="#ffb3c7", ON_LABEL="#2b1022")      # accent, and text on it
INK, PANEL, RAISED, LINE = _REST["INK"], _REST["PANEL"], _REST["RAISED"], _REST["LINE"]
MUTED, LABEL, ON_LABEL = _REST["MUTED"], _REST["LABEL"], _REST["ON_LABEL"]
TEXT = "#f6f2f7"
ALERT = "#ff9b85"
GOOD = "#9ed9b4"
FAINT = "#938a99"      # disabled
DARK = "#141014"       # text and icons on white
# Glass: laid over the glow, so they are see-through. Menus and dialogs float above it and stay solid.
GLASS, GLASS_HOVER, EDGE = "rgba(255,255,255,24)", "rgba(255,255,255,44)", "rgba(255,255,255,48)"
SHADE = "rgba(0,0,0,92)"          # behind lists, so small text stays easy to read

ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()
FAMILIES = ["Century Gothic", "Segoe UI"]      # Segoe UI has the letters Century Gothic lacks, such as Arabic


SCALES = {"small": .9, "normal": 1.0, "large": 1.16}
_scale = 1.0
_resized = False           # the text size was changed since the start


def set_text_size(name: str) -> None:
    global _scale
    _scale = SCALES.get(name, 1.0)


def px(size: int) -> int:
    """A length that grows and shrinks with the text."""
    return round(size * _scale)


def heading(size: int, weight=QFont.Weight.Bold) -> QFont:
    font = QFont(FAMILIES)
    font.setPixelSize(px(size))
    font.setWeight(weight)
    return font


def body(size: int, weight=QFont.Weight.Normal) -> QFont:
    font = QFont(FAMILIES)
    font.setPixelSize(px(size))
    font.setWeight(weight)
    return font


_ICONS = {
    "dashboard": '<path d="M4 4v16M8 4v16M12 4v16M16 4l4 15.500"/>',
    "library": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "artists": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.500 3.500-7 8-7s8 2.500 8 7"/>',
    "albums": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.500"/>',
    "metadata": '<path d="M4 20l1-5L16 4l4 4L9 19zM13.500 6.500l4 4"/>',
    "duplicates": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V4H4v12h4"/>',
    "lyrics": '<path d="M5 6h14M5 10h9M5 14h14M5 18h7"/>',
    "artwork": '<rect x="4" y="4" width="16" height="16" rx="2"/><circle cx="9" cy="9" r="1.500"/><path d="M4 17l5-5 4 4 3-3 4 4"/>',
    "spotify": '<path d="M4 6h10M4 11h10M4 16h6"/><path d="M14 16l3 3 4-6"/>',
    "organizer": '<path d="M3 6h6l2 2h10v11H3z"/>',
    "export": '<rect x="6" y="3" width="12" height="18" rx="2"/><path d="M9 6h6v5H9z"/><circle cx="12" cy="16" r="2"/>',
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M15.500 15.500L20 20"/>',
    "star": '<path d="M12 4l2.500 5.200 5.500.8-4 4 1 5.700-5-2.700-5 2.700 1-5.700-4-4 5.500-.8z"/>',
    "back": '<path d="M14 6l-6 6 6 6"/>',
    "play": '<path d="M8 5l11 7-11 7z"/>',
    "pause": '<path d="M8 5v14M16 5v14"/>',
    "next": '<path d="M6 6l9 6-9 6zM18 6v12"/>',
    "previous": '<path d="M18 6l-9 6 9 6zM6 6v12"/>',
    "shuffle": '<path d="M4 7h3l9 10h4M4 17h3l3-3.300M13 10.300L16 7h4M18 5l2 2-2 2M18 15l2 2-2 2"/>',
    "repeat": '<path d="M5 11V9a2 2 0 0 1 2-2h11M16 4.500L18.500 7 16 9.500M19 13v2a2 2 0 0 1-2 2H6M8 14.500L5.500 17 8 19.500"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "sound": '<path d="M4 10v4h4l5 4V6l-5 4zM16.500 9a4 4 0 0 1 0 6"/>',
    "grid": '<rect x="4" y="4" width="7" height="7"/><rect x="13" y="4" width="7" height="7"/><rect x="4" y="13" width="7" height="7"/><rect x="13" y="13" width="7" height="7"/>',
}


@lru_cache(maxsize=128)
def pixmap(name: str, color: str = TEXT, size: int = 20, fill: bool = False) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{color if fill else "none"}" '
           f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
           f'{_ICONS[name]}</svg>')
    image = QPixmap(QSize(size * 2, size * 2))
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    image.setDevicePixelRatio(2)
    return image


def icon(name: str, color: str = TEXT, active: str | None = None) -> QIcon:
    result = QIcon(pixmap(name, color))
    result.addPixmap(pixmap(name, active or color), QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(pixmap(name, FAINT), QIcon.Mode.Disabled, QIcon.State.Off)
    return result


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    image = QPixmap(128, 128)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for color, radius in (("#1f1a24", 62), (_REST["LABEL"], 28), ("#1f1a24", 7)):
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(64 - radius, 64 - radius, radius * 2, radius * 2))
    painter.end()
    return QIcon(image)


def contrast(first: QColor | str, second: QColor | str) -> float:
    """How well two colours can be told apart, from 1 to 21. Text needs 4.5."""
    def light(color):
        parts = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in QColor(color).getRgbF()[:3]]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
    low, high = sorted((light(first), light(second)))
    return (high + .05) / (low + .05)


def shades(color: str | None, exact: bool = False) -> dict[str, str]:
    """The whole look derived from one colour. Greyish covers keep the resting pink; a grey you picked yourself (exact) stays grey."""
    source = QColor(color) if color else QColor()
    if exact and source.isValid() and source.hslSaturationF() < .14:
        make = lambda l: QColor.fromHslF(0, 0, l).name()
        return dict(INK=make(.04), PANEL=make(.08), RAISED=make(.13), LINE=make(.23), MUTED=make(.82), LABEL=make(.86), ON_LABEL=make(.08))
    if not source.isValid() or not exact and (source.hslSaturationF() < .14 or not .06 < source.lightnessF() < .96):
        return dict(_REST)
    hue, strength = max(0.0, source.hslHueF()), source.hslSaturationF()
    make = lambda s, l: QColor.fromHslF(hue, s, l).name()
    return dict(INK=make(.5, .045), PANEL=make(.42, .085), RAISED=make(.34, .14), LINE=make(.3, .24),
                MUTED=make(.2, .82), LABEL=make(min(.95, max(.6, strength)), .8), ON_LABEL=make(.6, .1))


def follow(color: str | None, exact: bool = False) -> bool:
    """Take the look from an album colour, or go back to rest. False when nothing changes."""
    new = shades(color, exact)
    if all(globals()[name] == value for name, value in new.items()):
        return False
    globals().update(new)
    return True


def apply(app) -> None:
    app.setStyle("Fusion")
    app.setFont(body(13))
    for kind in ("QAbstractItemView", "QHeaderView", "QMenu", "QMessageBox", "QTipLabel"):      # Windows sets its own for these
        app.setFont(body(13), kind)
    paint(app)


def rows(table, height: int) -> None:
    """The height of a table's rows, which follows the text size."""
    table.setProperty("row", height)
    table.verticalHeader().setDefaultSectionSize(px(height))


def refit(app) -> None:
    """Give everything that is already on screen the new text size."""
    global _resized
    _resized = True
    apply(app)
    widgets = app.allWidgets()
    _letters(widgets)
    for widget in widgets:
        row = widget.property("row")
        if row:
            widget.verticalHeader().setDefaultSectionSize(px(row))


def _letters(widgets) -> None:
    for widget in widgets:
        size = widget.property("letters")
        if size and widget.font().pixelSize() != px(size):
            widget.setFont(heading(size) if widget.property("strong") else body(size))


def paint(target) -> None:
    """Give the app, or one part of it, the colours as they are now. A single page takes far less time than everything."""
    palette = QPalette()
    role = QPalette.ColorRole
    for name, color in ((role.Window, INK), (role.Base, INK), (role.AlternateBase, PANEL), (role.Button, RAISED),
                        (role.WindowText, TEXT), (role.Text, TEXT), (role.ButtonText, TEXT),
                        (role.Highlight, LABEL), (role.HighlightedText, ON_LABEL), (role.PlaceholderText, MUTED),
                        (role.ToolTipBase, RAISED), (role.ToolTipText, TEXT), (role.Link, LABEL)):
        palette.setColor(name, QColor(color))
    for name in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, name, QColor(FAINT))
    target.setPalette(palette)
    target.setStyleSheet(_style())
    if _resized and isinstance(target, QWidget):       # new colours make Qt go back to each label's first font
        _letters(target.findChildren(QLabel))


def _style() -> str:
    return f"""
QToolTip {{ background:{RAISED}; color:{TEXT}; border:1px solid {LINE}; padding:5px 7px; }}
QDialog {{ background:{PANEL}; }}
#panel {{ background:rgba(0,0,0,110); }}
#glass {{ background:{GLASS}; border:1px solid {EDGE}; border-radius:14px; }}
#muted {{ color:{MUTED}; }}
#alert {{ color:{ALERT}; }}
#notice {{ background:{SHADE}; border-left:3px solid {LABEL}; padding:10px 12px; }}
#toast {{ background:{TEXT}; color:#141014; padding:10px 16px; border-radius:4px; }}
QPushButton {{ background:{GLASS}; color:{TEXT}; border:1px solid {EDGE}; border-radius:16px; padding:7px 16px; }}
QPushButton:hover {{ background:{GLASS_HOVER}; }}
QPushButton:pressed {{ background:{EDGE}; }}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border:1px solid {LABEL}; }}
QPushButton:disabled {{ color:{FAINT}; background:transparent; }}
QPushButton:checked {{ color:{LABEL}; border-color:{LABEL}; }}
QPushButton#primary {{ background:{LABEL}; color:{ON_LABEL}; border-color:{LABEL}; font-weight:600; }}
QPushButton#primary:hover {{ background:{LABEL}; border-color:{TEXT}; }}
QPushButton#primary:disabled {{ background:{GLASS}; color:{FAINT}; border-color:{EDGE}; }}
QPushButton#nav {{ background:transparent; border:none; border-bottom:2px solid transparent; border-radius:0;
    padding:7px 2px; margin:0 9px; color:{MUTED}; font-size:{px(14)}px; }}
QPushButton#nav:hover {{ background:transparent; color:{TEXT}; }}
QPushButton#nav:checked {{ color:{TEXT}; border-bottom-color:{LABEL}; }}
QPushButton#nav:focus {{ color:{TEXT}; background:{GLASS}; }}
QPushButton#filter {{ background:transparent; padding:6px 13px; border-radius:14px; }}
QPushButton#filter:hover {{ background:{GLASS_HOVER}; }}
QPushButton#filter:checked {{ background:{LABEL}; color:{ON_LABEL}; border-color:{LABEL}; }}
QPushButton#filter:focus {{ border-color:{TEXT}; }}
QPushButton#tool {{ background:transparent; border:1px solid transparent; border-radius:17px; padding:0; }}
QPushButton#tool:hover {{ background:{GLASS_HOVER}; }}
QPushButton#tool:focus {{ border-color:{LABEL}; }}
QPushButton#play {{ background:#ffffff; border:2px solid #ffffff; border-radius:22px; padding:0; }}
QPushButton#play:hover, QPushButton#play:focus {{ background:#ffffff; border-color:{LABEL}; }}
QPushButton#white {{ background:#ffffff; color:{DARK}; border:2px solid #ffffff; font-weight:600; padding:7px 24px; }}
QPushButton#white:hover, QPushButton#white:focus {{ background:#ffffff; border-color:{LABEL}; }}
QPushButton#white:disabled {{ background:{GLASS}; color:{FAINT}; border-color:{EDGE}; }}
#popup {{ background:{RAISED}; border:1px solid {LINE}; }}
#picks::item {{ padding:6px 4px; }}
#picks::item:hover {{ background:{LINE}; }}
#picks::item:selected {{ background:{LINE}; color:{TEXT}; }}
QListView::indicator {{ width:14px; height:14px; border:1px solid {MUTED}; border-radius:3px; background:{INK}; }}
QListView::indicator:checked {{ background:{LABEL}; border-color:{LABEL}; image:url("{ASSETS}/tick.svg"); }}
QSlider::groove:horizontal {{ height:4px; background:rgba(255,255,255,60); border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:{TEXT}; border-radius:2px; }}
QSlider::handle:horizontal {{ background:{TEXT}; width:12px; height:12px; margin:-4px 0; border-radius:6px; }}
QPushButton#flat {{ background:transparent; border:1px solid transparent; }}
QPushButton#flat:hover {{ background:{GLASS_HOVER}; }}
QPushButton#flat:focus {{ border-color:{LABEL}; }}
QPushButton#letter {{ background:transparent; border:1px solid transparent; border-radius:4px; padding:4px 0; color:{MUTED}; }}
QPushButton#letter:disabled {{ color:rgba(255,255,255,60); }}
QPushButton#letter:hover, QPushButton#letter:focus {{ background:transparent; color:{TEXT}; border-color:{LABEL}; }}
#band {{ background:{SHADE}; border:1px solid {EDGE}; border-radius:12px; }}
#list::item {{ padding:9px 10px; }}
#list::item:selected {{ background:{EDGE}; color:{TEXT}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{ background:{GLASS}; border:1px solid {EDGE}; border-radius:8px; padding:7px 10px;
    selection-background-color:{LABEL}; selection-color:{ON_LABEL}; }}
QComboBox::drop-down {{ border:none; width:26px; }}
QComboBox::down-arrow {{ image:url("{ASSETS}/chevron.svg"); width:12px; height:12px; }}
QComboBox QAbstractItemView {{ background:{RAISED}; border:1px solid {LINE}; selection-background-color:{LINE};
    selection-color:{TEXT}; outline:0; }}
QListView, QTableView, QTreeView, QHeaderView, QMenu {{ font-family:"Century Gothic","Segoe UI"; font-size:{px(13)}px; }}
QListView, QTableView, QTreeView {{ background:transparent; border:none; outline:0;
    selection-background-color:transparent; selection-color:{TEXT}; }}
QTableView {{ background:{SHADE}; border-radius:10px; gridline-color:transparent; alternate-background-color:rgba(255,255,255,9); }}
#songs {{ background:transparent; }}
#songs::item {{ padding:0 8px 0 0; }}
QTableView::item {{ padding:0 8px; border:none; }}
QTableView::item:selected {{ background:{GLASS}; color:{TEXT}; }}
QTableView::indicator, QCheckBox::indicator {{ width:14px; height:14px; border:1px solid {MUTED}; border-radius:3px;
    background:{INK}; }}
QTableView::indicator:checked, QCheckBox::indicator:checked {{ background:{LABEL}; border-color:{LABEL};
    image:url("{ASSETS}/tick.svg"); }}
QHeaderView {{ background:transparent; }}
QHeaderView::section {{ text-align:left; background:transparent; color:{MUTED}; border:none; border-bottom:1px solid {EDGE}; padding:8px; }}
QAbstractScrollArea::corner {{ background:transparent; border:none; }}
QScrollArea, #page {{ background:transparent; border:none; }}
QScrollBar:vertical {{ width:12px; background:transparent; margin:0; }}
QScrollBar:horizontal {{ height:12px; background:transparent; margin:0; }}
QScrollBar::handle {{ background:rgba(255,255,255,70); border-radius:4px; margin:2px; min-height:32px; min-width:32px; }}
QScrollBar::handle:hover {{ background:rgba(255,255,255,130); }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
QProgressBar {{ background:rgba(255,255,255,50); border:none; border-radius:3px; height:6px; }}
QProgressBar::chunk {{ background:{LABEL}; border-radius:3px; }}
QSplitter::handle {{ background:{EDGE}; }}
QTabBar::tab {{ background:transparent; color:{MUTED}; padding:9px 4px; margin-right:22px; border-bottom:2px solid transparent; }}
QTabBar::tab:selected {{ color:{TEXT}; border-bottom-color:{LABEL}; }}
QTabBar::tab:hover {{ color:{TEXT}; }}
QMenu {{ background:{RAISED}; border:1px solid {LINE}; padding:4px; }}
QMenu::item {{ padding:7px 22px; }}
QMenu::item:selected {{ background:{LINE}; }}
"""
