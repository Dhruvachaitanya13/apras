"""Speaking: order, delay, fallbacks, and what each voice service is sent."""

from __future__ import annotations

import io
import itertools
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from apras.voice import engines
from apras.voice.engines import RATE, GeminiVoice, HiggsfieldVoice, VoiceError, decode, resample
from apras.voice.lines import LINES, Lines
from apras.voice.player import Player
from apras.voice.speaker import Speaker, SystemVoice
from conftest import wait_for
from fake_gemini import FakeGemini, speech

NEVER = threading.Event()


class Echo:
    """An engine that returns one sample per character, with a delay for some sentences."""

    id, parallel, rate = "echo", 2, RATE

    def __init__(self, slow: str = "", fail: str = ""):
        self.slow, self.fail = slow, fail
        self.asked: list[str] = []

    def stream(self, text: str, cancel: threading.Event) -> Iterator[Any]:
        self.asked.append(text)
        if self.slow and self.slow in text:
            time.sleep(0.15)
        if self.fail and self.fail in text:
            raise VoiceError("No voice.")
        yield np.full(len(text), len(self.asked), np.int16)


class Tape:
    """A player that writes down what it was given instead of making a sound."""

    made: list[Tape] = []

    def __init__(
        self, on_level: Callable[[float], None], on_end: Callable[[], None], rate: int = RATE
    ):
        self.rate = rate
        self.sounds: list[int] = []
        self._on_end = on_end
        Tape.made.append(self)

    def cue(self, reached: Callable[[], None]) -> None:
        reached()

    def push(self, sound: Any) -> None:
        self.sounds.append(len(sound))

    def complete(self) -> None:
        self._on_end()

    def stop(self) -> None:
        self._on_end()


@pytest.fixture
def speaker(qt: Any, tmp_path: Path, monkeypatch: Any) -> Iterator[Speaker]:
    Tape.made = []
    monkeypatch.setattr(Lines, "prepare", lambda self: None)
    made = Speaker(tmp_path, SystemVoice(engine="mock"))
    made.make_player = Tape  # type: ignore[assignment]
    yield made
    made.close()


def test_starts_talking_before_the_reply_is_finished(qt: Any, speaker: Speaker) -> None:
    engine = Echo()
    speaker.use(engine)
    started: list[bool] = []
    speaker.started.connect(lambda: started.append(True))
    speaker.begin()
    speaker.feed("The total is wrong. One of the ref")
    assert wait_for(qt, lambda: bool(started), 3)
    assert engine.asked == ["The total is wrong."] and speaker.busy
    speaker.feed("unds was counted twice.")
    speaker.end()
    assert wait_for(qt, lambda: not speaker.busy, 3)
    assert engine.asked[1] == "One of the refunds was counted twice."


def test_a_slow_sentence_does_not_let_the_next_one_overtake_it(qt: Any, speaker: Speaker) -> None:
    speaker.use(Echo(slow="first"))
    speaker.say("This first one is slow. Then comes this one.")
    assert wait_for(qt, lambda: not speaker.busy, 3)
    assert Tape.made[0].sounds == [len("This first one is slow."), len("Then comes this one.")]


def test_stopping_is_immediate_and_final(qt: Any, speaker: Speaker) -> None:
    speaker.use(Echo(slow="long"))
    speaker.say("This is a long story. It has a second part.")
    speaker.stop()
    assert not speaker.busy
    wait_for(qt, lambda: False, 0.3)
    assert Tape.made[0].sounds == [] and not speaker.speaking


def test_falls_back_to_this_computer_and_says_so_once(qt: Any, speaker: Speaker) -> None:
    said: list[str] = []
    problems: list[str] = []
    speaker.system.say = lambda text, start=-1: said.append(text)  # type: ignore[method-assign]
    speaker.trouble.connect(problems.append)
    speaker.use(Echo(fail="second"))
    speaker.say("This is the opening. Here is the second part. And here is the end.")
    assert wait_for(qt, lambda: bool(said), 3)
    assert said == ["Here is the second part.", "And here is the end."], "nothing is said twice"
    speaker.say("The next reply goes straight there.")
    assert said[2:] == ["The next reply goes straight there."] and problems == ["No voice."]


def test_a_failed_online_voice_hands_over_to_the_one_that_runs_here(
    qt: Any, speaker: Speaker
) -> None:
    here, problems = Echo(), []
    speaker.trouble.connect(problems.append)
    speaker.use(Echo(fail="second"), here)
    speaker.say("This is the opening. Here is the second part. And here is the end.")
    assert wait_for(qt, lambda: len(here.asked) == 2 and not speaker.busy, 4)
    assert here.asked == ["Here is the second part.", "And here is the end."]
    speaker.say("The next reply uses it from the start.")
    assert wait_for(qt, lambda: not speaker.busy, 3)
    assert here.asked[2:] == ["The next reply uses it from the start."] and problems == [
        "No voice."
    ]


