"""The lens: Apras's face and its privacy indicator.

The iris is honest. It is fully closed whenever Apras cannot see the screen and only opens while a
capture is happening or a task is using what it saw. Everything else, such as listening or
thinking, shows as light between the closed blades.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAccessible,
    QBrush,
    QColor,
    QConicalGradient,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from apras.ui.theme import AMBER, ICE, MINT, NIGHT, ROSE, Theme, alpha, mix

BLADES = 8
BARREL, CONE, GLASS = 1.0, 0.885, 0.775
CLOSED, WIDE = 0.006, 0.60
FAST, GENTLE = 16, 33  # milliseconds between frames
BONES = (
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11),
    (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)  # fmt: skip


class State(Enum):
    REST = "rest"
    LISTENING = "listening"
    THINKING = "thinking"
    LOOKING = "looking"
    ACTING = "acting"
    ASKING = "asking"
    SPEAKING = "speaking"
    PAUSED = "paused"


@dataclass(frozen=True)
class Pose:
    aperture: float
    glow: float
    color: str
    spin: float = 0.0  # radians per second
    lively: bool = False


POSES = {
    State.REST: Pose(0.0, 0.0, ICE),
    State.LISTENING: Pose(0.0, 0.85, AMBER, lively=True),
    State.THINKING: Pose(0.0, 0.8, ROSE, spin=1.9, lively=True),
    State.LOOKING: Pose(1.0, 0.25, MINT),
    State.ACTING: Pose(0.72, 0.45, MINT, spin=0.5, lively=True),
    State.ASKING: Pose(0.0, 1.0, AMBER),
    State.SPEAKING: Pose(0.0, 0.7, ICE, lively=True),
    State.PAUSED: Pose(0.0, 0.0, ICE),
}


class Lens(QWidget):
    clicked = Signal()
    dragged = Signal(QPointF)
    dropped = Signal()
    menu_requested = Signal(QPointF)

    def __init__(self, diameter: int = 148, parent: QWidget | None = None):
        super().__init__(parent)
        self.radius = diameter / 2
        self.pad = 14
        self.setFixedSize(diameter + 2 * self.pad, diameter + 2 * self.pad)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName("Apras")
        self.theme: Theme = NIGHT
        self.reduce_motion = False
        self.camera_on = False
        self.state = State.REST
        self._aperture = self._aperture_speed = 0.0
        self._glow = 0.0
        self._color = QColor(ICE)
        self._angle = 0.0
        self._level = self._level_target = 0.0
        self._layers: dict[str, tuple[tuple[object, ...], QPixmap]] = {}
        self._hand: list[list[float]] | None = None
        self._pinched = False
        self._hand_alpha = 0.0
        self._last = time.monotonic()
        self._press: QPointF | None = None
        self._moved = False
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    # Inputs

    def set_state(self, state: State) -> None:
        if state is self.state:
            return
        self.state = state
        self.setAccessibleDescription(state.value)
        QAccessible.updateAccessibility(_changed(self))
        if state not in (State.LISTENING, State.SPEAKING):
            self._level_target = 0.0
        self._wake()

    def set_level(self, level: float) -> None:
        self._level_target = min(1.0, max(0.0, level))
        self._wake()

    def set_hand(self, joints: list[list[float]] | None, pinched: bool = False) -> None:
        if joints is not None:
            self._hand = joints
        self._pinched = pinched
        self._hand_visible = joints is not None
        self._wake()

    _hand_visible = False

    def settle(self) -> None:
        """Jump to the end of every animation. Used for stills and reduced motion."""
        pose = POSES[self.state]
        self._aperture, self._aperture_speed = pose.aperture, 0.0
        self._glow, self._color = pose.glow, QColor(pose.color)
        self._level = self._level_target
        self._hand_alpha = 1.0 if self._hand_visible else 0.0
        self.update()

    def _wake(self) -> None:
        if not self._timer.isActive():
            self._last = time.monotonic()
            self._timer.start(FAST)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now
        pose = POSES[self.state]
        if self.reduce_motion:
            self.settle()
            self._timer.stop()
            return
        # A stiff spring with little bounce: a shutter, not a balloon. Closing is quicker.
        stiffness = 420.0 if pose.aperture < self._aperture else 260.0
        damping = 2 * math.sqrt(stiffness) * 0.82
        self._aperture_speed += (
            stiffness * (pose.aperture - self._aperture) - damping * self._aperture_speed
        ) * dt
        self._aperture = max(0.0, self._aperture + self._aperture_speed * dt)
        ease = 1 - math.exp(-dt * 9)
        self._glow += (pose.glow - self._glow) * ease
        self._color = mix(self._color, pose.color, ease)
        self._angle = (self._angle + pose.spin * dt) % (2 * math.pi)
        self._level += (self._level_target - self._level) * (1 - math.exp(-dt * 18))
        if self.state is State.SPEAKING:
            self._level_target *= math.exp(-dt * 5)
        self._hand_alpha += ((1.0 if self._hand_visible else 0.0) - self._hand_alpha) * ease
        self.update()
        settled = (
            abs(self._aperture - pose.aperture) < 0.002
            and abs(self._aperture_speed) < 0.01
            and abs(self._glow - pose.glow) < 0.004
            and self._level < 0.004
            and (self._hand_visible or self._hand_alpha < 0.01)
        )
        # At rest there is nothing to animate, so the timer stops and Apras costs no CPU.
        if settled and not pose.lively:
            self._timer.stop()
            return
        # Blades need every frame. Drifting light does not.
        moving = abs(self._aperture_speed) > 0.01 or abs(self._aperture - pose.aperture) > 0.002
        pace = FAST if moving or self._hand_visible else GENTLE
        if self._timer.interval() != pace:
            self._timer.setInterval(pace)

    # Painting

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.render_lens(p, QPointF(self.width() / 2, self.height() / 2), self.radius)
        if self.hasFocus():
            p.setPen(QPen(QColor(self.theme.text), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), *[self.radius + 4] * 2)

    def render_lens(self, p: QPainter, centre: QPointF, radius: float) -> None:
        """Draw the lens. Parts that did not change since the last frame are drawn as pictures.

        Most frames only move light, and drawing metal, blades and glass again for each of them
        would keep a processor core busy while a model is thinking.
        """
        device = p.device()
        ratio = device.devicePixelRatioF() if device is not None else 1.0
        theme = self.theme.name
        shape = round(self._aperture, 3)
        clip = QPainterPath()
        clip.addEllipse(QPointF(0, 0), GLASS, GLASS)

        def blades(q: QPainter) -> None:
            q.setClipPath(clip)
            self._paint_depth(q)
            self._paint_iris(q)

        def glass(q: QPainter) -> None:
            q.save()
            q.setClipPath(clip)
            self._paint_front(q)
            q.restore()
            q.setPen(QPen(alpha("#000000", 0.55), 0.014))
            q.setBrush(Qt.BrushStyle.NoBrush)
            q.drawEllipse(QPointF(0, 0), GLASS, GLASS)

        self._layer(p, "barrel", (theme, radius, ratio), self._paint_barrel, centre, radius, ratio)
        p.save()
        p.translate(centre)
        p.scale(radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        self._paint_marks(p)
        p.restore()
        self._layer(p, "blades", (shape, radius, ratio), blades, centre, radius, ratio)
        p.save()
        p.translate(centre)
        p.scale(radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setClipPath(clip)
        if self._glow >= 0.01:
            corners, bends, ends, _ = self._geometry()
            self._paint_glow(p, corners, bends, ends)
        self._paint_hand(p)
        p.restore()
        self._layer(p, "glass", (radius, ratio), glass, centre, radius, ratio)

    def _layer(
        self,
        p: QPainter,
        name: str,
        key: tuple[object, ...],
        paint: Callable[[QPainter], None],
        centre: QPointF,
        radius: float,
        ratio: float,
    ) -> None:
        kept = self._layers.get(name)
        reach = radius * 1.22
        if kept is None or kept[0] != key:
            side = math.ceil(2 * reach * ratio)
            picture = QPixmap(side, side)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            q = QPainter(picture)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.translate(reach, reach)
            q.scale(radius, radius)
            q.setPen(Qt.PenStyle.NoPen)
            paint(q)
            q.end()
            kept = self._layers[name] = (key, picture)
        p.drawPixmap(QPointF(centre.x() - reach, centre.y() - reach), kept[1])

    def _paint_barrel(self, p: QPainter) -> None:
        light, middle, dark = self.theme.barrel
        shadow = QRadialGradient(QPointF(0, 0.05), 1.15)
        weight = 0.40 if self.theme.name == "dark" else 0.24
        shadow.setColorAt(0.84, alpha("#04161B", weight))
        shadow.setColorAt(0.93, alpha("#04161B", weight * 0.28))
        shadow.setColorAt(1.0, alpha("#04161B", 0.0))
        p.setBrush(QBrush(shadow))
        p.drawEllipse(QPointF(0, 0.05), 1.15, 1.15)

        metal = QConicalGradient(QPointF(0, 0), 118)
        for stop, color in (
            (0.0, light), (0.10, middle), (0.27, dark), (0.42, middle), (0.52, light),
            (0.60, middle), (0.78, dark), (0.92, middle), (1.0, light),
        ):  # fmt: skip
            metal.setColorAt(stop, QColor(color))
        p.setBrush(QBrush(metal))
        p.drawEllipse(QPointF(0, 0), BARREL, BARREL)
        p.setPen(QPen(alpha(light, 0.55), 0.010))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(0, 0), 0.993, 0.993)

        # Focus-ring grip.
        grip = QPen(alpha("#000000", 0.30), 0.011)
        grip.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(grip)
        for i in range(96):
            a = i / 96 * 2 * math.pi
            c, s = math.cos(a), math.sin(a)
            p.drawLine(QPointF(c * 0.925, s * 0.925), QPointF(c * 0.972, s * 0.972))

        cone = QLinearGradient(QPointF(-0.5, -0.8), QPointF(0.5, 0.8))
        cone.setColorAt(0, QColor("#040C0F"))
        cone.setColorAt(1, QColor("#1C353C"))
        p.setBrush(QBrush(cone))
        p.drawEllipse(QPointF(0, 0), CONE, CONE)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i, r in enumerate((0.862, 0.838, 0.814, 0.792)):
            p.setPen(QPen(alpha("#6F959D", 0.20 - i * 0.03), 0.006))
            p.drawEllipse(QPointF(0, 0), r, r)
        p.setPen(Qt.PenStyle.NoPen)

    def _paint_marks(self, p: QPainter) -> None:
        dark = self.theme.barrel[2]
        # The index mark takes the current colour and orbits while Apras thinks.
        a = self._angle - math.pi / 2
        mark = QPointF(math.cos(a) * 0.948, math.sin(a) * 0.948)
        lit = 0.25 + 0.75 * min(1.0, self._glow * 1.3)
        p.setPen(Qt.PenStyle.NoPen)
        if self._glow > 0.02:
            halo = QRadialGradient(mark, 0.12)
            halo.setColorAt(0, alpha(self._color, 0.75 * self._glow))
            halo.setColorAt(1, alpha(self._color, 0))
            p.setBrush(QBrush(halo))
            p.drawEllipse(mark, 0.12, 0.12)
        p.setBrush(mix(dark, self._color, lit))
        p.drawEllipse(mark, 0.026, 0.026)

        # A separate lamp for the camera, because the camera is not the screen.
        if self.camera_on:
            lamp = QPointF(math.cos(math.pi / 4) * 0.948, math.sin(math.pi / 4) * 0.948)
            halo = QRadialGradient(lamp, 0.09)
            halo.setColorAt(0, alpha(MINT, 0.8))
            halo.setColorAt(1, alpha(MINT, 0))
            p.setBrush(QBrush(halo))
            p.drawEllipse(lamp, 0.09, 0.09)
            p.setBrush(QColor(MINT))
            p.drawEllipse(lamp, 0.022, 0.022)

    def _paint_depth(self, p: QPainter) -> None:
        """What shows through the open iris: dark glass and coated elements."""
        if self._aperture < 0.01:
            return
        deep = QRadialGradient(QPointF(0.0, 0.08), GLASS)
        deep.setColorAt(0, QColor("#0D2A30"))
        deep.setColorAt(0.6, QColor("#061418"))
        deep.setColorAt(1, QColor("#020709"))
        p.setBrush(QBrush(deep))
        p.drawEllipse(QPointF(0, 0), GLASS, GLASS)
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        a = min(1.0, self._aperture)
        for x, y, r, color, strength in (
            (-0.05, -0.07, 0.56, ROSE, 0.62),
            (0.06, 0.09, 0.47, MINT, 0.60),
            (-0.03, -0.02, 0.33, AMBER, 0.42),
            (0.02, 0.03, 0.18, ROSE, 0.55),
        ):
            # A crescent: a soft ring whose light side leans away from the centre.
            ring = QRadialGradient(QPointF(x, y), r, QPointF(x * 3.4, y * 3.4))
            ring.setColorAt(0.0, alpha(color, 0))
            ring.setColorAt(0.70, alpha(color, 0.02 * a))
            ring.setColorAt(0.93, alpha(color, strength * a))
            ring.setColorAt(1.0, alpha(color, 0))
            p.setBrush(QBrush(ring))
            p.drawEllipse(QPointF(x, y), r, r)
        pupil = QRadialGradient(QPointF(0.05, 0.06), 0.13)
        pupil.setColorAt(0, alpha("#DFFBF0", 0.75 * a))
        pupil.setColorAt(0.35, alpha(MINT, 0.35 * a))
        pupil.setColorAt(1, alpha(MINT, 0))
        p.setBrush(QBrush(pupil))
        p.drawEllipse(QPointF(0.05, 0.06), 0.13, 0.13)
        p.restore()

    def _geometry(self) -> tuple[list[QPointF], list[QPointF], list[QPointF], list[float]]:
        """Corners of the opening, then the bend and the barrel end of each curved blade edge."""
        opening = CLOSED + (WIDE - CLOSED) * min(1.12, self._aperture)
        turn = self._aperture * 0.95 + math.pi / 16
        step = 2 * math.pi / BLADES
        corners = [
            QPointF(math.cos(turn + i * step) * opening, math.sin(turn + i * step) * opening)
            for i in range(BLADES)
        ]
        ends, bends, angles = [], [], []
        outer = GLASS + 0.02
        # Blades pivot as they close, which wraps their edges into a swirl.
        swirl = math.radians(64) * (1 - min(1.0, self._aperture)) ** 1.2
        for i in range(BLADES):
            before, here = corners[i - 1], corners[i]
            dx, dy = here.x() - before.x(), here.y() - before.y()
            length = math.hypot(dx, dy) or 1.0
            dx, dy = dx / length, dy / length
            along = here.x() * dx + here.y() * dy
            reach = -along + math.sqrt(along * along - opening * opening + outer * outer)
            angle = math.atan2(here.y() + dy * reach, here.x() + dx * reach) - swirl * 0.35
            end = QPointF(math.cos(angle) * outer, math.sin(angle) * outer)
            middle = (here + end) / 2
            across = QPointF(end.y() - here.y(), here.x() - end.x())
            bends.append(middle - across * (0.10 + 0.24 * swirl))
            ends.append(end)
            angles.append(angle)
        return corners, bends, ends, angles

    def _paint_iris(self, p: QPainter) -> None:
        corners, bends, ends, angles = self._geometry()
        outer = GLASS + 0.02
        for i in range(BLADES):
            j = (i + 1) % BLADES
            blade = QPainterPath(ends[i])
            blade.quadTo(bends[i], corners[i])
            blade.lineTo(corners[j])
            blade.quadTo(bends[j], ends[j])
            sweep = (angles[j] - angles[i]) % (2 * math.pi)
            box = QRectF(-outer, -outer, 2 * outer, 2 * outer)
            blade.arcTo(box, -math.degrees(angles[j]), math.degrees(sweep))
            blade.closeSubpath()
            # Satin steel lit from the upper left, darker where the next blade overlaps it.
            facing = angles[i] + sweep / 2
            shine = 0.5 + 0.5 * math.cos(facing + math.pi * 0.72)
            steel = QLinearGradient(bends[j], bends[i])
            steel.setColorAt(0.0, mix("#09191E", "#274750", shine))
            steel.setColorAt(0.5, mix("#12292F", "#3E656E", shine))
            steel.setColorAt(1.0, mix("#1D3A42", "#618C95", shine))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(steel))
            p.drawPath(blade)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(BLADES):
            shine = 0.5 + 0.5 * math.cos(angles[i] + math.pi * 0.72)
            edge = self._seam(corners[i], bends[i], ends[i])
            p.setPen(QPen(alpha("#020809", 0.9), 0.016))
            p.drawPath(edge)
            p.save()
            p.rotate(-0.9)
            p.setPen(QPen(alpha("#B5D8DD", 0.10 + 0.38 * shine), 0.006))
            p.drawPath(edge)
            p.restore()
        if self._aperture > 0.02:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(alpha("#020809", 0.8), 0.018))
            p.drawPolygon(QPolygonF(corners))
            p.setPen(QPen(alpha("#B7DCE0", 0.35), 0.006))
            p.drawPolygon(QPolygonF(corners))

    @staticmethod
    def _seam(start: QPointF, bend: QPointF, end: QPointF) -> QPainterPath:
        path = QPainterPath(start)
        path.quadTo(bend, end)
        return path

    def _paint_glow(
        self, p: QPainter, corners: list[QPointF], bends: list[QPointF], ends: list[QPointF]
    ) -> None:
        """Light escaping between the blades."""
        if self._glow < 0.01:
            return
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setBrush(Qt.BrushStyle.NoBrush)
        level = self._level
        hidden = 1.0 - min(1.0, self._aperture)
        for i in range(BLADES):
            if self.state is State.THINKING:
                offset = (self._angle - i / BLADES * 2 * math.pi) % (2 * math.pi)
                strength = 0.30 + 1.0 * math.exp(-offset * 0.75)
            elif self.state is State.ASKING:
                strength = 0.9
            else:
                wave = 0.5 + 0.5 * math.sin(i * 2.4 + self._last * 3.1)
                strength = 0.34 + 0.18 * wave + 0.75 * level * (0.6 + 0.4 * wave)
            strength *= self._glow * (0.25 + 0.75 * hidden)
            reach = 1.0 if self.state in (State.THINKING, State.ASKING) else 0.62 + 0.38 * level
            seam = self._seam(corners[i], bends[i], ends[i])
            start, end = corners[i], seam.pointAtPercent(reach)
            for width, part in ((0.11, 0.10), (0.055, 0.20), (0.022, 0.55), (0.008, 1.0)):
                fade = QLinearGradient(start, end)
                color = mix(self._color, "#FFFFFF", 0.55 if width < 0.01 else 0.0)
                fade.setColorAt(0, alpha(color, part * strength))
                fade.setColorAt(0.65, alpha(color, part * strength * 0.75))
                fade.setColorAt(1, alpha(color, 0))
                pen = QPen(QBrush(fade), width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawPath(seam)
        p.setPen(Qt.PenStyle.NoPen)
        size = 0.20 + 0.26 * level + 0.06 * self._glow
        core = QRadialGradient(QPointF(0, 0), size)
        core.setColorAt(0, alpha(mix(self._color, "#FFFFFF", 0.35), 0.62 * self._glow * hidden))
        core.setColorAt(0.3, alpha(self._color, 0.26 * self._glow * hidden))
        core.setColorAt(1, alpha(self._color, 0))
        p.setBrush(QBrush(core))
        p.drawEllipse(QPointF(0, 0), size, size)
        p.restore()

    def _paint_hand(self, p: QPainter) -> None:
        """The tracked hand as points of light. This is all the camera process ever sends."""
        if self._hand is None or self._hand_alpha < 0.02:
            return
        points = [QPointF((x - 0.5) * 1.36, (y - 0.5) * 1.02) for x, y in self._hand]
        p.save()
        p.setBrush(alpha("#041014", 0.55 * self._hand_alpha))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, 0), GLASS, GLASS)
        color = MINT if self._pinched else ICE
        pen = QPen(alpha(color, 0.45 * self._hand_alpha), 0.014)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        for a, b in BONES:
            p.drawLine(points[a], points[b])
        p.setPen(Qt.PenStyle.NoPen)
        for index, point in enumerate(points):
            tip = index in (4, 8)
            p.setBrush(alpha(color, (1.0 if tip else 0.85) * self._hand_alpha))
            size = 0.034 if tip else 0.019
            p.drawEllipse(point, size, size)
        p.restore()

    def _paint_front(self, p: QPainter) -> None:
        """Reflections on the outermost glass."""
        p.setPen(Qt.PenStyle.NoPen)
        p.save()
        p.scale(0.01, 0.01)  # path subtraction flattens curves, so do it at a finer scale
        r = GLASS * 100
        dome, cut = QPainterPath(), QPainterPath()
        dome.addEllipse(QPointF(0, 0), r, r)
        cut.addEllipse(QPointF(16, 24), r * 1.05, r * 1.02)
        sheen = QLinearGradient(QPointF(-50, -65), QPointF(10, 10))
        sheen.setColorAt(0, alpha("#FFFFFF", 0.24))
        sheen.setColorAt(1, alpha("#FFFFFF", 0.02))
        p.setBrush(QBrush(sheen))
        p.drawPath(dome.subtracted(cut))
        p.restore()

        p.save()
        p.rotate(-38)
        box = QRectF(-0.13, -0.64, 0.26, 0.115)
        pane = QLinearGradient(box.topLeft(), box.bottomLeft())
        pane.setColorAt(0, alpha("#FFFFFF", 0.55))
        pane.setColorAt(1, alpha("#FFFFFF", 0.10))
        p.setBrush(QBrush(pane))
        p.drawRoundedRect(box, 0.045, 0.045)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        for color, r, span, strength in ((ROSE, 0.735, 58, 0.42), (AMBER, 0.712, 40, 0.30)):
            pen = QPen(alpha(color, strength), 0.012)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), int((-48 - span / 2) * 16), span * 16)

    # Interaction

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(event.globalPosition())
        elif event.button() == Qt.MouseButton.LeftButton:
            self._press, self._moved = event.globalPosition(), False

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press is None:
            return
        offset = event.globalPosition() - self._press
        if self._moved or offset.manhattanLength() > 6:
            self._moved = True
            self._press = event.globalPosition()
            self.dragged.emit(offset)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._press = None
        (self.dropped if self._moved else self.clicked).emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Enter):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


def _changed(widget: QWidget):  # type: ignore[no-untyped-def]
    from PySide6.QtGui import QAccessibleEvent

    return QAccessibleEvent(widget, QAccessible.Event.DescriptionChanged)
