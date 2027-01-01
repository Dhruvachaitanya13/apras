"""Reads replies aloud while they are being written."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QLocale, QObject, Qt, Signal, Slot

from apras.voice.engines import Engine, Sound, VoiceError
from apras.voice.lines import Lines
from apras.voice.player import Player
from apras.voice.text import Sentences

if TYPE_CHECKING:
    from PySide6.QtTextToSpeech import QTextToSpeech, QVoice

log = logging.getLogger(__name__)
PREFERRED = ("Jamie", "Oliver", "Daniel", "George", "Ryan")  # British English on macOS, Windows


class _Clip:
    """One sentence on its way: sound arrives in pieces while an earlier sentence plays."""

    def __init__(self, text: str, start: int = -1):
        self.text, self.start = text, start
        self.pieces: queue.SimpleQueue[Sound | None] = queue.SimpleQueue()
        self.problem = ""


class _Utterance:
    """One reply. Sentences are prepared in parallel and always played in order."""

    def __init__(
        self,
        engine: Engine,
        on_level: Callable[[float], None],
        on_start: Callable[[], None],
        on_end: Callable[[], None],
        on_problem: Callable[[str, list[tuple[str, int]]], None],
        make_player: Callable[..., Player] = Player,
        on_saying: Callable[[int], None] = lambda start: None,
    ):
        self._engine = engine
        self._on_start, self._on_problem = on_start, on_problem
        self._on_saying = on_saying
        self.cancel = threading.Event()
        self._clips: queue.SimpleQueue[_Clip | None] = queue.SimpleQueue()
        self._pool = ThreadPoolExecutor(engine.parallel, thread_name_prefix="speech")
        self._player = make_player(on_level, on_end, engine.rate)
        threading.Thread(target=self._play, name="speech-order", daemon=True).start()

    def add(self, text: str, start: int = -1) -> None:
        clip = _Clip(text, start)
        self._clips.put(clip)
        self._pool.submit(self._prepare, clip)

    def add_sound(self, sound: Sound) -> None:
        clip = _Clip("")
        clip.pieces.put(sound)
        clip.pieces.put(None)
        self._clips.put(clip)

    def end(self) -> None:
        self._clips.put(None)
        self._pool.shutdown(wait=False)

    def stop(self) -> None:
        self.cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._clips.put(None)
        self._player.stop()

    def _prepare(self, clip: _Clip) -> None:
        try:
            for sound in self._engine.stream(clip.text, self.cancel):
                clip.pieces.put(sound)
        except VoiceError as exc:
            clip.problem = str(exc)
        except Exception as exc:  # an engine fault must not leave the reply hanging
            clip.problem = f"Speech stopped working ({type(exc).__name__})."
        clip.pieces.put(None)

    def _play(self) -> None:
        begun = False
        unsaid: list[tuple[str, int]] = []
        problem = ""
        while (clip := self._clips.get()) is not None and not self.cancel.is_set():
            if problem:
                unsaid.append((clip.text, clip.start))
                continue
            heard = False
            if clip.start >= 0:
                self._player.cue(partial(self._on_saying, clip.start))
            while (sound := clip.pieces.get()) is not None and not self.cancel.is_set():
                try:
                    self._player.push(sound)
                except VoiceError as exc:
                    clip.problem = str(exc)
                    break
                heard = True
                if not begun:
                    begun = True
                    self._on_start()
            if clip.problem and not heard:
                problem = clip.problem
                unsaid.append((clip.text, clip.start))
        if self.cancel.is_set():
            return
        self._player.complete()
        if problem:
            self._on_problem(problem, [(text, start) for text, start in unsaid if text])


def _open_system_speech(engine: str | None, parent: QObject) -> QTextToSpeech | None:
    """Qt's speech module, or None on a Linux computer without the libraries it needs.

    It is loaded here and not with this file, so that a missing voice never stops Apras.
    """
    try:
        from PySide6.QtTextToSpeech import QTextToSpeech
    except ImportError as exc:
        log.warning("This computer's own voices cannot be used: %s", exc)
        return None
    return QTextToSpeech(engine, parent) if engine else QTextToSpeech(parent)


class SystemVoice(QObject):
    """The voices already installed on this computer. Nothing leaves it."""

    changed = Signal(bool)
    word = Signal()
    saying = Signal(int)

    def __init__(self, name: str = "", engine: str | None = None):
        super().__init__()
        self._tts = _open_system_speech(engine, self)
        self._speaking = False
        self._starts: dict[int, int] = {}
        if self._tts is None:
            return
        self._tts.stateChanged.connect(self._on_state)
        self._tts.sayingWord.connect(lambda *_: self.word.emit())
        self._tts.aboutToSynthesize.connect(self._on_next)
        self.choose(name)

    @property
    def available(self) -> bool:
        return self._tts is not None and self._tts.state() != self._tts.State.Error

    def voices(self) -> list[QVoice]:
        if self._tts is None:
            return []
        english = [
            v
            for v in self._tts.allVoices(None)  # type: ignore[arg-type]
            if v.locale().language() == QLocale.Language.English
        ]
        return english or list(self._tts.availableVoices())

    def choose(self, name: str) -> None:
        by_name = {v.name(): v for v in (self.voices() if self.available else [])}
        for candidate in [*([name] if name else []), *PREFERRED]:
            # Apple's downloadable voices sound far better than the ones a Mac starts with.
            better = [n for n in by_name if n.startswith(candidate) and "(" in n]
            match = next(iter([*better, *(n for n in by_name if n.startswith(candidate))]), None)
            if match is not None and self._tts is not None:
                self._tts.setLocale(by_name[match].locale())
                self._tts.setVoice(by_name[match])
                return

    def say(self, text: str, start: int = -1) -> None:
        if self._tts is not None and self.available and text:
            number = int(self._tts.enqueue(text))
            self._starts[number] = start
            if len(self._starts) == 1 and not self._speaking:
                self._on_next(number)  # the first one can begin before its number is known

    def stop(self) -> None:
        self._starts.clear()
        if self._tts is not None:
            self._tts.stop()

    def _on_next(self, number: int) -> None:
        start = self._starts.pop(number, -1)
        if start >= 0:
            self.saying.emit(start)

    def _on_state(self, state: QTextToSpeech.State) -> None:
        speaking = state in (state.Speaking, state.Synthesizing)
        if speaking != self._speaking:
            self._speaking = speaking
            self.changed.emit(speaking)


class Speaker(QObject):
    """The one object the app talks to. Falls back to the system voice when a better one fails."""

    started = Signal()
    finished = Signal()
    level = Signal(float)
    trouble = Signal(str)
    saying = Signal(int)  # where in the reply the sentence starts that is being heard now
    _begun = Signal(int)
    _reached = Signal(int, int)
    _ended = Signal(int)
    _failed = Signal(int, str, object)

    def __init__(self, lines_folder: Path, system: SystemVoice | None = None):
        super().__init__()
        self._folder = lines_folder
        self._system = system
        self._engine: Engine | None = None
        self._backup: Engine | None = None
        self._lines: Lines | None = None
        self._current: _Utterance | None = None
        self._number = 0
        self._open = False
        self._sentences = Sentences()
        self._broken = False
        self.speaking = False
        self.make_player: Callable[..., Player] = Player
        queued = Qt.ConnectionType.QueuedConnection
        self._begun.connect(self._on_begun, queued)
        self._ended.connect(self._on_ended, queued)
        self._failed.connect(self._on_failed, queued)
        self._reached.connect(self._on_reached, queued)

    @property
    def system(self) -> SystemVoice:
        if self._system is None:
            self._system = SystemVoice()
        if not getattr(self._system, "wired", False):
            self._system.changed.connect(self._on_system)
            self._system.word.connect(lambda: self.level.emit(0.7))
            self._system.saying.connect(self.saying)
            self._system.wired = True  # type: ignore[attr-defined]
        return self._system

    def use(self, engine: Engine | None, backup: Engine | None = None) -> None:
        """Choose a voice. None means the ones that came with this computer.

        `backup` takes over when a voice that depends on the internet lets the user down.
        """
        self.stop()
        self._backup = backup
        if self._lines is not None:
            self._lines.close()
        self._engine, self._lines, self._broken = engine, None, False
        if engine is not None:
            self._lines = Lines(engine, self._folder)
            threading.Thread(target=self._lines.prepare, name="voice-lines", daemon=True).start()

    # Speaking

    @property
    def busy(self) -> bool:
        """Something is being said or is about to be."""
        return self._open or self.speaking or self._current is not None

    def begin(self) -> None:
        """Start a reply. Its text follows in pieces through `feed`."""
        self.stop()
        self._open = True
        self._sentences = Sentences()

    def feed(self, text: str) -> None:
        if self._open:
            for sentence, start, _ in self._sentences.spans(text):
                self._say(sentence, start)

    def flush(self) -> None:
        """Say what has been written so far without waiting for more."""
        if self._open:
            for sentence, start, _ in self._sentences.last():
                self._say(sentence, start)

    def end(self) -> None:
        self.flush()
        self._open = False
        if self._current is not None:
            self._current.end()

    def say(self, text: str) -> None:
        self.begin()
        self.feed(text)
        self.end()

    def line(self, kind: str) -> bool:
        """Play a stock phrase at once, if this voice has it ready."""
        sound = self._lines.pick(kind) if self._lines is not None and not self._broken else None
        if sound is None:
            return False
        alone = not self._open and self._current is None
        self._utterance().add_sound(sound)
        if alone and self._current is not None:
            self._current.end()
        return True

    def stop(self) -> None:
        self._open = False
        self._number += 1  # anything still arriving belongs to the past
        current, self._current = self._current, None
        if current is not None:
            current.stop()
        if self._system is not None:
            self._system.stop()
        if self.speaking:
            self.speaking = False
            self.finished.emit()

    def close(self) -> None:
        self.stop()
        if self._lines is not None:
            self._lines.close()

    def _say(self, sentence: str, start: int = -1) -> None:
        if self._engine is None or self._broken:
            self.system.say(sentence, start)
        else:
            self._utterance().add(sentence, start)

    def _utterance(self) -> _Utterance:
        if self._current is None:
            assert self._engine is not None  # noqa: S101
            number = self._number
            self._current = _Utterance(
                self._engine,
                self.level.emit,
                lambda: self._begun.emit(number),
                lambda: self._ended.emit(number),
                lambda problem, rest: self._failed.emit(number, problem, rest),
                self.make_player,
                lambda start: self._reached.emit(number, start),
            )
        return self._current

    @Slot(int)
    def _on_begun(self, number: int) -> None:
        if number == self._number and not self.speaking:
            self.speaking = True
            self.started.emit()

    @Slot(int, int)
    def _on_reached(self, number: int, start: int) -> None:
        if number == self._number:
            self.saying.emit(start)

    @Slot(int)
    def _on_ended(self, number: int) -> None:
        if number != self._number:
            return
        self._current = None
        if self.speaking:
            self.speaking = False
            self.level.emit(0.0)
            self.finished.emit()

    @Slot(int, str, object)
    def _on_failed(self, number: int, problem: str, rest: list[tuple[str, int]]) -> None:
        still_open = self._open and number == self._number
        if number == self._number:
            self._current = None
        if self._backup is not None:
            waiting = self._sentences
            self.use(self._backup)
            self._open, self._sentences = still_open, waiting
        else:
            self._broken = True
        self.trouble.emit(problem)
        if rest and (still_open or not self.busy):
            for sentence, start in rest:
                self._say(sentence, start)
            if not still_open and self._current is not None:
                self._current.end()

    @Slot(bool)
    def _on_system(self, speaking: bool) -> None:
        if speaking and not self.speaking:
            self.speaking = True
            self.started.emit()
        elif not speaking and self.speaking and self._current is None and not self._open:
            self.speaking = False
            self.level.emit(0.0)
            self.finished.emit()
