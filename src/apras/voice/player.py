"""Plays sound as it arrives, and reports how loud it is so the lens can move with the voice."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from apras.voice.engines import RATE, Sound, VoiceError, resample

log = logging.getLogger(__name__)


class Player:
    """One utterance's worth of playback. The device is only open while something is playing."""

    def __init__(
        self, on_level: Callable[[float], None], on_end: Callable[[], None], rate: int = RATE
    ):
        self._source = rate
        self._on_level, self._on_end = on_level, on_end
        self._waiting: deque[Sound] = deque()
        self._lock = threading.Lock()
        self._complete = False
        self._ended = False
        self._stream: Any = None
        self._rate = rate
        self._pushed = self._played = 0
        self._cues: deque[tuple[int, Callable[[], None]]] = deque()

    def cue(self, reached: Callable[[], None]) -> None:
        """Call back when everything pushed so far has been heard, and the next sound begins."""
        with self._lock:
            self._cues.append((self._pushed, reached))

    def _open(self) -> None:
        try:
            import sounddevice
        except Exception as exc:  # Linux without a sound server fails here already
            log.info("The sound library did not load: %s", type(exc).__name__)
            raise VoiceError("Apras could not open the speakers.") from exc

        for rate in (self._source, None):
            try:
                wanted = rate or int(sounddevice.query_devices(kind="output")["default_samplerate"])
                self._stream = sounddevice.OutputStream(
                    samplerate=wanted, channels=1, dtype="int16", callback=self._fill
                )
                self._rate = wanted
                self._stream.start()
                return
            except (sounddevice.PortAudioError, ValueError) as exc:
                log.info("Output at %s Hz failed: %s", rate, type(exc).__name__)
        raise VoiceError("Apras could not open the speakers.")

    def push(self, sound: Sound) -> None:
        if self._ended or not len(sound):
            return
        if self._stream is None:
            self._open()
        with self._lock:
            piece = resample(sound, self._source, self._rate)
            self._waiting.append(piece)
            self._pushed += len(piece)

    def complete(self) -> None:
        """Nothing more is coming. `on_end` runs once what is waiting has been played."""
        self._complete = True
        if self._stream is None:
            self._end()

    def stop(self) -> None:
        with self._lock:
            self._waiting.clear()
            self._cues.clear()
        self._end()

    def _fill(self, out: Any, frames: int, when: Any, status: Any) -> None:
        filled = 0
        reached: list[Callable[[], None]] = []
        with self._lock:
            while filled < frames and self._waiting:
                head = self._waiting[0]
                part = head[: frames - filled]
                out[filled : filled + len(part), 0] = part
                filled += len(part)
                if len(part) == len(head):
                    self._waiting.popleft()
                else:
                    self._waiting[0] = head[len(part) :]
            empty = not self._waiting
            self._played += filled
            while self._cues and self._cues[0][0] < self._played:
                reached.append(self._cues.popleft()[1])
        out[filled:, 0] = 0
        for call in reached:
            call()
        if filled:
            loud = float(np.sqrt(np.mean((out[:filled, 0].astype(np.float32) / 32768) ** 2)))
            self._on_level(min(1.0, loud * 5.5))
        if empty and self._complete and not filled:
            # The device cannot be closed from its own callback.
            threading.Thread(target=self._end, daemon=True).start()

    def _end(self) -> None:
        with self._lock:
            if self._ended:
                return
            self._ended = True
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()
        self._on_end()
