"""The local speech and hand models: where they come from and proof they are the right files."""

from __future__ import annotations

import hashlib
import logging
import shutil
import ssl
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import certifi

from apras.config import models_dir

log = logging.getLogger(__name__)
Progress = Callable[[str, int, int], None]

_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
_ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"


@dataclass(frozen=True)
class Model:
    name: str
    url: str
    sha256: str
    size: int
    license: str
    archive_root: str = ""  # set for archives

    @property
    def path(self) -> Path:
        return models_dir() / (self.archive_root or self.name)

    @property
    def ready(self) -> bool:
        return (models_dir() / f".{self.name}.{self.sha256[:12]}").exists() and self.path.exists()


KWS = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
STT_BASE = "sherpa-onnx-moonshine-base-en-quantized-2026-02-27"
STT_TINY = "sherpa-onnx-moonshine-tiny-en-quantized-2026-02-27"
SPEECH = "sherpa-onnx-supertonic-tts-int8-2026-03-06"

MODELS = {
    "wake": Model(
        name=KWS,
        url=f"{_SHERPA}/kws-models/{KWS}.tar.bz2",
        sha256="f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a",
        size=17626723,
        license="Apache-2.0",
        archive_root=KWS,
    ),
    "vad": Model(
        name="silero_vad.onnx",
        url=f"{_SHERPA}/asr-models/silero_vad.onnx",
        sha256="9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
        size=643854,
        license="MIT",
    ),
    "stt-base": Model(
        name=STT_BASE,
        url=f"{_SHERPA}/asr-models/{STT_BASE}.tar.bz2",
        sha256="43232c1d13013d37317163baec3135bd771a186a4356f28c889bab453bb0e891",
        size=111266225,
        license="MIT",
        archive_root=STT_BASE,
    ),
    "stt-tiny": Model(
        name=STT_TINY,
        url=f"{_SHERPA}/asr-models/{STT_TINY}.tar.bz2",
        sha256="9ec31b342d8fa3240c3b81b8f82e1cf7e3ac467c93ca5a999b741d5887164f8d",
        size=29858559,
        license="MIT",
        archive_root=STT_TINY,
    ),
    "speech": Model(
        name=SPEECH,
        url=f"{_SHERPA}/tts-models/{SPEECH}.tar.bz2",
        sha256="8c74359f63edd5045d47747f65331f0f6dbcbc91d7e898dd756d631295fe3259",
        size=84692981,
        license="MIT code, OpenRAIL-M weights",
        archive_root=SPEECH,
    ),
    "palm": Model(
        name="palm_detection_mediapipe_2023feb.onnx",
        url=f"{_ZOO}/palm_detection_mediapipe/palm_detection_mediapipe_2023feb.onnx",
        sha256="78ff51c38496b7fc8b8ebdb6cc8c1abb02fa6c38427c6848254cdaba57fcce7c",
        size=3905734,
        license="Apache-2.0",
    ),
    "hand": Model(
        name="handpose_estimation_mediapipe_2023feb.onnx",
        url=f"{_ZOO}/handpose_estimation_mediapipe/handpose_estimation_mediapipe_2023feb.onnx",
        sha256="db0898ae717b76b075d9bf563af315b29562e11f8df5027a1ef07b02bef6d81c",
        size=4099621,
        license="Apache-2.0",
    ),
}


def needed(
    *, voice: bool = False, gestures: bool = False, speech: bool = False, stt: str = "base"
) -> list[Model]:
    keys: list[str] = []
    if speech:
        keys.append("speech")
    if voice:
        keys += ["wake", "vad", f"stt-{stt}"]
    if gestures:
        keys += ["palm", "hand"]
    return [MODELS[key] for key in keys]


def missing(models: list[Model]) -> list[Model]:
    return [m for m in models if not m.ready]


def download(models: list[Model], progress: Progress | None = None) -> None:
    """Fetch, verify and unpack. A file with the wrong checksum is deleted, never used."""
    root = models_dir()
    root.mkdir(parents=True, exist_ok=True)
    trust = ssl.create_default_context()
    trust.load_verify_locations(certifi.where())  # python.org builds on macOS ship without roots
    for model in models:
        if model.ready:
            continue
        with tempfile.TemporaryDirectory(dir=root) as scratch:
            temporary = Path(scratch) / "download"
            digest = hashlib.sha256()
            request = urllib.request.Request(model.url, headers={"User-Agent": "apras"})  # noqa: S310
            with (
                urllib.request.urlopen(request, timeout=60, context=trust) as response,  # noqa: S310
                temporary.open("wb") as out,
            ):
                done = 0
                while chunk := response.read(1 << 18):
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(model.name, done, model.size)
            if digest.hexdigest() != model.sha256:
                raise RuntimeError(f"{model.name} did not match its checksum, so it was deleted.")
            if model.archive_root:
                unpacked = Path(scratch) / "unpacked"
                with tarfile.open(temporary, "r:bz2") as archive:
                    archive.extractall(unpacked, filter="data")
                source = unpacked / model.archive_root
            else:
                source = temporary
            if model.path.is_dir():
                shutil.rmtree(model.path)
            source.replace(model.path)
        (root / f".{model.name}.{model.sha256[:12]}").touch()