def test_every_sentence_is_equally_loud_and_never_clips() -> None:
    wave = np.sin(np.arange(20_000) / 20, dtype=np.float32)
    loud = [engines.level_out(wave * size) for size in (0.05, 0.3, 0.9)]
    peaks = [int(np.max(np.abs(sound))) for sound in loud]
    assert max(peaks) < 32_000 and max(peaks) - min(peaks) < 400
    assert not engines.level_out(np.zeros(100, np.float32)).any()


def test_the_system_voice_reports_start_and_end(qt: Any, speaker: Speaker) -> None:
    ended: list[bool] = []
    speaker.finished.connect(lambda: ended.append(True))
    speaker.use(None)
    speaker.say("**Hi** there.")
    assert wait_for(qt, lambda: speaker.speaking, 3)
    assert wait_for(qt, lambda: bool(ended), 8) and not speaker.speaking


def test_a_computer_without_a_speech_library_still_works(
    qt: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Qt's speech module needs libraries that not every Linux has. Apras then stays silent."""
    monkeypatch.setitem(sys.modules, "PySide6.QtTextToSpeech", None)
    made = Speaker(tmp_path)
    made.use(None)
    assert not made.system.available and made.system.voices() == []
    made.say("Nobody can hear this.")
    made.system.choose("Daniel")
    assert wait_for(qt, lambda: not made.busy, 3)
    made.close()


def test_apras_opens_without_a_speech_library() -> None:
    code = "import sys; sys.modules['PySide6.QtTextToSpeech'] = None; import apras.app"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


# Stock phrases


def test_stock_phrases_are_made_once_and_hold_only_fixed_text(tmp_path: Path) -> None:
    engine = Echo()
    lines = Lines(engine, tmp_path)
    assert lines.pick("look") is None, "silence is better than a wait"
    lines.prepare()
    phrases = [phrase for group in LINES.values() for phrase in group]
    assert engine.asked == phrases
    assert sorted(p.suffix for p in tmp_path.rglob("*.*")) == [".wav"] * len(phrases)
    again = Echo()
    second = Lines(again, tmp_path)
    second.prepare()
    assert again.asked == [] and second.pick("act") is not None


def test_a_phrase_is_not_repeated_back_to_back(tmp_path: Path) -> None:
    lines = Lines(Echo(), tmp_path)
    lines.prepare()
    heard = []
    for _ in range(12):
        lines.pick("look")
        heard.append(lines._last)
    assert all(a != b for a, b in itertools.pairwise(heard))


# Gemini


def test_gemini_voice_streams_and_asks_google_to_keep_nothing() -> None:
    pcm = np.arange(-300, 300, dtype="<i2")
    raw = pcm.tobytes()
    with FakeGemini([speech(raw[:101], raw[101:700], raw[700:])]) as server:
        voice = GeminiVoice("secret", "Algieba", base_url=server.url)
        heard = np.concatenate(list(voice.stream("Hello there.", NEVER)))
    assert (heard == pcm).all(), "odd-sized pieces are joined without a click"
    request = server.requests[0]
    assert request["store"] is False and "secret" not in json.dumps(request)
    (step,) = request["input"]
    assert step["content"][0]["text"] == "Hello there."
    assert request["generation_config"]["speech_config"] == [{"voice": "Algieba"}]


def test_gemini_voice_explains_a_used_up_quota() -> None:
    with FakeGemini([429] * 8) as server:
        voice = GeminiVoice("k", "Algieba", base_url=server.url)
        with pytest.raises(VoiceError, match="quota"):
            list(voice.stream("Hi.", NEVER))


# Higgsfield


def tool(tmp_path: Path, body: str) -> str:
    """A stand-in for the Higgsfield command line tool."""
    path = tmp_path / "higgsfield"
    path.write_text(f"#!{sys.executable}\nimport json, sys, time\n{body}\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.skipif(sys.platform == "win32", reason="uses a script as the tool")
def test_arthur_is_asked_for_by_id_and_the_sound_is_fetched(
    tmp_path: Path, monkeypatch: Any
) -> None:
    log = tmp_path / "log.json"
    answer = {"id": "j", "page": "https://x.example/job", "result": ["https://x.example/a.mp3?t=1"]}
    path = tool(
        tmp_path, f"json.dump(sys.argv[1:], open({str(log)!r}, 'w'))\nprint({json.dumps(answer)!r})"
    )
    fetched: list[str] = []

    def download(link: str) -> Iterator[Any]:
        fetched.append(link)
        yield np.ones(5, np.int16)

    monkeypatch.setattr(HiggsfieldVoice, "_download", staticmethod(download))
    sound = list(HiggsfieldVoice(tool=path).stream("--wait, really?", NEVER))
    sent = json.loads(log.read_text())
    assert sent[:3] == ["generate", "create", "text2speech_v2"]
    assert "--prompt=--wait, really?" in sent, "text that looks like a flag stays text"
    assert f"--voice_id={engines.ARTHUR}" in sent and "--voice_type=preset" in sent
    assert fetched == ["https://x.example/a.mp3?t=1"] and len(sound[0]) == 5


@pytest.mark.skipif(sys.platform == "win32", reason="uses a script as the tool")
@pytest.mark.parametrize(
    ("said", "words"),
    [
        ("Session expired", "Sign in to Higgsfield"),
        ("This model isn't covered by the free trial. Choose a paid plan", "plan does not cover"),
        ("boom", "could not make"),
    ],
)
def test_higgsfield_problems_say_what_to_do(tmp_path: Path, said: str, words: str) -> None:
    path = tool(tmp_path, f"sys.exit({said!r})")
    with pytest.raises(VoiceError, match=words):
        list(HiggsfieldVoice(tool=path).stream("Hi.", NEVER))


@pytest.mark.skipif(sys.platform == "win32", reason="uses a script as the tool")
def test_stopping_ends_the_higgsfield_tool(tmp_path: Path) -> None:
    path, cancel = tool(tmp_path, "time.sleep(30)"), threading.Event()
    threading.Timer(0.2, cancel.set).start()
    began = time.monotonic()
    assert list(HiggsfieldVoice(tool=path).stream("Hi.", cancel)) == []
    assert time.monotonic() - began < 5


def test_without_the_tool_arthur_explains_what_is_missing(monkeypatch: Any) -> None:
    monkeypatch.setattr(engines, "find_higgsfield", lambda: None)
    with pytest.raises(VoiceError, match="command line tool"):
        list(HiggsfieldVoice().stream("Hi.", NEVER))


# Sound


@pytest.mark.parametrize("kind", ["WAV", "MP3"])
def test_decodes_sound_files_to_one_rate(kind: str) -> None:
    import soundfile

    tone = np.sin(np.arange(44_100) / 44_100 * 2 * np.pi * 220) * 0.5
    file = io.BytesIO()
    soundfile.write(file, np.stack([tone, tone], axis=1), 44_100, format=kind)
    sound = decode(file.getvalue())
    assert abs(len(sound) - RATE) < RATE * 0.12 and sound.dtype == np.int16
    assert 14_000 < np.abs(sound).max() < 19_000
    with pytest.raises(VoiceError):
        decode(b"not a sound")


def test_resampling_keeps_the_length_in_time() -> None:
    assert len(resample(np.zeros(2400, np.int16), 24_000, 48_000)) == 4800


def test_player_plays_in_order_and_ends_once(monkeypatch: Any) -> None:
    class Device:
        def __init__(self, callback: Any, **options: Any):
            self.callback = callback

        def start(self) -> None: ...
        def close(self) -> None: ...

    library: Any = ModuleType("sounddevice")
    library.OutputStream, library.PortAudioError = Device, OSError
    monkeypatch.setitem(sys.modules, "sounddevice", library)
    levels: list[float] = []
    ended = threading.Event()
    player = Player(levels.append, ended.set)
    player.push(np.full(6, 8000, np.int16))
    player.push(np.full(3, 4000, np.int16))
    device, out = player._stream, np.zeros((4, 1), np.int16)
    heard: list[int] = []
    player.complete()
    for _ in range(4):
        device.callback(out, 4, None, None)
        heard += out[:, 0].tolist()
    assert heard[:9] == [8000] * 6 + [4000] * 3 and not any(heard[9:])
    assert ended.wait(2) and levels and max(levels) <= 1.0


def test_a_computer_without_speakers_is_told_once_and_can_go_on(
    qt: Any, speaker: Speaker, monkeypatch: Any
) -> None:
    """On Linux without a sound server, the sound library cannot even be loaded."""
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    speaker.make_player = Player
    trouble: list[str] = []
    speaker.trouble.connect(trouble.append)
    speaker.use(Echo())
    speaker.say("The first sentence. The second sentence.")
    assert wait_for(qt, lambda: bool(trouble), 3)
    assert trouble == ["Apras could not open the speakers."]
    assert wait_for(qt, lambda: not speaker.busy, 8)
