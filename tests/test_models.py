"""Speech and hand tracking with the real model files. Run `apras setup` first."""

from __future__ import annotations

import os
import re
import sys
import time
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from apras import models
from apras.workers.ears import BLOCK, RATE, EarsEngine
from apras.workers.host import Worker

FIXTURES = Path(__file__).parent / "fixtures"
VOICE = models.needed(voice=True)
HANDS = models.needed(gestures=True)
SPEECH = models.needed(speech=True)
pytestmark = pytest.mark.models


@pytest.fixture(scope="module")
def engine() -> EarsEngine:
    if models.missing(VOICE):
        pytest.skip("voice models are not downloaded")
    paths = {
        "wake": str(models.MODELS["wake"].path),
        "vad": str(models.MODELS["vad"].path),
        "stt": str(models.MODELS["stt-base"].path),
    }
    return EarsEngine(paths, "hey gemini")


def hear(engine: EarsEngine, *names: str) -> list[Any]:
    """Play clips to the engine with a second of quiet before each, and a long one at the end."""
    pieces: list[Any] = []
    for name in names:
        with wave.open(str(FIXTURES / name)) as clip:
            pieces += [np.frombuffer(clip.readframes(clip.getnframes()), "<i2") / 32768]
        pieces += [np.zeros(RATE)]
    speech = np.concatenate(pieces[:-1])
    noise = np.random.default_rng(0).normal(0, 0.002, len(speech) + 9 * RATE)
    noise[RATE : RATE + len(speech)] += speech
    audio = noise.astype(np.float32)
    events = []
    for start in range(0, len(audio) - BLOCK, BLOCK):
        events += [e for e in engine.feed(audio[start : start + BLOCK]) if e[0] != "level"]
    return events


def test_wake_word_then_question(engine: EarsEngine) -> None:
    engine.wake_enabled = True
    assert hear(engine, "hey_gemini.wav") == [
        ("wake",),
        ("heard", "what does this error message mean?"),
    ]


def test_ordinary_speech_is_ignored(engine: EarsEngine) -> None:
    engine.wake_enabled = True
    assert hear(engine, "no_wake_word.wav") == []


def test_nothing_is_heard_with_the_wake_word_off(engine: EarsEngine) -> None:
    engine.wake_enabled = False
    assert hear(engine, "hey_gemini.wav") == []


def test_dictation_needs_no_wake_word(engine: EarsEngine) -> None:
    engine.wake_enabled = False
    engine.begin()
    assert hear(engine, "no_wake_word.wav")[0] == (
        "heard",
        "Remember to water the plants this evening.",
    )


def test_typing_by_voice_goes_on_from_one_sentence_to_the_next(engine: EarsEngine) -> None:
    engine.wake_enabled = False
    engine.dictate()
    events = hear(engine, "no_wake_word.wav", "hey_gemini.wav")
    heard = [event[1] for event in events if event[0] == "heard"]
    assert heard[0] == "Remember to water the plants this evening."
    assert "what does this error message mean" in heard[-1].lower()
    assert events[-1] == ("quiet",) and engine.capturing, "it waits, and does not give up by itself"
    engine.cancel()
    assert not engine.capturing and not engine.continuous


def test_what_apras_says_is_understood_again(engine: EarsEngine) -> None:
    """Its own voice, heard by its own ears, many times faster than real time."""
    import threading

    from apras.voice.engines import LocalVoice, resample

    if models.missing(SPEECH):
        pytest.skip("the voice is not downloaded")
    voice = LocalVoice(SPEECH[0].path, 9)
    list(voice.stream("Ready.", threading.Event()))
    began = time.monotonic()
    said = "The refund was counted twice, so the total is too high."
    sound = np.concatenate(list(voice.stream(said, threading.Event())))
    took, lasts = time.monotonic() - began, len(sound) / voice.rate
    assert 2 < lasts < 8 and took < lasts, "slower than speech would mean gaps"
    engine.cancel()
    engine._audio = [resample(sound, voice.rate, RATE).astype(np.float32) / 32768]
    heard = engine._transcribe()
    # The voice varies a little each time, so one word may be heard differently.
    said_words, heard_words = (re.findall(r"[a-z]+", t.lower()) for t in (said, heard))
    assert SequenceMatcher(None, said_words, heard_words).ratio() > 0.85, heard


@pytest.mark.skipif(sys.platform != "linux", reason="reads a video file in place of a camera")
def test_the_camera_worker_runs_inside_its_jail(tmp_path: Path) -> None:
    if models.missing(HANDS):
        pytest.skip("hand models are not downloaded")
    import cv2

    from apras.workers import hands

    clip = str(tmp_path / "blank.avi")
    writer = cv2.VideoWriter(clip, cv2.VideoWriter.fourcc(*"MJPG"), 24, (640, 480))
    for _ in range(12):
        writer.write(np.full((480, 640, 3), 90, np.uint8))
    writer.release()
    messages: list[Any] = []
    worker = Worker("hands", hands.run, messages.append)
    paths = {"palm": str(models.MODELS["palm"].path), "hand": str(models.MODELS["hand"].path)}
    worker.start({"models": paths, "camera": clip})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and ("no-camera",) not in messages:
        time.sleep(0.05)
    worker.stop()
    assert messages[0] == ("ready",) and not worker.running
    assert not any(m[0] == "error" for m in messages), os.linesep.join(map(str, messages))
