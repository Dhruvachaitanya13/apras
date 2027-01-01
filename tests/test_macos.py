"""The macOS backend's own logic, run against stand-ins for Apple's frameworks.

These catch mistakes in our code on any computer. The macOS job in CI runs the import, the real
bindings and `apras doctor` on an actual Mac.
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from apras.core.imaging import to_image
from apras.desktop.base import DesktopError, PermissionNeeded


class Recorder(types.ModuleType):
    """A module where every missing constant is its own name and every call is recorded."""

    def __init__(self, name: str, **known: Any):
        super().__init__(name)
        self.calls: list[tuple[Any, ...]] = []
        self.__dict__.update(known)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        if name.startswith(("kCG", "kAX", "NS", "AVMedia")):
            return name

        def call(*args: Any) -> Any:
            self.calls.append((name, *args))
            return (name, *args)

        return call


def bmp(width: int, height: int) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "BMP")
    return bytes(raw.data())


class Pool:
    def __enter__(self) -> None: ...
    def __exit__(self, *args: Any) -> None: ...


def entry(number: int, pid: int, app: str, layer: int = 0, alpha: float = 1.0) -> dict[str, Any]:
    return {
        "kCGWindowNumber": number,
        "kCGWindowOwnerPID": pid,
        "kCGWindowOwnerName": app,
        "kCGWindowLayer": layer,
        "kCGWindowAlpha": alpha,
        "kCGWindowBounds": {"X": 10, "Y": 20, "Width": 2000, "Height": 1000},
    }


@pytest.fixture
def mac(monkeypatch: Any) -> Any:
    ns = types.SimpleNamespace
    world = ns(
        front=2,
        stack=[entry(1, 9, "Menu", layer=25), entry(2, 2, "Safari"), entry(3, 3, "Mail")],
        screen=True,
        trusted=True,
        attributes={},
        hit=None,
        config=ns(sizes=[]),
        reads=0,
        performed=[],
        assigned=[],
        refuses=0,
        accepts_focus=True,
        listings=0,
    )
    flags = {
        "kCGEventFlagMaskCommand": 1,
        "kCGEventFlagMaskShift": 2,
        "kCGEventFlagMaskAlternate": 4,
        "kCGEventFlagMaskControl": 8,
        "kCGWindowListOptionOnScreenOnly": 1,
        "kCGWindowListExcludeDesktopElements": 16,
    }
    quartz = Recorder(
        "Quartz",
        **flags,
        CGWindowListCopyWindowInfo=lambda options, relative: world.stack,
        CGPreflightScreenCaptureAccess=lambda: world.screen,
        CGRequestScreenCaptureAccess=lambda: None,
        CGEventGetLocation=lambda event: ns(x=5.0, y=6.0),
    )
    application = lambda: ns(processIdentifier=lambda: world.front)  # noqa: E731

    class Bitmap:
        @classmethod
        def alloc(cls) -> Any:
            return cls()

        def initWithCGImage_(self, image: Any) -> Any:
            return self

        def representationUsingType_properties_(self, kind: int, options: Any) -> bytes:
            assert kind == 1
            return bmp(8, 4)

        pixelsWide = staticmethod(lambda: 8)
        pixelsHigh = staticmethod(lambda: 4)

    appkit = Recorder(
        "AppKit",
        NSWorkspace=ns(sharedWorkspace=lambda: ns(frontmostApplication=application)),
        NSBitmapImageRep=Bitmap,
    )

    def copy(element: Any, name: str, out: Any) -> tuple[int, Any]:
        value = world.attributes.get(element, {}).get(name)
        return (0, value) if value is not None else (-25212, None)

    missing = object()  # what macOS hands back in a batch for an attribute that is not there

    def copy_many(element: Any, names: list[str], options: int, out: Any) -> tuple[int, Any]:
        world.reads += 1
        found = world.attributes.get(element, {})
        return 0, [found.get(name, missing) for name in names]

    def perform(element: Any, action: str) -> int:
        world.performed.append((element, action))
        return world.refuses

    def assign(element: Any, name: str, value: Any) -> int:
        world.assigned.append((element, name, value))
        if name == "AXFocused" and world.accepts_focus:
            world.attributes.setdefault("system", {})["AXFocusedUIElement"] = element
        return 0

    access = Recorder(
        "ApplicationServices",
        AXUIElementCreateApplication=lambda pid: f"app-{pid}",
        AXUIElementCopyMultipleAttributeValues=copy_many,
        AXUIElementPerformAction=perform,
        AXUIElementSetAttributeValue=assign,
        AXValueGetType=lambda value: "kAXValueAXErrorType" if value is missing else "other",
        AXValueGetValue=lambda value, kind, out: (True, value),
        AXUIElementCreateSystemWide=lambda: "system",
        AXIsProcessTrusted=lambda: world.trusted,
        AXUIElementCopyAttributeValue=copy,
        AXUIElementCopyElementAtPosition=lambda system, x, y, out: (0, world.hit),
        kAXFocusedUIElementAttribute="AXFocusedUIElement",
    )

    class Config:
        @classmethod
        def alloc(cls) -> Any:
            return cls()

        def init(self) -> Any:
            world.config = self
            self.seen: dict[str, Any] = {}
            return self

        def __getattr__(self, name: str) -> Any:
            return lambda value: self.seen.__setitem__(name, value)

    class Filter:
        @classmethod
        def alloc(cls) -> Any:
            return cls()

        def initWithDesktopIndependentWindow_(self, target: Any) -> Any:
            world.captured = target.windowID()
            return self

    windows = [ns(windowID=lambda: 2), ns(windowID=lambda: 3)]

    def share(desktop: bool, visible: bool, done: Any) -> None:
        world.listings += 1
        done(ns(windows=lambda: windows), None)

    kit = Recorder(
        "ScreenCaptureKit",
        SCShareableContent=ns(
            getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_=share
        ),
        SCContentFilter=Filter,
        SCStreamConfiguration=Config,
        SCScreenshotManager=ns(
            captureImageWithFilter_configuration_completionHandler_=(
                lambda chosen, config, done: done("image", None)
            )
        ),
    )
    media = Recorder(
        "AVFoundation",
        AVCaptureDevice=ns(
            authorizationStatusForMediaType_=lambda kind: 2 if "Audio" in kind else 0
        ),
    )
    for name, module in (
        ("Quartz", quartz),
        ("AppKit", appkit),
        ("ApplicationServices", access),
        ("ScreenCaptureKit", kit),
        ("AVFoundation", media),
        ("objc", types.SimpleNamespace(autorelease_pool=Pool)),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "apras.desktop.macos", raising=False)
    monkeypatch.setattr("ctypes.util.find_library", lambda name: None)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    from apras.desktop.macos import MacDesktop

    world.desktop, world.quartz, world.access = MacDesktop(), quartz, access
    yield world
    sys.modules.pop("apras.desktop.macos", None)


def posted(mac: Any, name: str) -> list[tuple[Any, ...]]:
    return [c[1:] for c in mac.quartz.calls if c[0] == name]


def test_picks_the_front_app_and_skips_the_menu_bar(mac: Any) -> None:
    active = mac.desktop.active_window()
    assert (active.app, active.id, active.bounds.width) == ("Safari", 2, 2000)
    mac.front = 3
    assert mac.desktop.active_window().app == "Mail"


def test_captures_that_one_window_scaled_down(mac: Any) -> None:
    frame = mac.desktop.capture(mac.desktop.active_window())
    assert mac.captured == 2
    assert mac.config.seen["setWidth_"] == 2200 and mac.config.seen["setHeight_"] == 1100
    assert mac.config.seen["setScalesToFit_"] is True, "the window fills the picture on any screen"
    assert mac.config.seen["setShowsCursor_"] is False
    assert to_image(frame).pixelColor(3, 2).name() == "#336699"


def test_asks_for_the_list_of_windows_only_once_per_window(mac: Any) -> None:
    safari = mac.desktop.active_window()
    for _ in range(3):
        mac.desktop.capture(safari)
    assert mac.listings == 1, "that list is the slow part of taking a picture"
    mac.front = 3
    mac.desktop.capture(mac.desktop.active_window())
    assert mac.listings == 2 and mac.captured == 3


def page(mac: Any) -> Any:
    """A window with a toolbar button, a form and a link, as accessibility describes it."""
    ns = types.SimpleNamespace

    def item(role: str, x: float, y: float, w: float = 100, h: float = 30, **more: Any) -> Any:
        return {
            "AXRole": role,
            "AXPosition": ns(x=x, y=y),
            "AXSize": ns(width=w, height=h),
            **more,
        }

    mac.attributes = {
        "app-2": {"AXFocusedWindow": "window"},
        "window": item("AXWindow", 10, 20, 2000, 1000, AXChildren=["bar", "form"]),
        "bar": item("AXToolbar", 10, 20, 2000, 40, AXChildren=["reply", "ghost", "off"]),
        "reply": item("AXButton", 30, 25, AXTitle="Reply"),
        "ghost": item("AXButton", 200, 25),
        "off": item("AXButton", 300, 25, AXTitle="Undo", AXEnabled=False),
        "form": item("AXGroup", 10, 80, 2000, 900, AXChildren=["to", "pass", "ask", "far", "text"]),
        "to": item("AXTextField", 30, 100, AXDescription="To", AXValue="priya@example.com"),
        "pass": item(
            "AXTextField", 30, 150, AXTitle="Pass", AXSubrole="AXSecureTextField", AXValue="hunter2"
        ),
        "ask": item("AXCheckBox", 30, 200, AXTitle="Copy me", AXValue=1),
        "far": item("AXButton", 30, 5000, AXTitle="Below the fold"),
        "text": item("AXStaticText", 30, 300, AXValue="See you at 6:30."),
    }
    return mac.desktop.active_window()


def test_lists_the_controls_a_person_could_use(mac: Any) -> None:
    found = mac.desktop.controls(page(mac))
    assert [(c.kind, c.label, c.value) for c in found] == [
        ("button", "Reply", ""),
        ("field", "To", "priya@example.com"),
        ("field", "Pass", ""),
        ("checkbox", "Copy me", "on"),
    ]
    assert found[2].secure and "hunter2" not in repr(found)


def test_reads_the_whole_window_but_never_a_password(mac: Any) -> None:
    text = mac.desktop.read_text(page(mac))
    assert "See you at 6:30." in text and "hunter2" not in text


def test_presses_a_control_without_moving_the_mouse(mac: Any) -> None:
    reply = mac.desktop.controls(page(mac))[0]
    mac.desktop.press_control(reply)
    assert mac.performed == [("reply", "AXPress")] and not posted(mac, "CGEventCreateMouseEvent")
    mac.refuses = -25206
    mac.desktop.press_control(reply)
    assert posted(mac, "CGEventCreateMouseEvent"), "falls back to a real click"


def test_a_control_that_changed_since_it_was_listed_is_refused(mac: Any) -> None:
    reply = mac.desktop.controls(page(mac))[0]
    mac.attributes["reply"]["AXTitle"] = "Send"
    with pytest.raises(DesktopError, match="changed"):
        mac.desktop.press_control(reply)
    del mac.attributes["reply"]
    with pytest.raises(DesktopError, match="gone"):
        mac.desktop.press_control(reply)
    assert mac.performed == []


def test_filling_a_field_replaces_what_was_there(mac: Any) -> None:
    to = mac.desktop.controls(page(mac))[1]
    mac.desktop.set_text(to, "sam")
    assert ("to", "AXFocused", True) in mac.assigned
    assert [args[1] for args in posted(mac, "CGEventCreateKeyboardEvent")][:2] == [0, 0], "Cmd A"
    assert (3, "sam") in [args[1:] for args in posted(mac, "CGEventKeyboardSetUnicodeString")]


def test_never_types_when_the_field_did_not_take_the_cursor(mac: Any) -> None:
    window = page(mac)
    to, secret = mac.desktop.controls(window)[1:3]
    mac.accepts_focus = False
    with pytest.raises(DesktopError, match="cursor"):
        mac.desktop.set_text(to, "sam")
    with pytest.raises(DesktopError, match="not a field"):
        mac.desktop.set_text(secret, "sam")
    assert not posted(mac, "CGEventKeyboardSetUnicodeString")


def test_missing_permissions_say_where_to_fix_them(mac: Any) -> None:
    window = mac.desktop.active_window()
    mac.screen = mac.trusted = False
    with pytest.raises(PermissionNeeded, match="Screen & System Audio Recording"):
        mac.desktop.capture(window)
    with pytest.raises(PermissionNeeded, match="Accessibility"):
        mac.desktop.activate(window)
    checks = {c.name: c.ok for c in mac.desktop.checks()}
    assert checks == {
        "Screen recording": False,
        "Accessibility": False,
        "Microphone access": False,
        "Camera access": True,
    }


def test_reads_the_button_behind_an_icon(mac: Any) -> None:
    mac.hit = "icon"
    mac.attributes = {
        "icon": {"AXRole": "AXImage", "AXParent": "button"},
        "button": {"AXRole": "AXButton", "AXTitle": "Send"},
    }
    element = mac.desktop.element_at(1, 2)
    assert (element.role, element.label, element.secure) == ("AXImage", "Send", False)


def test_recognises_password_fields(mac: Any) -> None:
    mac.attributes = {
        "system": {"AXFocusedUIElement": "field"},
        "field": {"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField"},
    }
    assert mac.desktop.focused_element().secure


def test_double_click_counts_its_clicks(mac: Any) -> None:
    mac.desktop.click(30, 40, count=2)
    counts = [args[2] for args in posted(mac, "CGEventSetIntegerValueField")]
    assert counts == [1, 1, 2, 2]
    assert all(args[2] == (30, 40) for args in posted(mac, "CGEventCreateMouseEvent"))


def test_typing_splits_lines_and_counts_emoji_as_two_units(mac: Any) -> None:
    mac.desktop.type_text("hi 👋\nyo")
    typed = [args[1:] for args in posted(mac, "CGEventKeyboardSetUnicodeString")]
    assert typed == [(5, "hi 👋"), (5, "hi 👋"), (2, "yo"), (2, "yo")]
    assert (None, 36, True) in posted(mac, "CGEventCreateKeyboardEvent")


def test_shortcuts_combine_their_modifiers(mac: Any) -> None:
    mac.desktop.press(["cmd", "shift", "z"])
    assert [args[1] for args in posted(mac, "CGEventSetFlags")] == [3, 3]
    assert [args[1] for args in posted(mac, "CGEventCreateKeyboardEvent")] == [6, 6]


def test_scrolling_down_is_a_negative_wheel_and_keeps_its_length(mac: Any) -> None:
    mac.desktop.scroll(0, 300)
    wheels = [args[3] for args in posted(mac, "CGEventCreateScrollWheelEvent2")]
    assert all(w < 0 for w in wheels) and sum(wheels) == -300


def test_counts_clicks_without_saying_where(mac: Any) -> None:
    mac.quartz.CGEventSourceCounterForEventType = lambda state, kind: 41
    assert mac.desktop.clicks() == 41


def test_reads_words_and_their_places_with_vision(monkeypatch: Any) -> None:
    """Apple counts in UTF-16 units and measures from the bottom left corner."""
    from apras.desktop import reading
    from apras.desktop.base import Frame

    ns = types.SimpleNamespace
    text = "Pay 👋 now"
    asked: list[Any] = []

    def place(span: tuple[int, int], error: None) -> tuple[Any, None]:
        asked.append(span)
        start, length = span
        rect = ns(origin=ns(x=start / 10, y=0.7), size=ns(width=length / 10, height=0.1))
        return ns(boundingBox=lambda: rect), None

    candidate = ns(string=lambda: text, boundingBoxForRange_error_=place)

    class Request:
        settings: dict[str, Any] = {}

        @classmethod
        def alloc(cls) -> Any:
            return cls()

        def init(self) -> Any:
            return self

        def __getattr__(self, name: str) -> Any:
            return lambda *args: self.settings.__setitem__(name, args[0])

        def respondsToSelector_(self, name: str) -> bool:
            return name == "setAutomaticallyDetectsLanguage:"

        def results(self) -> list[Any]:
            return [ns(topCandidates_=lambda n: [candidate]), ns(topCandidates_=lambda n: [])]

    class Handler:
        @classmethod
        def alloc(cls) -> Any:
            return cls()

        def initWithData_options_(self, data: bytes, options: Any) -> Any:
            assert data[:2] == b"BM"
            return self

        def performRequests_error_(self, requests: list[Any], error: None) -> tuple[bool, None]:
            return True, None

    vision = Recorder(
        "Vision",
        VNRecognizeTextRequest=Request,
        VNImageRequestHandler=Handler,
        VNRequestTextRecognitionLevelAccurate=0,
    )
    foundation = Recorder("Foundation", NSData=ns(dataWithBytes_length_=lambda data, size: data))
    monkeypatch.setitem(sys.modules, "Vision", vision)
    monkeypatch.setitem(sys.modules, "Foundation", foundation)
    monkeypatch.setitem(sys.modules, "objc", Recorder("objc", autorelease_pool=Pool))
    monkeypatch.setattr(reading.sys, "platform", "darwin")
    found = reading.read(Frame(8, 4, 0, bmp(8, 4), "bmp"))
    assert found.text == text
    assert asked == [(0, 3), (4, 2), (7, 3)]  # the hand takes up two
    pay, _, now = found.lines[0].words
    assert (pay.box.x, pay.box.y) == (0.0, pytest.approx(0.2)) and now.box.x == 0.7
    assert Request.settings["setUsesLanguageCorrection_"] is False
    assert Request.settings["setAutomaticallyDetectsLanguage_"] is True
