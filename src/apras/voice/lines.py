"""Short stock phrases, ready before they are needed.

People answer "sure, one sec" before they have the answer. Apras does too, which only works if the
phrase plays at once, so each voice's phrases are made one time and kept as sound files. They are
fixed sentences from this file and never contain anything about the user.
"""

from __future__ import annotations

import logging
import random
import threading
import wave
from pathlib import Path

import numpy as np

from apras.voice.engines import Engine, Sound, VoiceError

log = logging.getLogger(__name__)

LINES: dict[str, tuple[str, ...]] = {
    "look": ("Let me have a look.", "Hmm, let me see.", "Sure, one sec."),
    "act": ("Okay, on it.", "Sure, I'll do that.", "Got it, give me a second."),
    "done": ("All done.", "There you go."),
    "ask": ("Is this one okay with you?", "Quick check before I do this one."),
    "missed": ("Sorry, I didn't catch that.",),
    "timer": ("Time's up.", "That's your timer."),
    "trouble": ("Hmm, that didn't work. Want to try again?",),
}


class Lines:
    def __init__(self, engine: Engine, folder: Path):
        self._engine = engine
        self._folder = folder / engine.id
        self._sounds: dict[str, Sound] = {}
        self._last = ""
        self._stop = threading.Event()

    def prepare(self) -> None:
        """Load the phrases, making any that are missing. Runs off the interface thread."""
        for kind, phrases in LINES.items():
            for number, phrase in enumerate(phrases):
                if self._stop.is_set():
                    return
                path = self._folder / f"{kind}-{number}.wav"
                try:
                    self._sounds[phrase] = _read(path, self._engine.rate)
                    continue
                except (OSError, wave.Error, EOFError):
                    pass
                try:
                    clips = list(self._engine.stream(phrase, self._stop))
                except VoiceError as exc:
                    log.info("Stock phrases are not ready: %s", exc)
                    return
                if clips and not self._stop.is_set():
                    self._sounds[phrase] = np.concatenate(clips)
                    _write(path, self._sounds[phrase], self._engine.rate)

    def close(self) -> None:
        self._stop.set()

    def pick(self, kind: str) -> Sound | None:
        """A phrase of this kind, not the same one twice in a row. None if none is ready."""
        ready = [p for p in LINES[kind] if p in self._sounds]
        fresh = [p for p in ready if p != self._last] or ready
        if not fresh:
            return None
        self._last = random.choice(fresh)  # noqa: S311
        return self._sounds[self._last]


def _read(path: Path, rate: int) -> Sound:
    with wave.open(str(path), "rb") as file:
        if file.getframerate() != rate or file.getnchannels() != 1 or file.getsampwidth() != 2:
            raise wave.Error("unexpected format")
        return np.frombuffer(file.readframes(file.getnframes()), dtype="<i2").astype(np.int16)


def _write(path: Path, sound: Sound, rate: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(sound.astype("<i2").tobytes())
    except OSError as exc:
        log.info("A stock phrase was not kept: %s", type(exc).__name__)
