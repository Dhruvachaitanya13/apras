"""Windows: PrintWindow for one window, SendInput (through pynput) for input, UI Automation."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import PureWindowsPath
from typing import Any

import uiautomation
from pynput import keyboard, mouse

from apras.desktop.base import Check, DesktopError, Element, Frame, Rect, Window, pick_active
from apras.desktop.pynput_input import PynputInput

user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)  # type: ignore[attr-defined]
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
dwmapi = ctypes.WinDLL("dwmapi")  # type: ignore[attr-defined]

GW_HWNDNEXT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
PW_RENDERFULLCONTENT = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
        ("bmiColors", wintypes.DWORD * 3),
    ]


# Handles are pointers: without these, ctypes would cut them to 32 bits.
for library, name, result, arguments in (
    (user32, "GetForegroundWindow", wintypes.HWND, []),
    (user32, "GetWindow", wintypes.HWND, [wintypes.HWND, wintypes.UINT]),
    (user32, "GetWindowDC", wintypes.HDC, [wintypes.HWND]),
    (user32, "ReleaseDC", ctypes.c_int, [wintypes.HWND, wintypes.HDC]),
    (user32, "IsWindowVisible", wintypes.BOOL, [wintypes.HWND]),
    (user32, "IsIconic", wintypes.BOOL, [wintypes.HWND]),
    (user32, "SetForegroundWindow", wintypes.BOOL, [wintypes.HWND]),
    (user32, "GetWindowRect", wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]),
    (user32, "GetWindowTextW", ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]),
    (user32, "GetClassNameW", ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]),
    (
        user32,
        "GetWindowThreadProcessId",
        wintypes.DWORD,
        [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
    ),
    (user32, "PrintWindow", wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT]),
    (gdi32, "CreateCompatibleDC", wintypes.HDC, [wintypes.HDC]),
    (gdi32, "CreateCompatibleBitmap", wintypes.HBITMAP, [wintypes.HDC, ctypes.c_int, ctypes.c_int]),
    (gdi32, "SelectObject", wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]),
    (gdi32, "DeleteObject", wintypes.BOOL, [wintypes.HGDIOBJ]),
    (gdi32, "DeleteDC", wintypes.BOOL, [wintypes.HDC]),
    (
        gdi32,
        "GetDIBits",
        ctypes.c_int,
        [
            wintypes.HDC,
            wintypes.HBITMAP,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
        ],
    ),
    (kernel32, "OpenProcess", wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
    (kernel32, "CloseHandle", wintypes.BOOL, [wintypes.HANDLE]),
    (
        kernel32,
        "QueryFullProcessImageNameW",
        wintypes.BOOL,
        [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
    ),
    (
        dwmapi,
        "DwmGetWindowAttribute",
        ctypes.c_long,
        [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD],
    ),
):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments


class WindowsDesktop(PynputInput):
    def __init__(self) -> None:
        super().__init__(mouse, keyboard)
        self._pid = os.getpid()
        self._clicks, self._held = 0, False

    def clicks(self) -> int:
        """How many presses of the mouse button have been noticed. Ask often to notice them all."""
        held = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
        self._clicks += held and not self._held
        self._held = held
        return self._clicks

    def active_window(self) -> Window | None:
        return pick_active(self._stack(), self._pid)

    def _stack(self) -> Any:
        handle = user32.GetForegroundWindow()
        for _ in range(300):
            if not handle:
                return
            window = self._describe_window(handle)
            if window is not None:
                yield window
            handle = user32.GetWindow(handle, GW_HWNDNEXT)

    @staticmethod
    def _describe_window(handle: int) -> Window | None:
        if not user32.IsWindowVisible(handle) or user32.IsIconic(handle):
            return None
        cloaked = wintypes.DWORD()
        dwmapi.DwmGetWindowAttribute(handle, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(handle, name, 256)
        if cloaked.value or name.value in SHELL_CLASSES:
            return None
        rect = wintypes.RECT()
        if dwmapi.DwmGetWindowAttribute(
            handle, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        ):
            user32.GetWindowRect(handle, ctypes.byref(rect))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(handle, title, 512)
        return Window(
            id=int(handle),
            pid=int(pid.value),
            app=_process_name(pid.value),
            title=title.value,
            bounds=Rect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top),
        )

    def capture(self, window: Window) -> Frame:
        outer = wintypes.RECT()
        if not user32.GetWindowRect(window.id, ctypes.byref(outer)):
            raise DesktopError("That window closed before Apras could look at it.")
        width, height = outer.right - outer.left, outer.bottom - outer.top
        source = user32.GetWindowDC(window.id)
        memory = gdi32.CreateCompatibleDC(source)
        bitmap = gdi32.CreateCompatibleBitmap(source, width, height)
        previous = gdi32.SelectObject(memory, bitmap)
        try:
            if not user32.PrintWindow(window.id, memory, PW_RENDERFULLCONTENT):
                raise DesktopError("Windows could not draw that window for Apras.")
            gdi32.SelectObject(memory, previous)
            info = BitmapInfo(40, width, -height, 1, 32, 0)
            pixels = ctypes.create_string_buffer(width * height * 4)
            if not gdi32.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(info), 0):
                raise DesktopError("The picture of the window could not be read.")
        finally:
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory)
            user32.ReleaseDC(window.id, source)
        # PrintWindow includes an invisible resize border. Crop to what the user actually sees,
        # so the model's coordinates line up with the visible window.
        visible = window.bounds
        left = max(0, int(visible.x) - outer.left)
        top = max(0, int(visible.y) - outer.top)
        w = max(1, min(int(visible.width), width - left))
        h = max(1, min(int(visible.height), height - top))
        view, stride = memoryview(pixels), width * 4
        rows = [
            view[(top + y) * stride + left * 4 : (top + y) * stride + (left + w) * 4]
            for y in range(h)
        ]
        return Frame(w, h, w * 4, b"".join(rows))

    def activate(self, window: Window) -> None:
        if window.pid == self._pid:
            return
        user32.SetForegroundWindow(window.id)
        for _ in range(20):
            if user32.GetForegroundWindow() == window.id:
                time.sleep(0.05)
                return
            time.sleep(0.03)

    def element_at(self, x: float, y: float) -> Element | None:
        with uiautomation.UIAutomationInitializerInThread():
            return self._element(uiautomation.ControlFromPoint(int(x), int(y)))

    def focused_element(self) -> Element | None:
        with uiautomation.UIAutomationInitializerInThread():
            return self._element(uiautomation.GetFocusedControl())

    @staticmethod
    def _element(control: Any) -> Element | None:
        if control is None:
            return None
        role, secure = str(control.ControlTypeName or ""), bool(control.IsPassword)
        label = str(control.Name or "").strip()
        for _ in range(2):
            if label:
                break
            control = control.GetParentControl()
            if control is None or control.ControlTypeName in ("WindowControl", "PaneControl"):
                break
            label = str(control.Name or "").strip()
        return Element(role=role, label=label[:120], secure=secure)

    def scroll(self, dx: float, dy: float) -> None:
        # 120 units is one notch, which most apps treat as about 100 pixels.
        if dy:
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, ctypes.c_long(round(-dy * 1.2)), 0)
        if dx:
            user32.mouse_event(MOUSEEVENTF_HWHEEL, 0, 0, ctypes.c_long(round(dx * 1.2)), 0)

    def checks(self) -> list[Check]:
        return [Check("Desktop access", True, "no extra permission is needed on Windows")]


def _process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "Unknown app"
    try:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return "Unknown app"
        return PureWindowsPath(path.value).stem
    finally:
        kernel32.CloseHandle(handle)
