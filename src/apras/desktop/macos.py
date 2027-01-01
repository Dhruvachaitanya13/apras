"""macOS: ScreenCaptureKit for one window, Quartz events for input, Accessibility for truth."""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import os
import threading
import time
from collections.abc import Iterator
from typing import Any

import AppKit
import ApplicationServices as AX
import AVFoundation
import objc
import Quartz
import ScreenCaptureKit as SCK

from apras.desktop.base import (
    Check,
    Control,
    DesktopError,
    Element,
    Frame,
    PermissionNeeded,
    Rect,
    Window,
    pick_active,
)

MAX_SIDE = 2200  # sharper than what is sent, so that small text can be read here
BMP = 1  # NSBitmapImageFileTypeBMP

# ANSI virtual key codes. Letters follow the physical US layout, as macOS shortcuts do.
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
    "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21,
    "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31,
    "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41,
    "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "backspace": 51, "esc": 53, "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100, "f9": 101,
    "f11": 103, "f10": 109, "f12": 111, "home": 115, "pageup": 116, "delete": 117, "f4": 118,
    "end": 119, "f2": 120, "pagedown": 121, "f1": 122, "left": 123, "right": 124, "down": 125,
    "up": 126,
}  # fmt: skip
FLAGS = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "shift": Quartz.kCGEventFlagMaskShift,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "ctrl": Quartz.kCGEventFlagMaskControl,
}
BUTTONS = {
    "left": (
        Quartz.kCGMouseButtonLeft,
        Quartz.kCGEventLeftMouseDown,
        Quartz.kCGEventLeftMouseUp,
    ),
    "right": (
        Quartz.kCGMouseButtonRight,
        Quartz.kCGEventRightMouseDown,
        Quartz.kCGEventRightMouseUp,
    ),
    "middle": (
        Quartz.kCGMouseButtonCenter,
        Quartz.kCGEventOtherMouseDown,
        Quartz.kCGEventOtherMouseUp,
    ),
}
PRIVACY = "System Settings > Privacy & Security"

# What each accessibility role is called in the list a model gets. Anything else is structure.
CONTROL_ROLES = {
    "AXButton": "button", "AXLink": "link", "AXTextField": "field", "AXTextArea": "text area",
    "AXCheckBox": "checkbox", "AXRadioButton": "option", "AXPopUpButton": "menu",
    "AXMenuButton": "menu", "AXComboBox": "field", "AXSlider": "slider", "AXSwitch": "switch",
    "AXDisclosureTriangle": "disclosure", "AXIncrementor": "stepper", "AXMenuItem": "menu item",
    "AXTab": "tab",
}  # fmt: skip
EDITABLE = ("AXTextField", "AXTextArea", "AXComboBox")
READ = (
    "AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXValue",
    "AXPosition", "AXSize", "AXEnabled", "AXVisibleChildren", "AXChildren",
)  # fmt: skip
NAMES = ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp")
MAX_CONTROLS, MAX_ELEMENTS, READ_SECONDS = 140, 4000, 0.7


def _await(start: Any, what: str, timeout: float = 6.0) -> Any:
    """Run one ScreenCaptureKit call that reports through a completion handler."""
    done = threading.Event()
    box: list[Any] = [None, None]

    def finished(value: Any, error: Any) -> None:
        box[0], box[1] = value, error
        done.set()

    start(finished)
    if not done.wait(timeout):
        raise DesktopError(f"macOS did not return {what} in time.")
    if box[0] is None:
        raise DesktopError(f"macOS could not return {what}.")
    return box[0]


