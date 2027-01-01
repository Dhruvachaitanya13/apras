"""Colour, type and icons.

The palette comes from camera lenses: a petrol body, near-black glass, and the amber, rose and mint
reflections of anti-reflective coatings. Each coating colour has one job, shared by every surface:
amber means Apras is waiting on you, rose means it is thinking, mint means it can see or act.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

HERE = Path(__file__).parent
FAMILY = "Barlow"

AMBER, ROSE, MINT, ICE = "#F2A93B", "#E0648F", "#62C9A3", "#BFE3E8"
# Chart colours, in this order and never recycled. Each set was checked against its background for
# contrast and for the common kinds of colour blindness.
SERIES = {
    "dark": ("#2FA57F", "#C98312", "#D9578A", "#5B8DEF"),
    "light": ("#16855F", "#C27C00", "#C63B6E", "#3D6FD0"),
}


@dataclass(frozen=True)
class Theme:
    name: str
    body: str
    edge: str
    well: str
    raised: str
    line: str
    text: str
    muted: str
    primary: str  # filled button
    on_primary: str
    barrel: tuple[str, str, str]  # light, mid, dark metal


NIGHT = Theme(
    "dark", "#17343B", "#2B5059", "#10272D", "#214650", "#2D5059", "#ECF2EF", "#A8C1C2",
    "#DDEBE8", "#12292F", ("#3F646D", "#1F4048", "#0C2026"),
)  # fmt: skip
DAY = Theme(
    "light", "#E4EAE8", "#FFFFFF", "#F7F9F8", "#D2DDDB", "#BFCBC9", "#12292F", "#48605F",
    "#17343B", "#F2F6F5", ("#FFFFFF", "#CDD6D5", "#93A2A2"),
)  # fmt: skip


def resolve(choice: str) -> Theme:
    if choice == "system":
        app = QApplication.instance()
        scheme = app.styleHints().colorScheme() if isinstance(app, QApplication) else None
        return DAY if scheme == Qt.ColorScheme.Light else NIGHT
    return DAY if choice == "light" else NIGHT


def load_fonts() -> None:
    for path in sorted((HERE / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))
    QApplication.setFont(font(15))


def font(size: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    result = QFont(FAMILY)
    result.setPixelSize(round(size))
    result.setWeight(weight)
    return result


def mix(a: QColor | str, b: QColor | str, t: float) -> QColor:
    first, second, t = QColor(a), QColor(b), min(1.0, max(0.0, t))
    return QColor.fromRgbF(
        first.redF() + (second.redF() - first.redF()) * t,
        first.greenF() + (second.greenF() - first.greenF()) * t,
        first.blueF() + (second.blueF() - first.blueF()) * t,
    )


def alpha(color: QColor | str, value: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(min(1.0, max(0.0, value)))
    return result


@lru_cache(maxsize=256)
def icon_pixmap(name: str, color: str, size: int, ratio: float) -> QPixmap:
    source = (HERE / "icons" / f"{name}.svg").read_text("utf-8").replace("currentColor", color)
    if name == "square":
        source = source.replace('fill="none"', f'fill="{color}"')
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(source.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def draw_icon(painter: QPainter, name: str, color: str, box: QRectF) -> None:
    device = painter.device()
    ratio = device.devicePixelRatioF() if device is not None else 1.0
    pixmap = icon_pixmap(name, QColor(color).name(), round(box.width()), ratio)
    painter.drawPixmap(box.topLeft(), pixmap)


def icon(name: str, color: str, size: int = 18) -> QIcon:
    result = QIcon()
    for ratio in (1.0, 2.0):
        result.addPixmap(icon_pixmap(name, QColor(color).name(), size, ratio))
    return result


def stylesheet(t: Theme) -> str:
    return f"""
    * {{ color: {t.text}; }}
    QToolTip {{ background: {t.text}; color: {t.body}; border: 0; padding: 5px 8px; }}
    #conversation, #conversation > QWidget, #conversation > QWidget > QWidget {{
        background: transparent; border: 0;
    }}
    QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
    QScrollBar::handle:vertical {{
        background: {t.line}; border-radius: 3px; min-height: 32px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {t.muted}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        height: 0; background: transparent;
    }}
    QMenu {{ background: {t.body}; border: 1px solid {t.line}; padding: 6px; }}
    QMenu::item {{ padding: 7px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {t.raised}; }}
    QMenu::item:disabled {{ color: {t.muted}; }}
    QMenu::separator {{ height: 1px; background: {t.line}; margin: 6px 8px; }}

    QPushButton {{
        background: {t.raised}; border: 1px solid transparent; border-radius: 9px;
        padding: 7px 14px; font-weight: 500;
    }}
    QPushButton:hover {{ border-color: {t.muted}; }}
    QPushButton:focus {{ border-color: {t.text}; }}
    QPushButton:disabled {{ color: {t.muted}; }}
    QPushButton[primary="true"] {{ background: {t.primary}; color: {t.on_primary}; }}
    QPushButton[quiet="true"] {{ background: transparent; border-color: {t.line}; }}

    QLineEdit, QComboBox, QSpinBox {{
        background: {t.well}; border: 1px solid {t.line}; border-radius: 9px; padding: 7px 10px;
        selection-background-color: {MINT}; selection-color: #0B1D22;
    }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {t.muted}; }}
    QComboBox::drop-down {{ border: 0; width: 26px; }}
    QComboBox::down-arrow {{
        image: url("{(HERE / "icons" / f"chevron-on-{t.name}.svg").as_posix()}");
        width: 16px; height: 16px;
    }}
    QComboBox QAbstractItemView {{
        background: {t.body}; border: 1px solid {t.line}; padding: 4px;
        selection-background-color: {t.raised}; selection-color: {t.text};
    }}
    QSlider::groove:horizontal {{ height: 4px; background: {t.line}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {t.muted}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: {t.text};
    }}
    QLabel[muted="true"] {{ color: {t.muted}; }}
    """
