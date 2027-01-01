"""Runs the focus lens: what it shows, in step with the voice, and what the user does with it.

Lives on the interface thread. Answers arrive through `feed`, and each of their sentences knows
which words in the window it is about. Text is read from the window on this computer, in the
background, and is only kept in memory.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, QRectF, QTimer, Signal, Slot

from apras.core.agent import Part, View
from apras.core.policy import may_look
from apras.core.session import Shelf
from apras.desktop.base import Desktop, DesktopError, Frame, Rect, Window
from apras.desktop.watcher import Watcher, gray, moved
from apras.features import words
from apras.features.marks import Mark, Spot, Story, Target, told
from apras.features.words import Box, Page
from apras.ui.focus import Caption, FocusLens, Place, Scene
from apras.ui.panel import Panel
from apras.ui.picker import Picker
from apras.voice.speaker import Speaker

log = logging.getLogger(__name__)

SHORTEST, PER_WORD = 2200, 330  # how long a sentence stays when nobody reads it out
ASIDE = 900  # how long the caption makes way for scrolling
LINGER = 2600  # after the last sentence
GLANCE = 9000  # when one sentence of an answer is looked up
MOST_PAGES = 6
# Marks that are worth seeing together once they have been gone through.
GATHER = ("important", "problems", "draft", "terms", "changed", "find")
# Answers in which a sentence without a mark is matched to the window by its own words.
WRITTEN = ("explain", "important", "problems", "draft", "connect", "terms", "tour", "part")
# These are for looking at and not for listening to.
SILENT = ("translate", "quiz")
UNHEARD = 5000  # when a voice has not begun after this long, go on without it
OUT_OF_VIEW = "This is out of view. Scroll to it and I’ll light it up."


WHOLE = Box(0, 0, 1, 1)


def _stamp(frame: Frame) -> Any:
    return gray(frame)[::7, ::7].copy()


@dataclass
class Telling:
    """One thing that is being shown: an answer, or something Apras found by itself."""

    story: Story
    kind: str
    window: Window | None = None
    page: Page | None = None
    frame: Frame | None = field(default=None, repr=False)
    scope: Box | None = None
    glance: bool = False  # a single sentence that was looked up from its answer
    at: int = -1
    gathered: bool = False
    again: Callable[[Page], Story | None] | None = None  # tell it anew when the window changes
    stamp: Any = field(default=None, repr=False)  # a tiny picture, to see whether it has changed
    asked: list[int] = field(default_factory=list)  # in a quiz, the questions still to come
    missed: list[int] = field(default_factory=list)
    knew: int = 0
    open: bool = False  # the fact in question has been uncovered


class Explainer(QObject):
    noticed = Signal(str)  # something to tell the user, in the conversation
    part_changed = Signal(bool)  # a part has been circled, or let go
    lit = Signal(object, int)  # the story and sentence in view now, or -1
    opened = Signal(bool)  # True when Esc should close it from any app
    closed = Signal()
    abandoned = Signal()  # closed in the middle of being walked through something
    _heard = Signal(object, str, object)  # from a watcher's thread
    _paged = Signal(object, object)  # a view's text has been read
    _done = Signal(object, object)  # a reading for `_look_now` has ended

    def __init__(
        self,
        panel: Panel,
        desktop: Desktop | None,
        speaker: Speaker,
        read: Callable[[Frame], Page | None],
        still: bool = False,
    ):
        super().__init__(panel)
        self.panel, self.desktop, self.speaker, self.read = panel, desktop, speaker, read
        self.focus, self.caption, self.picker = FocusLens(), Caption(), Picker()
        self.focus.still = still
        self.voiced = False  # sentences are being read aloud
        self.part: Part | None = None
        self.now: Telling | None = None
        self.answer: Telling | None = None  # what is being written, whether or not it is shown
        self._playing = False
        self._own = False  # the user took over, so sentences are said from here
        self._offsets: list[tuple[int, int]] = []  # where each sentence starts in what is said
        self._told = 0
        self._last_said = -1
        self._waiting = False  # for the next sentence to be written
        self._watcher: Watcher | None = None
        self._step: Future[tuple[str, str]] | None = None
        self._away = self._folded = False
        self._recent: dict[int, Page] = {}
        self._picking: tuple[Window, Frame] | None = None
        self._bounds: Rect | None = None
        self._dwell = QTimer(self, singleShot=True)
        self._dwell.timeout.connect(self._dwelt)

        self.caption.back.connect(lambda: self.step(-1))
        self.caption.forward.connect(self._forward)
        self.caption.paused.connect(self.toggle)
        self.caption.asked.connect(self.ask_here)
        self.caption.closed.connect(self.close_lens)
        self.caption.chosen.connect(self._chosen)
        self.caption.in_the_way.connect(self._step_aside)
        self._aside = QTimer(self, singleShot=True, interval=ASIDE)
        self._aside.timeout.connect(self._come_back)
        self.picker.picked.connect(self._picked)
        self.picker.cancelled.connect(self.picker_left)
        self._heard.connect(self._on_heard)
        self._paged.connect(self._on_paged)
        self._done.connect(lambda then, found: then(found))
        speaker.saying.connect(self._on_saying)
        speaker.finished.connect(self._on_quiet)

    # What others need to know

    @property
    def open(self) -> bool:
        return self.now is not None

    @property
    def playing(self) -> bool:
        """An explanation is under way, so nothing else should start by itself."""
        return self.now is not None and self._playing and not self.now.gathered

    @property
    def speaks(self) -> bool:
        """Sentences are given to the voice from here, and not as they are written."""
        return self._own and self.answer is not None and self.answer is self.now

    @property
    def guiding(self) -> bool:
        return self._step is not None and not self._step.done()

    # An answer from a model

    def begin(self, kind: str, voiced: bool) -> None:
        """A question has been asked. Its answer follows through `feed`."""
        part = self.part
        if part is None:
            self.close_lens()
        self.voiced, self._own = voiced and kind not in SILENT, False
        self.answer = Telling(Story(), kind or ("part" if part is not None else ""))
        if part is not None:
            self.answer.window, self.answer.scope = part.window, part.box
            self.answer.page, self.answer.frame = self._recent.get(part.window.id), part.frame

    @Slot(object)
    def seen(self, view: View) -> None:
        """The agent has looked at the window. Its text is on the way."""
        if self.answer is not None and self.answer.scope is None:
            self.answer.window, self.answer.frame, self.answer.page = view.window, view.frame, None
        view.page.add_done_callback(lambda _: self._paged.emit(view.frame, view))

    def _on_paged(self, frame: Frame, view: View) -> None:
        page = view.page.result()
        if page is not None:
            self._before = self._recent.get(view.window.id)
            self._remember(view.window, page)
        for telling in {id(t): t for t in (self.answer, self.now) if t is not None}.values():
            if telling.frame is frame:
                telling.page = page or Page([])
                telling.stamp = _stamp(frame)
        self._catch_up()

    def _remember(self, window: Window, page: Page) -> None:
        self._recent.pop(window.id, None)
        self._recent[window.id] = page
        while len(self._recent) > MOST_PAGES:
            self._recent.pop(next(iter(self._recent)))

    def feed(self, text: str) -> str:
        """Take in some of an answer. Returns what is to be shown and said of it."""
        if self.answer is None:
            return text
        clean = self.answer.story.feed(text)
        if self._own and self.answer is self.now:
            self._say_more()
        self._catch_up()
        return clean

    def finish(self) -> str:
        """The answer is complete."""
        if self.answer is None:
            return ""
        clean = self.answer.story.finish()
        if self._own and self.answer is self.now:
            self._say_more()
        self._catch_up()
        telling = self.answer
        if telling is self.now and self._waiting:
            self._advance()
        if telling is not self.now:
            telling.frame = None if telling.page is not None else telling.frame
            if self.now is not None and self.now.kind == "guide":
                self.close_lens()
        return clean

    def give_up(self) -> None:
        """The request failed or was stopped."""
        self.answer = self._step = None
        self.close_lens()

    def _catch_up(self) -> None:
        """Show the first sentence as soon as there is one, and then keep going."""
        telling = self.answer
        if telling is None or telling.kind in ("", "guide") or telling.window is None:
            return
        if telling.kind in SILENT:
            self._lay_out(telling)
            return
        if self.now is None or self.now.glance:
            if telling.at == -2:  # the user has closed it
                return
            first = self._next_lit(telling, -1)
            if first is None or (telling.page is None and telling.scope is None and self._reads):
                return
            self._open(telling)
            self._show(first)
            if self.voiced:
                self._dwell.start(UNHEARD)
            else:
                self._wait_for_reader()
        elif self.now is telling:
            if self._waiting and not self.voiced:
                self._advance()
            elif telling.at >= 0:
                self._light(telling.at)

    def _lay_out(self, telling: Telling) -> None:
        """Translations and covers belong to the whole window, and appear as they are written."""
        if telling.at == -2 or telling.page is None:
            return
        beats = telling.story.beats
        found = [n for n in range(len(beats)) if any(s.sure for s in self._spots(telling, n))]
        if not found:
            if telling.story.done and self.now is telling:
                self.close_lens()
            return
        fresh = self.now is not telling
        if fresh:
            self._open(telling)
            self._playing = False
        if telling.kind == "translate":
            self._show_translation(telling)
        else:
            if fresh:
                telling.at = found[0]
            done = telling.knew + len(telling.missed)
            telling.asked = found[done:] if not telling.gathered else []
            self._show_quiz(telling)

    # Translating in place

    def _show_translation(self, telling: Telling) -> None:
        places = []
        for number, beat in enumerate(telling.story.beats):
            for spot in self._spots(telling, number):
                if spot.sure:
                    places.append(Place(spot.boxes, card=beat.text))
        telling.gathered = True
        telling.at = max(0, telling.at)
        self._make_room(Scene(tuple(places)))
        self.focus.aim(Scene(tuple(places), dark=0.38, lens=False))
        if self._watcher is not None:
            self._watcher.focus(tuple(box for place in places for box in place.boxes))
        many = f"{len(places)} translated" if len(places) != 1 else "1 translated"
        self.caption.say(
            many if telling.story.done else f"{many} so far", choices=(("original", "Original"),)
        )
        self._stand_at_foot()

    # A quiz on what is in the window

    def _show_quiz(self, telling: Telling) -> None:
        if not telling.asked:
            return
        number = telling.at = telling.asked[0]
        rest = [s for n in telling.asked[1:] for s in self._spots(telling, n) if s.sure]
        now = [s for s in self._spots(telling, number) if s.sure]
        scene = Scene(
            tuple(Place(s.boxes, covered=not telling.open) for s in now),
            dark=0.38,
            veils=tuple(box for spot in rest for box in spot.boxes),
        )
        self._make_room(scene)
        self.focus.aim(scene)
        if self._watcher is not None:
            self._watcher.focus(scene.boxes)
        total = telling.knew + len(telling.missed) + len(telling.asked)
        place = total - len(telling.asked) + 1
        self.caption.say(
            telling.story.beats[number].text,
            f"{place} of {total}" if telling.story.done else str(place),
            choices=(("knew", "I knew it"), ("missed", "Not yet"))
            if telling.open
            else (("open", "Show answer"),),
        )
        self.caption.ask_key.hide()
        self._stand_by()
        self.lit.emit(telling.story, number)

    def _chosen(self, name: str) -> None:
        """A button on the caption that belongs to a quiz or a translation."""
        telling = self.now
        if telling is None:
            return
        if name == "original":
            shown = bool(self.focus.scene.places)
            if shown:
                self.focus.aim(Scene(dark=0))
                self.caption.say(self.caption.text, choices=(("original", "Translation"),))
                self.caption.stay()
            else:
                self._show_translation(telling)
        elif name == "open":
            telling.open = True
            self._show_quiz(telling)
        elif name in ("knew", "missed") and telling.asked:
            number = telling.asked.pop(0)
            telling.open = False
            if name == "knew":
                telling.knew += 1
            else:
                telling.missed.append(number)
            if telling.asked:
                self._show_quiz(telling)
            elif telling.story.done:
                self._end_quiz(telling)
        elif name == "again":
            telling.asked, telling.missed, telling.knew = list(telling.missed), [], 0
            telling.gathered = telling.open = False
            self._show_quiz(telling)
        elif name == "close":
            self.close_lens()

    def _end_quiz(self, telling: Telling) -> None:
        """Say how it went, with what was missed still lit."""
        telling.gathered = True
        total = telling.knew + len(telling.missed)
        spots = [s for n in telling.missed for s in self._spots(telling, n)]
        self.focus.aim(
            Scene(tuple(Place(s.boxes) for s in spots), dark=0.38 if spots else 0, lens=False)
        )
        text = f"You knew all {total}." if not spots else f"You knew {telling.knew} of {total}."
        again = (("again", "Try those again"),) if spots else ()
        self.caption.say(text, choices=(*again, ("close", "Done")))
        self.caption.ask_key.hide()
        self._stand_by()
        self.lit.emit(telling.story, -1)

    @property
    def _reads(self) -> bool:
        """Whether text can be found here at all."""
        from apras.desktop import reading

        return reading.available()

    def _spots(self, telling: Telling, number: int) -> tuple[Spot, ...]:
        beat = telling.story.beats[number]
        guess = telling.kind in WRITTEN and not beat.marks
        return beat.spots(telling.page, telling.scope, guess)

    def _next_lit(self, telling: Telling, after: int) -> int | None:
        """The next sentence that points at something."""
        for number in range(after + 1, len(telling.story.beats)):
            if self._spots(telling, number):
                return number
        return None

    # Opening and closing

    def _open(self, telling: Telling) -> None:
        self.now = telling
        self._playing, self._waiting, self._away = True, False, False
        self.opened.emit(True)
        if telling.window is None:
            return
        self._bounds = telling.window.bounds
        self.focus.cover(telling.window.bounds)
        self._watch(telling.window, telling.frame if telling.page is not None else None)

    def _stack(self) -> None:
        """The dark goes over the app, and Apras's own windows go over the dark."""
        self.focus.raise_()
        if self.panel.isVisible():
            self.panel.raise_()
        if self.caption.isVisible():
            self.caption.raise_()

    def _watch(self, window: Window, frame: Frame | None) -> None:
        self._unwatch()
        QTimer.singleShot(0, self, self._stack)
        if self.desktop is None:
            return
        holder: list[Watcher] = []

        def send(kind: str, data: Any) -> None:
            self._heard.emit(holder[0] if holder else None, kind, data)

        self._watcher = Watcher(self.desktop, window, send, self._read_again, frame)
        holder.append(self._watcher)

    def _read_again(self, frame: Frame) -> Page:
        return self.read(frame) or Page([])

    def _unwatch(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None

    @Slot()
    def close_lens(self) -> None:
        """Give the window back. The answer stays in the conversation."""
        guided = self.now is not None and self.now.kind == "guide"
        leaving = guided and self.answer is not None and not self.answer.story.done
        self._step = None
        telling, self.now = self.now, None
        self._dwell.stop()
        self._aside.stop()
        self._unwatch()
        self._playing = self._waiting = False
        self.focus.leave()
        self.caption.hide()
        if telling is not None and telling.kind == "quiz":
            telling.asked, telling.missed, telling.knew, telling.open = [], [], 0, False
        if telling is None:
            return
        if self._own or (telling.kind and self.voiced):
            self.speaker.stop()  # closing it also ends the talking
        self._own = False
        telling.frame = None
        if telling is self.answer and not telling.story.done:
            telling.at = -2  # do not open it again by itself
        self.lit.emit(telling.story, -1)
        if self._folded:
            self._folded = False
            self.panel.expand(focus=False)
        self.closed.emit()
        if leaving:
            self.abandoned.emit()

    # Showing one sentence

    def _show(self, number: int) -> None:
        telling = self.now
        if telling is None:
            return
        telling.at, telling.gathered, self._waiting = number, False, False
        self._light(number)
        self.lit.emit(telling.story, number)

    def _light(self, number: int, seeking: bool = False) -> None:
        """Draw a sentence's places where they are now."""
        telling = self.now
        if telling is None or self._away or telling.gathered:
            return
        spots = self._spots(telling, number)
        beat = telling.story.beats[number]
        lost = bool(beat.marks or beat.fixed) and not spots and telling.page is not None
        places = tuple(Place(s.boxes, s.note, s.problem, s.sure) for s in spots)
        joins = tuple(box for spot in spots for box in spot.joins)
        if places:
            scene = Scene(
                places, joins, 0.42 if telling.glance else 0.64, not joins, seeking=seeking
            )
        elif lost:
            scene = Scene(dark=0)
        else:  # a sentence about the whole thing leaves the lens where it is
            old = self.focus.scene
            scene = Scene(old.places, old.joins, old.dark or 0.64, old.lens, seeking=seeking)
        self._make_room(scene)
        self.focus.aim(scene)
        if self._watcher is not None:
            self._watcher.focus(scene.boxes)
        self._caption(number, OUT_OF_VIEW if lost else "")

    def _caption(self, number: int, hint: str = "") -> None:
        telling = self.now
        if telling is None or telling.window is None:
            return
        if telling.glance and not hint:
            self.caption.hide()
            return
        beats, story = telling.story.beats, telling.story
        beat = beats[number]
        unsure = any(not s.sure for s in self._spots(telling, number))
        if unsure and not hint:
            hint = "I am not sure of the exact place."
        total = f"{number + 1} of {len(beats)}" if story.done else f"{number + 1}"
        self.caption.say(
            beat.text,
            total if len(beats) > 1 else "",
            hint=hint,
            problem=any(s.problem for s in self._spots(telling, number)),
            playing=self._playing,
            steps=len(beats) > 1 or not story.done,
            first=number == 0,
            last=story.done and number == len(beats) - 1,
        )
        self._stand_by()

    def _step_aside(self) -> None:
        """Let the wheel reach the app under the caption, which takes every event it covers."""
        self.caption.hide()
        self._aside.start()

    def _come_back(self) -> None:
        if self.now is None or self._away or self.now.glance:
            return
        if self.now.kind == "translate":
            self._stand_at_foot()
        else:
            self._stand_by()

    def _stand_by(self) -> None:
        if self._aside.isActive():
            return
        window = QRectF(self.focus.geometry())
        boxes = self.focus.scene.boxes
        avoid = [self.focus.on_screen([b]) for b in (*boxes, *self.focus.scene.veils)]
        if self.panel.isVisible() and not self._folded:
            avoid.append(QRectF(self.panel.geometry()))
        self.caption.stand_by(self.focus.on_screen(boxes), window, avoid)

    def _stand_at_foot(self) -> None:
        """Keep the caption out of the way, at the bottom of the window."""
        if self._aside.isActive():
            return
        window = QRectF(self.focus.geometry())
        foot = QRectF(window.center().x() - 60, window.bottom() - 90, 120, 4)
        avoid = [QRectF(self.panel.geometry())] if self.panel.isVisible() else []
        self.caption.stand_by(foot, window, avoid)

    def _make_room(self, scene: Scene) -> None:
        """Fold the panel away when it covers what is being shown."""
        if not scene.boxes or not self.panel.expanded:
            return
        cover = QRectF(self.panel.geometry())
        if any(self.focus.on_screen([box]).intersects(cover) for box in scene.boxes):
            self._folded = True
            self.panel.collapse()

    # Keeping time

    def _dwell_for(self, number: int) -> int:
        telling = self.now
        count = len(telling.story.beats[number].text.split()) if telling else 0
        return max(SHORTEST, count * PER_WORD)

    def _wait_for_reader(self) -> None:
        if self.now is not None and self.now.at >= 0 and self._playing:
            self._dwell.start(self._dwell_for(self.now.at))

    def _dwelt(self) -> None:
        telling = self.now
        if telling is None:
            return
        over = telling.story.done and telling.at >= len(telling.story.beats) - 1
        if telling.glance or (over and not self._playing):
            self.close_lens()
        else:
            self._advance()

    def _advance(self) -> None:
        """Go to the next sentence, wait for it, or come to the end."""
        telling = self.now
        if telling is None or not self._playing:
            return
        if telling.at + 1 < len(telling.story.beats):
            self._show(telling.at + 1)
            self._wait_for_reader()
        elif not telling.story.done:
            self._waiting = True
        else:
            self._end_of_story()

    def _end_of_story(self) -> None:
        telling = self.now
        if telling is None or telling.gathered:
            return
        self._playing = False
        if telling.kind in GATHER and self._gather(telling):
            return
        if telling.kind == "read":
            self._caption(telling.at, "That is all the text in view. Scroll down and I’ll go on.")
            if self._watcher is not None:
                self._watcher.focus(())
            return
        self._caption(telling.at)
        self._dwell.start(LINGER)

    def _gather(self, telling: Telling) -> bool:
        """At the end, light up everything that was marked, with its notes."""
        places: list[Place] = []
        for number in range(len(telling.story.beats)):
            for spot in self._spots(telling, number):
                number_ = 0 if telling.kind == "find" else len(places) + 1
                places.append(Place(spot.boxes, spot.note, spot.problem, spot.sure, number_))
        if len(places) < 2:
            return False
        telling.gathered = True
        scene = Scene(tuple(places), dark=0.5, lens=False)
        self.focus.aim(scene)
        if self._watcher is not None:
            self._watcher.focus(scene.boxes)
        what = {"problems": "problems", "changed": "changes", "terms": "terms"}
        self.caption.say(
            f"{len(places)} {what.get(telling.kind, 'places')}",
            playing=False, first=telling.at < 0, last=telling.at >= 0,
        )  # fmt: skip
        self._stand_by()
        self.lit.emit(telling.story, -1)
        return True

    # The voice

    @Slot(int)
    def _on_saying(self, offset: int) -> None:
        """A sentence is being heard. Bring the lens to it."""
        telling = self.now
        if telling is None or not self._playing:
            self._last_said = offset
            return
        if self._own:
            number = next((n for at, n in reversed(self._offsets) if at <= offset), None)
        else:
            number = telling.story.at(offset)
        self._last_said = offset
        if number is None:
            return
        if number != telling.at:
            self._show(number)
        # In case the voice breaks off without a word: far longer than any sentence takes.
        self._dwell.start(UNHEARD + 2 * self._dwell_for(number))

    @Slot()
    def _on_quiet(self) -> None:
        """The voice has stopped: at the end, or because it broke."""
        telling = self.now
        if telling is None or not self._playing or not self.voiced or telling.glance:
            return
        if self._switching:
            return  # it stopped only to begin somewhere else
        if telling.kind == "read" and telling.at + 1 < len(telling.story.beats):
            self._go_to(telling.at + 1)  # these came into view while it was reading
        elif telling.at + 1 < len(telling.story.beats) or not telling.story.done:
            self._wait_for_reader()  # go on without it
        else:
            self._end_of_story()

    def _say_from(self, number: int) -> None:
        """Read out sentences starting with one that the user chose."""
        telling = self.now
        if telling is None:
            return
        self._own = self._switching = True
        self.speaker.begin()
        self._switching = False
        self._offsets, self._told, self._next_said = [], 0, number
        self._say_more()

    _next_said = 0
    _switching = False

    def _say_more(self) -> None:
        telling = self.now
        if telling is None:
            return
        while self._next_said < len(telling.story.beats):
            text = telling.story.beats[self._next_said].text
            self._offsets.append((self._told, self._next_said))
            self.speaker.feed(text + "\n")
            self._told += len(text) + 1
            self._next_said += 1
        if telling.story.done:
            self.speaker.end()

    # The user's hand on it

    def step(self, by: int) -> None:
        """Go to another sentence."""
        telling = self.now
        if telling is None or self.guiding or telling.kind in SILENT:
            return
        last = len(telling.story.beats) - 1
        if telling.gathered and telling.at >= 0:
            if by > 0:
                return
            by = 0  # back to the last one
        goal = telling.at + by
        if goal > last:
            if telling.story.done:
                self._playing = True
                self._end_of_story()
            return
        self._go_to(max(0, goal))

    def _go_to(self, number: int) -> None:
        self._dwell.stop()
        self._playing = True
        self._show(number)
        if self.voiced:
            self._say_from(number)
        else:
            self._wait_for_reader()

    def _forward(self) -> None:
        if self.guiding:
            self._end_step("next")
        else:
            self.step(1)

    def toggle(self) -> None:
        """Pause, or go on from the start of the sentence."""
        telling = self.now
        if telling is None or self.guiding or telling.kind in SILENT:
            return
        if self._playing and not telling.gathered:
            self._playing = False
            self._dwell.stop()
            if self.voiced:
                self._own = True
                self.speaker.stop()
            self._caption(telling.at)
        else:
            over = telling.gathered or telling.at >= len(telling.story.beats) - 1
            self._go_to(0 if over and telling.story.done else max(0, telling.at))

    def key(self, name: str) -> bool:
        """A key pressed in the panel while something is lit. True when it was used."""
        if self.now is None:
            return False
        plain = self.now.kind not in SILENT and not self.guiding and not self.now.glance
        if name == "escape":
            self.close_lens()
        elif name in ("left", "right") and plain:
            self.step(-1 if name == "left" else 1)
        else:
            return False
        return True

    # A sentence of an answer, looked up later

    def glance(self, telling: Telling, number: int) -> None:
        """Light up where one sentence of an answer came from."""
        if self.now is not None and self.now.story is telling.story and self.now.at == number:
            self.close_lens()
            return
        if self.guiding:
            return
        if self.now is not None and self.now.story is telling.story and not self.now.glance:
            self._go_to(number)
            return
        self.close_lens()
        window = self._window()
        if window is None or telling.window is None or window.id != telling.window.id:
            app = telling.window.app if telling.window else "another window"
            self.noticed.emit(f"That was in {app}. Bring that window to the front to see it.")
            return
        self.voiced = False
        look = Telling(
            telling.story, "", window, telling.page, scope=telling.scope, glance=True, at=number
        )

        def ready(found: tuple[Frame, Page | None] | None) -> None:
            if self.now is not None or found is None:
                return
            look.frame, page = found
            if page is not None:
                look.page = telling.page = page
                telling.stamp = _stamp(look.frame)
            self._open(look)
            self._show(number)
            self._playing = False
            self._dwell.start(GLANCE)

        self._look_now(window, ready, telling.stamp if telling.page is not None else None)

    # What Apras can do by itself, without a model

    def _window(self) -> Window | None:
        if self.desktop is None:
            return None
        try:
            window = self.desktop.active_window()
        except DesktopError:
            return None
        return window if window is not None and may_look(window.app) else None

    def _look_now(self, window: Window, then: Callable[[Any], None], stamp: Any = None) -> None:
        """Capture and read a window in the background, then go on here with (frame, page).

        When it still looks like `stamp`, its text is known and is not read again.
        """
        desktop = self.desktop

        def work() -> None:
            found = None
            try:
                assert desktop is not None  # noqa: S101
                frame = desktop.capture(window)
                known = stamp is not None and moved(stamp, _stamp(frame), (WHOLE,)) < 0.002
                found = (frame, None if known else self.read(frame))
            except DesktopError as exc:
                log.info("The window could not be read: %s", type(exc).__name__)
            self._done.emit(then, found)

        threading.Thread(target=work, name="read-text", daemon=True).start()

    def _by_itself(
        self,
        kind: str,
        voiced: bool,
        tell: Callable[[Window, Page], Story | None],
        again: bool = False,
    ) -> bool:
        """Read the window, and show what `tell` makes of it. False when there is no window."""
        window = self._window()
        if window is None:
            self.noticed.emit("There is no window here that Apras may look at.")
            return False
        self.close_lens()
        self.answer = None

        def ready(found: tuple[Frame, Page | None] | None) -> None:
            page = found[1] if found is not None else None
            if found is None or page is None:
                self.noticed.emit("Apras could not read the text in this window.")
                return
            frame = found[0]
            self._before = self._recent.get(window.id)
            story = tell(window, page)
            self._remember(window, page)
            if story is None or not story.beats or self.now is not None:
                return
            self.voiced = voiced
            telling = Telling(story, kind, window, page, frame, stamp=_stamp(frame))
            if again:
                telling.again = lambda page: tell(window, page)
            self._open(telling)
            if kind != "find" or not self._gather(telling):
                self._go_to(0)

        self._look_now(window, ready)
        return True

    _before: Page | None = None

    def find(self, wanted: str) -> bool:
        """Light up every place where some words appear."""

        def tell(window: Window, page: Page) -> Story | None:
            found = page.every(wanted)
            if not found:
                close = page.find(wanted)
                found = [close] if close is not None else []
            if not found:
                if self.now is None:  # when it only went out of view, the caption says so
                    self._not_here(window, wanted)
                return None
            return told(
                (page.around(match), Spot(match.boxes, sure=match.sure)) for match in found[:24]
            )

        return self._by_itself("find", False, tell, again=True)

    def _not_here(self, window: Window, wanted: str) -> None:
        text = ""
        reader = getattr(self.desktop, "read_text", None)
        if reader is not None:
            try:
                text = str(reader(window))
            except DesktopError:
                text = ""
        further = words.plain(wanted) in words.plain(text) if text else False
        self.noticed.emit(
            f"“{wanted}” is further down. Scroll to it, then try again."
            if further
            else f"“{wanted}” is not in the part of the window that is in view."
        )

    def read_aloud(self) -> bool:
        """Read the window's text out, with the lens on each sentence."""

        def tell(window: Window, page: Page) -> Story | None:
            found = words.readable(page)
            if not found:
                self.noticed.emit("There are no full sentences in view to read out.")
                return None
            return told((text, Spot(boxes)) for text, boxes in found)

        return self._by_itself("read", True, tell)

    def knows(self, shelf: Shelf) -> bool:
        """There is something to compare the window in front with."""
        window = self._window()
        return window is not None and bool(shelf.latest(window) or window.id in self._recent)

    def what_changed(self, shelf: Shelf, voiced: bool) -> bool:
        """Show what is new since a window was kept, or since Apras last looked at it."""
        front = self._window()
        name, kept = (front and shelf.latest(front)) or ("", None)

        def tell(window: Window, page: Page) -> Story | None:
            before = kept or self._before
            if before is None:
                self.noticed.emit(
                    "There is nothing to compare with yet. Use /keep now, and /changed later."
                )
                return None
            found, gone = words.changes(before, page)
            since = f"since you kept it as “{name}”" if kept else "since I last looked"
            if not found and not gone:
                self.noticed.emit(f"No text has changed here {since}.")
                return None
            beats: list[tuple[str, Mark | None]] = []
            for change in found[:20]:
                now, was = change.now[:90], change.before[:90]
                text = f"“{was}” is now “{now}”." if was else f"New: “{now}”."
                if len(now.split()) <= 3 and (name_ := page.label(change.boxes[0])):
                    text = f"{name_}: {text[0].lower() if not was else text[0]}{text[1:]}"
                target = Target(change.now, words.union(change.boxes).centre)
                beats.append((text, Mark((target,), note=f"was {was}" if was else "new")))
            if gone:
                listed = ", ".join(f"“{line[:50]}”" for line in gone[:3])
                more = f" and {len(gone) - 3} more" if len(gone) > 3 else ""
                beats.append((f"No longer here: {listed}{more}.", None))
            return told(beats)

        return self._by_itself("changed", voiced, tell)

    # Asking about a part

    def pick(self) -> None:
        """Let the user circle something."""
        window = self._window()
        if window is None or self.desktop is None:
            self.noticed.emit("There is no window here that Apras may look at.")
            return
        self.close_lens()
        self.clear_part()

        def ready(found: tuple[Frame, Page | None] | None) -> None:
            page = found[1] if found is not None else None
            if page is None:
                return
            self._remember(window, page)
            self.picker.page = page
            answer = self.answer
            if answer is not None and answer.scope is not None and answer.page is None:
                answer.page = page  # the question was quicker than the reading
                self._catch_up()

        try:
            frame = self.desktop.capture(window)
        except DesktopError as exc:
            self.noticed.emit(str(exc))
            return
        self._picking = (window, frame)
        if self.panel.expanded and self.panel.geometry().intersects(
            self.picker_area(window.bounds)
        ):
            self._folded = True
            self.panel.collapse()
        self.picker.open(window.bounds)
        self._look_now(window, ready)

    @staticmethod
    def picker_area(bounds: Rect) -> Any:
        from apras.ui.frame import to_logical

        return to_logical(bounds).toAlignedRect()

    def _picked(self, box: Box) -> None:
        if self._picking is None:
            return
        window, frame = self._picking
        self._picking = None
        self.set_part(window, frame, box)

    def picker_left(self) -> None:
        self._picking = None
        self._unfold()

    def _unfold(self) -> None:
        if self._folded:
            self._folded = False
            self.panel.expand(focus=False)

    def set_part(self, window: Window, frame: Frame, box: Box) -> None:
        """Ask about this piece from now on, and keep it lit while the question is written."""
        self.part = Part(window, box, frame)
        story = told([("", Spot((box,)))])
        self.now = Telling(story, "", window, self._recent.get(window.id), frame, glance=True, at=0)
        self._playing = False
        self._bounds = window.bounds
        self.focus.cover(window.bounds)
        self.focus.aim(Scene((Place((box,)),), dark=0.42))
        self._watch(window, frame)
        self.caption.hide()
        self._folded = False
        self.opened.emit(True)
        self.part_changed.emit(True)

    def ask_here(self) -> None:
        """The user wants to know more about what is lit now."""
        telling = self.now
        if telling is None or telling.window is None:
            return
        if self.guiding:
            self.panel.expand()
            self.panel.composer.setPlaceholderText("What is unclear about this step?")
            return
        boxes = self.focus.scene.boxes
        window = self._window()
        if not boxes or window is None or window.id != telling.window.id:
            self.panel.expand()
            return
        whole = words.union(boxes)
        page = telling.page
        if page is not None and (around := page.block(*whole.centre)) is not None:
            whole = whole.join(around) if around.h < 0.4 else whole
        air = Box(max(0.0, whole.x - 0.01), max(0.0, whole.y - 0.01), 0, 0)
        area = Box(
            air.x,
            air.y,
            min(1.0, whole.right + 0.01) - air.x,
            min(1.0, whole.bottom + 0.01) - air.y,
        )
        if self.voiced:
            self.speaker.stop()
        self.close_lens()
        try:
            assert self.desktop is not None  # noqa: S101
            frame = self.desktop.capture(window)
        except DesktopError as exc:
            self.noticed.emit(str(exc))
            return
        self.set_part(window, frame, area)

    def clear_part(self) -> None:
        if self.part is None:
            return
        self.part = None
        self.part_changed.emit(False)
        if self.now is not None and self.now.glance:
            self.close_lens()

    def in_front(self, window: Window | None) -> None:
        """Another window has come to the front, so a part of the old one is no longer meant."""
        if self.part is not None and window is not None and window.id != self.part.window.id:
            self.clear_part()

    # Walking the user through something

    def guide(self, step: dict[str, Any], future: Future[tuple[str, str]]) -> None:
        """Show one step, and answer `future` once the user has done it."""
        window, spot = step["window"], step["spot"]
        story = told([(step["say"], spot)])
        self._own = False
        telling = Telling(story, "guide", window, None, step["frame"])
        self._dwell.stop()
        self.now, self._step = telling, future
        self._playing, self._waiting, self._away = False, False, False
        self._bounds = window.bounds
        self.opened.emit(False)  # a step may ask the user to press Esc
        self.focus.cover(window.bounds)
        self._watch(window, step["frame"])
        telling.at = 0
        places = (Place(spot.boxes, "", False, spot.sure),) if spot else ()
        scene = Scene(places, dark=0.5 if places else 0)
        self._make_room(scene)
        self.focus.aim(scene)
        hint = {"click": "", "type": "I’ll wait while you type.", "look": ""}[step["do"]]
        if spot is not None and not spot.sure:
            hint = "It is about here. I am not sure of the exact place."
        self.caption.say(step["say"], f"Step {step['number']}", hint=hint, guide=True)
        self._stand_by()
        if self._watcher is not None:
            self._watcher.focus(scene.boxes)
            if step["do"] != "look" and places:
                self._watcher.expect(step["do"])

    def answer_step(self, text: str) -> None:
        """The user typed or said something instead of doing the step."""
        self._end_step("said", text)

    def _end_step(self, how: str, said: str = "") -> None:
        future, self._step = self._step, None
        if future is None or future.done():
            return
        future.set_result((how, said))
        if self._watcher is not None:
            self._watcher.expect("")
        self.focus.aim(Scene(dark=0))
        self.caption.say("One moment, checking.", "", steps=False)
        self.caption.ask_key.hide()
        self.caption.stay()

    # News from the window

    @Slot(object, str, object)
    def _on_heard(self, watcher: Watcher, kind: str, data: Any) -> None:
        telling = self.now
        if watcher is not self._watcher or telling is None:
            return
        if kind == "page":
            page, window = data
            telling.page, telling.window = page, window
            self._remember(window, page)
            telling.stamp = None
            if self._away:
                return
            if telling.kind == "read":
                self._read_on(telling, page)
            elif telling.again is not None:
                self._tell_again(telling, page)
            else:
                self._replace(telling)
        elif kind == "lost":
            if telling.kind == "translate" or telling.gathered:
                self.focus.aim(Scene(dark=0))  # nothing may stay on the wrong words
            elif telling.kind != "quiz" and telling.at >= 0 and not self.guiding:
                self._light(telling.at, seeking=True)
        elif kind == "moved":
            self._bounds = data
            self.focus.cover(data)
            if self.caption.isVisible():
                self._stand_by()
        elif kind == "away":
            self._away = True
            if self._playing and self.voiced:
                self._own = True
                self.speaker.stop()
            self._dwell.stop()
            self.focus.leave()
            self.caption.hide()
        elif kind == "back":
            self._away = False
            if self.guiding:
                self._replace(telling)
            elif self._playing and not telling.glance:
                self._go_to(max(0, telling.at))
            elif telling.kind in SILENT or telling.gathered:
                self._replace(telling)
            elif telling.at >= 0:
                self._light(telling.at)
        elif kind == "gone":
            self.close_lens()
        elif kind == "did":
            self._end_step(data)

    def _replace(self, telling: Telling) -> None:
        """The words have new places. Put the light there."""
        if self._away:
            return
        if telling.kind == "translate":
            self._show_translation(telling)
        elif telling.kind == "quiz":
            self._end_quiz(telling) if telling.gathered else self._show_quiz(telling)
        elif telling.gathered:
            telling.gathered = False
            self._gather(telling)
        elif self.guiding or (telling.glance and self.part is not None):
            # These places were not found by their words, so they cannot be followed.
            if self.part is not None and not self.guiding:
                self.clear_part()
                self.noticed.emit("The window has moved on, so the part you circled is gone.")
        elif telling.at >= 0:
            self._light(telling.at)

    def _tell_again(self, telling: Telling, page: Page) -> None:
        """The window has changed under words that were looked for. Look for them again."""
        assert telling.again is not None  # noqa: S101
        story = telling.again(page)
        if story is None:  # they have gone out of view
            for beat in telling.story.beats:
                beat.fixed, beat.marks = (), beat.marks or [Mark((Target("\u0000"),))]
            telling.gathered = False
            self._light(max(0, telling.at))
            return
        telling.story = story
        telling.at = min(telling.at, len(story.beats) - 1)
        if telling.at < 0 or telling.gathered:
            if self._gather(telling):
                return
            telling.at = 0
        telling.gathered = False
        self._light(telling.at)

    def _read_on(self, telling: Telling, page: Page) -> None:
        """The text has moved while it is read aloud, and more may have come into view."""
        now = {words.plain(text): (text, boxes) for text, boxes in words.readable(page)}
        for beat in telling.story.beats:
            found = now.pop(words.plain(beat.text), None)
            beat.fixed = (Spot(found[1]),) if found else ()
            beat.marks = [] if found else [Mark((Target(beat.text),))]
        reading = self.speaker.busy
        first = len(telling.story.beats)
        for text, boxes in now.values():
            telling.story.add(text, Spot(boxes))
        if not reading and first < len(telling.story.beats) and telling.at == first - 1:
            self._go_to(first)
        else:
            self._light(telling.at)

    # The end

    def forget(self) -> None:
        """A new conversation. Nothing that was read stays."""
        self.close_lens()
        self.clear_part()
        self.answer = None
        self._recent.clear()
        self._before = None

    def apply(self, still: bool) -> None:
        self.focus.still = still

    def shut(self) -> None:
        self._step = None
        self._unwatch()
        self._dwell.stop()
        for widget in (self.focus, self.caption, self.picker):
            widget.close()