class MacDesktop:
    def __init__(self) -> None:
        self._pid = os.getpid()
        self._filter: tuple[int, Any] | None = None
        self._woken: set[int] = set()
        self._system = AX.AXUIElementCreateSystemWide()
        AX.AXUIElementSetMessagingTimeout(self._system, 1.0)
        carbon = ctypes.util.find_library("Carbon")
        self._carbon = ctypes.CDLL(carbon) if carbon else None
        if self._carbon is not None:
            self._carbon.IsSecureEventInputEnabled.restype = ctypes.c_ubyte

    # Seeing

    def active_window(self) -> Window | None:
        with objc.autorelease_pool():
            front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            front_pid = int(front.processIdentifier()) if front is not None else None
            return pick_active(self._stack(), self._pid, front_pid)

    def _stack(self) -> list[Window]:
        options = (
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        )
        found = []
        for info in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []:
            if info.get(Quartz.kCGWindowLayer, 1) != 0 or info.get(Quartz.kCGWindowAlpha, 1) == 0:
                continue
            box = info[Quartz.kCGWindowBounds]
            found.append(
                Window(
                    id=int(info[Quartz.kCGWindowNumber]),
                    pid=int(info[Quartz.kCGWindowOwnerPID]),
                    app=str(info.get(Quartz.kCGWindowOwnerName) or "Unknown app"),
                    title=str(info.get(Quartz.kCGWindowName) or ""),
                    bounds=Rect(
                        float(box["X"]), float(box["Y"]), float(box["Width"]), float(box["Height"])
                    ),
                )
            )
        return found

    def capture(self, window: Window) -> Frame:
        if not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()
            raise PermissionNeeded(
                f"macOS has not allowed screen capture. Turn it on in {PRIVACY} > Screen & System "
                "Audio Recording for the app that started Apras, then restart Apras."
            )
        with objc.autorelease_pool():
            return self._capture(window)

    def _only(self, window: Window) -> Any:
        """A capture filter for one window. Asking macOS for its window list is the slow part."""
        if self._filter is not None and self._filter[0] == window.id:
            return self._filter[1]
        content = _await(
            lambda done: (
                SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                    True, True, done
                )
            ),
            "the window",
        )
        target = next((w for w in content.windows() if int(w.windowID()) == window.id), None)
        if target is None:
            raise DesktopError("That window closed before Apras could look at it.")
        chosen = SCK.SCContentFilter.alloc().initWithDesktopIndependentWindow_(target)
        self._filter = (window.id, chosen)
        return chosen

    def prepare(self, window: Window) -> None:
        """Find the window ahead of time. Nothing is captured, and the first picture is quicker."""
        if Quartz.CGPreflightScreenCaptureAccess():
            with objc.autorelease_pool(), contextlib.suppress(DesktopError):
                self._only(window)

    def _capture(self, window: Window) -> Frame:
        known = self._filter is not None and self._filter[0] == window.id
        try:
            return self._shoot(self._only(window), window)
        except DesktopError:
            self._filter = None
            if not known:
                raise
            return self._shoot(self._only(window), window)  # the remembered window was stale

    @staticmethod
    def _shoot(only_this_window: Any, window: Window) -> Frame:
        width, height = window.bounds.width, window.bounds.height
        scale = min(2.0, MAX_SIDE / max(width, height))
        config = SCK.SCStreamConfiguration.alloc().init()
        config.setWidth_(max(1, int(width * scale)))
        config.setHeight_(max(1, int(height * scale)))
        # Without this, macOS only ever makes a picture smaller. On a screen that is not Retina the
        # window would fill one corner, and every place found in it would be wrong.
        config.setScalesToFit_(True)
        config.setShowsCursor_(False)
        config.setIgnoreShadowsSingleWindow_(True)
        image = _await(
            lambda done: (
                SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
                    only_this_window, config, done
                )
            ),
            "the picture of the window",
        )
        bitmap = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(image)
        data = bitmap.representationUsingType_properties_(BMP, {})
        if data is None:
            raise DesktopError("The picture of the window could not be read.")
        return Frame(
            int(bitmap.pixelsWide()), int(bitmap.pixelsHigh()), 0, bytes(data), encoding="bmp"
        )

    # Reading. The same tree that VoiceOver uses, limited to the one active window.

    @staticmethod
    def _box(position: Any, size: Any) -> Rect | None:
        try:
            _, point = AX.AXValueGetValue(position, AX.kAXValueCGPointType, None)
            _, extent = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
            return Rect(float(point.x), float(point.y), float(extent.width), float(extent.height))
        except (TypeError, ValueError, AttributeError):
            return None

    @staticmethod
    def _present(value: Any) -> Any:
        """A missing attribute comes back as an error object, which would count as true."""
        if value is None or isinstance(value, (str, int, float, list, tuple)):
            return value
        try:
            if AX.AXValueGetType(value) == AX.kAXValueAXErrorType:
                return None
        except (TypeError, ValueError):
            pass  # some other kind of object, such as an array or an element
        return value

    def _root(self, window: Window) -> Any:
        """The accessibility element of this window, matched by position."""
        application = AX.AXUIElementCreateApplication(window.pid)
        AX.AXUIElementSetMessagingTimeout(application, 0.4)
        if window.pid not in self._woken:
            # Electron apps keep their controls to themselves until assistive software asks.
            AX.AXUIElementSetAttributeValue(application, "AXManualAccessibility", True)
            self._woken.add(window.pid)
        focused = self._get(application, "AXFocusedWindow")
        candidates = [focused, *(self._get(application, "AXWindows") or [])]
        for candidate in candidates:
            if candidate is None:
                continue
            box = self._box(self._get(candidate, "AXPosition"), self._get(candidate, "AXSize"))
            if (
                box is not None
                and abs(box.x - window.bounds.x) < 4
                and abs(box.y - window.bounds.y) < 4
            ):
                return candidate
        return None

    def _walk(
        self, window: Window, *, hidden: bool = False
    ) -> Iterator[tuple[Any, dict[str, Any]]]:
        """Every element in reading order, within a budget of time and size.

        `hidden` includes what is scrolled out of view, such as the rest of a long list.
        """
        root = self._root(window) if AX.AXIsProcessTrusted() else None
        waiting = [root] if root is not None else []
        deadline = time.monotonic() + READ_SECONDS
        for _ in range(MAX_ELEMENTS):
            if not waiting or time.monotonic() > deadline:
                return
            element = waiting.pop()
            error, values = AX.AXUIElementCopyMultipleAttributeValues(element, list(READ), 0, None)
            if error != 0 or values is None:
                continue
            found = dict(zip(READ, map(self._present, values), strict=False))
            yield element, found
            children = (None if hidden else found["AXVisibleChildren"]) or found["AXChildren"]
            if children is not None:
                waiting.extend(reversed(list(children)))

    @staticmethod
    def _words(found: dict[str, Any], *names: str) -> str:
        for name in names:
            text = found.get(name)
            if isinstance(text, str) and text.strip():
                return " ".join(text.split())
        return ""

    def controls(self, window: Window) -> list[Control]:
        result: list[Control] = []
        with objc.autorelease_pool():
            for element, found in self._walk(window):
                role = found["AXRole"]
                kind = CONTROL_ROLES.get(role) if isinstance(role, str) else None
                if kind is None or found["AXEnabled"] is False:
                    continue
                box = self._box(found["AXPosition"], found["AXSize"])
                if box is None or min(box.width, box.height) < 4:
                    continue
                if not window.bounds.contains(*box.center):
                    continue
                label = self._words(found, *NAMES)
                if not label and kind == "link":
                    label = self._describe(element).label
                editable = role in EDITABLE
                if not label and not editable:
                    continue
                secure = found["AXSubrole"] == "AXSecureTextField"
                value = "" if secure or not editable else self._words(found, "AXValue")
                if kind in ("checkbox", "option", "switch") and found["AXValue"] in (0, 1):
                    value = "on" if found["AXValue"] else "off"
                result.append(
                    Control(kind, label[:80], box, value[:120], secure, editable, handle=element)
                )
                if len(result) >= MAX_CONTROLS:
                    break
        return result

    def read_text(self, window: Window) -> str:
        """All text in the window. Password fields are skipped."""
        parts: list[str] = []
        with objc.autorelease_pool():
            for _, found in self._walk(window, hidden=True):
                if found["AXSubrole"] == "AXSecureTextField":
                    continue
                if found["AXRole"] in ("AXStaticText", "AXTextArea", "AXTextField", "AXHeading"):
                    text = found["AXValue"]
                    if not isinstance(text, str) or not text.strip():
                        text = self._words(found, "AXTitle", "AXDescription")
                    if text.strip() and (not parts or parts[-1] != text.strip()):
                        parts.append(text.strip())
        if not parts:
            raise DesktopError("This app does not share its text. Use the picture instead.")
        return "\n".join(parts)

    def app_icon(self, window: Window) -> bytes | None:
        """The app's own icon as a small PNG, for the panel."""
        with objc.autorelease_pool():
            running = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(
                window.pid
            )
            icon = running.icon() if running is not None else None
            if icon is None:
                return None
            icon.setSize_((64, 64))
            bitmap = AppKit.NSBitmapImageRep.imageRepWithData_(icon.TIFFRepresentation())
            data = bitmap.representationUsingType_properties_(4, {}) if bitmap is not None else None
            return bytes(data) if data is not None else None

    # Acting

    def _still(self, control: Control) -> None:
        """Refuse if the control was replaced or renamed since the list was made.

        "Send" may now stand where "Reply" did, and only "Reply" was checked.
        """
        role = self._get(control.handle, "AXRole")
        if role is None:
            raise DesktopError("That control is gone. Look at the window again.")
        label = self._words({n: self._get(control.handle, n) for n in NAMES}, *NAMES)[:80]
        if label and label != control.label:
            raise DesktopError("That control has changed. Look at the window again.")

    def press_control(self, control: Control) -> None:
        self._need_accessibility()
        self._still(control)
        if AX.AXUIElementPerformAction(control.handle, "AXPress") != 0:
            # Some web controls only answer to a real click.
            x, y = control.bounds.center
            self.move(x, y)
            self.click(x, y)

    def set_text(self, control: Control, text: str) -> None:
        """Replace a field's text by typing, so web pages notice it as they would a person."""
        self._need_accessibility()
        if not control.editable or control.secure:
            raise DesktopError("That is not a field Apras can write in.")
        self._still(control)
        AX.AXUIElementSetAttributeValue(control.handle, "AXFocused", True)
        time.sleep(0.05)
        focused = self._get(self._system, AX.kAXFocusedUIElementAttribute)
        if focused != control.handle:
            x, y = control.bounds.center
            self.move(x, y)
            self.click(x, y)
            time.sleep(0.08)
            focused = self._get(self._system, AX.kAXFocusedUIElementAttribute)
            role = self._get(focused, "AXRole") if focused is not None else None
            if role not in EDITABLE:
                raise DesktopError("That field did not accept the cursor.")
        if self._get(control.handle, "AXValue"):
            self.press(["cmd", "a"])
            if not text:
                self.press(["backspace"])
        self.type_text(text)

    def _need_accessibility(self) -> None:
        if AX.AXIsProcessTrusted():
            return
        AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True})
        raise PermissionNeeded(
            f"macOS has not allowed Apras to click and type. Turn it on in {PRIVACY} > "
            "Accessibility for the app that started Apras, then try again."
        )

    def activate(self, window: Window) -> None:
        self._need_accessibility()
        if window.pid == self._pid:
            return
        application = AX.AXUIElementCreateApplication(window.pid)
        AX.AXUIElementSetAttributeValue(application, AX.kAXFrontmostAttribute, True)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if front is not None and int(front.processIdentifier()) == window.pid:
                time.sleep(0.05)
                return
            time.sleep(0.03)

    @staticmethod
    def _get(element: Any, attribute: str) -> Any:
        error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
        return value if error == 0 else None

    def _describe(self, element: Any) -> Element:
        """Read a control's role and label, climbing out of icons and text inside a button."""
        role, label, secure = "", "", False
        for level in range(4):
            if element is None:
                break
            this_role = str(self._get(element, "AXRole") or "")
            if level == 0:
                role = this_role
                secure = self._get(element, "AXSubrole") == "AXSecureTextField"
            for name in ("AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue"):
                text = self._get(element, name)
                if isinstance(text, str) and text.strip():
                    label = label or text.strip()
                    break
            if not label and this_role == "AXStaticText":
                text = self._get(element, "AXValue")
                label = text.strip()[:120] if isinstance(text, str) else ""
            if label or this_role in ("AXWindow", "AXWebArea", "AXTextArea", "AXTextField"):
                break
            element = self._get(element, "AXParent")
        return Element(role=role, label=label, secure=secure)

    def element_at(self, x: float, y: float) -> Element | None:
        self._need_accessibility()
        error, element = AX.AXUIElementCopyElementAtPosition(self._system, x, y, None)
        return self._describe(element) if error == 0 and element is not None else None

    def focused_element(self) -> Element | None:
        self._need_accessibility()
        # Password fields switch on secure input, even in apps with no accessibility labels.
        if self._carbon is not None and self._carbon.IsSecureEventInputEnabled():
            return Element(role="AXTextField", secure=True)
        element = self._get(self._system, AX.kAXFocusedUIElementAttribute)
        return self._describe(element) if element is not None else None

    def pointer(self) -> tuple[float, float]:
        point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return float(point.x), float(point.y)

    def clicks(self) -> int:
        """How often the mouse button has been pressed. The system keeps this count, and it says
        nothing about where or on what."""
        return int(
            Quartz.CGEventSourceCounterForEventType(
                Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGEventLeftMouseDown
            )
        )

    @staticmethod
    def _post(event: Any) -> None:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _mouse(self, kind: int, x: float, y: float, button: int, clicks: int = 0) -> None:
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button)
        Quartz.CGEventSetFlags(event, 0)
        if clicks:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
        self._post(event)

    def move(self, x: float, y: float) -> None:
        self._mouse(Quartz.kCGEventMouseMoved, x, y, Quartz.kCGMouseButtonLeft)
        time.sleep(0.03)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        code, down, up = BUTTONS[button]
        for n in range(1, count + 1):
            self._mouse(down, x, y, code, n)
            time.sleep(0.02)
            self._mouse(up, x, y, code, n)
            time.sleep(0.04)

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        left = Quartz.kCGMouseButtonLeft
        self.move(*start)
        self._mouse(Quartz.kCGEventLeftMouseDown, *start, left, 1)
        try:
            for step in range(1, 21):
                t = step / 20
                x = start[0] + (end[0] - start[0]) * t
                y = start[1] + (end[1] - start[1]) * t
                self._mouse(Quartz.kCGEventLeftMouseDragged, x, y, left)
                time.sleep(0.012)
        finally:
            self._mouse(Quartz.kCGEventLeftMouseUp, *end, left, 1)

    def scroll(self, dx: float, dy: float) -> None:
        steps = max(1, int(max(abs(dx), abs(dy)) // 90) + 1)
        for _ in range(steps):
            # The "2" variant is not variadic, which matters on Apple silicon.
            event = Quartz.CGEventCreateScrollWheelEvent2(
                None, Quartz.kCGScrollEventUnitPixel, 2, round(-dy / steps), round(-dx / steps), 0
            )
            self._post(event)
            if steps > 1:
                time.sleep(0.01)

    def type_text(self, text: str) -> None:
        run = ""
        for char in text.replace("\r\n", "\n"):
            if char in "\n\t":
                self._type_run(run)
                run = ""
                self.press(["enter" if char == "\n" else "tab"])
            else:
                run += char
                if len(run.encode("utf-16-le")) >= 32:
                    self._type_run(run)
                    run = ""
        self._type_run(run)

    def _type_run(self, run: str) -> None:
        if not run:
            return
        length = len(run.encode("utf-16-le")) // 2
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventSetFlags(event, 0)
            Quartz.CGEventKeyboardSetUnicodeString(event, length, run)
            self._post(event)
        time.sleep(0.012)

    def press(self, keys: list[str]) -> None:
        flags = 0
        main = ""
        for key in keys:
            if key in FLAGS:
                flags |= FLAGS[key]
            else:
                main = key
        if not main:
            raise DesktopError("That shortcut has no main key.")
        if main not in KEYCODES:
            if flags:
                raise DesktopError(f"Apras cannot press {main} with a modifier.")
            self._type_run(main)
            return
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[main], down)
            Quartz.CGEventSetFlags(event, flags)
            self._post(event)
            time.sleep(0.02)

    @staticmethod
    def media_blocked(kind: str) -> bool:
        """Whether the user has refused the "microphone" or "camera".

        macOS hands a refused microphone silence instead of an error, so this has to be asked.
        """
        media = {
            "microphone": AVFoundation.AVMediaTypeAudio,
            "camera": AVFoundation.AVMediaTypeVideo,
        }[kind]
        status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(media)
        return int(status) in (1, 2)  # restricted, denied

    def checks(self) -> list[Check]:
        screen = bool(Quartz.CGPreflightScreenCaptureAccess())
        trusted = bool(AX.AXIsProcessTrusted())
        return [
            Check(
                "Screen recording",
                screen,
                "allowed" if screen else f"turn on in {PRIVACY} > Screen & System Audio Recording",
            ),
            Check(
                "Accessibility",
                trusted,
                "allowed" if trusted else f"turn on in {PRIVACY} > Accessibility",
            ),
            *(
                Check(
                    f"{kind.capitalize()} access",
                    not self.media_blocked(kind),
                    f"refused: turn on in {PRIVACY} > {kind.capitalize()}"
                    if self.media_blocked(kind)
                    else "allowed, or macOS will ask the first time",
                    required=False,
                )
                for kind in ("microphone", "camera")
            ),
        ]
