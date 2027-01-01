"""Wake word, end-of-speech detection and transcription, all on this computer.

Audio stays in this process, in a short rolling buffer. The only things that leave are a loudness
number for the animation and the text of what was said after the wake word or a press of the
microphone button.
"""

from __future__ import annotations

import contextlib
import hashlib
import queue
import re
import time
from collections import deque
from collections.abc import Iterator
from difflib import SequenceMatcher
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import numpy as np

RATE = 16_000
BLOCK = 1_600  # 100 ms
PRE_ROLL = 1.5  # seconds kept from before the wake word fired: the whole phrase, to cut in text
END_SILENCE = 0.9
LIKELY_END = 0.5  # enough of a pause when what was said already sounds complete
DICTATION_SILENCE = 0.65
SILENT_DEVICE = 2.0  # seconds without any audio, not even silence, before a microphone is gone
RETRY_DEVICE = 3.0
START_TIMEOUT = 6.0
MAX_UTTERANCE = 25.0

Audio = np.ndarray[Any, np.dtype[np.float32]]
Event = tuple[Any, ...]


def strip_wake_phrase(text: str, phrase: str) -> str:
    """Remove everything up to and including the wake phrase from a transcript.

    The spotter fires about half a second after the phrase ends, by which time a short command may
    be over. So the phrase is transcribed too and removed here, allowing for near misses in
    spelling such as "Hey, Jemini".
    """
    words = list(re.finditer(r"[\w']+", text))
    target = re.sub(r"\W", "", phrase.lower())
    count = len(phrase.split())
    best_score, best_end = 0.0, 0
    for start in range(min(8, len(words))):
        for size in range(max(1, count - 1), count + 3):
            if start + size > len(words):
                break
            heard = "".join(w[0].lower() for w in words[start : start + size])
            score = SequenceMatcher(None, heard, target).ratio()
            if score > best_score:
                best_score, best_end = score, words[start + size - 1].end()
    if best_score >= 0.6:
        text = text[best_end:]
    text = text.lstrip(" ,.!?;:…-\n").rstrip()
    return text if re.search(r"\w", text) else ""


_OPEN_ENDED = re.compile(
    r"\b(?:and|or|but|so|to|the|a|an|of|for|with|in|on|at|from|by|about|that|then|because|if|my|"
    r"your|is|are|um|uh|like)\W*$",
    re.I,
)


def finished(text: str) -> bool:
    """Whether a transcript reads like a complete request rather than a pause for breath."""
    text = text.strip()
    enough = len(text.split()) >= 3 or text.lower().strip(" .!") in ("stop", "cancel", "yes", "no")
    return enough and text[-1:] in ".?!" and not _OPEN_ENDED.search(text)


def write_keywords(model: Path, phrase: str) -> Path:
    """The keyword spotter reads its phrase from a file of model tokens."""
    import sentencepiece

    encoder = sentencepiece.SentencePieceProcessor()
    encoder.load(str(model / "bpe.model"))
    line = " ".join(encoder.encode(phrase.upper(), out_type=str)) + " @wake\n"
    path = model / f"apras-{hashlib.sha256(line.encode()).hexdigest()[:10]}.txt"
    if not path.exists():
        path.write_text(line, "utf-8")
    return path


