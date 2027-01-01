from __future__ import annotations

from typing import Any

import pytest

from apras.config import Settings
from apras.ui.lens import POSES, Lens, State
from conftest import wait_for
from fakes import FakeDesktop, window


@pytest.fixture
def app(qt: Any, monkeypatch: Any) -> Any:
    from apras.app import Apras

    monkeypatch.setattr(Apras, "_download", lambda self, *args: None)
    # Tests must not claim a real shortcut.
    monkeypatch.setattr(Apras, "_hold_key", lambda self, *args, **more: True)
    app = Apras(qt, Settings(reduce_motion=True), FakeDesktop())
    app.start()
    wait_for(qt, lambda: app.panel.expanded, 2)
    yield app
    app.shutdown()
    app.panel.close()


def settle(qt: Any, seconds: float = 0.25) -> None:
    wait_for(qt, lambda: False, seconds)


def steady(qt: Any, value: Any, seconds: float = 0.3) -> Any:
    """What `value()` comes to rest at. A slow computer needs longer to lay a window out."""
    for _ in range(40):
        before = value()
        if not wait_for(qt, lambda before=before: value() != before, seconds):
            return before
    raise AssertionError("it never came to rest")


def test_the_iris_opens_only_when_apras_can_see(qt: Any) -> None:
    for state, pose in POSES.items():
        sees = state in (State.LOOKING, State.ACTING)
        assert (pose.aperture > 0) == sees, state


def test_the_lens_stops_animating_at_rest(qt: Any) -> None:
    lens = Lens()
    lens.show()
    lens.set_state(State.LOOKING)
    assert lens._timer.isActive()
    lens.set_state(State.REST)
    assert wait_for(qt, lambda: not lens._timer.isActive(), 5), "a resting lens must cost no CPU"
    assert lens._aperture < 0.01
    lens.close()


def test_first_run_asks_for_a_key_and_does_not_start_a_task(app: Any) -> None:
    assert app.panel.conversation.key_card is not None
    app.ask("hello")
    assert not app.busy


def test_status_names_the_window_in_front(qt: Any, app: Any) -> None:
    app._refresh_front()
    assert app.panel.status.text() == "Not looking"
    assert app.panel.look_chip.text() == "Mail" and not app.panel.look_chip._private
    app.desktop.active = window("1Password")
    app._refresh_front()
    assert app.panel.detail.text() == "1Password is off limits to Apras"


def test_pause_stops_every_sensor(app: Any) -> None:
    stopped = []
    app.ears.stop = lambda: stopped.append("ears")
    app.hands.stop = lambda: stopped.append("hands")
    app.toggle_pause()
    assert stopped == ["ears", "hands"] and app.panel.status.text() == "Paused"
    app.toggle_pause()
    assert app.panel.status.text() == "Not looking"


def test_new_conversation_forgets_everything(app: Any) -> None:
    app.notes.remember("a", "b")
    app.history.add_user("hi")
    app._on_notes()
    assert app.panel.notes_button.isVisibleTo(app.panel.body)
    app.new_conversation()
    assert not app.notes.items() and not app.history.steps
    assert not app.panel.notes_button.isVisibleTo(app.panel.body)


def test_losing_the_camera_turns_the_switch_off(app: Any) -> None:
    app.settings.gestures_enabled = True
    app._sync_toggles()
    app._on_hands(("no-camera",))
    assert not app.settings.gestures_enabled and not app.panel.hands_toggle.isChecked()


def test_gesture_scrolling_goes_to_the_active_window(app: Any) -> None:
    app._on_hands(("grab", 0.0))
    assert app.desktop.position == app.desktop.active.bounds.center
    app._on_hands(("drag", 0.1))
    ((_, dx, dy),) = app.desktop.did("scroll")
    assert dx == 0 and dy < 0, "hand down moves the page down, which reveals what is above"
    app._on_hands(("release", 0.0))
    app._on_hands(("drag", 0.1))
    assert len(app.desktop.did("scroll")) == 1


