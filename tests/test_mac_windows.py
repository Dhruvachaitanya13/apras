"""The overlays as real windows on a real Mac. Needs QT_QPA_PLATFORM=cocoa and a screen.

The other tests draw without a screen, so they cannot see what AppKit makes of these windows.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import pytest

from conftest import wait_for
from fake_gemini import text
from test_explain import ANSWER, ask, lens, shown  # noqa: F401
from test_ui import app  # noqa: F401

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") != "cocoa",
    reason="needs a Mac with a screen and QT_QPA_PLATFORM=cocoa",
)


def native(widget: Any) -> Any:
    """The AppKit window that macOS shows for a widget."""
    import objc

    return objc.objc_object(c_void_p=int(widget.winId())).window()


def test_the_lens_floats_over_everything_and_lets_clicks_through(qt: Any, lens: Any) -> None:  # noqa: F811
    from apras.ui.mac import FULL_SCREEN_AUXILIARY, JOIN_ALL_SPACES

    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: shown(lens) and lens.explain.caption.isVisible(), 5)
    light, caption, panel = (
        native(w) for w in (lens.explain.focus, lens.explain.caption, lens.panel)
    )
    for window in (light, caption, panel):
        everywhere = JOIN_ALL_SPACES | FULL_SCREEN_AUXILIARY
        assert window.collectionBehavior() & everywhere == everywhere
        assert not window.hidesOnDeactivate(), "it must stay while another app is being used"
        assert window.level() > 0, "it must be above ordinary windows"
    assert light.ignoresMouseEvents(), "a click on a lit word belongs to the app underneath"
    assert not light.isOpaque()
    assert not caption.ignoresMouseEvents(), "the caption has buttons"


def test_the_caption_does_not_bring_apras_in_front(qt: Any, lens: Any) -> None:  # noqa: F811
    import AppKit

    ask(qt, lens, "explain this bill", text(ANSWER))
    assert wait_for(qt, lambda: lens.explain.caption.isVisible(), 5)
    caption = native(lens.explain.caption)
    assert caption.isKindOfClass_(AppKit.NSPanel)
    assert caption.styleMask() & AppKit.NSWindowStyleMaskNonactivatingPanel
