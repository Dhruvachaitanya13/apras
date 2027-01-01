"""What a model is allowed to ask for. Anything not listed here does not exist for it.

Tools are offered in groups. A plain question needs few of them, and every description that is
sent along costs time and makes a small model more likely to pick a wrong one.
"""

from __future__ import annotations

from typing import Any

# Held buttons and keys can be left stuck and are hard to review one step at a time.
EXCLUDED = ["mouse_down", "mouse_up", "key_down", "key_up"]

POINTER = {
    "click",
    "double_click",
    "triple_click",
    "middle_click",
    "right_click",
    "move",
    "drag_and_drop",
    "scroll",
}
KEYBOARD = {"type", "press_key", "hotkey", "set_text"}
CONTROL = {"press_control", "set_text"}
PASSIVE = {"take_screenshot", "wait"}
DESKTOP_ACTIONS = POINTER | KEYBOARD | PASSIVE | CONTROL


def _tool(
    name: str, description: str, required: tuple[str, ...] = (), /, **properties: dict[str, Any]
) -> dict[str, Any]:
    parameters: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        parameters["required"] = list(required)
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": parameters,
    }


def _text(description: str = "", /, **more: Any) -> dict[str, Any]:
    return {"type": "string", **({"description": description} if description else {}), **more}


def _list(items: dict[str, Any], description: str = "") -> dict[str, Any]:
    return {
        "type": "array",
        "items": items,
        **({"description": description} if description else {}),
    }


def _object(required: tuple[str, ...], /, **properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


_WHOLE, _NUMBER, _YES = {"type": "integer"}, {"type": "number"}, {"type": "boolean"}

_ACROSS = {**_WHOLE, "description": "0-999 across the window."}
_DOWN = {**_WHOLE, "description": "0-999 down the window."}
_WHY = _text("Why, in a few words.")
_LISTED = {**_WHOLE, "description": "The number in the list of controls, if it has one."}
_WORDS = _text("Or the words on it, exactly as they appear in the window.")
_ELSE = {**_WHOLE, "description": "Otherwise the place, 0-999 across."}

SEE = _tool(
    "take_screenshot",
    "See the active window. Use it when the answer depends on what is on the screen and no "
    "picture came with the message.",
)

# The same actions that Google's own computer use tool has, for models that do not have it.
ACTIONS: list[dict[str, Any]] = [
    _tool("click", "Click in the active window.", ("x", "y"), x=_ACROSS, y=_DOWN, intent=_WHY),
    _tool("double_click", "Double-click.", ("x", "y"), x=_ACROSS, y=_DOWN, intent=_WHY),
    _tool("right_click", "Right-click.", ("x", "y"), x=_ACROSS, y=_DOWN, intent=_WHY),
    _tool(
        "type",
        "Type text at the cursor. Click in the field first.",
        ("text",),
        text=_text(),
        press_enter={**_YES, "description": "Press Enter afterwards."},
        intent=_WHY,
    ),
    _tool(
        "hotkey",
        "Press one key or a combination.",
        ("keys",),
        keys=_list(_text(), "Such as enter, tab, esc, or cmd and c."),
        intent=_WHY,
    ),
    _tool(
        "scroll",
        "Scroll at a place in the window.",
        ("x", "y", "direction"),
        x=_ACROSS,
        y=_DOWN,
        direction=_text(enum=["up", "down", "left", "right"]),
        magnitude_in_pixels={**_WHOLE, "description": "How far, 0-999. Normally 500."},
        intent=_WHY,
    ),
    _tool(
        "drag_and_drop",
        "Drag from one place to another.",
        ("start_x", "start_y", "end_x", "end_y"),
        start_x=_ACROSS,
        start_y=_DOWN,
        end_x=_ACROSS,
        end_y=_DOWN,
        intent=_WHY,
    ),
    SEE,
    _tool("wait", "Wait for the window to finish loading.", seconds=_NUMBER),
]

MORE = _tool(
    "more_tools",
    "Get tools you do not have yet. act: click, type and scroll in the active window. show: the "
    "whiteboard, charts, checklists and quizzes. screen: point at things in the window, measure "
    "colours, keep a window to compare later.",
    ("kind",),
    kind=_text(enum=["act", "show", "screen"]),
)
SKILLS = ("act", "show", "screen")

FUNCTIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "open_browser",
        "description": (
            "Open a page or a web search in Apras's own private browser window and return its "
            "text. Use it when the answer needs current information from the web. Give either "
            "`query` or `url`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words to search the web for."},
                "url": {"type": "string", "description": "A full https:// address."},
            },
        },
    },
    {
        "type": "function",
        "name": "read_browser_page",
        "description": (
            "Read the page in Apras's own browser window again, for example after scrolling or "
            "clicking in it. It cannot read the user's normal browser."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "type": "function",
        "name": "remember",
        "description": (
            "Keep one small fact until Apras quits. Use it only when the user asks you to "
            "remember something. Never store passwords, codes or card numbers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Two to five words naming the fact."},
                "value": {"type": "string", "description": "The fact, in one sentence."},
            },
            "required": ["name", "value"],
        },
    },
    {
        "type": "function",
        "name": "forget",
        "description": "Remove one remembered fact by name.",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
]


