"""Small pieces: settings, keys, coordinates, session memory, gestures, downloads, text."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from apras import config, models
from apras.config import Settings
from apras.core import intent
from apras.core.session import MAX_TURNS, History, SessionNotes
from apras.desktop.base import BROWSER_TITLE, Rect, pick_active
from apras.desktop.keys import normalise, pretty
from apras.vision.gestures import PinchScroll
from apras.voice.text import Sentences, speakable
from apras.workers.ears import strip_wake_phrase
from fakes import window

# Settings


def test_every_sensor_starts_off() -> None:
    s = Settings()
    assert not (s.wake_word_enabled or s.gestures_enabled or s.spoken_replies)


def test_settings_round_trip_and_survive_damage(tmp_path: Path) -> None:
    path = tmp_path / "s.toml"
    config.save_settings(Settings(wake_word_enabled=True, scroll_speed=2.0), path)
    assert config.load_settings(path) == Settings(wake_word_enabled=True, scroll_speed=2.0)
    path.write_text('thinking = "huge"\nmax_steps = 9999\nscroll_speed = 2\nunknown = 1\n')
    loaded = config.load_settings(path)
    assert (loaded.thinking, loaded.max_steps, loaded.scroll_speed) == ("auto", 60, 2.0)
    path.write_text("not [ toml")
    assert config.load_settings(path) == Settings()


def test_settings_file_never_holds_the_key(tmp_path: Path) -> None:
    config.save_settings(Settings(), tmp_path / "s.toml")
    assert "key" not in (tmp_path / "s.toml").read_text().replace("hotkey", "")


def test_key_order_is_environment_then_dotenv(monkeypatch: Any, tmp_path: Path) -> None:
    (tmp_path / ".env").write_text('# c\nexport GEMINI_API_KEY="from-file"\n')
    assert config.load_key("google") == ("from-file", ".env file")
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    assert config.load_key("google") == ("from-env", "environment")


# Desktop


def test_coordinates_always_land_inside_the_window() -> None:
    box = Rect(100, 50, 1000, 500)
    assert box.at(500, 500) == pytest.approx((600.5, 300.25))
    for point in ((0, 0), (999, 999), (-50, 5000)):
        assert box.contains(*box.at(*point))


def test_apras_never_looks_at_its_own_panel_but_can_use_its_browser() -> None:
    panel = window("Apras", pid=1, number=1, title="Apras")
    browser = window("Apras", pid=1, number=2, title=f"News – {BROWSER_TITLE}")
    mail = window("Mail", pid=2, number=3)
    assert pick_active([panel, mail], own_pid=1) == mail
    assert pick_active([panel, browser, mail], own_pid=1) == browser
    assert pick_active([panel], own_pid=1) is None


def test_the_front_app_wins_over_a_floating_window() -> None:
    floating, mail = window("Notes", pid=5, number=1), window("Mail", pid=2, number=2)
    assert pick_active([floating, mail], own_pid=1, front_pid=2) == mail
    assert pick_active([floating, mail], own_pid=1, front_pid=1) == floating


def test_key_names() -> None:
    assert normalise("Control+Shift+A") == ["ctrl", "shift", "a"]
    assert normalise(["c", "Meta"]) == ["cmd", "c"]
    assert normalise("ctrl++") == ["ctrl", "+"]
    assert normalise("Return") == ["enter"]
    assert pretty(["cmd", "shift", "s"], "darwin") == "⌘⇧S".replace("⌘⇧", "⌘⇧")
    with pytest.raises(ValueError):
        normalise("hyperspace")


# Session memory


def test_notes_are_small_and_bounded() -> None:
    notes = SessionNotes()
    for n in range(40):
        notes.remember(f"n{n}", "x" * 1000)
    assert len(notes) == 24 and all(len(v) <= 280 for _, v in notes.items())
    assert notes.forget("N39") and not notes.forget("N39")
    notes.clear()
    assert notes.items() == []


def test_history_keeps_recent_turns_only() -> None:
    history = History()
    for n in range(MAX_TURNS + 5):
        history.add_user(str(n))
        history.extend([{"type": "model_output", "content": []}])
    assert len(history.steps) == MAX_TURNS * 2
    assert history.steps[0]["content"][0]["text"] == "5"


# Gestures


def hand(y: float, gap: float) -> Any:
    joints = np.full((21, 2), 0.5)
    joints[0], joints[9] = (0.5, y + 0.2), (0.5, y)
    joints[4], joints[8] = (0.5, y), (0.5 + gap * 0.2 / (4 / 3), y)
    return joints


def play(scroll: PinchScroll, frames: list[tuple[float, float]]) -> list[Any]:
    out = []
    for i, (y, gap) in enumerate(frames):
        out += scroll.update(hand(y, gap), i / 24)
    return out


def test_an_open_hand_never_scrolls() -> None:
    assert play(PinchScroll(), [(0.2 + i * 0.02, 0.9) for i in range(24)]) == []


def test_pinch_and_move_scrolls_by_the_distance_moved() -> None:
    frames = [(0.3, 0.1)] * 4 + [(0.3 + i * 0.01, 0.1) for i in range(20)] + [(0.49, 0.1)] * 8
    out = play(PinchScroll(), frames)
    assert out[0].kind == "grab"
    assert sum(g.amount for g in out if g.kind == "drag") == pytest.approx(0.19, abs=0.02)


def test_release_flings_only_when_moving_fast() -> None:
    fast = [(0.3, 0.1)] * 3 + [(0.3 + i * 0.04, 0.1) for i in range(8)] + [(0.6, 0.9)] * 2
    still = [(0.3, 0.1)] * 12 + [(0.3, 0.9)] * 2
    assert play(PinchScroll(), fast)[-1].kind == "release"
    assert play(PinchScroll(), fast)[-1].amount > 0.45
    assert play(PinchScroll(), still)[-1].amount == 0


def test_a_wobbly_pinch_does_not_flicker() -> None:
    frames = [(0.3, 0.1)] * 3 + [(0.3, 0.30 + 0.05 * math.sin(i)) for i in range(40)]
    assert [g.kind for g in play(PinchScroll(), frames)].count("grab") == 1


def test_losing_the_hand_lets_go() -> None:
    scroll = PinchScroll()
    play(scroll, [(0.3, 0.1)] * 4)
    assert scroll.held and scroll.update(None, 0.2) == []
    assert scroll.update(None, 1.0)[0].kind == "release" and not scroll.held


# Text


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("Hey Gemini, what’s this?", "what’s this?"),
        ("Hey, Jemini. Open the browser", "Open the browser"),
        ("Hey Jim and I stop", "stop"),
        ("so anyway hey gemini scroll down", "scroll down"),
        ("Hey Gemini.", ""),
        ("What does this error mean?", "What does this error mean?"),
    ],
)
def test_wake_phrase_is_removed(heard: str, expected: str) -> None:
    assert strip_wake_phrase(heard, "hey gemini") == expected


def test_markdown_is_not_read_aloud() -> None:
    spoken = speakable(
        "## Fix\n- Use **uv**, see [docs](https://x.y)\n```\ncode\n```\nhttps://a.b/c"
    )
    assert spoken == "Fix Use uv, see docs I've put the code on screen. a link"
    assert speakable("Nice work 🎉 ✅") == "Nice work"


def test_sentences_are_ready_as_soon_as_they_end() -> None:
    sentences, said = Sentences(), []
    reply = (
        "Sure. Dr. Lee wrote at 6.30 p.m. about it. It is off by $40.50! Fix:\n```\na. b\n```\nOk"
    )
    for start in range(0, len(reply), 5):
        said += sentences.feed(reply[start : start + 5])
    assert said[0] == "Sure. Dr. Lee wrote at 6.30 p.m. about it."
    assert said[1:] == ["It is off by $40.50!", "Fix:", "I've put the code on screen."]
    assert sentences.flush() == ["Ok"] and sentences.flush() == []


@pytest.mark.parametrize(
    ("message", "look", "act"),
    [
        ("Explain this", True, False),
        ("What does it say?", True, False),
        ("Click Reply", True, True),
        ("Can you fix the error", True, True),
        ("Capital of France?", False, False),
        ("What’s the weather this week?", False, False),
        ("Remember that my hotel is the Drake", False, False),
        ("Write a haiku about snow", False, True),
    ],
)
def test_only_questions_about_the_screen_send_the_screen(
    message: str, look: bool, act: bool
) -> None:
    assert (intent.about_screen(message), intent.acts(message)) == (look, act)


def test_an_old_settings_file_gets_the_faster_default(tmp_path: Path) -> None:
    path = tmp_path / "s.toml"
    path.write_text('thinking = "low"\nspoken_replies = true\n')
    assert config.load_settings(path).thinking == "auto"
    config.save_settings(Settings(thinking="low"), path)
    assert config.load_settings(path).thinking == "low", "a choice made since then is kept"


# Downloads


def fake_model(tmp_path: Path, content: bytes, digest: str) -> models.Model:
    source = tmp_path / "source.bin"
    source.write_bytes(content)
    return models.Model("m.bin", source.as_uri(), digest, len(content), "MIT")


def test_download_checks_the_hash(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("APRAS_MODELS", str(tmp_path / "models"))
    good = fake_model(tmp_path, b"weights", hashlib.sha256(b"weights").hexdigest())
    models.download([good])
    assert good.ready and good.path.read_bytes() == b"weights"


def test_a_tampered_download_is_deleted(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("APRAS_MODELS", str(tmp_path / "models"))
    bad = fake_model(tmp_path, b"evil", hashlib.sha256(b"weights").hexdigest())
    with pytest.raises(RuntimeError, match="checksum"):
        models.download([bad])
    assert not bad.ready and not bad.path.exists()


def test_every_model_is_pinned_over_https() -> None:
    for model in models.MODELS.values():
        assert model.url.startswith("https://") and len(model.sha256) == 64


def test_old_defaults_move_to_the_new_ones_and_choices_stay(tmp_path: Path) -> None:
    path = tmp_path / "old.toml"
    path.write_text('format = 2\nmodel = "gemini-helium"\nvoice_engine = "natural"\n', "utf-8")
    settings = config.load_settings(path)
    assert (settings.model, settings.voice_engine) == ("auto", "local")
    path.write_text('format = 2\nmodel = "gemini-4-neon"\nvoice_engine = "arthur"\n', "utf-8")
    settings = config.load_settings(path)
    assert (settings.model, settings.voice_engine) == ("gemini-4-neon", "arthur")
    path.write_text('format = 3\nmodel = "gemini-helium"\n', "utf-8")
    assert config.load_settings(path).model == "gemini-helium", "chosen on purpose this time"


@pytest.mark.parametrize(
    ("asked", "said", "seconds"),
    [
        ("what time is it", "It’s 12:40 PM.", 0),
        ("What's the date today?", "It’s Thursday, December 31, 2026.", 0),
        ("what's 15% of 240?", "15% of 240 = 36", 0),
        ("$1,200 * 1.08", "$1,200 * 1.08 = $1,296", 0),
        ("how much is 1,000 divided by 8", "1,000 divided by 8 = 125", 0),
        ("set a timer for 10 minutes", "Timer set for 10 minutes.", 600),
        ("remind me in 1h30 to call mom", "Timer set for 1 hour 30 minutes: call mom.", 5400),
        ("set an alarm for 7pm", "Timer set until 7:00 PM.", 22800),
    ],
)
def test_some_questions_need_no_model(asked: str, said: str, seconds: float) -> None:
    from apras.core.instant import answer

    found = answer(asked, datetime(2026, 12, 31, 12, 40).astimezone())
    assert found is not None and found.text == said
    assert found.timer.get("seconds", 0) == seconds


@pytest.mark.parametrize(
    "asked",
    [
        "what is 24/7", "what is 9/11", "2020-2024", "12/31/2026", "what time is it in Tokyo",
        "what is the time complexity of quicksort", "what is 5G", "3 ideas for dinner",
        "what is the date on this email", "set a timer", "50% off", "what is 15% of this",
        "set the timer in this app to 5 minutes", "10 minutes before noon timer",
    ],
)  # fmt: skip
def test_questions_that_only_look_simple_go_to_a_model(asked: str) -> None:
    from apras.core.instant import answer

    assert answer(asked, datetime(2026, 12, 31, 12, 40).astimezone()) is None
