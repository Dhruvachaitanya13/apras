"""A quick local guess at what a message needs, made before anything is sent.

Waiting for a model to ask for a picture or a tool costs a whole round trip. When the words already
make it plain that a question is about the screen, Apras sends the active window along with it. When
they do not, nothing is captured, and the model can still ask.
"""

from __future__ import annotations

import re

_TIME = r"(?!\s+(?:week|month|year|morning|afternoon|evening|weekend|season|century|time)\b)"
_SCREEN = re.compile(
    rf"\b(?:this|these|here){_TIME}\b|"
    r"\bon (?:my |the )?screen\b|\bwhat(?:'|’)?s (?:open|on|happening|going on|wrong)\b|"
    r"\b(?:the|my|that|current|open) (?:\w+ )?(?:screen|window|page|tab|e-?mail|message|thread|"
    r"article|document|doc|spreadsheet|sheet|table|chart|graph|form|field|button|dialog|menu|"
    r"code|error|warning|slide|photo|picture|image|video|paragraph|sentence|selection|cell|row|"
    r"column|list|comment|chat|conversation|post|site|website|app)\b|"
    r"\b(?:highlighted|selected|above|below)\b|\bam i looking at\b|\bdo you see\b|"
    r"\bwhere(?:'s|’s| is| are| do i| can i| would i)\b|"
    r"\bshow me (?:where|how)\b|"
    r"\b(?:colou?rs?|contrast) (?:here|check)\b|"
    r"\bcan you see\b|\blook at\b|\bsay(?:s|ing)?\?|\bread (?:it|this|that)\b",
    re.I,
)
_ACT = re.compile(
    r"(?:^|\b(?:please|can you|could you|would you|will you|go ahead and|and|then|now|just|"
    r"help me|i want you to|i need you to)\s+)"
    r"(?:click|tap|press|hit|type|write|fill|enter|insert|paste|reply|respond|"
    r"answer (?:her|him|them)|draft|send|scroll|select|choose|pick|tick|check off|uncheck|"
    r"toggle|turn (?:on|off)|open|close|"
    r"delete|remove|change|replace|rename|fix|correct|edit|move|drag|add|create|book|schedule|"
    r"set|sort|filter|format|go to|navigate|search for|sign|submit|play|pause|mute|save)\b",
    re.I,
)
_MAKE = re.compile(
    r"\b(?:draw|sketch|diagram|map out|mind ?map|flow ?chart|whiteboard|board|brainstorm|chart|"
    r"plot|graph|quiz|test me|checklist|to-?do list|compare|timeline)\b",
    re.I,
)
_PLACE = re.compile(
    r"\bwhere(?:'s|’s| is| are| do i| can i| would i)\b|\bshow me (?:where|how)\b|"
    r"\bhow (?:do|can|would) i\b|\b(?:which|what) (?:button|menu|link|tab|field|option)\b|"
    r"\bpoint (?:to|at)\b|\bwalk me through\b",
    re.I,
)
_GO_ON = re.compile(
    r"^\s*(?:yes|yeah|yep|sure|ok(?:ay)?|please|go (?:on|ahead)|continue|do (?:it|that|so)|again|"
    r"try again|next|now|and|also|then|same|the (?:other|next|first|second|last)|another|no,)\b",
    re.I,
)
_GENERAL = re.compile(r"^\s*(?:write|draft|create|open|search for|play|set)\b", re.I)