CONTROL_FUNCTIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "press_control",
        "description": (
            "Press a button, link, checkbox or menu from the list of controls. Faster and more "
            "reliable than click. Use click only for things that are not in the list."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "The number in the list of controls."},
                "intent": {"type": "string", "description": "Why, in a few words."},
            },
            "required": ["id"],
        },
    },
    {
        "type": "function",
        "name": "set_text",
        "description": (
            "Replace everything in a text field from the list of controls. Use it to fill in "
            "forms. To add to text that is already there, click in it and use type instead."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "The number in the list of controls."},
                "text": {"type": "string"},
            },
            "required": ["id", "text"],
        },
    },
    {
        "type": "function",
        "name": "read_window",
        "description": (
            "Return the text of the active window, including parts that are scrolled out of view. "
            "Use it for long pages, emails and documents, in place of scrolling through them."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
]


# These show something to the user or work something out. None of them can touch another app.
FEATURES: list[dict[str, Any]] = [
    _tool(
        "draw_on_board",
        "Draw on the user's whiteboard: flow charts, architecture, mind maps, plans, pros and "
        "cons, brainstorms. Positions are worked out for you. Reuse an id to change an item.",
        ("items",),
        title=_text(),
        clear={**_YES, "description": "Start with an empty board. Use it for a new subject."},
        layout=_text(
            "down or right for steps and systems, columns for groups of notes, mind for ideas "
            "around one centre.",
            enum=["down", "right", "columns", "mind"],
        ),
        items=_list(
            _object(
                ("id", "text"),
                id=_text("Short and unique."),
                text=_text("One to eight words. Up to twenty for a note."),
                kind=_text(
                    "round for a start or end, diamond for a decision, note for a sticky note.",
                    enum=["box", "round", "diamond", "note", "text"],
                ),
                colour=_text(
                    "Only when it means something.",
                    enum=["plain", "amber", "rose", "mint", "ice"],
                ),
                group=_text("The heading this belongs under. Only for columns."),
            )
        ),
        links=_list(
            _object(
                ("from", "to"),
                **{"from": _text("An item id."), "to": _text("An item id."), "label": _text()},
            ),
            "Name the main path first.",
        ),
        remove=_list(_text(), "Ids to take off the board."),
        unlink=_list(
            _object(("from", "to"), **{"from": _text(), "to": _text()}),
            "Links to take away, for example when something goes in between.",
        ),
    ),
    _tool(
        "read_board",
        "Read what is on the whiteboard, including what the user added or moved.",
    ),
    _tool(
        "point_at",
        "Put numbered markers on the active window to show the user where several things are at "
        "once. Nothing is clicked. Look at the window first.",
        ("places",),
        places=_list(
            _object(
                ("label",),
                id=_LISTED,
                words=_WORDS,
                x=_ELSE,
                y=_DOWN,
                label=_text("What to do there, in two to eight words."),
            ),
            "Up to nine.",
        ),
    ),
    _tool(
        "guide_step",
        "Show the user one step to do themselves, and wait until they have done it. You get a new "
        "picture back, so give the next step then. Use it when they want to be walked through "
        "something. One step per turn.",
        ("say", "do"),
        say=_text("What to do and why, in one short sentence."),
        do=_text(
            "click for one click, type for filling in text, look when there is nothing to do.",
            enum=["click", "type", "look"],
        ),
        id=_LISTED,
        words=_WORDS,
        x=_ELSE,
        y=_DOWN,
    ),
    _tool(
        "draw_chart",
        "Show a chart. Use line for change over time and bar for comparing things.",
        ("kind", "title", "labels", "series"),
        kind=_text(enum=["bar", "line"]),
        title=_text("What it shows."),
        labels=_list(_text(), "One for each value."),
        series=_list(_object(("values",), name=_text(), values=_list(_NUMBER)), "Up to four."),
        unit=_text("Such as $, % or km."),
    ),
    _tool(
        "checklist",
        "Show a checklist the user can tick. Use the same title again to change it.",
        ("title", "items"),
        title=_text(),
        items=_list(_object(("text",), text=_text(), done=_YES)),
    ),
    _tool(
        "quiz",
        "Quiz the user with multiple choice questions. They answer on the card.",
        ("title", "questions"),
        title=_text(),
        questions=_list(
            _object(
                ("question", "options", "answer", "why"),
                question=_text(),
                options=_list(_text(), "Two to five, with one right."),
                answer={**_WHOLE, "description": "Which option is right, counting from 0."},
                why=_text("Why it is right, in one sentence."),
            )
        ),
    ),
    _tool(
        "set_timer",
        "Start a timer or a reminder. It ends with a sound. Timers stop when Apras quits.",
        (),
        seconds={**_NUMBER, "description": "How long from now."},
        at=_text("Or a time of day, as 15:00."),
        label=_text("What it is for, in a few words."),
        cancel={**_YES, "description": "Cancel the timer with this label instead."},
    ),
    _tool("read_cards", "Read the checklists, quiz answers and timers as they are now."),
    _tool(
        "keep_view",
        "Keep a picture of the active window so it can be compared later. Only when asked.",
        ("name",),
        name=_text("One to four words."),
    ),
    _tool("show_kept", "See a window that was kept earlier.", ("name",), name=_text()),
    _tool(
        "check_colours",
        "Measure the exact text colour, background colour and WCAG contrast at places in the "
        "active window, and show them. Never judge contrast by eye.",
        ("spots",),
        spots=_list(
            _object(
                ("x", "y", "what"),
                x={**_WHOLE, "description": "0-999 across, on the text."},
                y={**_WHOLE, "description": "0-999 down."},
                what=_text("What is there, in a few words."),
            ),
            "Up to eight.",
        ),
    ),
    _tool(
        "calculate",
        "Work out sums exactly. Use it for all arithmetic beyond the trivial.",
        ("expressions",),
        expressions=_list(
            _text("Such as (1240.5 + 99) * 8% or avg(3, 4, 8). Also sum, min, max, round, sqrt.")
        ),
    ),
]


_BY_NAME = {tool["name"]: tool for tool in (*FUNCTIONS, *FEATURES, *CONTROL_FUNCTIONS)}
_CORE = (
    "open_browser", "read_browser_page", "remember", "forget", "calculate", "set_timer",
)  # fmt: skip
_SHOW = ("draw_on_board", "read_board", "draw_chart", "checklist", "quiz", "read_cards")
_SCREEN = ("point_at", "guide_step", "check_colours", "keep_view", "show_kept")

COMPUTER_USE: dict[str, Any] = {
    "type": "computer_use",
    "environment": "desktop",
    "enable_prompt_injection_detection": True,
    "excluded_predefined_functions": EXCLUDED,
}


def tools_for(
    skills: frozenset[str], controls: bool = False, *, computer: bool = False
) -> list[dict[str, Any]]:
    """The tools for one request.

    `controls` means this desktop can name a window's buttons and fields. `computer` means the
    model has Google's computer use tool, which replaces Apras's own versions of the same actions.
    """
    tools: list[dict[str, Any]] = []
    if "act" in skills:
        tools += [COMPUTER_USE] if computer else ACTIONS
        if controls:
            tools += [_BY_NAME["press_control"], _BY_NAME["set_text"]]
    else:
        tools.append(SEE)
    if controls and skills & {"act", "screen"}:
        tools.append(_BY_NAME["read_window"])
    tools += [_BY_NAME[name] for name in _CORE]
    if "screen" in skills:
        tools += [_BY_NAME[name] for name in _SCREEN]
    if "show" in skills:
        tools += [_BY_NAME[name] for name in _SHOW]
    if not skills.issuperset(SKILLS):
        tools.append(MORE)
    return tools
