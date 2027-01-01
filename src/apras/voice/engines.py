"""Where a voice comes from. Every engine turns one sentence into mono sound at its own rate."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import shutil
import ssl
import subprocess
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from apras.core.net import DAY, LIMIT, Failure, Net

log = logging.getLogger(__name__)

Sound = npt.NDArray[np.int16]
RATE = 24_000


class VoiceError(Exception):
    """A failure with a message that is ready to show to the user."""


class Engine(Protocol):
    id: str  # names the folder that this voice's short stock phrases are kept in
    parallel: int  # how many sentences to prepare at once
    rate: int  # samples per second

    def stream(self, text: str, cancel: threading.Event) -> Iterator[Sound]: ...


# On this computer


LOCAL_VOICES = (  # Supertonic's ten voices have no names, so they are grouped by measured pitch
    (9, "Deep 1"), (6, "Deep 2"), (7, "Deep 3"), (8, "Medium 1"), (5, "Medium 2"),
    (4, "High 1"), (2, "High 2"), (0, "High 3"), (1, "High 4"), (3, "High 5"),
)  # fmt: skip
LOUDNESS = 0.11  # how loud speech should be on average. The model speaks rather quietly


class LocalVoice:
    """Supertonic, running here. It speaks many times faster than real time on any recent laptop,
    has no limits, works offline, and no word of a reply leaves the computer."""

    parallel = 1
    rate = 44_100
    _models: dict[str, Any] = {}
    _lock = threading.Lock()

    def __init__(self, folder: Path, voice: int):
        self.id = f"local-{voice}"
        self._folder, self._voice = folder, voice

    def _model(self) -> Any:
        """Loading takes most of a second, so one copy is kept for every voice."""
        with self._lock:
            found = self._models.get(str(self._folder))
            if found is None:
                import sherpa_onnx as so

                f = self._folder
                config = so.OfflineTtsConfig(
                    model=so.OfflineTtsModelConfig(
                        supertonic=so.OfflineTtsSupertonicModelConfig(
                            duration_predictor=str(f / "duration_predictor.int8.onnx"),
                            text_encoder=str(f / "text_encoder.int8.onnx"),
                            vector_estimator=str(f / "vector_estimator.int8.onnx"),
                            vocoder=str(f / "vocoder.int8.onnx"),
                            tts_json=str(f / "tts.json"),
                            unicode_indexer=str(f / "unicode_indexer.bin"),
                            voice_style=str(f / "voice.bin"),
                        ),
                        num_threads=2,
                    )
                )
                found = self._models[str(self._folder)] = so.OfflineTts(config)
            return found

    def stream(self, text: str, cancel: threading.Event) -> Iterator[Sound]:
        import sherpa_onnx as so

        if cancel.is_set():
            return
        try:
            settings = so.GenerationConfig()
            settings.sid, settings.num_steps, settings.extra = self._voice, 5, {"lang": "en"}
            made = self._model().generate(text, settings)
        except Exception as exc:
            log.warning("The local voice failed: %s", type(exc).__name__)
            raise VoiceError("The voice on this computer could not say that.") from exc
        if not cancel.is_set() and len(made.samples):
            yield level_out(np.asarray(made.samples, np.float32))


def level_out(samples: npt.NDArray[np.float32]) -> Sound:
    """The same comfortable loudness for every sentence, without clipping."""
    loud = samples[np.abs(samples) > 0.01]
    average = float(np.sqrt(np.mean(loud**2))) if len(loud) else 0.0
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if not average or not peak:
        return (samples * 32767).astype(np.int16)
    gain = min(LOUDNESS / average, 0.95 / peak, 6.0)
    return np.asarray(samples * gain * 32767, dtype=np.int16)


# Gemini


GEMINI_MODEL = "gemini-3.8-flash-lite-tts"
GEMINI_VOICES = (
    ("Algieba", "Algieba, smooth"),
    ("Achird", "Achird, friendly"),
    ("Umbriel", "Umbriel, easy-going"),
    ("Zubenelgenubi", "Zubenelgenubi, casual"),
    ("Charon", "Charon, informative"),
    ("Sulafat", "Sulafat, warm"),
    ("Aoede", "Aoede, breezy"),
    ("Vindemiatrix", "Vindemiatrix, gentle"),
    ("Callirrhoe", "Callirrhoe, easy-going"),
    ("Leda", "Leda, youthful"),
)
STYLE = (
    "warm and relaxed, like a friend sitting next to you, natural conversational rhythm, "
    "light smile, never like an announcer"
)


class GeminiVoice:
    """Uses the key Apras already has. Only the reply's own text is sent, and it is not stored.

    A free key allows about ten sentences a day, so this is a voice for paid keys.
    """

    parallel = 2
    rate = RATE

    def __init__(self, api_key: str, voice: str, base_url: str | None = None):
        self.voice = voice
        self.id = f"natural-{voice.lower()}"
        self._headers = {"x-goog-api-key": api_key}
        # Speech is only served from the beta version of the API.
        home = base_url or "https://generativelanguage.googleapis.com"
        self._url = f"{home}/v1beta/interactions"
        self._net = Net()

    def stream(self, text: str, cancel: threading.Event) -> Iterator[Sound]:
        spoken = {
            "type": "text",
            "text": text,
            "annotations": [{"type": "speech_metadata", "style": STYLE}],
        }
        body = {
            "model": GEMINI_MODEL,
            "input": [{"type": "user_input", "content": [spoken]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": self.voice}]},
            "store": False,
            "stream": True,
        }
        left = b""
        try:
            for event in self._net.events(self._url, self._headers, body, silence=12.0):
                if cancel.is_set():
                    return
                delta = event.get("delta") or {}
                if delta.get("type") == "audio" and delta.get("data"):
                    raw = left + base64.b64decode(delta["data"])
                    whole = len(raw) - len(raw) % 2
                    left = raw[whole:]
                    yield np.frombuffer(raw[:whole], dtype="<i2").astype(np.int16)
        except Failure as exc:
            log.warning("Gemini speech failed: %s", exc)
            if exc.kind in (LIMIT, DAY):
                raise VoiceError("The Gemini voice quota for this key is used up for now.") from exc
            raise VoiceError("Gemini’s voice is not available right now.") from exc


# Higgsfield


ARTHUR = "30fc8796-ceb6-4a66-b3a7-4a145ef7f346"
MAX_CLIP = 20_000_000


def find_higgsfield() -> str | None:
    """The Higgsfield command line tool. Apps started from the Dock have a short PATH."""
    places = [os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"]
    places += [str(Path.home() / part) for part in (".local/bin", ".higgsfield/bin", "bin")]
    return shutil.which("higgsfield", path=os.pathsep.join(places))


def _audio_links(value: Any) -> Iterator[str]:
    """Every https address in a JSON answer, sound files first."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, str) and node.startswith("https://"):
            found.append(node)

    walk(value)
    sounds = (".mp3", ".wav", ".ogg", ".flac", ".m4a")
    yield from sorted(found, key=lambda url: not url.split("?")[0].lower().endswith(sounds))


