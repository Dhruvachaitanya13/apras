"""The panel: a camera body with the lens set into its lower right corner.

It is only as tall as what it holds. The lens never moves when the body grows or shrinks.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache

import numpy as np
from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
    QShowEvent,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from apras.features.shortcuts import Shortcut, matching
from apras.ui import mac
from apras.ui.conversation import Conversation
from apras.ui.lens import Lens, State
from apras.ui.slash import SlashList
from apras.ui.theme import AMBER, MINT, Theme, alpha, draw_icon, font, resolve, stylesheet

WIDTH = 468
LOWEST, TALLEST = 300, 720
SHADOW = 30
OVERHANG = 22  # how far the lens sits outside the body
GAP = 9
CORNER = 20


@lru_cache(maxsize=1)
def _grain() -> QPixmap:
    """A trace of texture, which also hides banding in the gradient under it."""
    size = 160
    noise = np.random.default_rng(7).integers(0, 7, (size, size), dtype=np.uint8)
    light = np.random.default_rng(8).integers(0, 2, (size, size), dtype=np.uint8) * 255
    # Premultiplied, so the colour channels are scaled by alpha.
    channel = (light.astype(np.uint16) * noise // 255).astype(np.uint8)
    pixels = np.dstack([channel, channel, channel, noise]).tobytes()
    image = QImage(pixels, size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied)
    pixmap = QPixmap.fromImage(image.copy())
    pixmap.setDevicePixelRatio(2)
    return pixmap


class SensorToggle(QAbstractButton):
    """A switch for something that listens, watches or speaks. A lit lamp means it is on."""

    def __init__(self, icon: str, name: str, tip: str):
        super().__init__()
        self._icon = icon
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setAccessibleName(name)
        self.setAccessibleDescription(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(32, 32)
        self.theme: Theme | None = None
        self.busy = False

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.theme is None:
            return
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(QPen(QColor(t.text), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
        lit = on or self.underMouse()
        p.setBrush(QColor(t.raised) if lit else Qt.BrushStyle.NoBrush)
        p.drawEllipse(box)
        draw_icon(p, self._icon, t.text if lit else t.muted, QRectF(8, 8, 16, 16))
        if on:
            p.setPen(QPen(QColor(t.well), 2))
            p.setBrush(QColor(AMBER if self.busy else MINT))
            p.drawEllipse(QPointF(25, 7), 4.4, 4.4)


class LookChip(QAbstractButton):
    """The app in front, and whether Apras may look at it without being told to.

    On: a question about the screen sends this window along with it, which is faster.
    Off: Apras only looks after the model asks to.
    """

    WIDEST = 128
    dropped = Signal()  # the circled part is no longer wanted

    def __init__(self) -> None:
        super().__init__()
        self._part = False
        self.setCheckable(True)
        self.setChecked(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme: Theme | None = None
        self._picture: QPixmap | None = None
        self._private = False
        self.setFont(font(14, QFont.Weight.Medium))
        self.toggled.connect(self._describe)
        self.show_app("", None, False)

    def show_app(self, name: str, picture: QPixmap | None, private: bool) -> None:
        self.setText(name)
        self._picture, self._private = picture, private
        self.setVisible(bool(name))
        self._describe()
        width = self.fontMetrics().horizontalAdvance(self._shown()) + 40
        self.setFixedSize(min(self.WIDEST, width), 32)
        self.update()

    def show_part(self, on: bool) -> None:
        """Say that only the part the user has circled will be sent."""
        if on == self._part:
            return
        self._part = on
        if on:
            self._before = (self.text(), self._picture, self._private)
            self.show_app("This part", None, False)
        else:
            self._part = False
            self.show_app(*self._before)

    _before: tuple[str, QPixmap | None, bool] = ("", None, False)

    def nextCheckState(self) -> None:
        if self._part:
            self.dropped.emit()
        else:
            super().nextCheckState()

    def _shown(self) -> str:
        room = self.WIDEST - 40
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, room)

    def _describe(self, *_: object) -> None:
        name = self.text() or "the window in front"
        if self._part:
            tip = "Only the part you circled is sent. Click to ask about the whole window again."
        elif self._private:
            tip = f"Apras never looks at {name}"
        elif self.isChecked():
            tip = f"Looks at {name} right away when you ask about the screen. Click to change."
        else:
            tip = f"Looks at {name} only when the answer needs it. Click to change."
        self.setToolTip(tip)
        self.setAccessibleName(tip)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.theme is None:
            return
        t = self.theme
        p = QPainter(self)
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        box = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        ready = (self.isChecked() or self._part) and not self._private
        edge = (
            AMBER
            if self._part
            else t.text
            if self.hasFocus()
            else (t.muted if self.underMouse() else t.line)
        )
        p.setPen(QPen(QColor(edge), 1.5 if self.hasFocus() else 1))
        p.setBrush(QColor(t.raised) if ready else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        spot = QRectF(8, 7, 18, 18)
        ink = t.text if ready else t.muted
        if self._picture is not None and not self._private:
            p.setOpacity(1.0 if ready else 0.5)
            p.drawPixmap(spot, self._picture, QRectF(self._picture.rect()))
            p.setOpacity(1.0)
        else:
            name = "lasso" if self._part else "eye" if ready else "eye-off"
            draw_icon(p, name, ink, QRectF(10, 8, 16, 16))
        p.setPen(QColor(ink))
        p.setFont(self.font())
        p.drawText(
            self.rect().adjusted(31, 0, -4, -1), Qt.AlignmentFlag.AlignVCenter, self._shown()
        )


class Wave(QWidget):
    """The last few seconds of the microphone, drawn where the words are about to appear."""

    BAR, STEP = 3.0, 6.0

    def __init__(self) -> None:
        super().__init__()
        self._levels: list[float] = []
        self.setAccessibleName("Microphone level")
        self.hide()

    def clear(self) -> None:
        self._levels = []

    def push(self, level: float) -> None:
        self._levels.append(min(1.0, max(0.0, level)))
        del self._levels[: -int(self.width() / self.STEP) - 1]
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        count = int(self.width() / self.STEP)
        levels = [0.0] * (count - len(self._levels)) + self._levels[-count:]
        for index, level in enumerate(levels):
            tall = 3 + (self.height() - 4) * level**0.7
            p.setBrush(alpha(AMBER, 0.35 + 0.65 * index / max(1, count - 1)))
            p.drawRoundedRect(
                QRectF(index * self.STEP, (self.height() - tall) / 2, self.BAR, tall),
                self.BAR / 2,
                self.BAR / 2,
            )


class IconButton(QAbstractButton):
    def __init__(self, icon: str, tip: str, size: int = 32, filled: bool = False):
        super().__init__()
        self._icon, self._filled = icon, filled
        self.setFixedSize(size, size)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme: Theme | None = None

    def set_icon(self, icon: str, tip: str) -> None:
        self._icon = icon
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.theme is None:
            return
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(t.text), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
        if self._filled and self.isEnabled():
            p.setBrush(QColor(t.primary))
        elif self.underMouse() or self.hasFocus():
            p.setBrush(QColor(t.raised))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(box)
        ink = t.on_primary if self._filled and self.isEnabled() else t.muted
        if self.underMouse() and not self._filled:
            ink = t.text
        size = self.width() * 0.53
        draw_icon(
            p,
            self._icon,
            ink,
            QRectF((self.width() - size) / 2, (self.width() - size) / 2, size, size),
        )


class Composer(QPlainTextEdit):
    submitted = Signal(str)
    escaped = Signal()
    height_changed = Signal()

    default = ""  # what Enter asks when nothing has been typed
    keys: Callable[[str], bool] = staticmethod(lambda name: False)  # who else wants arrows and Esc

    def __init__(self) -> None:
        super().__init__()
        self.slash: SlashList | None = None
        self.setFont(font(16))
        self.setTabChangesFocus(True)
        self.setAccessibleName("Message")
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setStyleSheet("background: transparent; border: 0;")
        self.textChanged.connect(self._fit)
        self._fit()

    def _fit(self) -> None:
        lines = 0
        block = self.document().firstBlock()
        while block.isValid():
            layout = block.layout()
            lines += max(1, layout.lineCount() if layout is not None else 1)
            block = block.next()
        height = min(4, max(1, lines)) * self.fontMetrics().lineSpacing() + 4
        if height != self.height():
            self.setFixedHeight(height)
            self.height_changed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        offered = self.slash.current if self.slash is not None else None
        if offered is not None and self.slash is not None:
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self.slash.step(-1 if key == Qt.Key.Key_Up else 1)
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                self.slash.chosen.emit(offered)
                return
            if key == Qt.Key.Key_Escape:
                self.clear()
                return
        name = {
            Qt.Key.Key_Escape: "escape", Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right",
        }.get(Qt.Key(event.key()))  # fmt: skip
        empty = not self.toPlainText()
        if name and (empty or name == "escape") and self.keys(name):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submit()
        elif event.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
        else:
            super().keyPressEvent(event)

    def submit(self) -> None:
        text = self.toPlainText().strip() or self.default
        if text:
            self.clear()
            self.submitted.emit(text)


class Panel(QWidget):
    submitted = Signal(str)
    new_requested = Signal()
    look_toggled = Signal(bool)
    stop_requested = Signal()
    dictate_requested = Signal()
    settings_requested = Signal()
    notes_requested = Signal(QPoint)
    menu_requested = Signal(QPoint)
    board_requested = Signal()
    pick_requested = Signal()
    part_dropped = Signal()
    opened = Signal()
    moved = Signal()

    PLACEHOLDER = "Ask about this window, or type /"

    def __init__(self, theme_choice: str = "system", reduce_motion: bool = False):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setWindowTitle("Apras")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.reduce_motion = reduce_motion
        self._choice = theme_choice
        self.theme = resolve(theme_choice)
        self.expanded = False
        self._busy = self._hearing = False
        self._reveal = 0.0
        self._snapshot: QPixmap | None = None
        self._height = self._goal = self._room = LOWEST
        self._grab_at: QPointF | None = None

        self.lens = Lens(148, self)
        self.lens.reduce_motion = reduce_motion
        self.lens.dragged.connect(self._drag)
        self.lens.dropped.connect(self._drop)
        self.lens.menu_requested.connect(lambda at: self.menu_requested.emit(at.toPoint()))

        self.body = QWidget(self)
        self.look_chip = LookChip()
        self.look_chip.clicked.connect(self.look_toggled)
        self.look_chip.dropped.connect(self.part_dropped)
        self.wake_toggle = SensorToggle("ear", "Wake word", "Listen for the wake word")
        self.hands_toggle = SensorToggle("hand", "Hands", "Scroll with a pinch gesture")
        self.voice_toggle = SensorToggle("volume-2", "Voice", "Read replies aloud")
        self.new_button = IconButton("square-pen", "New conversation")
        self.board_button = IconButton("presentation", "Whiteboard")
        self.slash_button = IconButton("square-slash", "Shortcuts")
        self.pick_button = IconButton("lasso", "Circle something to ask about it")
        self.pick_button.clicked.connect(self.pick_requested)
        self.own_shortcuts: dict[str, str] = {}
        self.notes_button = IconButton("sticky-note", "What Apras is remembering")
        self.settings_button = IconButton("settings", "Settings")
        self.close_button = IconButton("minus", "Close the panel")
        self.new_button.clicked.connect(self.new_requested)
        self.board_button.clicked.connect(self.board_requested)
        self.slash_button.clicked.connect(self._open_slash)
        self.notes_button.hide()
        self.notes_button.clicked.connect(
            lambda: self.notes_requested.emit(
                self.notes_button.mapToGlobal(QPoint(0, self.notes_button.height() + 4))
            )
        )
        self.settings_button.clicked.connect(self.settings_requested)
        self.close_button.clicked.connect(self.collapse)

        self.conversation = Conversation(self.theme)
        self.conversation.starter.connect(self.submitted)
        self.conversation.resized.connect(self._fit_soon)
        self.status = QLabel("Not looking")
        self.status.setFont(font(17, QFont.Weight.DemiBold))
        self.detail = QLabel("")
        self.detail.setFont(font(14))
        self.detail.setProperty("muted", True)
        self.composer = Composer()
        self.composer.setPlaceholderText(self.PLACEHOLDER)
        self.composer.submitted.connect(self.submitted)
        self.composer.escaped.connect(self._escape)
        self.composer.height_changed.connect(self._composer_grew)
        self.composer.textChanged.connect(self._update_send)
        self.composer.textChanged.connect(self._offer_shortcuts)
        self.wave = Wave()
        self.send_button = IconButton("mic", "Speak", 34, filled=True)
        self.send_button.clicked.connect(self._send_clicked)

        header = QHBoxLayout()
        header.setContentsMargins(12, 10, 12, 2)
        header.setSpacing(4)
        for button in (self.new_button, self.pick_button, self.board_button, self.slash_button):
            header.addWidget(button)
        header.addStretch(1)
        for button in (self.notes_button, self.settings_button, self.close_button):
            header.addWidget(button)
        self._top = QWidget(self.body)
        column = QVBoxLayout(self._top)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(header)
        column.addWidget(self.conversation, 1)
        for widget in (
            self.status, self.detail, self.composer, self.wave, self.look_chip, self.wake_toggle,
            self.hands_toggle, self.voice_toggle, self.send_button,
        ):  # fmt: skip
            widget.setParent(self.body)
        self.wave.hide()
        self.slash = SlashList(self.body)
        self.slash.chosen.connect(self._take_shortcut)
        self.composer.slash = self.slash

        self._animation = QVariantAnimation(self)
        self._animation.setDuration(260)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_reveal)
        self._animation.finished.connect(self._on_revealed)
        self._growth = QVariantAnimation(self)
        self._growth.setDuration(190)
        self._growth.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._growth.valueChanged.connect(self._on_growth)
        self._growth.finished.connect(self._on_grown)
        self._fitting = QTimer(self, singleShot=True, interval=0)
        self._fitting.timeout.connect(self._fit)

        self.apply_theme(theme_choice)
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda _: self.apply_theme(self._choice)
        )
        self.body.hide()
        self._place_default()

    # Geometry. The lens centre is the fixed point; the body opens up and to the left of it.

    @property
    def _lens_inset(self) -> float:
        return self.lens.radius - OVERHANG

    def _size(self) -> QSize:
        if self.expanded:
            extra = SHADOW + OVERHANG
            return QSize(WIDTH + SHADOW + extra, self._room + SHADOW + extra)
        return self.lens.size()

    def _lens_centre(self) -> QPointF:
        if self.expanded:
            return QPointF(
                SHADOW + WIDTH - self._lens_inset, SHADOW + self._room - self._lens_inset
            )
        return QPointF(self.lens.width() / 2, self.lens.height() / 2)

    def _apply_geometry(self, centre: QPointF) -> None:
        """Resize around a lens centre given in screen coordinates."""
        self._centre = QPointF(centre)
        size, inner = self._size(), self._lens_centre()
        self.setGeometry(
            QRect(
                round(centre.x() - inner.x()),
                round(centre.y() - inner.y()),
                size.width(),
                size.height(),
            )
        )
        self.lens.move(
            round(inner.x() - self.lens.width() / 2), round(inner.y() - self.lens.height() / 2)
        )
        self._lay_out()

    # Kept here rather than read back from pos(), which lags behind on X11 while the window
    # manager catches up, and would make the lens jump.
    _centre = QPointF()

    def screen_centre(self) -> QPointF:
        return QPointF(self._centre)

    def _place_default(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        margin = self.lens.radius + 26
        self._apply_geometry(QPointF(area.right() - margin, area.bottom() - margin))

    def _clamped(self, centre: QPointF) -> QPointF:
        """Keep the open body on screen, moving the lens if it has to."""
        screen = QGuiApplication.screenAt(centre.toPoint()) or QGuiApplication.primaryScreen()
        area = QRectF(screen.availableGeometry())
        edge = self.lens.radius + 6
        left = WIDTH - self._lens_inset + 8 if self.expanded else edge
        top = self._goal - self._lens_inset + 8 if self.expanded else edge
        x = min(area.right() - edge, max(area.left() + left, centre.x()))
        y = min(area.bottom() - edge, max(area.top() + top, centre.y()))
        return QPointF(x, y)

    # Height. The window makes room first, then the body grows into it, so the window itself is
    # resized once instead of on every frame.

    @property
    def _body_top(self) -> int:
        return SHADOW + self._room - self._height

    def _tallest(self) -> int:
        """As tall as fits above the lens without moving it."""
        screen = QGuiApplication.screenAt(self._centre.toPoint()) or QGuiApplication.primaryScreen()
        if screen is None:
            return TALLEST
        above = self._centre.y() - screen.availableGeometry().top() + self._lens_inset - 8
        return max(LOWEST, min(TALLEST, int(above)))

    def _shelf(self) -> int:
        """Height of the part that shares its rows with the lens."""
        return max(round(self._lens_inset + self.lens.radius + GAP), self._well_height() + 16 + 54)

    def _well_height(self) -> int:
        return self.composer.height() + 58

    def _wanted(self) -> int:
        content = self.conversation.content_height()
        if self.slash.isVisibleTo(self.body):
            content = max(content, self.slash.sizeHint().height() - 8)
        return max(LOWEST, min(self._tallest(), 46 + content + self._shelf()))

    def _fit_soon(self) -> None:
        if self.expanded and not self._fitting.isActive():
            self._fitting.start()

    def _fit(self) -> None:
        if not self.expanded:
            return
        goal = self._wanted()
        if abs(goal - self._goal) < 3:
            return
        self._goal = goal
        if self._reveal < 1 or self.reduce_motion:
            self._growth.stop()
            self._height = goal
            self._on_grown()
            return
        self._growth.stop()
        self._room = max(self._height, goal)
        self._apply_geometry(self._centre)
        self._growth.setStartValue(float(self._height))
        self._growth.setEndValue(float(goal))
        self._growth.start()

    def _on_growth(self, value: float) -> None:
        self._height = round(float(value))
        self._lay_out()

    def _on_grown(self) -> None:
        self._height = self._room = self._goal
        self._apply_geometry(self._centre)

    def _lay_out(self) -> None:
        if not self.expanded:
            return
        height = self._height
        self.body.setGeometry(SHADOW, self._body_top, WIDTH, height)
        bite = self.lens.radius + GAP
        well_height = self._well_height()
        self._top.setGeometry(0, 0, WIDTH, height - self._shelf())
        right = round(WIDTH - self._lens_inset - bite - 12)
        self._well = QRectF(14, height - 14 - well_height, right - 14, well_height)
        left, top = 28, round(self._well.top()) + 12
        self.composer.setGeometry(left, top, right - left - 14, self.composer.height())
        self.wave.setGeometry(left, top, right - left - 14, self.composer.height())
        row = round(self._well.bottom()) - 39
        self.look_chip.move(20, row)
        self.send_button.move(right - self.send_button.width() - 6, row - 1)
        x = right - self.send_button.width() - 12
        for toggle in (self.voice_toggle, self.hands_toggle, self.wake_toggle):
            x -= toggle.width() + 1
            toggle.move(x, row)
        self._place_slash()
        self.status.setGeometry(18, round(self._well.top()) - 50, right - 18, 24)
        self.detail.setGeometry(18, round(self._well.top()) - 28, right - 18, 20)
        self.update()

    _well = QRectF()

    # Shortcuts

    def _place_slash(self) -> None:
        tall = self.slash.sizeHint().height()
        lens_top = self._height - self._lens_inset - self.lens.radius - GAP
        foot = round(min(self._well.top() - 6, lens_top - 2))
        self.slash.setGeometry(14, foot - tall, WIDTH - 28, tall)
        self.slash.raise_()

    def _offer_shortcuts(self) -> None:
        self.slash.offer(matching(self.composer.toPlainText(), self.own_shortcuts))
        for label in (self.status, self.detail):
            label.setVisible(self.slash.isHidden())
        self._place_slash()
        self._fit_soon()

    def _open_slash(self) -> None:
        if self.slash.isVisible():
            self.composer.clear()
        else:
            self.composer.setPlainText("/")
            self.composer.moveCursor(QTextCursor.MoveOperation.End)
        self.composer.setFocus()

    def _take_shortcut(self, shortcut: Shortcut) -> None:
        """Run a shortcut, or leave it in the box if it needs a few more words."""
        self.composer.setPlainText(f"/{shortcut.name} ")
        self.composer.moveCursor(QTextCursor.MoveOperation.End)
        self.composer.setFocus()
        if not shortcut.needs and not (shortcut.asks and not shortcut.prompt):
            self.composer.submit()

    def body_path(self) -> QPainterPath:
        body = QPainterPath()
        body.addRoundedRect(QRectF(SHADOW, self._body_top, WIDTH, self._height), CORNER, CORNER)
        bite = QPainterPath()
        radius = self.lens.radius + GAP
        bite.addEllipse(self._lens_centre(), radius, radius)
        return body.subtracted(bite)

    # Opening and closing

    def expand(self, focus: bool = True) -> None:
        if not self.expanded:
            centre = self.screen_centre()
            self.expanded = True
            self._height = self._room = self._goal = self._wanted()
            self._apply_geometry(self._clamped(centre))
            self._animate(1.0)
            self.opened.emit()
        self.show()
        if focus:
            mac.take_focus()
            self.raise_()
            self.activateWindow()
            self.composer.setFocus()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        mac.float_everywhere(self)

    def collapse(self) -> None:
        if self.expanded:
            self._animate(0.0)

    def toggle(self) -> None:
        self.collapse() if self.expanded else self.expand()

    def _animate(self, end: float) -> None:
        if self.reduce_motion:
            self._reveal = end
            self._on_revealed()
            return
        self._animation.stop()
        if self._snapshot is None:
            self.body.show()
            self._lay_out()
            ratio = self.devicePixelRatioF()
            self._snapshot = QPixmap(self.body.size() * ratio)
            self._snapshot.setDevicePixelRatio(ratio)
            self._snapshot.fill(Qt.GlobalColor.transparent)
            self.body.render(
                self._snapshot, QPoint(), self.body.rect(), QWidget.RenderFlag.DrawChildren
            )
        self.body.hide()
        self._animation.setStartValue(self._reveal)
        self._animation.setEndValue(end)
        self._animation.start()

    def _on_reveal(self, value: float) -> None:
        self._reveal = float(value)
        self.update()

    def _on_revealed(self) -> None:
        self._snapshot = None
        if self._reveal >= 0.5:
            self._reveal = 1.0
            self.body.show()
            self.lens.raise_()
            if self.isActiveWindow():
                self.composer.setFocus()
        else:
            self._reveal = 0.0
            centre = self.screen_centre()
            self.body.hide()
            self.expanded = False
            self._apply_geometry(centre)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.expanded or self._reveal <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = self.body_path()
        if self._reveal < 1:
            # The body opens outwards from the lens.
            centre = self._lens_centre()
            reach = math.hypot(WIDTH + SHADOW, self._height + SHADOW)
            grown = QPainterPath()
            radius = self.lens.radius + (reach - self.lens.radius) * self._reveal
            grown.addEllipse(centre, radius, radius)
            p.setClipPath(grown)
            p.setOpacity(min(1.0, self._reveal * 2.2))
        self._paint_body(p)
        t = self.theme
        # Light falls from the upper left, as it does on the lens.
        glow = QRadialGradient(QPointF(SHADOW + 90, self._body_top - 40), WIDTH * 0.95)
        glow.setColorAt(0, alpha(t.edge, 0.55))
        glow.setColorAt(1, alpha(t.edge, 0))
        p.fillPath(path, QBrush(glow))
        p.setPen(QPen(QColor(t.muted if self.composer.hasFocus() else t.line), 1))
        p.setBrush(QColor(t.well))
        p.drawRoundedRect(self._well.translated(SHADOW, self._body_top), 22, 22)
        if self._snapshot is not None:
            p.drawPixmap(QPoint(SHADOW, self._body_top), self._snapshot)

    def _paint_body(self, p: QPainter) -> None:
        """Two slices of one tall picture: the top edge downwards, and the lens end upwards."""
        picture = self._body_picture()
        ratio = picture.devicePixelRatio()
        wide = picture.width() / ratio
        tall = picture.height() / ratio
        lower = 190 + SHADOW + OVERHANG
        top = self._body_top - SHADOW
        upper = self.height() - top - lower
        p.drawPixmap(
            QRectF(0, top, wide, upper), picture, QRectF(0, 0, wide * ratio, upper * ratio)
        )
        p.drawPixmap(
            QRectF(0, top + upper, wide, lower),
            picture,
            QRectF(0, (tall - lower) * ratio, wide * ratio, lower * ratio),
        )

    def _body_picture(self) -> QPixmap:
        """The body at its tallest, drawn once per theme and display."""
        ratio = self.devicePixelRatioF()
        key = (self.theme.name, ratio)
        if self._body_cache is not None and self._body_cache[0] == key:
            return self._body_cache[1]
        t = self.theme
        body = QPainterPath()
        body.addRoundedRect(QRectF(SHADOW, SHADOW, WIDTH, TALLEST), CORNER, CORNER)
        bite = QPainterPath()
        radius = self.lens.radius + GAP
        bite.addEllipse(
            QPointF(SHADOW + WIDTH - self._lens_inset, SHADOW + TALLEST - self._lens_inset),
            radius,
            radius,
        )
        path = body.subtracted(bite)
        extra = 2 * SHADOW + OVERHANG
        pixmap = QPixmap(QSize(WIDTH + extra, TALLEST + extra) * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for spread in range(12, 0, -1):
            soft = QPen(alpha("#04161B", 0.013), spread * 3.4)
            soft.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(soft)
            p.drawPath(path.translated(0, 5))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.body))
        p.drawPath(path)
        p.setBrush(QBrush(_grain()))
        p.drawPath(path)
        p.setPen(QPen(QColor(t.edge), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()
        self._body_cache = (key, pixmap)
        return pixmap

    _body_cache: tuple[tuple[str, float], QPixmap] | None = None

    # Moving

    def _drag(self, offset: QPointF) -> None:
        self._centre += offset
        self.move((self._centre - self._lens_centre()).toPoint())

    def _drop(self) -> None:
        self._apply_geometry(self._clamped(self.screen_centre()))
        self.moved.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        inside = self.body_path().contains(event.position())
        if self.expanded and event.button() == Qt.MouseButton.LeftButton and inside:
            self._grab_at = event.globalPosition()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._grab_at is not None:
            self._drag(event.globalPosition() - self._grab_at)
            self._grab_at = event.globalPosition()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._grab_at is not None:
            self._grab_at = None
            self._drop()

    # State

    @property
    def choice(self) -> str:
        """The theme setting, which may be "system"."""
        return self._choice

    def apply_theme(self, choice: str) -> None:
        self._choice = choice
        self.theme = resolve(choice)
        self.setStyleSheet(stylesheet(self.theme))
        for widget in (
            self.wake_toggle,
            self.hands_toggle,
            self.voice_toggle,
            self.look_chip,
            self.new_button,
            self.pick_button,
            self.board_button,
            self.slash_button,
            self.slash,
            self.notes_button,
            self.settings_button,
            self.close_button,
            self.send_button,
            self.lens,
        ):
            widget.theme = self.theme
            widget.update()
        self.conversation.restyle(self.theme)
        self.update()

    def set_state(self, state: State, status: str, detail: str = "") -> None:
        self.lens.set_state(state)
        self.status.setText(status)
        self.set_detail(detail)

    def set_detail(self, detail: str) -> None:
        width = max(60, self.detail.width())
        self.detail.setText(
            self.detail.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, width)
        )

    def show_part(self, on: bool) -> None:
        """The next question is about a part that the user has circled."""
        self.look_chip.show_part(on)
        self.composer.default = "What is this?" if on else ""
        self.composer.setPlaceholderText(
            "Ask about this part, or press Enter" if on else self.PLACEHOLDER
        )
        self._lay_out()

    def show_app(self, name: str, picture: QPixmap | None = None, private: bool = False) -> None:
        if self.composer.default:
            return  # the chip stands for the circled part now
        self.look_chip.show_app(name, picture, private)
        self.conversation.show_app(name, picture)

    def set_level(self, level: float) -> None:
        self.lens.set_level(level)
        if self.wave.isVisible():
            self.wave.push(level)

    def set_listening(self, on: bool) -> None:
        """Swap the text box for the microphone's level while Apras is listening."""
        if on and not self.wave.isVisible():
            self.wave.clear()
        had_focus = self.composer.hasFocus() or self.send_button.hasFocus()
        self.wave.setVisible(on)
        self.composer.setVisible(not on)
        self._hearing = on
        self._update_send()
        if had_focus:  # keep it out of the switches, where Space would flip one
            (self.send_button if on else self.composer).setFocus()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_send()

    def _update_send(self) -> None:
        if self._busy or self._hearing:
            self.send_button.set_icon("square", "Stop")
        elif self.composer.toPlainText().strip():
            self.send_button.set_icon("arrow-up", "Send")
        else:
            self.send_button.set_icon("mic", "Speak")

    def _send_clicked(self) -> None:
        if self._busy or self._hearing:
            self.stop_requested.emit()
        elif self.composer.toPlainText().strip():
            self.composer.submit()
        else:
            self.dictate_requested.emit()

    def _composer_grew(self) -> None:
        self._lay_out()
        self._fit_soon()

    def _escape(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self.collapse()

    def flash_focus(self) -> None:
        QTimer.singleShot(0, self.composer.setFocus)