class EarsEngine:
    """Pure logic: feed it 16 kHz audio, get events back. No microphone needed."""

    def __init__(self, models: dict[str, str], phrase: str, sensitivity: float = 0.5):
        import sherpa_onnx as so

        self.phrase = phrase
        wake, stt = Path(models["wake"]), Path(models["stt"])
        keywords = write_keywords(wake, phrase)
        part = "epoch-12-avg-2-chunk-16-left-64"
        self._spotter = so.KeywordSpotter(
            tokens=str(wake / "tokens.txt"),
            encoder=str(wake / f"encoder-{part}.int8.onnx"),
            decoder=str(wake / f"decoder-{part}.onnx"),
            joiner=str(wake / f"joiner-{part}.int8.onnx"),
            keywords_file=str(keywords),
            num_threads=1,
            # Swept on 98 synthetic clips: these midpoints caught every wake word without a
            # false alarm. The library defaults missed a third of the short commands.
            max_active_paths=8,
            num_trailing_blanks=0,
            keywords_score=1.0 + sensitivity,
            keywords_threshold=0.3 - 0.2 * sensitivity,
        )
        self._recognizer = so.OfflineRecognizer.from_moonshine_v2(
            encoder=str(stt / "encoder_model.ort"),
            decoder=str(stt / "decoder_model_merged.ort"),
            tokens=str(stt / "tokens.txt"),
            num_threads=2,
        )
        self._vad = so.VoiceActivityDetector(
            so.VadModelConfig(
                silero_vad=so.SileroVadModelConfig(
                    model=models["vad"], threshold=0.45, min_silence_duration=0.3
                ),
                sample_rate=RATE,
            ),
            buffer_size_in_seconds=30,
        )
        self.wake_enabled = False
        self.capturing = False
        self.continuous = False  # dictation: keep going, one sentence after another
        self._from_wake = False
        self._recent: deque[Audio] = deque(maxlen=int(PRE_ROLL * RATE / BLOCK) + 1)
        self._restart_spotting()
        self._leftover: Audio = np.zeros(0, np.float32)
        self._reset_capture()

    def _reset_capture(self) -> None:
        self._early = ""  # a transcript made during a pause that may be the end
        self._audio: list[Audio] = []
        self._elapsed = 0.0
        self._since_speech = 0.0
        self._heard_speech = False
        self._leftover = np.zeros(0, np.float32)
        self._vad.reset()

    def begin(self, pre_roll: bool = False) -> None:
        self._reset_capture()
        self._from_wake = pre_roll
        if pre_roll:
            self._audio = list(self._recent)
            self._heard_speech = True
        self.capturing = True

    def dictate(self) -> None:
        self.begin()
        self.continuous = True

    def cancel(self) -> None:
        self.capturing = self.continuous = False
        self._restart_spotting()
        self._recent.clear()
        self._reset_capture()

    def feed(self, block: Audio) -> Iterator[Event]:
        if self.capturing:
            yield from self._capture(block)
            return
        self._recent.append(block)
        if self.wake_enabled and self._woke(block):
            yield ("wake",)
            self.begin(pre_roll=True)

    def _restart_spotting(self) -> None:
        self._streams = [self._spotter.create_stream(), self._spotter.create_stream()]
        self._quiet_blocks = 0

    def _woke(self, block: Audio) -> bool:
        """Spot the phrase with two staggered decoders.

        The spotter silently restarts after every 1.5 s of silence, and a wake word that straddles
        a restart is lost: about one in seven in testing. A second decoder that restarts at other
        moments covers those gaps. Speech lines the two up again, so the second one is moved out of
        step each time the room has been quiet for 0.7 s, and every few seconds after that.
        """
        self._vad_feed(block)
        self._quiet_blocks = 0 if self._vad.is_speech_detected() else self._quiet_blocks + 1
        if self._quiet_blocks % 75 == 7:
            self._streams[1] = self._spotter.create_stream()
        found = False
        for stream in self._streams:
            stream.accept_waveform(RATE, block)
            while self._spotter.is_ready(stream):
                self._spotter.decode_stream(stream)
                found = found or bool(self._spotter.get_result(stream))
        return found

    def _vad_feed(self, block: Audio) -> None:
        pending = np.concatenate([self._leftover, block])
        whole = len(pending) // 512 * 512
        for start in range(0, whole, 512):
            self._vad.accept_waveform(pending[start : start + 512])
        self._leftover = pending[whole:]
        while not self._vad.empty():
            self._vad.pop()

    def _capture(self, block: Audio) -> Iterator[Event]:
        seconds = len(block) / RATE
        self._audio.append(block)
        self._elapsed += seconds
        level = float(np.sqrt(np.mean(block**2)))
        yield ("level", round(min(1.0, level * 9), 3))

        self._vad_feed(block)
        if self._vad.is_speech_detected():
            self._heard_speech, self._since_speech, self._early = True, 0.0, ""
        else:
            self._since_speech += seconds

        if not self._heard_speech:
            if self._elapsed >= START_TIMEOUT:
                if self.continuous:
                    # Keep the last moment, in case it holds the start of a word.
                    tail = self._audio[-5:]
                    self._reset_capture()
                    self._audio = tail
                    yield ("quiet",)
                else:
                    self.cancel()
                    yield ("nothing",)
            return
        pause = DICTATION_SILENCE if self.continuous else END_SILENCE
        if not self.continuous and not self._early and self._since_speech >= LIKELY_END:
            # Transcribe now instead of after the full pause. If it reads like a whole sentence,
            # there is nothing to wait for. If not, the work is already done when the pause ends.
            self._early = self._transcribe() or " "
            if finished(self._said(self._early)):
                pause = LIKELY_END
        if self._since_speech >= pause or self._elapsed >= MAX_UTTERANCE:
            text = self._said(self._early or self._transcribe())
            waited = self._elapsed
            if self.continuous:
                self._reset_capture()
                if text:
                    yield ("heard", text)
            elif text:
                self.cancel()
                yield ("heard", text)
            elif waited < START_TIMEOUT:
                self._reset_capture()  # only the wake word so far: keep listening
                self._elapsed = waited
            else:
                self.cancel()
                yield ("nothing",)

    def _said(self, heard: str) -> str:
        return strip_wake_phrase(heard, self.phrase) if self._from_wake else heard.strip()

    def _transcribe(self) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(RATE, np.concatenate(self._audio))
        self._recognizer.decode_stream(stream)
        return str(stream.result.text).strip()