_LENS: tuple[tuple[str, str], ...] = (
    (
        "draft",
        r"\bbefore i (?:send|hit send|reply|post)\b|\b(?:ok|okay|ready|fine|good|safe) to send\b|"
        r"\bdoes (?:this|my \w+) (?:sound|come across|read) \w+|\bdo i sound\b|"
        r"\bcheck (?:my|this) (?:e-?mail|message|reply|draft|post)\b",
    ),
    (
        "quiz",
        r"\bquiz me here\b|\b(?:cover|hide) (?:up )?(?:the )?(?:answers?|(?:key )?(?:facts?|parts?|"
        r"words?|terms?|numbers?))\b|\btest (?:me|my memory) (?:here|on this (?:page|window))\b",
    ),
    (
        "translate",
        r"\btranslate (?:this|these|it|what|everything|all|the (?:page|window|screen|text|menu|"
        r"site|website|document|form|article))\b|\btranslate here\b|\bin place\b.*\btranslat",
    ),
    (
        "guide",
        r"\bwalk me through (?:how|the steps|it step|\w+ing)\b|\bguide me\b|\bstep by step\b|"
        r"\bshow me how to\b|\bteach me (?:how )?to\b",
    ),
    (
        "problems",
        r"\b(?:find|spot|mark|show|any|are there|check (?:\w+ )?for) (?:me )?(?:any |the |all )?"
        r"(?:problems?|mistakes?|errors?|typos?|issues?|risks?)\b|\bproof ?read\b|"
        r"\b(?:check|do) (?:these|the|those) (?:totals?|sums?|numbers?)\b|"
        r"\b(?:what(?:'s|’s| is)|anything|something) wrong (?:here|with (?:this|these|it))\b|"
        r"\bred flags?\b",
    ),
    (
        "important",
        r"\bwhat matters\b|\b(?:key|main) (?:points?|parts?|things?|takeaways?)\b|"
        r"\bhighlight\b|\b(?:most )?important (?:parts?|bits?|lines?|things?|points?)\b|"
        r"\bwhat(?:'s|’s| is) important\b|\bwhat should i (?:read|look at|focus on|pay attention)|"
        r"\bmark (?:what|the (?:parts?|lines?|bits?))\b",
    ),
    (
        "connect",
        r"\bhow (?:do|does|are|is) .{1,60}\b(?:connect(?:ed)?|relate[ds]?|fit together|add up|"
        r"depend|linked)\b|\bconnect the\b|\bwhere does (?:this|that|the) .{1,40}\bcome from\b|"
        r"\bwhat (?:leads to|makes up)\b",
    ),
    (
        "terms",
        r"\bjargon\b|\bacronyms?\b|\babbreviations?\b|\b(?:hard|difficult|legal|technical) "
        r"(?:words?|terms?)\b|\b(?:explain|define) (?:the|these) (?:words?|terms?)\b|"
        r"\bwhat do (?:these|the) (?:words?|terms?) mean\b",
    ),
    (
        "tour",
        r"\btour\b|\bshow me around\b|\bwhat is all (?:this|of this)\b|"
        r"\bwhat(?:'s|’s| is) all this\b|\bwhat can i do here\b|"
        r"\bnew to this\b|\bhow is this (?:\w+ )?laid out\b",
    ),
    (
        "explain",
        r"\bexplain\b|\bhelp me understand\b|\bbreak (?:this|it|that|the .{1,40}) down\b|"
        r"\bmake sense of\b|\b(?:walk|talk|take) me through\b|\bwhat am i looking at\b|"
        r"\bwhat do(?:es)? (?:this|that|these|those|it|all this|the .{1,40}) mean\b|"
        r"\bpoint (?:it |this |things )?out\b|"
        r"\bi do(?:n't|n’t| not) (?:get|understand) (?:this|it)\b",
    ),
)
_KINDS = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in _LENS)
_CHANGED = re.compile(
    r"\bwhat(?:'s|’s|s| has| have)? "
    r"(?:changed|(?:is |been )?(?:different|new) (?:here|now|since))\b|"
    r"\bshow me what(?:'s|’s| has)? changed\b|\bdid (?:anything|something) change\b",
    re.I,
)
_READ = re.compile(
    r"^(?:please |can you |could you )?read (?:me )?(?:this|it|the (?:page|article|text|window|"
    r"document|e-?mail|message))(?: page| article| text| window| document| e-?mail| message)?"
    r"(?: (?:out|aloud|out loud|to me|for me))*[.?!]*$",
    re.I,
)
_FIND = re.compile(
    r"^(?:please |can you )?(?:find|light up|look for) (?:the words? )?[\"“'‘](.{1,80}?)[\"”'’]"
    r"(?: (?:here|in (?:this|here)|on (?:this|the) (?:page|screen|window)|in the window))*[.?!]*$",
    re.I,
)
_TOPIC = re.compile(r"\b(?:of|in|about|with|between)\b", re.I)
_MOUSE = re.compile(
    r"\b(?:under|at|near|by|next to|where) (?:my |the )?(?:mouse|cursor|pointer)\b|"
    r"\b(?:what|where) (?:am i|i(?:'|’)?m) pointing\b|\bpointing (?:at|to)\b",
    re.I,
)
_POINTING = re.compile(r"\b(?:this|that|here|it)\b", re.I)


def lens(text: str) -> str:
    """How the focus lens should help: "explain", "problems", and so on. Empty for a plain answer.

    "Explain gravity" is a plain question. "Explain this chart" is about the window.
    """
    for kind, pattern in _KINDS:
        if pattern.search(text):
            if kind == "translate" and re.search(r":\s*\S", text):
                return ""  # the words to translate are in the message
            if kind not in ("guide", "draft") and acts(text):
                return ""  # "translate this and send it" is something to do
            here = _SCREEN.search(text) or kind in ("guide", "tour", "draft", "quiz", "translate")
            brief = kind in ("important", "problems") and not _TOPIC.search(text)
            return kind if here or brief else ""
    return ""


def what_changed(text: str) -> bool:
    return bool(_CHANGED.search(text)) and len(text.split()) <= 9


def read_aloud(text: str) -> bool:
    return bool(_READ.match(text.strip()))


def find_words(text: str) -> str:
    """The words to light up, for a request such as: find "refund" here."""
    match = _FIND.match(text.strip())
    return match[1].strip() if match else ""


def pointing(text: str, spoken: bool) -> bool:
    """The user may mean whatever their mouse is on: "what is this?", when it is said out loud.

    Someone who types has just had their hands on the keyboard, so they have to mention the mouse.
    """
    if _MOUSE.search(text):
        return True
    return spoken and bool(_POINTING.search(text)) and len(text.split()) <= 14


def acts(text: str) -> bool:
    """The user wants something done, not only answered."""
    return bool(_ACT.search(text))


def makes(text: str) -> bool:
    """The user wants something put together, which is worth a little thought."""
    return bool(_MAKE.search(text))


def places(text: str) -> bool:
    """The answer is a place in the window, so its buttons and fields are worth listing."""
    return bool(_PLACE.search(text))


def goes_on(text: str) -> bool:
    """A short follow-up such as "yes, do it", which needs what the last request needed."""
    return bool(_GO_ON.match(text)) and len(text.split()) <= 12


def about_screen(text: str) -> bool:
    """The active window is needed to answer or to act."""
    if _SCREEN.search(text):
        return True
    # "Write a haiku" needs no window. "Click Reply" does.
    return acts(text) and not _GENERAL.match(text)