class HiggsfieldVoice:
    """Arthur, or any other Higgsfield voice, through the Higgsfield command line tool.

    The tool holds the account's sign-in, so Apras never sees it. Speech needs a paid plan.
    """

    parallel = 3
    rate = RATE

    def __init__(self, voice_id: str = ARTHUR, name: str = "arthur", tool: str | None = None):
        self.id = name
        self._voice_id = voice_id
        self._tool = tool or find_higgsfield()

    def stream(self, text: str, cancel: threading.Event) -> Iterator[Sound]:
        if self._tool is None:
            raise VoiceError(
                "Arthur needs the Higgsfield command line tool. The README shows how to add it."
            )
        command = [
            self._tool, "generate", "create", "text2speech_v2", f"--prompt={text}",
            "--variant=elevenlabs", "--voice_type=preset", f"--voice_id={self._voice_id}",
            "--wait", "--json",
        ]  # fmt: skip
        process = subprocess.Popen(  # noqa: S603
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        while True:
            try:
                out, problem = process.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if cancel.is_set():
                    process.kill()
                    process.communicate()
                    return
        if process.returncode != 0:
            raise VoiceError(self._explain(f"{problem} {out}"))
        try:
            link = next(_audio_links(json.loads(out)))
        except (ValueError, StopIteration) as exc:
            raise VoiceError("Higgsfield did not return any speech.") from exc
        yield from self._download(link)

    @staticmethod
    def _explain(output: str) -> str:
        said = output.lower()
        if any(word in said for word in ("not authenticated", "session expired", "auth login")):
            return "Sign in to Higgsfield again: run higgsfield auth login."
        if any(word in said for word in ("plan", "trial", "credit", "upgrade")):
            return "Your Higgsfield plan does not cover speech, or it is out of credits."
        return "Higgsfield could not make the speech."

    @staticmethod
    def _download(link: str) -> Iterator[Sound]:
        import certifi

        secure = ssl.create_default_context(cafile=certifi.where())
        try:
            with urllib.request.urlopen(link, timeout=20, context=secure) as answer:  # noqa: S310
                data = answer.read(MAX_CLIP)
        except OSError as exc:
            raise VoiceError("Higgsfield’s speech could not be downloaded.") from exc
        yield decode(data)


def decode(data: bytes) -> Sound:
    """Any common sound file as 24 kHz mono."""
    import soundfile

    try:
        samples, rate = soundfile.read(io.BytesIO(data), dtype="float32", always_2d=True)
    except soundfile.LibsndfileError as exc:
        raise VoiceError("The speech came back in a format Apras cannot play.") from exc
    return resample((samples.mean(axis=1) * 32767).astype(np.int16), rate, RATE)


def resample(sound: Sound, source: int, target: int) -> Sound:
    if source == target or not len(sound):
        return sound
    length = max(1, round(len(sound) * target / source))
    places = np.arange(length) * source / target
    return np.interp(places, np.arange(len(sound)), sound).astype(np.int16)
