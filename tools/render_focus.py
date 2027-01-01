"""Render the focus lens for the README, from the real widgets over a drawn letter.

python tools/render_focus.py          stills
python tools/render_focus.py --demo   also focus.gif (needs ffmpeg)
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QRegion,
)
from PySide6.QtWidgets import QApplication, QWidget
from render_images import HEIGHT, OUT, RATIO, WIDTH, canvas, film

import apras.ui.focus as focus_module
from apras.desktop.base import Rect
from apras.features.marks import locate, understand
from apras.features.words import Box, Line, Page, Word
from apras.ui.focus import Caption, FocusLens, Place, Scene
from apras.ui.lens import Lens, State
from apras.ui.theme import alpha, font, load_fonts

WINDOW = QRectF(70, 44, 1060, 672)
LETTER = (
    (44, 66, 30, "Your lease renewal", True),
    (44, 100, 16, "Maple Court Apartments, 14 January", False),
    (
        44,
        158,
        18,
        "Your lease ends on 31 March. We would be glad to have you for another year.",
        False,
    ),
    (44, 186, 18, "Reply by 1 March to keep your apartment. After that, we may offer it to", False),
    (44, 214, 18, "someone else.", False),
    (44, 272, 18, "Rent today", False),
    (330, 272, 18, "$1,450", False),
    (44, 306, 18, "Increase", False),
    (330, 306, 18, "$85", False),
    (44, 340, 18, "Parking, which was free until now", False),
    (330, 340, 18, "$60", False),
    (44, 374, 18, "New total each month", True),
    (330, 374, 18, "$1,595", True),
    (
        44,
        432,
        18,
        "The new term is twelve months. Ending it early costs two months of rent.",
        False,
    ),
    (44, 460, 18, "Your deposit stays in escrow until you move out.", False),
    (44, 518, 18, "Questions? Write to office@maplecourt.example or stop by on weekdays.", False),
)
GERMAN = (
    (44, 66, 30, "Hinweise für Mieter", True),
    (44, 124, 18, "Bitte trennen Sie Papier, Glas und Restmüll.", False),
    (44, 168, 18, "Ruhezeiten sind täglich von 22 bis 6 Uhr.", False),
    (44, 212, 18, "Fahrräder gehören in den Keller und nicht in den Flur.", False),
    (44, 256, 18, "Die Waschküche ist am Sonntag geschlossen.", False),
    (44, 314, 18, "Bei einem Notfall rufen Sie die Hausverwaltung an.", False),
)
ENGLISH = (
    "Notes for tenants {{Hinweise für Mieter}}",
    "Please separate paper, glass and waste. {{Bitte trennen Sie Papier, Glas und Restmüll.}}",
    "Quiet hours are from 10 pm to 6 am every day. {{Ruhezeiten sind täglich von 22 bis 6 Uhr.}}",
    "Bicycles belong in the cellar, not in the hall. "
    "{{Fahrräder gehören in den Keller und nicht in den Flur.}}",
    "The laundry room is closed on Sundays. {{Die Waschküche ist am Sonntag geschlossen.}}",
    "In an emergency, call the building manager. "
    "{{Bei einem Notfall rufen Sie die Hausverwaltung an.}}",
)
TOLD = (
    ("This renews your lease for another year, at a higher price.", "twelve months"),
    (
        "You would pay $145 more a month. Part of that is parking, which is new.",
        "$1,450 | $85 | $60 -> $1,595",
    ),
    ("The date that matters is 1 March.", "Reply by 1 March to keep your apartment"),
    ("And leaving early would be expensive.", "Ending it early costs two months of rent"),
)


def paper(lines: tuple[tuple[int, int, int, str, bool], ...]) -> tuple[QImage, Page]:
    """Draw a letter in a window, and note where each word is, as text recognition would."""
    image = canvas(WIDTH, HEIGHT)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    sky = QLinearGradient(0, 0, WIDTH, HEIGHT)
    for at, colour in ((0.0, "#6F8F96"), (1.0, "#3D5A63")):
        sky.setColorAt(at, QColor(colour))
    p.fillRect(0, 0, WIDTH, HEIGHT, sky)
    for grow in range(18, 0, -3):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alpha("#000000", 0.03))
        p.drawRoundedRect(WINDOW.adjusted(-grow, -grow + 6, grow, grow + 6), 14 + grow, 14 + grow)
    p.setBrush(QColor("#FFFFFF"))
    p.drawRect(WINDOW)
    p.translate(WINDOW.topLeft())
    found = []
    for x, y, size, text, strong in lines:
        face = font(size, QFont.Weight.Bold if strong else QFont.Weight.Normal)
        metrics = QFontMetricsF(face)
        p.setFont(face)
        p.setPen(QPen(QColor("#1B2A2E" if size != 16 else "#6B7C80")))
        p.drawText(QPointF(x, y), text)
        words, at = [], float(x)
        for word in text.split():
            wide = metrics.horizontalAdvance(word)
            box = Box(
                at / WINDOW.width(), (y - metrics.capHeight()) / WINDOW.height(),
                wide / WINDOW.width(), (metrics.capHeight() + 4) / WINDOW.height(),
            )  # fmt: skip
            words.append(Word(word, box))
            at += metrics.horizontalAdvance(word + " ")
        found.append(Line(tuple(words)))
    p.end()
    return image, Page(found)


class Stage:
    """The letter with the real overlay, caption and lens on top."""

    def __init__(self, lines: tuple[tuple[int, int, int, str, bool], ...]) -> None:
        self.now = 0.0
        focus_module.time = types.SimpleNamespace(monotonic=lambda: self.now)  # type: ignore[attr-defined]
        focus_module.to_logical = lambda r: QRectF(r.x, r.y, r.width, r.height)  # type: ignore[attr-defined]
        Caption._room = staticmethod(lambda lit: QRectF(0, 0, WIDTH, HEIGHT))  # type: ignore[method-assign]
        self.image, self.page = paper(lines)
        self.focus, self.caption = FocusLens(), Caption()
        self.focus.cover(Rect(WINDOW.x(), WINDOW.y(), WINDOW.width(), WINDOW.height()))
        self.lens = Lens(148)
        self.lens.reduce_motion = True
        self.dark = 1.0

    def places(self, mark: str, **more: object) -> tuple[tuple[Place, ...], tuple[Box, ...]]:
        spot = locate(understand(mark), self.page)  # type: ignore[arg-type]
        assert spot is not None and spot.sure, mark
        place = Place(spot.boxes, spot.note, spot.problem, spot.sure, **more)  # type: ignore[arg-type]
        return (place,), spot.joins

    def aim(self, scene: Scene, text: str = "", count: str = "", **more: object) -> None:
        self.focus.aim(scene)
        if text:
            self.caption.say(text, count, **more)  # type: ignore[arg-type]
            lit = self.focus.on_screen(scene.boxes)
            avoid = [self.focus.on_screen([b]) for b in (*scene.boxes, *scene.veils)]
            self.caption.stand_by(lit, WINDOW, avoid)

    def frame(self, state: State = State.SPEAKING) -> QImage:
        image = QImage(self.image)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.dark)
        self._paint(p, self.focus, QPoint(round(WINDOW.x()), round(WINDOW.y())))
        if self.caption.text:
            self._paint(p, self.caption, self.caption.pos())
        p.setOpacity(1)
        self.lens.set_state(state)
        self.lens.settle()
        self.lens.render_lens(p, QPointF(WIDTH - 104, HEIGHT - 104), 74)
        p.end()
        return image

    @staticmethod
    def _paint(painter: QPainter, widget: QWidget, at: QPoint) -> None:
        sheet = QImage(widget.size() * RATIO, QImage.Format.Format_ARGB32_Premultiplied)
        sheet.setDevicePixelRatio(RATIO)
        sheet.fill(Qt.GlobalColor.transparent)
        widget.render(sheet, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        painter.drawImage(at, sheet)

    def close(self) -> None:
        self.focus.close()
        self.caption.close()


def explained(stage: Stage, number: int) -> None:
    text, mark = TOLD[number]
    places, joins = stage.places(mark)
    scene = Scene(places, joins, lens=not joins)
    more = {"first": number == 0, "last": number == len(TOLD) - 1}
    stage.aim(scene, text, f"{number + 1} of {len(TOLD)}", **more)


def stills() -> None:
    stage = Stage(LETTER)
    explained(stage, 1)
    stage.now += 5
    stage.frame().save(str(OUT / "focus-explain.png"))
    stage.close()

    stage = Stage(LETTER)
    facts = ("31 March", "1 March", "two months of rent")
    hidden = [stage.places(fact)[0][0] for fact in facts]
    scene = Scene(
        (Place(hidden[2].boxes, covered=True),), dark=0.38, veils=hidden[0].boxes + hidden[1].boxes
    )
    stage.aim(scene, "What does it cost to leave early?", "1 of 3", choices=(("a", "Show answer"),))
    stage.caption.ask_key.hide()
    stage.now += 5
    stage.frame(State.REST).save(str(OUT / "focus-quiz.png"))
    stage.close()

    stage = Stage(GERMAN)
    places = []
    for line in ENGLISH:
        text, _, mark = line.partition(" {{")
        boxes = stage.places(mark.removesuffix("}}"))[0][0].boxes
        places.append(Place(boxes, card=text))
    stage.aim(Scene(tuple(places), dark=0.38, lens=False))
    stage.now += 5
    stage.frame(State.REST).save(str(OUT / "focus-translate.png"))
    stage.close()


def demo() -> None:
    fps = 15
    stage = Stage(LETTER)

    def hold(seconds: float) -> Iterator[QImage]:
        for _ in range(round(seconds * fps)):
            stage.now += 1 / fps
            yield stage.frame()

    def story() -> Iterator[QImage]:
        stage.dark = 0.0
        yield from hold(0.7)
        for number, seconds in enumerate((2.6, 3.4, 2.3, 2.3)):
            explained(stage, number)
            if number == 0:
                for part in range(1, 4):
                    stage.dark = part / 3
                    yield from hold(1 / fps)
            yield from hold(seconds)
        kept = [stage.places(f"{mark} :: {note}", number=n)[0][0] for n, (mark, note) in enumerate(
            (("$60", "new"), ("Reply by 1 March", "deadline"), ("two months of rent", "costly")), 1,
        )]  # fmt: skip
        stage.aim(Scene(tuple(kept), dark=0.5, lens=False), "3 places", playing=False, last=True)
        yield from hold(3.0)
        for part in range(2, -1, -1):
            stage.dark = part / 3
            yield from hold(1 / fps)
        yield from hold(0.5)

    film(OUT / "focus.gif", fps, story(), 128)
    stage.close()


if __name__ == "__main__":
    app = QApplication([])
    load_fonts()
    OUT.mkdir(parents=True, exist_ok=True)
    stills()
    if "--demo" in sys.argv:
        demo()