def test_confirmation_card_answers_once(qt: Any, app: Any) -> None:
    from concurrent.futures import Future

    future: Future[str] = Future()
    app._on_confirm("Click “Send”", "Mail", False, future)
    assert app.panel.lens.state is State.ASKING
    app._ask_card.yes.click()
    assert future.result(1) == "once" and app._ask_card is None


def test_panel_stays_on_screen_and_the_lens_does_not_jump(qt: Any, app: Any) -> None:
    app.panel.collapse()
    before = app.panel.screen_centre()
    app.panel.expand()
    area = app.panel.screen().availableGeometry()
    moved = app.panel.screen_centre() - before
    assert area.contains(app.panel.screen_centre().toPoint())
    if area.width() > 600 and area.height() > 800:
        assert moved.manhattanLength() < 3


def test_dragging_moves_the_lens_with_the_pointer(qt: Any, app: Any) -> None:
    from PySide6.QtCore import QPointF

    app.panel.collapse()
    app.panel._apply_geometry(QPointF(400, 400))
    for _ in range(10):
        app.panel._drag(QPointF(12.4, -3.3))
    app.panel._drop()
    assert (app.panel.screen_centre() - QPointF(524, 367)).manhattanLength() < 1


def test_settings_apply_as_they_change(qt: Any, app: Any) -> None:
    app.open_settings()
    dialog = app._settings_dialog
    dialog._set("theme", "light")
    assert app.panel.theme.name == "light"
    dialog._set("confirm", "every")
    from apras.config import load_settings

    assert load_settings().confirm == "every"
    dialog.close()
    assert wait_for(qt, lambda: app._settings_dialog is None, 3)


def test_the_panel_is_as_tall_as_what_it_holds(qt: Any, app: Any) -> None:
    from apras.ui.panel import LOWEST, TALLEST

    app.keys = {"google": ("k", "this session")}
    app.new_conversation()
    short, before = steady(qt, lambda: app.panel._height), app.panel.screen_centre()
    app.panel.conversation.ask("Hi")
    app.panel.conversation.add_text("A line of text.\n\n" * 9)
    assert LOWEST <= short < steady(qt, lambda: app.panel._height) <= TALLEST
    assert (app.panel.screen_centre() - before).manhattanLength() < 1, "the lens stays put"
    app.new_conversation()
    assert steady(qt, lambda: app.panel._height) == short


def test_opening_suggestions_follow_the_app_in_front(qt: Any, app: Any) -> None:
    from apras.ui.conversation import Starter

    app.keys = {"google": ("k", "this session")}
    app.new_conversation()

    def offered() -> list[str]:
        return [b.text() for b in app.panel.conversation.widget().findChildren(Starter)]

    app._refresh_front()
    assert "Draft a reply to this" in offered()
    app.desktop.active = window("Visual Studio Code")
    app._refresh_front()
    settle(qt)
    assert "Explain this error" in offered() and "Draft a reply to this" not in offered()


def test_finished_steps_fold_into_one_line_unless_something_failed(qt: Any) -> None:
    from apras.ui.conversation import Conversation, Steps
    from apras.ui.theme import NIGHT

    view = Conversation(NIGHT)
    for state in ("done", "failed"):
        view.clear()
        view.ask("Fill this in")
        for number in range(4):
            view.add_action(f"Step {number}", "running")
            view.add_action(f"Step {number}", "done" if number < 3 else state)
        view.add_text("Done.")
        view.finish()
        (steps,) = view.widget().findChildren(Steps)
        hidden = [line for line in steps.lines if line.isHidden()]
        assert len(steps.lines) == 4 and len(hidden) == (4 if state == "done" else 0)


def test_copying_an_answer(qt: Any) -> None:
    from PySide6.QtGui import QGuiApplication

    from apras.ui.conversation import Reply
    from apras.ui.theme import NIGHT

    reply = Reply(NIGHT)
    reply.answer.set_text("Bring **cash**.")
    reply._copy.click()
    assert QGuiApplication.clipboard().text() == "Bring **cash**."


