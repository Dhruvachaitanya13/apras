"""Wires everything together. The interface lives here; the work happens elsewhere.

main thread     interface, browser, speech, scrolling
agent thread    one per request: window capture, clicks and keys
model threads   one per model that is asked, so that a slow one can be left behind
ears process    microphone, wake word, transcription; no network, no file writes
hands process   camera, hand tracking; no network, no file writes
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QImageWriter, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from apras import config, models
from apras.config import Settings
from apras.core import instant, intent
from apras.core.agent import Agent, Outcome, Part, keep
from apras.core.brains import check_key
from apras.core.imaging import encode
from apras.core.model import Cancelled, ModelError
from apras.core.net import KEY, Failure, Net
from apras.core.policy import may_look
from apras.core.router import Router
from apras.core.session import History, SessionNotes, Shelf
from apras.desk import Desk
from apras.desktop import get_desktop, reading
from apras.desktop.base import Desktop, DesktopError, Frame, Window
from apras.desktop.executor import Executor
from apras.dictation import Typist
from apras.explain import SILENT, Explainer
from apras.features import shortcuts, timers
from apras.features.calc import CalcError, calculate
from apras.features.words import Page
from apras.ui import mac
from apras.ui.collector import Collector
from apras.ui.frame import WindowFrame
from apras.ui.lens import Lens, State
from apras.ui.panel import Panel
from apras.ui.scroll import ScrollDriver
from apras.ui.theme import load_fonts
from apras.voice.engines import Engine, GeminiVoice, HiggsfieldVoice, LocalVoice
from apras.voice.player import Player
from apras.voice.speaker import Speaker
from apras.workers import ears, hands
from apras.workers.host import Message, Worker

log = logging.getLogger(__name__)


class Bridge(QObject):
    """Signals that carry work from other threads to the interface."""

    text = Signal(str)
    thinking = Signal()
    look = Signal(object)
    action = Signal(str, str)
    point = Signal(float, float)
    notes = Signal()
    confirm = Signal(str, str, bool, object)
    browse = Signal(str, str, object)
    show = Signal(str, object, object)
    view = Signal(object)
    guide = Signal(object, object)
    read_page = Signal(object)
    status = Signal(str)
    finished = Signal(object)
    failed = Signal(str, str)
    stopped = Signal()
    ears = Signal(object)
    typed = Signal(str)
    typing_stopped = Signal(object, str)
    hands = Signal(object)
    download = Signal(str, int)
    downloaded = Signal(str, str)
    key_checked = Signal(str, str, str)
    hotkey = Signal()
    point_hotkey = Signal()
    escape = Signal()


class AgentHost:
    """Implements the agent's Host protocol on top of the bridge."""

    def __init__(self, bridge: Bridge, cancel: threading.Event):
        self._bridge, self._cancel = bridge, cancel
        self.on_text = bridge.text.emit
        self.on_thinking = bridge.thinking.emit
        self.on_look = bridge.look.emit
        self.on_view = bridge.view.emit
        self.on_action = bridge.action.emit
        self.on_point = bridge.point.emit
        self.on_notes = bridge.notes.emit

    def _wait(self, future: Future[Any]) -> Any:
        while True:
            try:
                return future.result(timeout=0.1)
            except FutureTimeout:
                if self._cancel.is_set():
                    raise Cancelled from None

    def confirm(self, question: str, app: str, can_remember: bool) -> str:
        future: Future[str] = Future()
        self._bridge.confirm.emit(question, app, can_remember, future)
        return str(self._wait(future))

    def open_browser(self, query: str, url: str) -> str:
        future: Future[str] = Future()
        self._bridge.browse.emit(query, url, future)
        return str(self._wait(future))

    def read_browser(self) -> str:
        future: Future[str] = Future()
        self._bridge.read_page.emit(future)
        return str(self._wait(future))

    def show(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        future: Future[dict[str, Any]] = Future()
        self._bridge.show.emit(kind, data, future)
        return dict(self._wait(future))

    def guide(self, step: dict[str, Any]) -> tuple[str, str]:
        future: Future[tuple[str, str]] = Future()
        self._bridge.guide.emit(step, future)
        how, said = self._wait(future)
        return str(how), str(said)


def read_text(frame: Frame) -> Page | None:
    """The words in a picture and their places, or None where that is not possible."""
    try:
        return reading.read(frame)
    except reading.ReadingError:
        return None


def _resolve(future: Future[str], value: str) -> None:
    if not future.done():
        future.set_result(value)


class Apras(QObject):
    def __init__(self, qt: QApplication, settings: Settings, desktop: Desktop | None = None):
        super().__init__()
        self.qt, self.settings = qt, settings
        self.notes, self.history, self.shelf = SessionNotes(), History(), Shelf()
        self.desktop: Desktop | None = desktop
        self.desktop_problem = ""
        if self.desktop is None:
            try:
                self.desktop = get_desktop()
            except (DesktopError, ImportError, OSError) as exc:
                self.desktop_problem = (
                    str(exc) if isinstance(exc, DesktopError) else "Apras cannot see this desktop."
                )
        self.keys = config.load_keys()
        self._cancel = threading.Event()
        self._task: threading.Thread | None = None
        self._ask_card: Any = None
        self._pending: Future[str] | None = None
        self._paused = False
        self._listening = False
        self._front = ""
        self._browser: Any = None
        self._router: Router | None = None
        self._router_for: tuple[Any, ...] = ()
        self._router_lock = threading.Lock()
        self._asked = ""  # the last question, for another try
        self._status = ""  # what the search for an answer is up to
        self._waiting = 0  # seconds since the question, while there is nothing to show
        self._prepared = 0  # the window that is ready to be captured
        self._ears_died: list[float] = []
        self._pictures: dict[str, QPixmap | None] = {}
        self._by_voice = False
        self._said_anything = False
        self.speaker = Speaker(config.voice_dir())
        self._settings_dialog: Any = None
        self._hotkeys: dict[str, Any] = {}
        self._downloading: set[str] = set()

        self.bridge = Bridge()
        self.panel = Panel(settings.theme, settings.reduce_motion)
        self.panel.own_shortcuts = settings.shortcuts
        self.frame = WindowFrame()
        self.desk = Desk(self.panel, self.shelf, self.desktop, settings.reduce_motion)
        self.explain = Explainer(
            self.panel, self.desktop, self.speaker, read_text, settings.reduce_motion
        )
        self.typist: Typist | None = None
        self._bell: Player | None = None
        self.ears = Worker("ears", ears.run, self.bridge.ears.emit)
        self.hands = Worker("hands", hands.run, self.bridge.hands.emit)
        self.scroll = ScrollDriver(self.desktop, settings, self._scroll_failed)
        self._connect()
        self._build_tray()

        self._watch = QTimer(self, interval=1200)
        self._watch.timeout.connect(self._refresh_front)
        self._watch.start()
        self._look_timer = QTimer(self, singleShot=True, interval=650)
        self._look_timer.timeout.connect(self._after_look)
        self._ack_timer = QTimer(self, singleShot=True, interval=700)
        self._ack_timer.timeout.connect(self._acknowledge)
        self._clock = QTimer(self, interval=1000)
        self._clock.timeout.connect(self._on_clock)

    # Setup

    def _connect(self) -> None:
        b, p, queued = self.bridge, self.panel, Qt.ConnectionType.QueuedConnection
        for source, slot in (
            (b.text, self._on_text), (b.thinking, self._on_thinking), (b.look, self._on_look),
            (b.action, self._on_action), (b.point, self.frame.mark), (b.notes, self._on_notes),
            (b.confirm, self._on_confirm), (b.browse, self._on_browse),
            (b.read_page, self._on_read_page), (b.show, self._on_show),
            (b.finished, self._on_finished), (b.status, self._on_status),
            (b.failed, self._on_failed), (b.stopped, self._on_stopped), (b.ears, self._on_ears),
            (b.hands, self._on_hands), (b.download, self._on_download),
            (b.downloaded, self._on_downloaded), (b.key_checked, self._on_key_checked),
            (b.hotkey, self._on_hotkey), (b.typed, self._on_typed),
            (b.view, self.explain.seen), (b.guide, self._on_guide),
            (b.point_hotkey, self.pick), (b.escape, self.explain.close_lens),
            (b.typing_stopped, self._on_typist_stopped),
        ):  # fmt: skip
            source.connect(slot, queued)
        p.submitted.connect(self.ask)
        p.stop_requested.connect(self.stop)
        p.dictate_requested.connect(self.dictate)
        p.settings_requested.connect(self.open_settings)
        p.board_requested.connect(self.desk.open_board)
        self.desk.alarm.connect(self._on_alarm)
        p.pick_requested.connect(self.pick)
        p.part_dropped.connect(self.explain.clear_part)
        p.composer.keys = self.explain.key
        p.conversation.looked_up.connect(self._look_up)
        self.explain.noticed.connect(p.conversation.notice)
        self.explain.part_changed.connect(self._on_part)
        self.explain.lit.connect(p.conversation.light)
        self.explain.opened.connect(self._lens_opened)
        self.explain.closed.connect(self._lens_closed)
        self.explain.abandoned.connect(self.stop)
        p.new_requested.connect(self.new_conversation)
        p.look_toggled.connect(lambda on: self._toggle("look_first", on))
        p.notes_requested.connect(self._show_notes)
        p.menu_requested.connect(self._show_menu)
        p.opened.connect(self._refresh_front)
        p.opened.connect(self._warm)
        p.lens.clicked.connect(self._on_lens)
        p.conversation.link.connect(lambda url: self._browser_window().open("", url, _ignore))
        p.conversation.key_submitted.connect(lambda key: self._check_key("google", key))
        p.conversation.again.connect(self._try_again)
        p.conversation.settings.connect(self.open_settings)
        p.conversation.speak.connect(self._speak_again)
        self.speaker.started.connect(self._rest)
        self.speaker.finished.connect(self._on_spoken)
        self.speaker.level.connect(p.lens.set_level)
        self.speaker.trouble.connect(self._on_voice_trouble)
        for toggle, name in (
            (p.wake_toggle, "wake_word_enabled"),
            (p.hands_toggle, "gestures_enabled"),
            (p.voice_toggle, "spoken_replies"),
        ):
            toggle.setChecked(getattr(self.settings, name))
            toggle.toggled.connect(lambda on, n=name: self._toggle(n, on))
        p.look_chip.setChecked(self.settings.look_first)
        p.conversation.still = self.settings.reduce_motion
        self.qt.aboutToQuit.connect(self.shutdown)

    def start(self) -> None:
        self.panel.show()
        self._reset_conversation()
        self._register_hotkeys()
        if self.settings.wake_word_enabled:
            self._start_ears()
        if self.settings.gestures_enabled:
            self._start_hands()
        self.panel.expand()
        self._rest()
        self._use_voice()
        self._warm()

    # Models, kept ready so that a question does not have to wait for them

    @property
    def ready(self) -> bool:
        """There is at least one model to ask."""
        return bool(self.keys) or self.settings.use_local or self.settings.model == "local"

    def _models(self) -> Router:
        """Everything that can answer. It remembers limits, so it is kept until the keys change."""
        keys = {supplier: key for supplier, (key, _) in self.keys.items()}
        s = self.settings
        wanted = (tuple(sorted(keys.items())), s.model, s.thinking, s.use_local)
        with self._router_lock:
            if self._router is None or self._router_for != wanted:
                self._router = Router(
                    keys, s.model, s.thinking, local=s.use_local, notify=self.bridge.status.emit
                )
                self._router_for = wanted
            return self._router

    def _warm(self) -> None:
        if not self.ready:
            return

        def work() -> None:
            try:
                self._models().warm()
            except Exception as exc:  # only a head start: the question itself reports problems
                log.info("Could not get ready: %s", type(exc).__name__)

        threading.Thread(target=work, name="warm-up", daemon=True).start()

    def _reset_conversation(self) -> None:
        if self.ready:
            self.panel.conversation.show_empty()
        else:
            self.panel.conversation.show_key_card()
        if self.desktop_problem:
            self.panel.conversation.notice(self.desktop_problem)
        elif sys.platform == "darwin" and not reading.available():
            self.panel.conversation.notice(f"The focus lens: {reading.MISSING}")

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(tray_icon(), self)
        self.tray.setToolTip("Apras")
        self._tray_menu = QMenu()
        self._fill_menu(self._tray_menu)
        self._tray_menu.aboutToShow.connect(lambda: self._fill_menu(self._tray_menu))
        self.tray.setContextMenu(self._tray_menu)
        self.tray.show()

    def _fill_menu(self, menu: QMenu) -> None:
        menu.clear()

        def add(text: str, action: Any) -> QAction:
            item = menu.addAction(text)
            item.triggered.connect(lambda checked=False: action())
            return item

        add("Close panel" if self.panel.expanded else "Open Apras", self.panel.toggle)
        add("New conversation", self.new_conversation)
        add("Circle something to ask about it", self.pick)
        add("Open whiteboard", self.desk.open_board)
        add("Open browser", self._show_browser)
        add("Stop dictating" if self.typist else "Dictate into this app", self.toggle_dictation)
        for running in self.desk.timers:
            left = "time’s up" if running.ringing else timers.clock(running.left)
            add(f"{running.label or 'Timer'}: {left}", self.panel.expand)
        menu.addSeparator()
        add("Resume" if self._paused else "Pause microphone, camera and actions", self.toggle_pause)
        add("Settings…", self.open_settings)
        menu.addSeparator()
        add("Quit Apras", self.quit)

    def _show_menu(self, at: QPoint) -> None:
        menu = QMenu(self.panel)
        self._fill_menu(menu)
        menu.popup(at)

    def _register_hotkeys(self) -> None:
        for name, reached in (
            ("hotkey", self.bridge.hotkey.emit),
            ("point_hotkey", self.bridge.point_hotkey.emit),
        ):
            keys = getattr(self.settings, name)
            if not self._hold_key(name, keys, reached):
                self.panel.conversation.notice(
                    f"The shortcut {keys} is not available. Choose another in Settings."
                )

    def _hold_key(self, name: str, keys: str, reached: Any, alone: bool = False) -> bool:
        from apras.desktop import hotkey

        self._let_key_go(name)
        try:
            self._hotkeys[name] = hotkey.register(keys, reached, alone)
        except (hotkey.HotkeyError, ImportError, OSError) as exc:
            log.warning("The shortcut %s is unavailable: %s", name, type(exc).__name__)
            return False
        return True

    def _let_key_go(self, name: str) -> None:
        held = self._hotkeys.pop(name, None)
        if held is not None:
            held.stop()

    # Asking

    @property
    def busy(self) -> bool:
        return self._task is not None

    @Slot(str)
    def ask(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        asked, lens = text, ""
        if self.explain.guiding:  # a question about the step, or "I have done it"
            self.panel.conversation.ask(text)
            self.explain.answer_step(text)
            return
        command = shortcuts.parse(text, self.settings.shortcuts)
        if command is not None:
            lens = command.shortcut.lens
            if not command.prompt:
                self._run_here(command)
                return
            asked = command.prompt
        elif shortcuts.wants_dictation(text):
            self.start_dictation()
            return
        if self.busy:
            self.panel.conversation.notice("Still working on the last request. Stop it first.")
            return
        if self._paused:
            self.toggle_pause()
        if command is None and self._show_here(text):
            return
        if self._answer_here(asked, text):
            return
        if not self.ready:
            card = self.panel.conversation.key_card or self.panel.conversation.show_key_card()
            card.field.setFocus()
            return
        if self.desktop is None:
            self.panel.conversation.notice(self.desktop_problem)
            return
        self.stop_dictation()
        self.speaker.stop()
        self.desk.hide_markers()
        lens = lens or intent.lens(asked)
        spoken = self.settings.spoken_replies and lens not in SILENT
        pointing = intent.pointing(asked, self._by_voice) and self._mouse_is_free()
        if pointing and not lens and not intent.acts(asked) and not intent.makes(asked):
            lens = "part"
        self.explain.begin(lens, spoken)
        self.panel.conversation.ask(text)
        self.panel.set_busy(True)
        self._asked, self._status, self._waiting = text, "", 0
        self._clock.start()
        self._cancel = threading.Event()
        self.shelf.board_in_front = self.desk.board_in_front
        self._task = threading.Thread(
            target=self._run,
            args=(asked, self._cancel, spoken, lens, self.explain.part, pointing),
            name="agent",
            daemon=True,
        )
        self._said_anything = False
        self._acts = intent.acts(asked) or intent.makes(asked)
        if spoken:
            self.speaker.begin()
            self._ack_timer.start()
        self._on_thinking()
        self._task.start()

    def _run(
        self,
        text: str,
        cancel: threading.Event,
        spoken: bool,
        lens: str,
        part: Part | None,
        pointing: bool,
    ) -> None:
        s = self.settings
        assert self.desktop is not None  # noqa: S101
        try:
            agent = Agent(
                self._models(),
                self.desktop,
                AgentHost(self.bridge, cancel),
                self.notes,
                self.history,
                encode,
                confirm_mode=s.confirm,
                max_steps=s.max_steps,
                look_first=s.look_first,
                shelf=self.shelf,
                read=read_text,
            )
            outcome = agent.run(
                text, spoken=spoken, cancel=cancel, lens=lens, part=part, pointing=pointing
            )
            self.bridge.finished.emit(outcome)
        except Cancelled:
            self.bridge.stopped.emit()
        except ModelError as exc:
            self.bridge.failed.emit(str(exc), exc.kind)
        except DesktopError as exc:
            self.bridge.failed.emit(str(exc), "")
        except Exception as exc:
            log.error("Request failed: %s", type(exc).__name__)
            log.debug("Details", exc_info=True)
            self.bridge.failed.emit("Something went wrong inside Apras.", "again")

    def _answer_here(self, asked: str, shown: str) -> bool:
        """Answer the time, a sum or a timer on the spot. Nothing is sent anywhere."""
        found = instant.answer(asked, datetime.now().astimezone())
        if found is None:
            return False
        self.speaker.stop()
        self.panel.conversation.ask(shown)
        if found.timer:
            try:
                self.desk.start_timer(found.timer["seconds"], found.timer["label"])
            except timers.TimerError as exc:
                self.panel.conversation.notice(str(exc))
                return True
        self.panel.conversation.add_text(found.text)
        self.panel.conversation.finish()
        self.history.add_user(asked)
        self.history.extend(
            [{"type": "model_output", "content": [{"type": "text", "text": found.text}]}]
        )
        if self.settings.spoken_replies:
            self.speaker.say(found.text)
        self._after_reply()
        return True

    def _show_here(self, text: str) -> bool:
        """Find words, read aloud or compare on the spot. Nothing is sent anywhere."""
        if wanted := intent.find_words(text):
            return self._look_here(text, "find", wanted)
        if intent.read_aloud(text):
            return self._look_here(text, "read", "")
        if intent.what_changed(text) and self.explain.knows(self.shelf):
            return self._look_here(text, "changed", "")
        return False

    def _look_here(self, shown: str, what: str, wanted: str) -> bool:
        if self.busy:
            self.panel.conversation.notice("Still working on the last request. Stop it first.")
            return True
        self.speaker.stop()
        self.desk.hide_markers()
        say = self.panel.conversation
        say.ask(shown)
        say.set_waiting(False)
        if what == "find":
            self.explain.find(wanted)
        elif what == "read":
            if not self.settings.spoken_replies:
                self._choose_voice()
            self._by_voice = False
            self.explain.read_aloud()
        else:
            self.explain.what_changed(self.shelf, self.settings.spoken_replies)
        return True

    def _mouse_is_free(self) -> bool:
        """The mouse is over some app, and not over Apras itself."""
        at = QCursor.pos()
        return not (self.panel.isVisible() and self.panel.geometry().contains(at))

    # The focus lens

    @Slot()
    def pick(self) -> None:
        """Let the user circle something to ask about."""
        if self.busy:
            self.panel.conversation.notice("Still working on the last request. Stop it first.")
            return
        if self._paused:
            self.toggle_pause()
        self.speaker.stop()
        self.desk.hide_markers()
        self.explain.pick()

    @Slot(bool)
    def _on_part(self, chosen: bool) -> None:
        self.panel.show_part(chosen)
        if chosen:
            self.panel.expand()
        else:
            self._refresh_front()

    @Slot(object, int)
    def _look_up(self, telling: Any, number: int) -> None:
        if not self.busy and telling is not None:
            self.explain.glance(telling, number)

    @Slot(bool)
    def _lens_opened(self, own_keys: bool) -> None:
        """While something is lit, Esc puts it away, whichever app is in front."""
        self.desk.hide_markers()
        if own_keys and "escape" not in self._hotkeys:
            self._hold_key("escape", "esc", self.bridge.escape.emit, alone=True)

    @Slot()
    def _lens_closed(self) -> None:
        self._let_key_go("escape")
        if not self.busy:
            self._rest()
            self._after_reply()

    @Slot(object, object)
    def _on_guide(self, step: dict[str, Any], future: Future[tuple[str, str]]) -> None:
        """Show the user their next step, and wait for them."""
        self._look_timer.stop()
        self._clock.stop()
        self.panel.conversation.set_waiting(False)
        self.panel.set_state(State.ASKING, "Your turn", step["say"])
        self.explain.guide(step, future)
        self.speaker.feed(step["say"] + "\n")
        self._said_anything = True

    def _try_again(self) -> None:
        if self._asked and not self.busy:
            self.ask(self._asked)

    @Slot()
    def stop(self) -> None:
        self._cancel.set()
        if self.busy:
            self._clock.stop()
            self.panel.set_state(State.THINKING, "Stopping", "")
        elif self.explain.playing:
            self.explain.close_lens()
        self.stop_dictation()
        self._by_voice = False  # stopping also ends a spoken back-and-forth
        self.speaker.stop()
        if self._listening:
            self.ears.send("cancel")
            self._stop_listening()

    def new_conversation(self) -> None:
        self.stop()
        self.history.clear()
        self.notes.clear()
        self.shelf.clear()
        if self._browser is not None:
            self._browser.forget()
        self._on_notes()
        self._reset_conversation()
        self.desk.forget()
        self.explain.forget()
        self.panel.expand()

    # Agent events, on the interface thread

    @Slot(str)
    def _on_status(self, text: str) -> None:
        """Another model is being asked, or there is a wait. Never leave that unsaid."""
        self._status = text
        if self.busy and self.panel.lens.state is State.THINKING:
            self.panel.set_detail(text)

    def _on_clock(self) -> None:
        self._waiting += 1
        if self.busy and self.panel.lens.state is State.THINKING and self._waiting > 2:
            self.panel.set_detail(self._patience())

    def _patience(self) -> str:
        if self._status:
            return self._status
        return f"{self._waiting} seconds" if self._waiting > 2 else "One moment"

    @Slot(str)
    def _on_text(self, text: str) -> None:
        self._status, self._waiting = "", 0
        self._said_anything = True
        self._add_text(self.explain.feed(text))

    def _add_text(self, text: str) -> None:
        """Show and say some of an answer, which has had its marks taken out."""
        if text:
            self.panel.conversation.add_text(text)
            if not self.explain.speaks:
                self.speaker.feed(text)

    @Slot()
    def _on_thinking(self) -> None:
        if self._ask_card is None:
            self.panel.conversation.set_waiting(self.busy)
            if self._cancel.is_set():
                return
            if not self._look_timer.isActive() and not self.speaker.speaking:
                self.panel.set_state(State.THINKING, "Thinking", self._patience())

    def _acknowledge(self) -> None:
        """Say "sure, one sec" if the answer is taking longer than a person would stay silent."""
        if self.busy and not self._said_anything and not self.speaker.speaking:
            self.speaker.line("act" if self._acts else "look")

    @Slot(object)
    def _on_look(self, window: Window) -> None:
        self._front = window.app
        self.frame.show_around(window.bounds)
        self.panel.set_state(State.LOOKING, f"Looking at {window.app}", "Only this window")
        self._look_timer.start()

    def _after_look(self) -> None:
        if self.busy and self._ask_card is None:
            self._on_thinking()

    @Slot(str, str)
    def _on_action(self, text: str, state: str) -> None:
        self._status, self._waiting = "", 0
        self.panel.conversation.add_action(text, state)
        self.speaker.flush()  # whatever was being said is complete once Apras starts to act
        if state == "running":
            self._look_timer.stop()
            self.panel.set_state(State.ACTING, f"Working in {self._front or 'this window'}", text)

    @Slot()
    def _on_notes(self) -> None:
        self.panel.notes_button.setVisible(len(self.notes) + len(self.shelf) > 0)

    @Slot(str, str, bool, object)
    def _on_confirm(self, question: str, app: str, can_remember: bool, future: Future[str]) -> None:
        self._look_timer.stop()
        self._pending = future

        def reply(value: str) -> None:
            self._ask_card = self._pending = None
            self.panel.composer.setFocus()  # not the next switch along
            self._on_thinking()
            _resolve(future, value)

        self.panel.expand(focus=False)
        self.panel.set_state(State.ASKING, "Waiting for your OK", f"In {app}")
        self._ask_card = self.panel.conversation.confirm(question, app, can_remember, reply)
        if self.settings.spoken_replies:
            self.speaker.flush()
            self.speaker.line("ask")

    @Slot(str, str, object)
    def _on_browse(self, query: str, url: str, future: Future[str]) -> None:
        self._browser_window().open(query, url, lambda title: _resolve(future, title))

    @Slot(object)
    def _on_read_page(self, future: Future[str]) -> None:
        if self._browser is None:
            _resolve(future, "No page is open in Apras's browser.")
        else:
            self._browser.read(lambda text: _resolve(future, text))

    @Slot(str, object, object)
    def _on_show(self, kind: str, data: dict[str, Any], future: Future[dict[str, Any]]) -> None:
        try:
            result = self.desk.show(kind, data)
        except Exception as exc:  # the agent thread is waiting, whatever went wrong here
            if not future.done():
                future.set_exception(exc)
            return
        if not future.done():
            future.set_result(result)

    def _end_task(self) -> None:
        self._task = None
        self._clock.stop()
        self._look_timer.stop()
        self._ack_timer.stop()
        self.panel.set_busy(False)
        if self._ask_card is not None:
            self._ask_card.setParent(None)
            self._ask_card = None
        self._rest()

    @Slot(object)
    def _on_finished(self, outcome: Outcome) -> None:
        if self.settings.spoken_replies and not outcome.text:
            self.speaker.line("done")
        self._add_text(self.explain.finish())
        if self.explain.answer is not None and self.explain.answer.story.points:
            self.panel.conversation.set_telling(self.explain.answer)
        self.speaker.end()
        self._end_task()
        about = f"{outcome.by}, {outcome.waited:.1f} s" if outcome.by else ""
        self.panel.conversation.finish(about)
        if outcome.cut:
            self.panel.conversation.problem("The connection dropped before the end.", "again")
        self._after_reply()

    @Slot(str, str)
    def _on_failed(self, message: str, kind: str) -> None:
        self.explain.give_up()
        self.speaker.end()
        if self.settings.spoken_replies:
            self.speaker.line("trouble")
        self._end_task()
        self.panel.conversation.problem(message, kind)

    @Slot()
    def _on_stopped(self) -> None:
        self.speaker.stop()
        self.explain.give_up()
        self._end_task()
        self.panel.conversation.add_action("Stopped", "failed")

    # What is in front

    def _front_text(self) -> str:
        """What Apras is waiting for, under "Not looking"."""
        if self.settings.wake_word_enabled:
            return f"Say “{self.settings.wake_phrase.title()}”"
        return "Until you ask about it" if self._front else ""

    def _picture_of(self, window: Window) -> QPixmap | None:
        """The app's icon, looked up once per app."""
        if window.app not in self._pictures:
            find = getattr(self.desktop, "app_icon", None)
            picture = None
            try:
                data = find(window) if find is not None else None
            except Exception as exc:  # an icon is never worth an error
                log.info("No icon for the app in front: %s", type(exc).__name__)
                data = None
            if data:
                picture = QPixmap()
                if not picture.loadFromData(data):
                    picture = None
            self._pictures[window.app] = picture
        return self._pictures[window.app]

    def _refresh_front(self) -> None:
        if self.desktop is None or not self.panel.expanded or self.busy:
            return
        if self.desk.board_in_front:
            self.panel.show_app("Whiteboard")
            return
        try:
            window = self.desktop.active_window()
        except DesktopError:
            window = None
        self._front = window.app if window else ""
        self.explain.in_front(window)
        self._get_window_ready(window)
        self.panel.show_app(
            self._front,
            self._picture_of(window) if window else None,
            bool(self._front) and not may_look(self._front),
        )
        if self.panel.lens.state is State.REST:
            self.panel.set_detail(self._rest_detail())

    def _get_window_ready(self, window: Window | None) -> None:
        """Let the system find the window in front now, so that looking at it later is quicker."""
        prepare = getattr(self.desktop, "prepare", None)
        if prepare is None or window is None or window.id == self._prepared:
            return
        self._prepared = window.id
        if self.settings.look_first and may_look(window.app):
            threading.Thread(target=prepare, args=(window,), name="prepare", daemon=True).start()

    def _rest_detail(self) -> str:
        if self._front and not may_look(self._front):
            return f"{self._front} is off limits to Apras"
        return self._front_text()

    def _rest(self) -> None:
        if self._paused:
            self.panel.set_state(State.PAUSED, "Paused", "Microphone and camera are off")
        elif self._ask_card is not None:
            pass  # the question stays in view while Apras asks it out loud
        elif self.speaker.speaking:
            self.panel.set_state(State.SPEAKING, "Speaking", "Click the lens to stop")
        elif self.typist is not None:
            where = f"Typing into {self.typist.window.app}"
            self.panel.set_state(State.LISTENING, where, "Say “stop dictation”")
        elif self._listening:
            self.panel.set_state(State.LISTENING, "Listening", "Speak now")
        elif self.busy:
            self.panel.set_state(State.THINKING, "Thinking", self._patience())
        else:
            self.panel.set_state(State.REST, "Not looking", self._rest_detail())

    # Lens, shortcut, pause

    @Slot()
    def _on_lens(self) -> None:
        if self.busy or self._listening or self.speaker.speaking:
            if self.panel.expanded:
                self.stop()
            else:
                self.panel.expand()
        else:
            self.panel.toggle()

    @Slot()
    def _on_hotkey(self) -> None:
        if self.busy:
            self.stop()
        elif self.panel.expanded and self.panel.isActiveWindow():
            self.panel.collapse()
        else:
            self.panel.expand()

    def toggle_pause(self) -> None:
        self._paused = not self._paused
        if self._paused:
            self.stop()
            self.ears.stop()
            self._stop_hands()
        else:
            if self.settings.wake_word_enabled:
                self._start_ears()
            if self.settings.gestures_enabled:
                self._start_hands()
        self._rest()

    # Commands that need no model

    def _run_here(self, command: shortcuts.Command) -> None:
        """Do what a "/" command says on this computer."""
        say, rest = self.panel.conversation.notice, command.rest
        name = command.shortcut.name
        if command.shortcut.needs and not rest:
            say(f"Type {command.shortcut.needs} after /{name}.")
        elif name == "board":
            self.desk.open_board()
        elif name == "dictate":
            self.start_dictation()
        elif name == "keep":
            self._keep(rest)
        elif name == "this":
            self.pick()
        elif name in ("find", "read", "changed"):
            self._look_here(f"/{name} {rest}".strip(), name, rest)
        elif name == "timer":
            try:
                self.desk.start_timer(*timers.understand(rest, datetime.now().astimezone()))
            except timers.TimerError as exc:
                say(str(exc))
        elif name == "calc":
            try:
                self.panel.conversation.add_action(f"{rest} = {calculate(rest)}", "done")
            except CalcError as exc:
                say(str(exc))

    def _keep(self, name: str) -> None:
        """Hold on to the window in front, in memory, so it can be compared later."""
        say = self.panel.conversation
        if self.desktop is None:
            say.notice(self.desktop_problem)
            return
        try:
            executor = Executor(self.desktop)
            window = executor.begin()
            if window is None or not may_look(window.app):
                say.notice("There is no window here that Apras may look at.")
                return
            self.frame.show_around(window.bounds)
            kept = keep(self.shelf, executor, window, name or window.app, encode, read_text)
        except DesktopError as exc:
            say.notice(str(exc))
            return
        self._on_notes()
        say.add_action(f"Kept {window.app} as “{kept}”. Later, use /changed.", "done")

    @Slot(str)
    def _on_alarm(self, label: str) -> None:
        self.panel.expand(focus=False)
        self.tray.showMessage("Time’s up", label or "Your timer has finished.", tray_icon(), 8000)
        if self._bell is not None:
            self._bell.stop()
        try:
            self._bell = Player(lambda level: None, lambda: None)
            self._bell.push(timers.chime())
            self._bell.complete()
        except Exception as exc:  # no sound card: the system's own beep will have to do
            log.info("No chime: %s", type(exc).__name__)
            self._bell = None
            self.qt.beep()
        if self.settings.spoken_replies and not self.busy and not self.speaker.speaking:
            QTimer.singleShot(1900, lambda: self.speaker.line("timer"))

    # Dictation: speech goes straight into the app in front

    def toggle_dictation(self) -> None:
        self.stop_dictation() if self.typist is not None else self.start_dictation()

    def start_dictation(self) -> None:
        if self.busy or self.typist is not None:
            return
        if self._paused:
            self.toggle_pause()
        if self.desktop is None:
            self.panel.conversation.notice(self.desktop_problem)
            return
        try:
            window = self.desktop.active_window()
            if window is not None:
                self.desktop.activate(window)
            problem = Typist.refusal(self.desktop, window)
        except DesktopError as exc:
            window, problem = None, str(exc)
        if window is None or problem:
            self.panel.conversation.notice(problem)
            return
        self.speaker.stop()
        b = self.bridge
        self.typist = Typist(self.desktop, window, b.typed.emit, b.typing_stopped.emit)
        if self.ears.running:
            self.ears.send("dictate")
        else:
            self._start_ears(then="dictate")

    @Slot(str)
    def _on_typed(self, text: str) -> None:
        self.panel.conversation.add_action(text, "typed")

    @Slot(object, str)
    def _on_typist_stopped(self, typist: Typist, why: str) -> None:
        if typist is not self.typist:
            return
        self.stop_dictation()
        self.panel.conversation.notice(why)

    def stop_dictation(self) -> None:
        if self.typist is None:
            return
        self.typist.end()
        self.typist = None
        self.ears.send("cancel")
        self._stop_listening()

    def _on_dictated(self, message: Message) -> None:
        assert self.typist is not None  # noqa: S101
        kind = message[0]
        if kind == "listening":
            self._listening = True
            self.panel.set_listening(True)
            self._rest()
        elif kind == "level":
            self.panel.set_level(message[1])
        elif kind == "heard":
            if shortcuts.ends_dictation(message[1]):
                self.stop_dictation()
            else:
                self.typist.add(message[1])
        elif kind == "quiet" and self.typist.quiet():
            self.stop_dictation()
            self.panel.conversation.add_action("Dictation ended after a long silence", "note")

    # Voice

    def dictate(self) -> None:
        """Take one spoken question, as the microphone button does."""
        if self.busy or self._paused or self.typist is not None:
            return
        self.speaker.stop()
        if self.ears.running:
            self.ears.send("listen")
        else:
            self._start_ears(then="listen")

    def _blocked(self, kind: str) -> bool:
        """Explain a microphone or camera that the system has been told to refuse."""
        check = getattr(self.desktop, "media_blocked", None)
        if check is None or not check(kind):
            return False
        self.panel.conversation.notice(
            f"macOS is blocking the {kind}. Turn it on in System Settings > Privacy & Security > "
            f"{kind.capitalize()} for the app that started Apras, then try again."
        )
        return True

    def _start_ears(self, then: str = "") -> None:
        """Start the microphone process, then tell it to "listen" or "dictate" if asked."""
        if self._blocked("microphone"):
            self.stop_dictation()
            self._turn_off("wake_word_enabled")
            return
        wanted = models.needed(voice=True, stt=self.settings.stt_model)
        if models.missing(wanted):
            self._download("voice", wanted, then)
            return
        self.ears.start(
            {
                "models": {
                    "wake": str(models.MODELS["wake"].path),
                    "vad": str(models.MODELS["vad"].path),
                    "stt": str(models.MODELS[f"stt-{self.settings.stt_model}"].path),
                },
                "phrase": self.settings.wake_phrase,
                "sensitivity": self.settings.wake_sensitivity,
            }
        )
        self.ears.send("wake", self.settings.wake_word_enabled)
        if then:
            self.ears.send(then)

    @Slot(object)
    def _on_ears(self, message: Message) -> None:
        kind = message[0]
        if self.typist is not None and kind in ("listening", "level", "heard", "quiet"):
            self._on_dictated(message)
        elif kind in ("wake", "listening"):
            if self.busy and not self.explain.guiding:
                # Saying the wake word during a task is the hands-free way to stop it.
                self.stop()
            self.speaker.stop()
            self._listening = True
            self.panel.expand(focus=False)
            self.panel.set_listening(True)
            self.panel.set_state(State.LISTENING, "Listening", "Speak now")
        elif kind == "level":
            self.panel.set_level(message[1])
        elif kind == "heard":
            self._stop_listening()
            if message[1].lower().strip(" .!") not in ("stop", "cancel", "never mind", "nevermind"):
                # A task that the wake word interrupted may need a moment to wind down.
                self._by_voice = True
                self._ask_when_free(message[1])
            else:
                self._by_voice = False
        elif kind == "nothing":
            self._stop_listening()
            self._by_voice = False
        elif kind == "no-microphone":
            self.stop_dictation()
            self._stop_listening()
            self._turn_off("wake_word_enabled")
            self.panel.conversation.notice(
                "Apras could not open the microphone. Check that it is connected and allowed."
            )
        elif kind in ("error", "stopped"):
            self._revive_ears()
        elif kind == "microphone-lost":
            self.panel.set_detail("Waiting for a microphone")
        elif kind == "microphone-back":
            self._rest()

    def _revive_ears(self) -> None:
        """The microphone process ended by itself. Start it again, unless it keeps dying."""
        self.stop_dictation()
        self._stop_listening()
        self.ears.stop()
        now = time.monotonic()
        self._ears_died = [t for t in self._ears_died if now - t < 120] + [now]
        if not self.settings.wake_word_enabled or self._paused:
            return
        if len(self._ears_died) <= 3:
            log.warning("Hearing stopped, so it is being started again")
            QTimer.singleShot(400 * len(self._ears_died), self._start_ears)
            return
        self._turn_off("wake_word_enabled")
        self.panel.conversation.notice("Voice stopped working. Turn it on again to retry.")

    def _ask_when_free(self, text: str, tries: int = 40) -> None:
        if self.busy and tries and not self.explain.guiding:
            QTimer.singleShot(100, lambda: self._ask_when_free(text, tries - 1))
        else:
            self.ask(text)

    def _stop_listening(self) -> None:
        self._listening = False
        self.panel.set_listening(False)
        self.panel.lens.set_level(0)
        if not self.busy:
            self._rest()

    # Speech

    def _own_voice(self) -> LocalVoice | None:
        """The voice that runs here, if it has been downloaded."""
        model = models.MODELS["speech"]
        return LocalVoice(model.path, self.settings.local_voice) if model.ready else None

    def _engine(self) -> Engine | None:
        """The chosen voice. None means the voices that came with this computer."""
        choice = self.settings.voice_engine
        if choice == "arthur":
            return HiggsfieldVoice()
        if choice == "natural" and "google" in self.keys:
            return GeminiVoice(self.keys["google"][0], self.settings.natural_voice)
        return None if choice == "system" else self._own_voice()

    def _use_voice(self) -> None:
        """Get the voice ready, but only once spoken replies are wanted."""
        if not self.settings.spoken_replies:
            self.speaker.use(None)
            return
        self._choose_voice()

    def _choose_voice(self) -> None:
        engine = self._engine()
        own = None if self.settings.voice_engine in ("system", "local") else self._own_voice()
        self.speaker.use(engine, own)
        if engine is None:
            mac.show_qt_plugins()
            self.speaker.system.choose(self.settings.voice_name)
        if self.settings.voice_engine != "system" and self._own_voice() is None:
            self._download("speech", models.needed(speech=True))

    def _speak_again(self, text: str) -> None:
        if self.busy:
            return
        if not self.settings.spoken_replies:
            self._choose_voice()
        self._by_voice = False
        self.speaker.say(text)

    def preview_voice(self) -> None:
        self._choose_voice()
        self.speaker.say("Hi, it's good to meet you. Ask me about whatever's in front of you.")

    @Slot()
    def _on_spoken(self) -> None:
        if not self.busy:
            self._rest()
            self._after_reply()

    def _after_reply(self) -> None:
        """After a spoken question, listen for a moment in case there is another one."""
        if self.busy or self.speaker.busy or not self._by_voice or self.explain.playing:
            return
        self._by_voice = False
        s = self.settings
        if s.follow_up and s.spoken_replies and s.wake_word_enabled and not self._paused:
            self.dictate()

    @Slot(str)
    def _on_voice_trouble(self, message: str) -> None:
        self.panel.conversation.notice(f"{message} Using a voice on this computer for now.")
        if self._settings_dialog is not None:
            self._settings_dialog.show_voice_note(message)

    # Hands

    def _start_hands(self) -> None:
        if self._blocked("camera"):
            self._turn_off("gestures_enabled")
            return
        wanted = models.needed(gestures=True)
        if models.missing(wanted):
            self._download("hands", wanted)
            return
        self.hands.start(
            {
                "models": {
                    "palm": str(models.MODELS["palm"].path),
                    "hand": str(models.MODELS["hand"].path),
                },
                "camera": self.settings.camera_index,
            }
        )
        self.panel.hands_toggle.busy = True

    def _stop_hands(self) -> None:
        self.hands.stop()
        self.scroll.cancel()
        self.panel.lens.camera_on = False
        self.panel.lens.set_hand(None)

    @Slot(object)
    def _on_hands(self, message: Message) -> None:
        kind = message[0]
        if kind == "ready":
            self.panel.hands_toggle.busy = False
            self.panel.hands_toggle.update()
            self.panel.lens.camera_on = True
            self.panel.lens.update()
        elif kind == "hand":
            self.panel.lens.set_hand(message[1], self.scroll.held)
        elif kind in ("grab", "drag", "release"):
            if not self.busy:  # never fight the agent for the pointer
                self.scroll.handle(kind, message[1])
        elif kind in ("no-camera", "error"):
            self._stop_hands()
            self._turn_off("gestures_enabled")
            self.panel.conversation.notice(
                "Apras could not use the camera. Check that it is connected, allowed and not in "
                "use by another app."
            )

    def _scroll_failed(self, message: str) -> None:
        self._stop_hands()
        self._turn_off("gestures_enabled")
        self.panel.conversation.notice(message)

    # Model downloads

    def _download(self, group: str, wanted: list[models.Model], then: str = "") -> None:
        if group in self._downloading:
            return
        self._downloading.add(group)
        self.panel.wake_toggle.busy = self.panel.wake_toggle.busy or group == "voice"
        self.panel.hands_toggle.busy = self.panel.hands_toggle.busy or group == "hands"
        self.panel.voice_toggle.busy = self.panel.voice_toggle.busy or group == "speech"
        total = sum(m.size for m in models.missing(wanted)) or 1

        def work() -> None:
            sizes: dict[str, int] = {}
            last = -1

            def progress(name: str, done: int, size: int) -> None:
                nonlocal last
                sizes[name] = done
                percent = int(sum(sizes.values()) / total * 100)
                if percent != last:
                    last = percent
                    self.bridge.download.emit(group, min(99, percent))

            try:
                models.download(wanted, progress)
                self.bridge.downloaded.emit(group, then or "ok")
            except Exception as exc:
                log.warning("Model download failed: %s", type(exc).__name__)
                self.bridge.downloaded.emit(group, "failed")

        threading.Thread(target=work, name=f"download-{group}", daemon=True).start()

    @Slot(str, int)
    def _on_download(self, group: str, percent: int) -> None:
        if not self.busy and not self._listening:
            what = "Apras’s voice" if group == "speech" else f"{group} models"
            self.panel.set_detail(f"Downloading {what}, {percent}%")

    @Slot(str, str)
    def _on_downloaded(self, group: str, result: str) -> None:
        self._downloading.discard(group)
        if group == "speech":
            self.panel.voice_toggle.busy = False
            self.panel.voice_toggle.update()
            if result == "failed":
                self.panel.conversation.notice(
                    "Apras’s voice could not be downloaded, so this computer’s own voice is used."
                )
            elif self.settings.voice_engine == "local" and not self.speaker.busy:
                self._use_voice()
            if not self.busy:
                self._rest()
            return
        toggle, name = (
            (self.panel.wake_toggle, "wake_word_enabled")
            if group == "voice"
            else (self.panel.hands_toggle, "gestures_enabled")
        )
        toggle.busy = False
        toggle.update()
        if result == "failed":
            self._turn_off(name)
            self.stop_dictation()
            self.panel.conversation.notice(
                f"The {group} models could not be downloaded. Check your connection and try again."
            )
        elif group == "voice":
            self._start_ears(then=result if result in ("listen", "dictate") else "")
        elif self.settings.gestures_enabled:
            self._start_hands()
        if not self.busy:
            self._rest()

    # Settings

    def _toggle(self, name: str, on: bool) -> None:
        setattr(self.settings, name, on)
        self._apply({name})

    def _turn_off(self, name: str) -> None:
        setattr(self.settings, name, False)
        self._sync_toggles()
        config.save_settings(self.settings)

    def _sync_toggles(self) -> None:
        for toggle, name in (
            (self.panel.wake_toggle, "wake_word_enabled"),
            (self.panel.hands_toggle, "gestures_enabled"),
            (self.panel.voice_toggle, "spoken_replies"),
        ):
            toggle.blockSignals(True)
            toggle.setChecked(getattr(self.settings, name))
            toggle.blockSignals(False)
            toggle.update()

    @Slot(object)
    def _apply(self, names: set[str]) -> None:
        s = self.settings.validated()
        config.save_settings(s)
        self._sync_toggles()
        if names & {"theme", "reduce_motion"}:
            self.panel.reduce_motion = self.panel.lens.reduce_motion = s.reduce_motion
            self.panel.conversation.still = s.reduce_motion
            self.panel.apply_theme(s.theme)
            self.desk.apply_theme(s.theme, s.reduce_motion)
            self.explain.apply(s.reduce_motion)
            if self._browser is not None:
                self._browser.apply_theme(s.theme)
            if self._settings_dialog is not None:
                self._settings_dialog.apply_theme()
        if names & {"hotkey", "point_hotkey"}:
            self._register_hotkeys()
        if names & {"spoken_replies", "voice_engine", "local_voice", "natural_voice", "voice_name"}:
            self._use_voice()
        if "shortcuts" in names:
            self.panel.own_shortcuts = s.shortcuts
        if "look_first" in names:
            self.panel.look_chip.setChecked(s.look_first)
        if names & {"model", "thinking", "use_local"}:
            self._warm()
            card = self.panel.conversation.key_card
            if card is not None and self.ready:
                self._reset_conversation()
        if names & {"wake_word_enabled", "wake_phrase", "wake_sensitivity", "stt_model"}:
            self._listening = False
            if s.wake_word_enabled and not self._paused:
                self._start_ears()
            else:
                self.ears.stop()
        if names & {"gestures_enabled", "camera_index"}:
            self._stop_hands()
            if s.gestures_enabled and not self._paused:
                self._start_hands()
        if not self.busy:
            self._rest()

    def open_settings(self) -> None:
        from apras.ui.settings import SettingsDialog

        if self._settings_dialog is not None:
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return
        try:
            mac.show_qt_plugins()
            voices = sorted({v.name() for v in self.speaker.system.voices()})
        except RuntimeError:
            voices = []
        sources = {supplier: source for supplier, (_, source) in self.keys.items()}
        dialog = SettingsDialog(self.settings, sources, voices, self.panel)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.changed.connect(self._apply)
        dialog.key_submitted.connect(self._check_key)
        dialog.key_removed.connect(self._remove_key)
        dialog.preview_requested.connect(self.preview_voice)
        dialog.destroyed.connect(self._settings_closed)
        self._settings_dialog = dialog
        dialog.show()

    def _settings_closed(self) -> None:
        self._settings_dialog = None

    @Slot(str, str)
    def _check_key(self, supplier: str, key: str) -> None:
        def work() -> None:
            problem = ""
            try:
                check_key(Net(), supplier, key)
            except Failure as exc:
                problem = (
                    "That key was not accepted. Copy it again and paste all of it."
                    if exc.kind == KEY
                    else "The key could not be checked. Look at your connection, then try again."
                )
            except Exception as exc:
                log.warning("Key check failed: %s", type(exc).__name__)
                problem = "The key could not be checked. Try again."
            self.bridge.key_checked.emit(supplier, key, problem)

        threading.Thread(target=work, name="key-check", daemon=True).start()

    @Slot(str, str, str)
    def _on_key_checked(self, supplier: str, key: str, problem: str) -> None:
        card, dialog = self.panel.conversation.key_card, self._settings_dialog
        if problem:
            if dialog is not None:
                dialog.show_key_note(supplier, problem)
            if card is not None:
                card.fail(problem)
            return
        note, source = "Connected. The key is in your system keychain.", "system keychain"
        try:
            config.store_key(supplier, key)
        except Exception as exc:
            log.warning("Keychain write failed: %s", type(exc).__name__)
            source = "this session"
            note = "Connected for now. Add the key to .env to keep it: no keychain was found."
        self.keys = {**self.keys, supplier: (key, source)}
        self._warm()
        if dialog is not None:
            dialog.show_key_note(supplier, note)
        if card is not None:
            self._reset_conversation()
            self.panel.flash_focus()

    @Slot(str)
    def _remove_key(self, supplier: str) -> None:
        try:
            config.delete_key(supplier)
        except Exception as exc:
            log.warning("Keychain delete failed: %s", type(exc).__name__)
        self.keys = config.load_keys()
        if not self.ready and not self.busy:
            self._reset_conversation()

    # Notes and browser

    def _show_notes(self, at: QPoint) -> None:
        menu = QMenu(self.panel)
        header = menu.addAction("Remembered until Apras quits")
        header.setEnabled(False)
        for name, value in self.notes.items():
            shown = value if len(value) < 48 else value[:47] + "…"
            item = menu.addAction(f"{name}: {shown}")
            item.setToolTip("Forget this")
            item.triggered.connect(lambda checked=False, n=name: self._forget(n))
        for name, app in self.shelf.items():
            item = menu.addAction(f"Kept window: {name}" + (f" ({app})" if app else ""))
            item.triggered.connect(lambda checked=False, n=name: self._drop_kept(n))
        menu.addSeparator()
        menu.addAction("Forget everything").triggered.connect(lambda: self._forget(None))
        menu.popup(at)

    def _forget(self, name: str | None) -> None:
        if name is None:
            self.notes.clear()
            self.shelf.clear()
        else:
            self.notes.forget(name)
        self._on_notes()

    def _drop_kept(self, name: str) -> None:
        self.shelf.forget(name)
        self._on_notes()

    def _browser_window(self) -> Any:
        if self._browser is None:
            from apras.ui.browser import Browser

            self._browser = Browser(self.settings.theme, self.settings.search_url)
        return self._browser

    def _show_browser(self) -> None:
        window = self._browser_window()
        window.show()
        window.raise_()
        window.activateWindow()
        window.address.setFocus()

    def quit(self) -> None:
        """From the menu. Closing down for the system or Ctrl+C does not stop to ask."""
        if self.desk.may_quit():
            self.qt.quit()

    @Slot()
    def shutdown(self) -> None:
        self._cancel.set()
        self.stop_dictation()
        self.desk.close()
        if self._bell is not None:
            self._bell.stop()
        self._ack_timer.stop()
        self._clock.stop()
        self.speaker.close()
        self.ears.stop()
        self.hands.stop()
        self.scroll.cancel()
        for name in list(self._hotkeys):
            self._let_key_go(name)
        self.explain.shut()
        if self._browser is not None:
            self._browser.shutdown()
        self.notes.clear()
        self.shelf.clear()
        self.history.clear()
        self.tray.hide()


def _ignore(value: str) -> None:
    return None


def tray_icon() -> QIcon:
    """The closed iris as a template image, so macOS can tint it for the menu bar."""
    import math

    icon = QIcon()
    for size in (18, 36, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(size / 2, size / 2)
        p.scale(size / 2, size / 2)
        color = QColor("#000000" if sys.platform == "darwin" else "#BFE3E8")
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QPainterPath, QPen

        p.setPen(QPen(color, 0.15))
        p.drawEllipse(QPointF(0, 0), 0.84, 0.84)
        p.setPen(QPen(color, 0.12))
        for i in range(6):
            a = i / 6 * 2 * math.pi
            path = QPainterPath(QPointF(math.cos(a) * 0.12, math.sin(a) * 0.12))
            path.quadTo(
                QPointF(math.cos(a + 0.15) * 0.62, math.sin(a + 0.15) * 0.62),
                QPointF(math.cos(a + 0.95) * 0.80, math.sin(a + 0.95) * 0.80),
            )
            p.drawPath(path)
        p.end()
        icon.addPixmap(pixmap)
    icon.setIsMask(sys.platform == "darwin")
    return icon


def app_icon() -> QIcon:
    from PySide6.QtCore import QPointF

    pixmap = QPixmap(512, 512)
    pixmap.fill(Qt.GlobalColor.transparent)
    lens = Lens(148)
    lens.set_state(State.LOOKING)
    lens.settle()
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    lens.render_lens(p, QPointF(256, 250), 218)
    p.end()
    return QIcon(pixmap)


def run() -> int:
    """Start Apras and block until it quits."""
    mac.before_app()
    qt = QApplication(sys.argv[:1])
    mac.after_app()
    QImageWriter.supportedImageFormats()  # finds the image plugins now, while they are visible
    qt.setApplicationName("Apras")
    qt.setQuitOnLastWindowClosed(False)
    load_fonts()
    qt.setWindowIcon(app_icon())
    collector = Collector(qt)
    settings = config.load_settings()
    apras = Apras(qt, settings)
    # Quit cleanly on Ctrl+C or a shutdown. The timer lets Python see signals while Qt is busy.
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: qt.quit())
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(400)
    apras.start()
    QTimer.singleShot(4000, collector.settle)
    return qt.exec()
