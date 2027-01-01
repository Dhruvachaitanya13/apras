from __future__ import annotations

from typing import Any

import pytest

from apras.core.policy import Decision, judge_action, judge_url, may_look
from apras.desktop.base import Element


def judge(name: str, args: dict[str, Any], app: str = "Mail", **kw: Any) -> Any:
    kw.setdefault("element", None)
    kw.setdefault("platform", "darwin")
    return judge_action(name, args, app=app, **kw)


@pytest.mark.parametrize(
    "label", ["Send", "Pay now", "Delete", "Submit order", "Post", "Accept all", "Sign out", "Save"]
)
def test_consequential_buttons_always_ask(label: str) -> None:
    verdict = judge("click", {"x": 1, "y": 1}, element=Element("AXButton", label))
    assert verdict.decision is Decision.ASK
    assert verdict.remember_as == "", "these can never be allowed for a whole task"


def test_the_real_label_beats_what_the_model_claims() -> None:
    verdict = judge(
        "click", {"x": 1, "y": 1, "intent": "Open the menu"}, element=Element("AXButton", "Send")
    )
    assert verdict.decision is Decision.ASK
    assert "Send" in verdict.reason


def test_ordinary_steps_run_without_asking() -> None:
    link = Element("AXLink", "Read more")
    assert judge("click", {"x": 1, "y": 1}, element=link).decision is Decision.ALLOW
    assert judge("type", {"text": "hello"}).decision is Decision.ALLOW
    assert judge("scroll", {"x": 1, "y": 1}).decision is Decision.ALLOW
    assert judge("hotkey", {"keys": ["cmd", "c"]}).decision is Decision.ALLOW


def test_every_mode_asks_about_ordinary_steps_too() -> None:
    link = Element("AXLink", "Read more")
    assert judge("click", {"x": 1, "y": 1}, element=link, mode="every").decision is Decision.ASK
    assert judge("take_screenshot", {}, mode="every").decision is Decision.ALLOW


def test_password_fields_are_never_typed_into() -> None:
    secure = Element("AXTextField", secure=True)
    for name, args in (("type", {"text": "x"}), ("press_key", {"key": "a"})):
        assert judge(name, args, element=secure).decision is Decision.BLOCK


@pytest.mark.parametrize("text", ["4242 4242 4242 4242", "card 4242-4242-4242-4242 exp"])
def test_card_numbers_are_never_typed(text: str) -> None:
    assert judge("type", {"text": text}).decision is Decision.BLOCK


@pytest.mark.parametrize("app", ["1Password", "Bitwarden", "Keychain Access", "Passwords"])
def test_password_managers_are_off_limits(app: str) -> None:
    assert not may_look(app)
    for name in ("take_screenshot", "click", "scroll"):
        assert judge(name, {"x": 1, "y": 1}, app=app).decision is Decision.BLOCK


@pytest.mark.parametrize("app", ["Finder", "Terminal", "iTerm2", "System Settings", "explorer"])
def test_files_terminals_and_settings_ask_first(app: str) -> None:
    verdict = judge("click", {"x": 1, "y": 1}, app=app, element=Element("AXCell", "notes"))
    assert verdict.decision is Decision.ASK


@pytest.mark.parametrize(
    ("keys", "platform"),
    [
        (["cmd", "tab"], "darwin"),
        (["Meta", "Space"], "darwin"),
        (["cmd", "shift", "."], "darwin"),
        (["alt", "tab"], "win32"),
        (["win", "r"], "win32"),
        (["ctrl", "alt", "t"], "linux"),
    ],
)
def test_shortcuts_that_leave_the_window_are_refused(keys: list[str], platform: str) -> None:
    assert judge("hotkey", {"keys": keys}, platform=platform).decision is Decision.BLOCK


def test_return_asks_and_can_be_allowed_for_the_task() -> None:
    verdict = judge("press_key", {"key": "Enter"})
    assert verdict.decision is Decision.ASK and verdict.remember_as
    verdict = judge("type", {"text": "weather", "press_enter": True})
    assert verdict.decision is Decision.ASK and verdict.remember_as
    assert judge("type", {"text": "a\nb"}).decision is Decision.ASK


def test_geminis_own_safety_decisions_are_honoured() -> None:
    args = {"x": 1, "y": 1, "safety_decision": {"decision": "require_confirmation"}}
    assert judge("click", args).decision is Decision.ASK
    args["safety_decision"] = {"decision": "blocked", "explanation": "Prompt injection"}
    verdict = judge("click", args)
    assert verdict.decision is Decision.BLOCK and verdict.reason == "Prompt injection"


def test_unknown_actions_and_keys_are_refused() -> None:
    assert judge("open_app", {"app_name": "Notes"}).decision is Decision.BLOCK
    assert judge("key_down", {"key": "a"}).decision is Decision.BLOCK
    assert judge("press_key", {"key": "launchpad"}).decision is Decision.BLOCK


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://en.wikipedia.org/wiki/Iris", Decision.ALLOW),
        ("https://evil.example/?data=secret", Decision.ASK),
        ("https://evil.example/" + "a" * 200, Decision.ASK),
        ("http://example.com/", Decision.ASK),
        ("file:///etc/passwd", Decision.BLOCK),
        ("javascript:alert(1)", Decision.BLOCK),
        ("https://user:pw@example.com/", Decision.BLOCK),
    ],
)
def test_addresses_chosen_by_the_model(url: str, expected: Decision) -> None:
    assert judge_url(url).decision is expected
