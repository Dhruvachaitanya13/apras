"""The guard between what a model asks for and what happens on the computer.

These rules are code, not prompt text. A web page that talks the model into something still has to
get past them, and the label checked here comes from the operating system's accessibility API, not
from the model's own description of what it is clicking.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import urlsplit

from apras.core.tools import DESKTOP_ACTIONS, KEYBOARD
from apras.desktop.base import Element
from apras.desktop.keys import normalise, pretty


class Decision(Enum):
    ALLOW = "allow"
    ASK = "ask"
    BLOCK = "block"


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""
    # A key for "allow until this task ends". Empty means it must be asked every single time.
    remember_as: str = ""


ALLOW = Verdict(Decision.ALLOW)

NEVER_LOOK = re.compile(
    r"1password|bitwarden|keepass|lastpass|dashlane|keychain access|^passwords$|proton ?pass|"
    r"nordpass|enpass|authenticator|authy|credential manager",
    re.I,
)
CAREFUL_APPS = re.compile(
    r"^finder$|^explorer$|file explorer|^files$|nautilus|dolphin|thunar|nemo|"
    r"terminal|iterm|warp|ghostty|alacritty|kitty|wezterm|konsole|xterm|powershell|cmd\.exe|"
    r"command prompt|system settings|system preferences|^settings$|control panel|"
    r"activity monitor|task manager|registry editor|disk utility|script editor|automator",
    re.I,
)
CONSEQUENTIAL = re.compile(
    r"\b(send|submit|pay|buy|purchase|order|check ?out|subscribe|unsubscribe|donate|transfer|"
    r"delete|remove|trash|erase|discard|empty|reset|format|uninstall|install|update now|"
    r"post|publish|share|tweet|reply all|invite|"
    r"accept|agree|consent|allow|grant|authori[sz]e|approve|confirm|sign (in|up|out)|log ?(in|out)|"
    r"save|overwrite|replace|upload|download|attach|export|import|open file|choose file|browse|"
    r"merge|deploy|run|execute|shut ?down|restart|book|reserve|apply|enrol+)\b",
    re.I,
)
SENSITIVE_TEXT = re.compile(r"\b(?:\d[ -]?){13,19}\b")

# These leave the active window, reveal hidden things, or reach the system itself.
BLOCKED_COMBOS = {
    frozenset(c.split("+"))
    for c in (
        "cmd+tab", "cmd+shift+tab", "cmd+space", "cmd+alt+space", "cmd+h", "cmd+alt+h", "cmd+m",
        "cmd+alt+esc", "cmd+ctrl+q", "cmd+shift+q", "cmd+shift+3", "cmd+shift+4", "cmd+shift+5",
        "cmd+shift+.", "ctrl+up", "ctrl+down", "ctrl+left", "ctrl+right", "f3", "f4", "f11",
        "cmd+alt+d",
    )
}  # fmt: skip
BLOCKED_COMBOS_PC = {
    frozenset(c.split("+"))
    for c in ("alt+tab", "alt+shift+tab", "alt+esc", "ctrl+esc", "ctrl+shift+esc", "alt+space",
              "ctrl+alt+delete", "ctrl+alt+t")
}  # fmt: skip
ASK_COMBOS = {
    frozenset(c.split("+"))
    for c in (
        "cmd+q", "cmd+w", "cmd+shift+w", "cmd+s", "cmd+shift+s", "cmd+o", "cmd+p", "cmd+enter",
        "cmd+shift+enter", "cmd+backspace", "cmd+delete", "cmd+shift+backspace", "cmd+shift+g",
        "ctrl+enter", "ctrl+shift+enter", "alt+enter", "ctrl+w", "ctrl+s", "ctrl+shift+s",
        "ctrl+o", "ctrl+p", "ctrl+q", "alt+f4", "ctrl+f4", "shift+delete", "enter", "delete",
    )
}  # fmt: skip


def may_look(app: str) -> bool:
    """Password managers are never captured, even when they are the active window."""
    return not NEVER_LOOK.search(app)


def _combo(keys: list[str], platform: str) -> Verdict:
    combo = frozenset(keys)
    blocked = BLOCKED_COMBOS if platform == "darwin" else BLOCKED_COMBOS_PC
    # On Windows and Linux the logo key belongs to the system, whatever it is combined with.
    if combo in blocked or (platform != "darwin" and "cmd" in combo):
        return Verdict(Decision.BLOCK, "That shortcut leaves the active window.")
    if combo in ASK_COMBOS:
        return Verdict(Decision.ASK, f"Press {pretty(keys, platform)}", f"keys:{'+'.join(keys)}")
    return ALLOW


def _quote(text: str, limit: int = 48) -> str:
    text = " ".join(text.split())
    return f"“{text[: limit - 1]}…”" if len(text) > limit else f"“{text}”"


def judge_action(
    name: str,
    args: dict[str, Any],
    *,
    app: str,
    element: Element | None,
    mode: str = "risky",
    platform: str = sys.platform,
) -> Verdict:
    """Decide whether one desktop action may run, needs the user's yes, or is refused."""
    if name not in DESKTOP_ACTIONS:
        return Verdict(Decision.BLOCK, "Apras does not support that action.")
    if not may_look(app):
        return Verdict(Decision.BLOCK, f"Apras never looks at or acts in {app}.")

    safety = args.get("safety_decision")
    if isinstance(safety, dict) and safety.get("decision"):
        decision = str(safety["decision"]).lower()
        detail = str(safety.get("explanation") or "Gemini flagged this step as sensitive.")
        if decision == "require_confirmation":
            return Verdict(Decision.ASK, detail)
        if decision not in ("regular", "allowed", "allow"):
            return Verdict(Decision.BLOCK, detail)

    if name in ("take_screenshot", "wait", "move", "scroll"):
        return ALLOW

    if name in KEYBOARD and element is not None and element.secure:
        return Verdict(Decision.BLOCK, "That is a password field. Type it yourself.")

    label = (element.label if element else "").strip()
    intent = str(args.get("intent") or "").strip()

    keys: list[str] = []
    if name in ("press_key", "hotkey"):
        try:
            keys = normalise(args.get("keys") or args.get("key") or [], platform)
        except ValueError as exc:
            return Verdict(Decision.BLOCK, str(exc))
        verdict = _combo(keys, platform)
        if verdict.decision is Decision.BLOCK:
            return verdict
    else:
        verdict = ALLOW

    if name in ("type", "set_text"):
        text = str(args.get("text") or "")
        if SENSITIVE_TEXT.search(text):
            return Verdict(Decision.BLOCK, "That looks like a card number. Type it yourself.")
        if name == "type" and (args.get("press_enter") or "\n" in text or "\r" in text):
            verdict = Verdict(
                Decision.ASK, f"Type {_quote(text)} and press Return", f"type-enter:{app}"
            )

    if name.endswith("click") or name == "press_control":
        if label and CONSEQUENTIAL.search(label):
            return Verdict(Decision.ASK, f"Click {_quote(label)}")
        if CONSEQUENTIAL.search(intent):
            return Verdict(Decision.ASK, intent if label == "" else f"Click {_quote(label)}")
    if name == "drag_and_drop":
        verdict = Verdict(Decision.ASK, intent or "Drag something in this window")

    if verdict.decision is Decision.ALLOW and (mode == "every" or CAREFUL_APPS.search(app)):
        return Verdict(Decision.ASK, describe(name, args, label, platform), f"any:{app}")
    return verdict


