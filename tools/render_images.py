"""Render the README images from the real interface.

    python tools/render_images.py          stills
    python tools/render_images.py --demo   also demo.gif and board.gif (needs ffmpeg)

The panel, lens, whiteboard and markers are the shipped widgets. The mail window is a drawing.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "2")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QVariantAnimation  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget  # noqa: E402

import apras.ui.frame as frame_module  # noqa: E402
import apras.ui.lens as lens_module  # noqa: E402
from apras.core.session import Shelf  # noqa: E402
from apras.desk import Desk  # noqa: E402
from apras.desktop.base import Rect  # noqa: E402
from apras.features.board import Stroke  # noqa: E402
from apras.ui.board import Ink, Whiteboard  # noqa: E402
from apras.ui.cards import PlacesCard  # noqa: E402
from apras.ui.frame import Pointers, WindowFrame  # noqa: E402
from apras.ui.lens import Lens, State  # noqa: E402
from apras.ui.panel import TALLEST, Panel  # noqa: E402
from apras.ui.theme import DAY, NIGHT, alpha, font, load_fonts  # noqa: E402

OUT = ROOT / "docs" / "images"
RATIO = 2
WIDTH, HEIGHT = 1280, 760


def canvas(width: int, height: int) -> QImage:
    image = QImage(width * RATIO, height * RATIO, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(RATIO)
    image.fill(Qt.GlobalColor.transparent)
    return image


def settle(app: QApplication, rounds: int = 12) -> None:
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


def no_focus_rings(view: Panel) -> None:
    for widget in (view.lens, *view.findChildren(QAbstractButton)):
        widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def open_panel(app: QApplication, theme: str, fill: Callable[[Panel], None]) -> Panel:
    view = Panel(theme, reduce_motion=True)
    no_focus_rings(view)
    view.expand()
    settle(app, 2)
    fill(view)
    settle(app)
    view.lens.settle()
    view.composer.clearFocus()
    settle(app)
    return view


def paint_widget(painter: QPainter, widget: QWidget, at: QPoint) -> None:
    widget.render(painter, at, widget.rect(), QWidget.RenderFlag.DrawChildren)


def still(app: QApplication, theme: str, fill: Callable[[Panel], None], name: str) -> None:
    view = open_panel(app, theme, fill)
    image = canvas(view.width(), view.height())
    painter = QPainter(image)
    paint_widget(painter, view, QPoint())
    painter.end()
    image.save(str(OUT / name))
    view.close()


# Conversations


def app_picture(top: str, bottom: str, letter: str = "") -> QPixmap:
    """A made-up app icon. Real ones belong to their makers, so none are used here."""
    pixmap = QPixmap(128, 128)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint = QLinearGradient(QPointF(0, 0), QPointF(0, 128))
    paint.setColorAt(0, QColor(top))
    paint.setColorAt(1, QColor(bottom))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(paint)
    p.drawRoundedRect(QRectF(6, 6, 116, 116), 27, 27)
    if letter:
        p.setPen(QColor("#FFFFFF"))
        p.setFont(font(64, QFont.Weight.DemiBold))
        p.drawText(QRectF(0, -3, 128, 128), Qt.AlignmentFlag.AlignCenter, letter)
    else:
        pen = QPen(QColor("#FFFFFF"), 7)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(30, 40, 68, 48), 6, 6)
        p.drawPolyline([QPointF(32, 44), QPointF(64, 68), QPointF(96, 44)])
    p.end()
    return pixmap


def mail(view: Panel) -> None:
    view.show_app("Mail", app_picture("#E08A5B", "#B8512F"))


def code(view: Panel) -> None:
    view.show_app("Code", app_picture("#6C7BD8", "#3C479C", "{ }"))


def empty(view: Panel) -> None:
    mail(view)
    view.conversation.show_empty()
    view.wake_toggle.setChecked(True)
    view.set_state(State.REST, "Not looking", "Say “Hey Gemini”")


def looking(view: Panel) -> None:
    code(view)
    c = view.conversation
    c.ask("Why won’t this build?")
    c.add_text(
        "The compiler can’t find `httpx`. It’s listed under **dev** dependencies, but "
        "`client.py` imports it at runtime.\n\nMove it to the main list, then reinstall:\n\n"
        "```\npip install -e .\n```"
    )
    c.finish()
    c.ask("Fix that line for me")
    c.add_action("Double-click “dev”", "done")
    c.add_action("Type “dependencies”", "running")
    view.set_busy(True)
    view.set_state(State.LOOKING, "Looking at Code", "Only this window")


def asking(view: Panel) -> None:
    mail(view)
    c = view.conversation
    c.ask("Tell Priya I can make it at 6:30")
    c.add_action("Click “Reply”", "done")
    c.add_action("Write “Hi Priya, 6:30 works for me.”", "done")
    c.confirm("Click “Send”", "Mail", False, lambda value: None)
    view.voice_toggle.setChecked(True)
    view.set_busy(True)
    view.set_state(State.ASKING, "Waiting for your OK", "In Mail")


def listening(view: Panel) -> None:
    mail(view)
    c = view.conversation
    c.ask("What do they need from me?")
    c.add_text("Just a time. They can do **6:30** or **8:15**, for four people.")
    c.finish()
    view.wake_toggle.setChecked(True)
    view.voice_toggle.setChecked(True)
    view.set_listening(True)
    settle(QApplication.instance(), 3)  # type: ignore[arg-type]
    for index in range(60):
        view.set_level(abs(math.sin(index * 0.5) * math.sin(index * 0.13)) * 0.9)
    view.set_state(State.LISTENING, "Listening", "Speak now")


def charted(view: Panel) -> None:
    view.show_app("Numbers", app_picture("#57B894", "#2B7F62", "#"))
    c = view.conversation
    c.ask("How did signups go?")
    organic, paid = [120, 132, 141, 150, 190, 214, 220, 248], [80, 95, 90, 70, 60, 64, 58, 61]
    days = ["1 Nov", "8 Nov", "15 Nov", "22 Nov", "29 Nov", "6 Dec", "13 Dec", "20 Dec"]
    series = [{"name": "Organic", "values": organic}, {"name": "Paid", "values": paid}]
    data = {"kind": "line", "title": "Signups per week", "labels": days, "series": series}
    Desk(view, Shelf(), None, still=True).chart(data)
    c.add_text("Organic doubled, while paid slipped by a quarter.")
    c.finish()
    view.set_state(State.REST, "Not looking", "Until you ask about it")


def quizzed(view: Panel) -> None:
    view.show_app("Preview", app_picture("#7FA6D8", "#3E659B", "P"))
    view.conversation.ask("/quiz")
    desk = Desk(view, Shelf(), None, still=True)
    first = {
        "question": "Where do the light-dependent reactions happen?",
        "options": ["In the stroma", "In the thylakoid membrane", "In the mitochondria"],
        "answer": 1,
        "why": "Chlorophyll sits in the thylakoid membrane, so that is where light is caught.",
    }
    desk.ask_quiz({"title": "Photosynthesis", "questions": [first] * 5})
    assert desk.quiz is not None
    desk.quiz.choices[1].click()
    view.set_state(State.REST, "Not looking", "Until you ask about it")


def offering(view: Panel) -> None:
    mail(view)
    view.conversation.show_empty()
    view.composer.setPlainText("/")


PULL_REQUEST: dict[str, Any] = {
    "title": "How a pull request ships",
    "layout": "down",
    "items": [
        {"id": "open", "text": "Pull request opened", "kind": "round", "colour": "ice"},
        {"id": "ci", "text": "Run tests and type checks"},
        {"id": "ok", "text": "All green?", "kind": "diamond", "colour": "amber"},
        {"id": "fix", "text": "Push a fix", "colour": "rose"},
        {"id": "review", "text": "Review by a teammate"},
        {"id": "stage", "text": "Deploy to staging"},
        {"id": "live", "text": "Live in production", "kind": "round", "colour": "mint"},
    ],
    "links": [
        {"from": "open", "to": "ci"},
        {"from": "ci", "to": "ok"},
        {"from": "ok", "to": "review", "label": "Yes"},
        {"from": "ok", "to": "fix", "label": "No"},
        {"from": "fix", "to": "ci"},
        {"from": "review", "to": "stage"},
        {"from": "stage", "to": "live"},
    ],
}
PLATFORM: dict[str, Any] = {
    "title": "Healthcare data platform",
    "layout": "right",
    "items": [
        {"id": "a", "text": "Hospital records", "kind": "round"},
        {"id": "b", "text": "Public datasets", "kind": "round"},
        {"id": "c", "text": "Provider registry", "kind": "round"},
        {"id": "in", "text": "Python ingestion", "colour": "ice"},
        {"id": "db", "text": "DuckDB warehouse", "colour": "mint"},
        {"id": "dbt", "text": "dbt models and tests", "colour": "mint"},
        {"id": "bi", "text": "Power BI report", "colour": "amber"},
        {"id": "rag", "text": "Ask-the-data assistant", "colour": "rose"},
    ],
    "links": [
        {"from": "a", "to": "in"},
        {"from": "b", "to": "in"},
        {"from": "c", "to": "in"},
        {"from": "in", "to": "db", "label": "raw tables"},
        {"from": "db", "to": "dbt"},
        {"from": "dbt", "to": "bi", "label": "marts"},
        {"from": "dbt", "to": "rag"},
        {"from": "db", "to": "rag", "label": "documents"},
    ],
}


def board_still(app: QApplication, theme: str, name: str) -> None:
    board = Whiteboard(theme, still=True)
    board.resize(1080, 560)
    board.show()
    board.draw(PLATFORM)
    settle(app)
    image = canvas(board.width(), board.height())
    board.render(image)
    image.save(str(OUT / name))
    board.close()


def marked(app: QApplication) -> None:
    """The mail window with markers on it."""
    view = open_panel(app, "dark", mail)
    view.conversation.ask("How do I answer this?")
    labels = ["Open the reply", "Write it here", "Send it"]
    view.conversation.add_card(PlacesCard(labels, view.theme))
    view.set_state(State.REST, "Not looking", "Until you ask about it")
    settle(app)
    view.lens.settle()
    frame_module.to_logical = lambda r: QRectF(r.x, r.y, r.width, r.height)
    marks = Pointers()
    marks.still = True
    left, top = MAIL.left() + 40, MAIL.top()
    places = (Rect(left, 40, 96, 36), Rect(left, top + 290, 556, 100), Rect(left + 18, 494, 84, 40))
    places = (Rect(MAIL.right() - 130, top + 74, 90, 38), *places[1:])
    marks.show_spots(
        Rect(MAIL.x(), MAIL.y(), MAIL.width(), MAIL.height()),
        list(zip(places, labels, strict=True)),
    )
    image = scene(view, "", False, 0.0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#B9C6C8"), 1.2))
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(QRectF(places[0].x, places[0].y, 90, 38), 9, 9)
    painter.setPen(QColor("#1B2A2E"))
    painter.setFont(font(16, QFont.Weight.Medium))
    reply = QRectF(places[0].x, places[0].y, 90, 38)
    painter.drawText(reply, Qt.AlignmentFlag.AlignCenter, "Reply")
    painter.translate(MAIL.topLeft())
    for number, ((spot, label), tag) in enumerate(
        zip(marks._spots, marks._tags, strict=True), start=1
    ):
        marks.draw(painter, spot, tag, number, label)
    painter.end()
    image.save(str(OUT / "markers.png"))
    marks.close()
    view.close()


def lens_states() -> None:
    states = (
        (State.REST, "Not looking", 0.0),
        (State.LISTENING, "Listening", 0.6),
        (State.THINKING, "Thinking", 0.0),
        (State.LOOKING, "Looking", 0.0),
        (State.ASKING, "Waiting for you", 0.0),
    )
    for theme, name in ((NIGHT, "lens-dark.png"), (DAY, "lens-light.png")):
        image = canvas(1000, 250)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.body))
        painter.drawRoundedRect(QRectF(0, 0, 1000, 250), 18, 18)
        for index, (state, label, level) in enumerate(states):
            lens = Lens(148)
            lens.theme = theme
            lens.set_state(state)
            lens.set_level(level)
            lens._angle = 1.1 if state is State.THINKING else 0.0
            lens.settle()
            lens.render_lens(painter, QPointF(105 + index * 197.5, 108), 78)
            painter.setPen(QColor(theme.text))
            painter.setFont(font(16, QFont.Weight.Medium))
            box = QRectF(6 + index * 197.5, 204, 198, 28)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
        image.save(str(OUT / name))


# A desktop with a mail window


MAIL = QRectF(56, 92, 636, 540)


def desktop(painter: QPainter, reply: str | None, sent: bool) -> None:
    ground = QLinearGradient(QPointF(0, 0), QPointF(WIDTH, HEIGHT))
    ground.setColorAt(0, QColor("#D9CFCB"))
    ground.setColorAt(0.55, QColor("#B9C6C6"))
    ground.setColorAt(1, QColor("#8FA9AC"))
    painter.fillRect(QRectF(0, 0, WIDTH, HEIGHT), ground)
    painter.setPen(Qt.PenStyle.NoPen)
    for spread in range(14, 0, -1):
        painter.setBrush(alpha("#0B1D22", 0.012))
        grow = spread * 2.4
        painter.drawRoundedRect(
            MAIL.adjusted(-grow, 6 - grow, grow, 10 + grow), 14 + grow, 14 + grow
        )
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(MAIL, 12, 12)

    left, top = MAIL.left() + 40, MAIL.top()
    ink, soft = QColor("#1B2A2E"), QColor("#64757A")

    def write(x: float, y: float, text: str, size: int, weight: Any, color: QColor) -> None:
        painter.setPen(color)
        painter.setFont(font(size, weight))
        painter.drawText(QPointF(x, y), text)

    normal, medium, bold = QFont.Weight.Normal, QFont.Weight.Medium, QFont.Weight.DemiBold
    for index in range(3):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#D5DCDD"))
        painter.drawEllipse(QPointF(MAIL.left() + 24 + index * 20, top + 24), 6, 6)
    write(left, top + 92, "Dinner on Thursday?", 27, bold, ink)
    write(left, top + 126, "Priya to you", 16, normal, soft)
    for index, line in enumerate(
        (
            "Hi! The new place finally has a table for four.",
            "They can do 6:30 or 8:15. Which works better for you?",
        )
    ):
        write(left, top + 176 + index * 27, line, 18, normal, ink)
    write(left, top + 246, "Priya", 18, normal, ink)

    if reply is None:
        painter.setPen(QPen(QColor("#B9C6C8"), 1.2))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(QRectF(left, top + 290, 96, 40), 9, 9)
        write(left + 26, top + 316, "Reply", 16, medium, ink)
    else:
        box = QRectF(left, top + 290, MAIL.width() - 80, 170)
        painter.setPen(QPen(QColor("#B9C6C8"), 1.2))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(box, 10, 10)
        write(left + 18, top + 326, "Sent" if sent else reply, 18, normal, soft if sent else ink)
        if not sent:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#2B6CB0"))
            painter.drawRoundedRect(QRectF(left + 18, top + 402, 84, 40), 9, 9)
            write(left + 42, top + 428, "Send", 16, medium, QColor("#FFFFFF"))


def scene(view: Panel, reply: str | None, sent: bool, frame: float) -> QImage:
    image = canvas(WIDTH, HEIGHT)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    desktop(painter, reply, sent)
    if frame > 0:
        WindowFrame.draw(painter, MAIL.adjusted(-9, -9, 9, 9), frame)
    # The lens stays in its corner, and the body grows upwards from it.
    corner = QPoint(WIDTH - view.width() - 14, HEIGHT - view.height() - 12)
    paint_widget(painter, view, corner)
    painter.end()
    return image


def hero(app: QApplication) -> None:
    view = open_panel(app, "dark", asking)
    view.set_state(State.LOOKING, "Looking at Mail", "Only this window")
    view.conversation.clear()
    view.conversation.ask("Tell Priya I can make it at 6:30")
    view.conversation.add_action("Click “Reply”", "done")
    view.conversation.add_action("Write “Hi Priya, 6:30 works for me.”", "running")
    settle(app)
    view.lens.settle()
    scene(view, "Hi Priya, 6:30 works for me.", False, 1.0).save(str(OUT / "hero.png"))
    view.close()


# The demo


class Clock:
    now = 100.0

    @classmethod
    def monotonic(cls) -> float:
        return cls.now


def film(target: Path, fps: int, images: Iterator[QImage], colours: int = 160) -> None:
    palette = (
        f"fps={fps},scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors={colours}"
        ":stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    )
    raw = f"{WIDTH * RATIO}x{HEIGHT * RATIO}"
    command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra"]
    command += ["-s", raw, "-r", str(fps), "-i", "-", "-vf", palette, str(target)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        assert encoder.stdin is not None
        for image in images:
            encoder.stdin.write(bytes(image.constBits()))
        encoder.stdin.close()


def step(animation: QVariantAnimation, milliseconds: int) -> bool:
    """Move an animation on by hand. Drawing a frame takes longer than showing it."""
    kinds = animation.State
    if animation.state() == kinds.Running:
        animation.pause()
    if animation.state() != kinds.Paused:
        return False
    now = animation.currentTime() + milliseconds
    if now >= animation.duration():
        animation.setCurrentTime(animation.duration())
        animation.stop()
        return True
    animation.setCurrentTime(now)
    return False


def type_out(view: Panel, text: str) -> Iterator[None]:
    for end in range(2, len(text) + 2, 2):
        view.composer.setPlainText(text[:end])
        cursor = view.composer.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        view.composer.setTextCursor(cursor)
        yield


def board_demo(app: QApplication) -> None:
    """Ask for a drawing, watch it being drawn, mark it by hand, and ask for a change."""
    fps = 15
    lens_module.time = Clock  # type: ignore[attr-defined]
    view = Panel("dark", reduce_motion=True)
    view.expand()
    view.reduce_motion = view.lens.reduce_motion = False
    no_focus_rings(view)
    view.show_app("Code", app_picture("#6C7BD8", "#3C479C", "{ }"))
    view.conversation.show_empty()
    view.set_state(State.REST, "Not looking", "Until you ask about it")
    board = Whiteboard("dark")
    board.resize(860, 712)
    board.show()
    settle(app, 25)

    def frame() -> QImage:
        for _ in range(4):
            Clock.now += 1 / fps / 4
            view.lens._tick()
        app.processEvents()
        if step(view._growth, round(1000 / fps)):
            view._height = view._goal
            view._on_grown()
        step(board.sheet._entrance, round(1000 / fps))
        app.processEvents()
        image = canvas(WIDTH, HEIGHT)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ground = QLinearGradient(QPointF(0, 0), QPointF(WIDTH, HEIGHT))
        for at, colour in ((0, "#D9CFCB"), (0.55, "#B9C6C6"), (1, "#8FA9AC")):
            ground.setColorAt(at, QColor(colour))
        painter.fillRect(QRectF(0, 0, WIDTH, HEIGHT), ground)
        paper = QImage(board.size() * RATIO, QImage.Format.Format_ARGB32_Premultiplied)
        paper.setDevicePixelRatio(RATIO)
        board.render(paper)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(24, 24, board.width(), board.height()), 12, 12)
        painter.setClipPath(shape)
        painter.drawImage(QPointF(24, 24), paper)
        painter.setClipping(False)
        corner = QPoint(WIDTH - view.width() - 14, HEIGHT - view.height() - 12)
        paint_widget(painter, view, corner)
        painter.end()
        return image

    def frames(seconds: float) -> Iterator[QImage]:
        for _ in range(round(seconds * fps)):
            yield frame()

    def answer(question: str, drawing: dict[str, Any], reply: str) -> Iterator[QImage]:
        for _ in type_out(view, question):
            yield frame()
        yield from frames(0.3)
        view.composer.clear()
        view.conversation.ask(question)
        view.set_busy(True)
        view.set_state(State.THINKING, "Thinking", "One moment")
        yield from frames(0.9)
        view.conversation.add_action("Drew on the whiteboard", "done")
        board.draw(drawing)
        view.show_app("Whiteboard")
        view.set_state(State.ACTING, "Drawing", "On the whiteboard")
        yield from frames(1.7)
        view.conversation.add_text(reply)
        view.conversation.finish()
        view.set_busy(False)
        view.set_state(State.REST, "Not looking", "Until you ask about it")
        settle(app, 3)
        yield from frames(0.5)

    def story() -> Iterator[QImage]:
        yield from frames(0.7)
        yield from answer(
            "/board how our pull requests ship", PULL_REQUEST, "Seven steps, with one loop back."
        )
        sheet = board.sheet
        board.tools["pen"].click()
        board._pick("amber")
        stage = sheet.board.items["stage"]
        around = Stroke([(stage.x + stage.width / 2 + 16, stage.y - 4)], "amber")
        sheet.remember()
        sheet.board.strokes.append(around)
        ink = Ink(around, sheet)
        sheet.scene().addItem(ink)
        for turn in range(1, 23):
            angle = turn / 21 * 2 * math.pi
            across, down = stage.width / 2 + 16 + turn * 0.25, stage.height / 2 + 13
            around.points.append(
                (stage.x + across * math.cos(angle), stage.y - 4 + down * math.sin(angle))
            )
            ink.refresh()
            yield frame()
        board.tools["move"].click()
        yield from frames(0.5)
        change = {
            "items": [
                {"id": "ok2", "text": "Healthy?", "kind": "diamond", "colour": "amber"},
                {"id": "back", "text": "Roll back", "colour": "rose"},
            ],
            "unlink": [{"from": "stage", "to": "live"}],
            "links": [
                {"from": "stage", "to": "ok2"},
                {"from": "ok2", "to": "live", "label": "Yes"},
                {"from": "ok2", "to": "back", "label": "No"},
            ],
        }
        yield from answer(
            "Add a health check after the one I circled", change, "Added, with a way back."
        )
        yield from frames(2.4)

    film(OUT / "board.gif", fps, story(), colours=128)
    board.close()
    view.close()


def demo(app: QApplication) -> None:
    fps = 15
    lens_module.time = Clock  # type: ignore[attr-defined]
    view = Panel("dark", reduce_motion=True)
    view.expand()
    view.reduce_motion = view.lens.reduce_motion = False
    no_focus_rings(view)
    mail(view)
    view.conversation.show_empty()
    view.set_state(State.REST, "Not looking", "Until you ask about it")
    settle(app, 25)
    state: dict[str, Any] = {"reply": None, "sent": False, "frame": 0.0}

    def frames(seconds: float) -> Iterator[QImage]:
        for _ in range(round(seconds * fps)):
            for _ in range(4):
                Clock.now += 1 / fps / 4
                view.lens._tick()
            state["frame"] = max(0.0, state["frame"] - 0.7 / fps)
            app.processEvents()
            if step(view._growth, round(1000 / fps)):
                view._height = view._goal
                view._on_grown()
            app.processEvents()
            yield scene(view, state["reply"], state["sent"], min(1.0, state["frame"]))

    def look() -> None:
        state["frame"] = 1.5
        view.set_state(State.LOOKING, "Looking at Mail", "Only this window")

    def think() -> None:
        view.conversation.set_waiting(True)
        view.set_state(State.THINKING, "Thinking", "One moment")

    def act(text: str) -> None:
        view.conversation.add_action(text, "running")
        view.set_state(State.ACTING, "Working in Mail", text)

    def story() -> Iterator[QImage]:
        c = view.conversation
        yield from frames(0.8)
        question = "Tell Priya I can make it at 6:30"
        for _ in type_out(view, question):
            yield from frames(1 / fps)
        yield from frames(0.4)
        view.composer.clear()
        c.ask(question)
        view.set_busy(True)
        look()
        yield from frames(1.1)
        think()
        yield from frames(0.7)
        act("Click “Reply”")
        yield from frames(0.5)
        state["reply"] = ""
        c.add_action("Click “Reply”", "done")
        text = "Hi Priya, 6:30 works for me."
        act("Write “Hi Priya, 6:30 works for me.”")
        for end in range(3, len(text) + 3, 3):
            state["reply"] = text[:end]
            yield from frames(1 / fps)
        c.add_action("Write “Hi Priya, 6:30 works for me.”", "done")
        look()
        yield from frames(0.8)
        card = c.confirm("Click “Send”", "Mail", False, lambda value: None)
        view.set_state(State.ASKING, "Waiting for your OK", "In Mail")
        yield from frames(2.2)
        card.yes.setDown(True)
        yield from frames(0.2)
        card.yes.click()
        act("Click “Send”")
        yield from frames(0.5)
        state["sent"] = True
        c.add_action("Click “Send”", "done")
        look()
        yield from frames(0.9)
        think()
        yield from frames(0.5)
        for piece in ("Sent. ", "Priya knows ", "you’ll be ", "there at 6:30."):
            c.add_text(piece)
            settle(app, 3)
            yield from frames(0.15)
        c.finish()
        view.set_busy(False)
        view.set_state(State.REST, "Not looking", "Until you ask about it")
        yield from frames(2.6)

    film(OUT / "demo.gif", fps, story())
    view.close()


def main() -> None:
    app = QApplication([])
    Panel._tallest = lambda self: TALLEST  # type: ignore[method-assign]  # no real screen here
    load_fonts()
    OUT.mkdir(parents=True, exist_ok=True)
    still(app, "dark", empty, "panel-empty-dark.png")
    still(app, "dark", looking, "panel-looking-dark.png")
    still(app, "light", asking, "panel-asking-light.png")
    still(app, "dark", listening, "panel-listening-dark.png")
    still(app, "dark", charted, "panel-chart-dark.png")
    still(app, "light", quizzed, "panel-quiz-light.png")
    still(app, "dark", offering, "panel-shortcuts-dark.png")
    board_still(app, "dark", "board-dark.png")
    board_still(app, "light", "board-light.png")
    marked(app)
    lens_states()
    hero(app)
    if "--demo" in sys.argv:
        board_demo(app)
        demo(app)


if __name__ == "__main__":
    main()