class Microphone:
    """Open only while the wake word is on or the user is dictating."""

    def __init__(self, sounddevice: Any):
        self._sd = sounddevice
        self._stream: Any = None
        self._rate = RATE
        self.heard = 0.0  # when audio last came in
        self.blocks: queue.Queue[Audio] = queue.Queue(maxsize=100)

    @property
    def open(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        device_rate = int(self._sd.query_devices(kind="input")["default_samplerate"])
        last: Exception | None = None
        for rate in dict.fromkeys((RATE, device_rate)):
            try:
                stream = self._sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="float32",
                    blocksize=rate // 10,
                    callback=self._on_audio,
                )
                stream.start()
            except Exception as exc:  # PortAudioError, or a driver refusing the rate
                last = exc
                continue
            self._stream, self._rate = stream, rate
            self.heard = time.monotonic()
            return
        raise last or RuntimeError("no microphone")

    @property
    def lost(self) -> bool:
        """Open, but delivering nothing: unplugged, or left behind when the computer slept."""
        return self.open and time.monotonic() - self.heard > SILENT_DEVICE

    def refresh(self) -> None:
        """Close, and make the audio library look again at which devices there are."""
        with contextlib.suppress(Exception):
            self.stop()
        self._stream = None
        with contextlib.suppress(Exception):
            self._sd._terminate()
            self._sd._initialize()

    def _on_audio(self, data: Any, frames: int, when: Any, status: Any) -> None:
        self.heard = time.monotonic()
        block = data[:, 0].copy()
        if self._rate != RATE:
            width = max(1, self._rate // RATE)
            smooth = np.convolve(block, np.ones(width, np.float32) / width, "same")
            position = np.arange(BLOCK) * (len(block) / BLOCK)
            block = np.interp(position, np.arange(len(block)), smooth).astype(np.float32)
        with contextlib.suppress(queue.Full):  # the engine is behind: drop audio, do not grow
            self.blocks.put_nowait(block)

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        while not self.blocks.empty():
            self.blocks.get_nowait()


def run(inbox: Connection, outbox: Connection, options: dict[str, Any]) -> None:
    """Worker process entry point."""
    try:
        import sounddevice
    except Exception:  # Linux without the PortAudio system library, or without a sound server
        outbox.send(("no-microphone",))
        return

    write_keywords(Path(options["models"]["wake"]), options["phrase"])

    from apras.workers.jail import lock_down

    lock_down()
    engine = EarsEngine(options["models"], options["phrase"], options["sensitivity"])
    outbox.send(("ready",))
    serve(inbox, outbox.send, engine, Microphone(sounddevice))


def serve(inbox: Connection, send: Any, engine: Any, microphone: Any) -> None:
    """Follow commands and feed the engine, whatever the microphone does meanwhile."""
    lost = False  # the microphone went away and has not come back yet
    next_try = 0.0

    def open_it() -> bool:
        nonlocal lost, next_try
        try:
            microphone.start()
        except Exception:
            microphone.refresh()
            next_try = time.monotonic() + RETRY_DEVICE
            return False
        if lost:
            lost = False
            send(("microphone-back",))
        return True

    while True:
        wanted = engine.wake_enabled or engine.capturing
        while inbox.poll(0.1 if lost and wanted else 0 if microphone.open else 0.25):
            command, *rest = inbox.recv()
            if command == "quit":
                microphone.stop()
                return
            if command == "wake":
                engine.wake_enabled = bool(rest[0])
            elif command == "listen":
                engine.begin()
                send(("listening",))
            elif command == "dictate":
                engine.dictate()
                send(("listening",))
            elif command == "cancel":
                engine.cancel()
            wanted = engine.wake_enabled or engine.capturing
            if not wanted and microphone.open:
                microphone.stop()
            elif (
                wanted and not microphone.open and not open_it() and (engine.capturing or not lost)
            ):
                # Someone is waiting for it right now, so say so instead of trying quietly.
                engine.cancel()
                engine.wake_enabled = False
                send(("no-microphone",))
            if microphone.open:
                break
        if microphone.open and microphone.lost:
            lost = True
            send(("microphone-lost",))
            if engine.capturing:
                engine.cancel()
                send(("nothing",))
            microphone.refresh()
            next_try = 0.0
        if not microphone.open:
            if lost and engine.wake_enabled and time.monotonic() >= next_try:
                open_it()
            continue
        try:
            block = microphone.blocks.get(timeout=0.2)
        except queue.Empty:
            continue
        for event in engine.feed(block):
            send(event)
        if not engine.wake_enabled and not engine.capturing:
            microphone.stop()