def test_every_settings_page_opens(app: Any) -> None:
    app.open_settings()
    dialog = app._settings_dialog
    titles = [button.text() for button in dialog._tabs.buttons()]
    assert titles == ["Models", "Listening", "Voice", "Hands", "Actions", "Shortcuts", "Appearance"]
    for index, title in enumerate(titles):
        dialog.show_page(title)
        assert dialog._pages.currentIndex() == index
    dialog.close()


# The whole app against a local Gemini


@pytest.fixture
def talking(qt: Any, app: Any, monkeypatch: Any) -> Any:
    """The app with spoken replies on, a voice that only takes notes, and no real microphone."""
    from apras.voice.speaker import SystemVoice
    from test_voice import Echo, Tape

    Tape.made = []
    engine = Echo()
    monkeypatch.setattr("apras.voice.lines.Lines.prepare", lambda self: None)
    app.speaker._system = SystemVoice(engine="mock")
    app.speaker.make_player = Tape
    app._engine = lambda: engine
    app._start_ears = lambda then="": None
    app.keys = {"google": ("k", "this session")}
    app.settings.spoken_replies = app.settings.wake_word_enabled = True
    app._use_voice()
    app.engine = engine
    return app


def answer_with(app: Any, server: Any) -> None:
    from apras.core.router import Router

    router = Router({"google": "k"}, bases={"google": server.url})
    app._models = lambda: router


def test_a_spoken_question_gets_a_spoken_answer_then_the_microphone(qt: Any, talking: Any) -> None:
    from fake_gemini import FakeGemini, text

    listened: list[bool] = []
    talking.dictate = lambda: listened.append(True)
    with FakeGemini([text("They want a time. Pick one by Friday.")]) as server:
        answer_with(talking, server)
        talking._on_ears(("heard", "What does this say?"))
        assert wait_for(qt, lambda: bool(listened), 8)
    assert talking.engine.asked == ["They want a time.", "Pick one by Friday."]
    assert "spoken aloud" in server.requests[0]["system_instruction"]
    assert server.requests[0]["input"][0]["content"][0]["type"] == "image"
    assert talking.panel.status.text() == "Not looking" and not talking.speaker.busy


def test_typing_never_opens_the_microphone_afterwards(qt: Any, talking: Any) -> None:
    from fake_gemini import FakeGemini, text

    listened: list[bool] = []
    talking.dictate = lambda: listened.append(True)
    with FakeGemini([text("Paris.")]) as server:
        answer_with(talking, server)
        talking.ask("Capital of France?")
        assert wait_for(qt, lambda: not talking.busy and not talking.speaker.busy, 8)
        settle(qt)
    assert not listened


def test_silence_ends_the_back_and_forth(qt: Any, talking: Any) -> None:
    listened: list[bool] = []
    talking.dictate = lambda: listened.append(True)
    talking._by_voice = True
    talking._on_ears(("nothing",))
    talking._on_spoken()
    assert not listened


def test_listening_shows_the_microphone_level_in_place_of_the_text_box(qt: Any, app: Any) -> None:
    app._on_ears(("listening",))
    app._on_ears(("level", 0.5))
    assert app.panel.wave.isVisible() and not app.panel.composer.isVisible()
    assert app.panel.send_button.accessibleName() == "Stop"
    app.panel.send_button.click()
    assert app.panel.composer.isVisible() and not app.panel.wave.isVisible()
    assert app.panel.send_button.accessibleName() == "Speak"


# When things go wrong, and what is offered


def test_running_out_offers_the_settings(qt: Any, app: Any) -> None:
    from apras.core.router import GEMINI
    from apras.ui.conversation import Problem
    from fake_gemini import FakeGemini, used_up

    app.keys = {"google": ("k", "this session")}
    opened: list[bool] = []
    app.panel.conversation.settings.connect(lambda: opened.append(True))
    app.open_settings = lambda: None
    with FakeGemini(models={b.id: used_up() for b in GEMINI}) as server:
        answer_with(app, server)
        app.ask("Capital of France?")
        assert wait_for(qt, lambda: not app.busy, 8)
    (card,) = app.panel.conversation.findChildren(Problem)
    assert "used up on every model" in card._line._label.text()
    card.button.click()
    assert opened == [True]


