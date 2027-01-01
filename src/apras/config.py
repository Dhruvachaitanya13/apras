"""Settings on disk, and keys in the system keychain.

Only preferences are ever written. Conversations, screenshots, audio, transcripts and session
notes have no save path anywhere in the codebase.
"""

from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import platformdirs
import tomli_w

from apras.features import shortcuts

log = logging.getLogger(__name__)

APP = "Apras"
KEYRING_SERVICE = "apras"
SUPPLIERS = {  # where a key can come from: environment or .env name, and keychain entry
    "google": ("GEMINI_API_KEY", "gemini-api-key"),
    "groq": ("GROQ_API_KEY", "groq-api-key"),
    "cerebras": ("CEREBRAS_API_KEY", "cerebras-api-key"),
}

THINKING_LEVELS = ("auto", "minimal", "low", "medium", "high")
VOICE_ENGINES = ("local", "natural", "arthur", "system")
FORMAT = 3  # raised when an old file needs changing on load
CONFIRM_MODES = ("risky", "every")
THEMES = ("system", "dark", "light")
STT_MODELS = ("base", "tiny")


def config_path() -> Path:
    override = os.environ.get("APRAS_CONFIG")
    if override:
        return Path(override)
    return Path(platformdirs.user_config_dir(APP, appauthor=False)) / "settings.toml"


def models_dir() -> Path:
    override = os.environ.get("APRAS_MODELS")
    if override:
        return Path(override)
    return Path(platformdirs.user_cache_dir(APP, appauthor=False)) / "models"


def voice_dir() -> Path:
    """Where a voice's short stock phrases are kept. Never anything the user said or was told."""
    override = os.environ.get("APRAS_VOICES")
    if override:
        return Path(override)
    return Path(platformdirs.user_cache_dir(APP, appauthor=False)) / "voices"


@dataclass
class Settings:
    """User preferences. Every sensor is off until it is turned on."""

    model: str = "auto"
    thinking: str = "auto"
    use_local: bool = False  # let a model on this computer help out
    look_first: bool = True

    wake_word_enabled: bool = False
    wake_phrase: str = "hey gemini"
    wake_sensitivity: float = 0.5
    stt_model: str = "base"
    spoken_replies: bool = False
    voice_engine: str = "local"
    local_voice: int = 9
    natural_voice: str = "Algieba"
    voice_name: str = ""
    follow_up: bool = True

    gestures_enabled: bool = False
    camera_index: int = 0
    scroll_speed: float = 1.0
    natural_scroll: bool = True

    confirm: str = "risky"
    max_steps: int = 25
    search_url: str = "https://duckduckgo.com/?q={query}"

    hotkey: str = "ctrl+alt+space"
    point_hotkey: str = "ctrl+alt+a"  # circle something to ask about it
    theme: str = "system"
    reduce_motion: bool = False

    shortcuts: dict[str, str] = field(default_factory=dict)  # name: what to ask

    def validated(self) -> Settings:
        """Clamp or reset anything a hand-edited file could have broken."""
        defaults = Settings()
        for name, allowed in (
            ("thinking", THINKING_LEVELS),
            ("confirm", CONFIRM_MODES),
            ("theme", THEMES),
            ("stt_model", STT_MODELS),
            ("voice_engine", VOICE_ENGINES),
        ):
            if getattr(self, name) not in allowed:
                log.warning("Unknown value for %s; using the default", name)
                setattr(self, name, getattr(defaults, name))
        self.wake_sensitivity = min(1.0, max(0.0, float(self.wake_sensitivity)))
        self.scroll_speed = min(4.0, max(0.25, float(self.scroll_speed)))
        self.max_steps = min(60, max(1, int(self.max_steps)))
        self.camera_index = max(0, int(self.camera_index))
        self.local_voice = min(9, max(0, int(self.local_voice)))
        self.shortcuts = shortcuts.clean(dict(self.shortcuts))
        self.wake_phrase = " ".join(self.wake_phrase.lower().split()) or defaults.wake_phrase
        if "{query}" not in self.search_url or not self.search_url.startswith("https://"):
            self.search_url = defaults.search_url
        return self


def load_settings(path: Path | None = None) -> Settings:
    path = path or config_path()
    try:
        raw: dict[str, Any] = tomllib.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.warning("Settings file could not be read (%s); using defaults", type(exc).__name__)
        return Settings()
    if raw.get("format", 1) < 2 and raw.get("thinking") == "low":
        del raw["thinking"]  # the old default, which was slower for simple questions
    if raw.get("format", 1) < 3:
        # Old defaults that a free key allows only 20 and 10 times a day.
        if raw.get("model") == "gemini-helium":
            del raw["model"]
        if raw.get("voice_engine") == "natural":
            del raw["voice_engine"]
    settings = Settings()
    for known in fields(Settings):
        if known.name not in raw:
            continue
        value, default = raw[known.name], getattr(settings, known.name)
        if isinstance(default, float) and type(value) is int:
            value = float(value)
        if type(value) is type(default):
            setattr(settings, known.name, value)
    return settings.validated()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(tomli_w.dumps({"format": FORMAT, **asdict(settings)}), "utf-8")
    temporary.replace(path)


def _read_dotenv() -> dict[str, str]:
    """A deliberately small .env reader: KEY=value lines, nothing else."""
    values: dict[str, str] = {}
    candidates = (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env")
    for candidate in candidates:
        try:
            lines = candidate.read_text("utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values.setdefault(
                key.strip().removeprefix("export ").strip(), value.strip().strip("'\"")
            )
    return values


def load_key(supplier: str) -> tuple[str, str]:
    """Return (key, where it came from). Order: environment, .env, system keychain."""
    name, entry = SUPPLIERS[supplier]
    key = os.environ.get(name, "").strip()
    if key:
        return key, "environment"
    key = _read_dotenv().get(name, "").strip()
    if key and not key.startswith("your-"):
        return key, ".env file"
    try:
        import keyring

        key = (keyring.get_password(KEYRING_SERVICE, entry) or "").strip()
    except Exception as exc:  # keyring backends raise many unrelated types
        log.info("System keychain is unavailable (%s)", type(exc).__name__)
        key = ""
    return (key, "system keychain") if key else ("", "")


def load_keys() -> dict[str, tuple[str, str]]:
    """Every key there is, by supplier, each with where it came from."""
    found = {supplier: load_key(supplier) for supplier in SUPPLIERS}
    return {supplier: pair for supplier, pair in found.items() if pair[0]}


def store_key(supplier: str, key: str) -> None:
    """Save a key in the system keychain. Raises if there is no usable keychain."""
    import keyring

    keyring.set_password(KEYRING_SERVICE, SUPPLIERS[supplier][1], key.strip())


def delete_key(supplier: str) -> None:
    import contextlib

    import keyring
    import keyring.errors

    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(KEYRING_SERVICE, SUPPLIERS[supplier][1])
