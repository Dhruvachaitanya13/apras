"""Key names. Models, users and operating systems all spell them differently."""

from __future__ import annotations

import sys

ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "win": "cmd",
    "windows": "cmd",
    "option": "alt",
    "opt": "alt",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "back": "backspace",
    "spacebar": "space",
    " ": "space",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "page_up": "pageup",
    "page_down": "pagedown",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "plus": "+",
    "minus": "-",
}
MODIFIERS = ("ctrl", "cmd", "alt", "shift")
NAMED = {
    "enter", "tab", "space", "backspace", "delete", "esc", "up", "down", "left", "right",
    "home", "end", "pageup", "pagedown", *(f"f{n}" for n in range(1, 13)),
}  # fmt: skip


def normalise(keys: list[str] | str, platform: str = sys.platform) -> list[str]:
    """Return canonical key names, modifiers first. Raises ValueError for anything unknown."""
    if isinstance(keys, str):
        keys = [keys]
    parts: list[str] = []
    for key in keys:
        text = str(key)
        if len(text) > 1 and "+" in text:
            parts.extend(p for p in text.split("+") if p)
            if text.endswith("++"):
                parts.append("+")
        else:
            parts.append(text)
    result: list[str] = []
    for part in parts:
        name = part if part == " " else part.strip().lower()
        name = ALIASES.get(name, name)
        if name not in MODIFIERS and name not in NAMED and len(name) != 1:
            raise ValueError(f"Unknown key: {part}")
        if name not in result:
            result.append(name)
    if not result:
        raise ValueError("No key was given.")
    order = {name: i for i, name in enumerate(MODIFIERS)}
    return sorted(result, key=lambda k: order.get(k, len(order)))


def pretty(keys: list[str], platform: str = sys.platform) -> str:
    if platform == "darwin":
        symbols = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘", "enter": "Return"}
        return "".join(symbols.get(k, k.capitalize() if len(k) > 1 else k.upper()) for k in keys)
    names = {"cmd": "Win" if platform == "win32" else "Super"}
    return " + ".join(names.get(k, k.capitalize() if len(k) > 1 else k.upper()) for k in keys)