def test_try_again_asks_the_same_question(qt: Any, app: Any, monkeypatch: Any) -> None:
    from apras.core import router
    from apras.ui.conversation import Problem
    from fake_gemini import FakeGemini, text

    monkeypatch.setattr(router, "LONGEST_WAIT", 0.0)
    app.keys = {"google": ("k", "this session")}
    with FakeGemini(models={b.id: 503 for b in router.GEMINI}) as server:
        answer_with(app, server)
        app.ask("Capital of France?")
        assert wait_for(qt, lambda: not app.busy, 8)
        server.models = {b.id: text("Paris.") for b in router.GEMINI}
        for state in app._models()._states.values():
            state.rests_until = 0.0
        before = len(server.requests)
        app.panel.conversation.findChildren(Problem)[0].button.click()
        assert wait_for(qt, lambda: len(server.requests) > before and not app.busy, 8)
    settle(qt)
    assert not app.panel.conversation.findChildren(Problem)
    assert server.requests[-1]["input"][-1]["content"][-1]["text"] == "Capital of France?"
    assert app.panel.conversation._reply._about.text().startswith("Flash-Lite, 0.")


def test_a_switch_between_models_is_shown_while_waiting(qt: Any, app: Any) -> None:
    from apras.core.router import GEMINI, Router
    from fake_gemini import FakeGemini, slow, text

    app.keys = {"google": ("k", "this session")}
    models = {GEMINI[0].id: slow(6, text("Late")), GEMINI[1].id: slow(1, text("Here"))}
    with FakeGemini(models=models) as server:
        router = Router({"google": "k"}, bases={"google": server.url})
        router.notify = app.bridge.status.emit
        router._patience = lambda brain, seen: 0.3 if brain is GEMINI[0] else 9.0  # type: ignore[method-assign]
        app._models = lambda: router
        app.ask("Capital of France?")
        seen = "Flash-Lite is slow, asking Flash-Lite 3.1"
        assert wait_for(qt, lambda: app.panel.detail.text() == seen, 3)
        assert wait_for(qt, lambda: not app.busy, 8)


def test_stopping_is_shown_at_once(qt: Any, app: Any) -> None:
    from apras.core.router import GEMINI
    from fake_gemini import FakeGemini, slow, text

    app.keys = {"google": ("k", "this session")}
    with FakeGemini(models={b.id: slow(9, text("Late")) for b in GEMINI}) as server:
        answer_with(app, server)
        app.ask("Capital of France?")
        settle(qt)
        app.stop()
        assert app.panel.status.text() == "Stopping"
        assert wait_for(qt, lambda: not app.busy, 1), "nobody waits for a model they stopped"


def test_the_time_sums_and_timers_need_no_key_and_no_network(qt: Any, app: Any) -> None:
    app._models = lambda: 1 / 0
    app.ask("what's 15% of 240?")
    assert not app.busy and app.panel.conversation._reply.answer.text == "15% of 240 = 36"
    app.ask("set a timer for 10 minutes")
    assert [round(t.left) for t in app.desk.timers] == [600]
    assert len(app.history.steps) == 4, "a follow-up can build on them"


def test_a_second_key_is_checked_and_used(qt: Any, app: Any, monkeypatch: Any) -> None:
    from apras import app as apras_app
    from apras.core.net import KEY, Failure

    stored: list[tuple[str, str]] = []
    monkeypatch.setattr("apras.config.store_key", lambda *pair: stored.append(pair))

    def check(net: Any, supplier: str, key: str) -> None:
        if key != "good":
            raise Failure(KEY)

    monkeypatch.setattr(apras_app, "check_key", check)
    app._warm = lambda: None
    app.open_settings()
    dialog = app._settings_dialog
    for typed, said in (("bad", "not accepted"), ("good", "Connected")):
        dialog.key_fields["groq"].setText(typed)
        dialog.key_fields["groq"].returnPressed.emit()
        note = dialog._key_notes["groq"]
        assert wait_for(qt, lambda note=note, said=said: said in note.text(), 3)
    assert stored == [("groq", "good")]
    assert [b.supplier for b in app._models().lineup()] == ["groq"]
    dialog.close()
