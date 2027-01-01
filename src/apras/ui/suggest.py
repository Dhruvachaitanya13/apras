"""Requests that fit the app in front. Chosen here from its name alone, with nothing captured."""

from __future__ import annotations

import re

_KINDS: tuple[tuple[str, str, tuple[str, str, str]], ...] = (
    (
        "board",
        r"whiteboard",
        ("What is missing here?", "Tidy up the wording", "Turn this into a checklist"),
    ),
    (
        "mail",
        r"mail|outlook|thunderbird|spark|superhuman|mimestream",
        (
            "What do they need from me?",
            "Draft a reply to this",
            "Check my message before I send it",
        ),
    ),
    (
        "chat",
        r"slack|messages|discord|teams|whatsapp|telegram|signal|zoom",
        ("Catch me up on this chat", "Draft a reply to this", "Check my message before I send it"),
    ),
    (
        "code",
        r"code|cursor|xcode|pycharm|intellij|webstorm|android studio|zed|sublime|vim|emacs|"
        r"terminal|iterm|warp|ghostty|kitty|alacritty|konsole|powershell|jupyter",
        ("Explain this error", "What does this code do?", "Find the problems here"),
    ),
    (
        "sheet",
        r"excel|numbers|sheets|calc|airtable",
        ("Check these totals", "What stands out in this table?", "Write a formula for this column"),
    ),
    (
        "design",
        r"figma|sketch|photoshop|illustrator|canva|affinity|framer|blender",
        ("Critique this layout", "Suggest better wording for this", "Check the contrast here"),
    ),
    (
        "slides",
        r"keynote|powerpoint|impress",
        ("Tighten the text on this slide", "What is unclear here?", "Write notes for this slide"),
    ),
    (
        "writing",
        r"word|pages|notes|notion|obsidian|bear|ulysses|textedit|writer|craft|preview|acrobat",
        ("Summarize this document", "Tighten this paragraph", "Find mistakes in this"),
    ),
    (
        "web",
        r"safari|chrome|firefox|edge|arc|brave|opera|vivaldi|browser|orion",
        ("Explain this page", "What matters here?", "Quiz me here"),
    ),
)
_ANY = ("Explain what’s on this screen", "What can I do here?", "Summarize this")


def kind_of(app: str) -> str:
    return next(
        (kind for kind, words, _ in _KINDS if re.search(rf"\b(?:{words})\b", app, re.I)), ""
    )


def suggestions(app: str) -> tuple[str, str, str]:
    kind = kind_of(app)
    return next((three for name, _, three in _KINDS if name == kind), _ANY)