def describe(name: str, args: dict[str, Any], label: str = "", platform: str = sys.platform) -> str:
    """One plain phrase for the activity list and confirmations."""
    intent = str(args.get("intent") or "").strip().rstrip(".")
    if name == "set_text":
        where = f" in {_quote(label)}" if label else ""
        return f"Write {_quote(str(args.get('text') or ''))}{where}"
    if name == "type":
        return f"Type {_quote(str(args.get('text') or ''))}"
    if name in ("press_key", "hotkey"):
        try:
            keys = normalise(args.get("keys") or args.get("key") or [], platform)
            return f"Press {pretty(keys, platform)}"
        except ValueError:
            return "Press a key"
    if name == "scroll":
        return f"Scroll {args.get('direction', 'down')}"
    if name == "take_screenshot":
        return "Look at the window"
    if name == "wait":
        return "Wait"
    if label:
        verb = {"right_click": "Right-click", "double_click": "Double-click"}.get(name, "Click")
        return f"{verb} {_quote(label)}"
    return intent or name.replace("_", " ").capitalize()


def judge_url(url: str) -> Verdict:
    """Addresses chosen by the model can carry screen content out in the query string."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return Verdict(Decision.BLOCK, "That is not a valid web address.")
    if parts.scheme not in ("https", "http") or not host or parts.username or parts.password:
        return Verdict(Decision.BLOCK, "Only normal web addresses can be opened.")
    if parts.query or parts.fragment or len(parts.path) > 120 or parts.scheme == "http":
        shown = url if len(url) <= 160 else url[:159] + "…"
        return Verdict(Decision.ASK, f"Open {shown}")
    return ALLOW
