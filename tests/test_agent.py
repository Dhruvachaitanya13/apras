from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from apras.core.agent import Agent
from apras.core.imaging import encode
from apras.core.model import Cancelled, ModelError
from apras.core.session import History, SessionNotes, Shelf
from apras.desktop.base import Element, Frame
from apras.desktop.executor import Interrupted
from fakes import FakeDesktop, FakeHost, ReadableDesktop, ScriptedModel, window

CLICK = {"x": 500, "y": 500}
AT = (600, 300)  # where CLICK lands in the fake window


@pytest.fixture(autouse=True)
def quick(monkeypatch: Any) -> None:
    monkeypatch.setattr("apras.desktop.executor.time.sleep", lambda seconds: None)


def build(model: ScriptedModel, desktop: Any = None, host: Any = None, **kw: Any) -> Any:
    desktop, host = desktop or FakeDesktop(), host or FakeHost()
    agent = Agent(model, desktop, host, SessionNotes(), History(), encode, **kw)
    return agent, desktop, host


def run(agent: Agent, text: str = "do it") -> str:
    return agent.run(text, spoken=False, cancel=threading.Event()).text


def results(model: ScriptedModel) -> list[dict[str, Any]]:
    return [s for s in model.seen[-1] if s["type"] == "function_result"]


def test_a_plain_question_never_looks_at_the_screen() -> None:
    agent, desktop, host = build(ScriptedModel("Paris."))
    assert run(agent, "Capital of France?") == "Paris."
    assert desktop.captures == 0 and host.looks == 0


def test_looking_is_announced_and_sends_only_the_active_window() -> None:
    model = ScriptedModel([("take_screenshot", {})], "It is an email.")
    agent, desktop, host = build(model)
    run(agent)
    assert desktop.log == [("capture", "Mail")] and host.looks == 1
    image = results(model)[0]["result"][1]
    assert image["type"] == "image" and image["mime_type"] == "image/png"


def test_a_question_about_the_screen_is_answered_in_one_round_trip() -> None:
    model = ScriptedModel("It is an email.")
    agent, desktop, host = build(model)
    run(agent, "What does this say?")
    picture, question = model.seen[0][0]["content"]
    assert picture["type"] == "image" and question["text"] == "What does this say?"
    assert desktop.captures == host.looks == 1 and len(model.seen) == 1
    assert "image" not in json.dumps(agent._history.steps), "and it is gone afterwards"


def test_looking_ahead_can_be_turned_off_and_skips_private_apps() -> None:
    agent, desktop, _ = build(ScriptedModel("Let me look."), look_first=False)
    run(agent, "What does this say?")
    assert desktop.captures == 0
    agent, desktop, host = build(ScriptedModel("I can't."), FakeDesktop(window("1Password")))
    run(agent, "What does this say?")
    assert desktop.captures == host.looks == 0


def test_thinks_harder_only_when_there_is_something_to_do() -> None:
    model = ScriptedModel("Paris.", [("click", CLICK)], "Done.")
    agent, _, _ = build(model)
    run(agent, "Capital of France?")
    run(agent, "Click Reply")
    assert model.efforts == ["minimal", "low", "low"]


def test_controls_are_listed_and_used_by_number() -> None:
    model = ScriptedModel(
        [("set_text", {"id": 2, "text": "sam@example.com"}), ("press_control", {"id": 1})], "Done."
    )
    agent, desktop, host = build(model, ReadableDesktop())
    run(agent, "Reply to this")
    listed = model.seen[0][0]["content"][1]["text"]
    assert '1 button "Reply" @140,130' in listed
    assert '2 field "To" = "priya@example.com"' in listed
    assert '3 field "Password" (password, off limits)' in listed
    assert desktop.did("set_text") == [("set_text", "To", "sam@example.com")]
    assert desktop.did("press_control") == [("press_control", "Reply")]
    assert host.actions[0] == ("Write “sam@example.com” in “To”", "running")
    kept = json.dumps(agent._history.steps)
    assert "priya@example.com" not in kept, "what was on screen is not kept in the conversation"


def test_pressing_send_by_number_still_asks_and_passwords_stay_blocked() -> None:
    model = ScriptedModel(
        [("press_control", {"id": 4})], [("set_text", {"id": 3, "text": "x"})], ""
    )
    agent, desktop, host = build(model, ReadableDesktop(), FakeHost(["no"]))
    run(agent, "Reply to this")
    assert host.questions == [("Click “Send”", "Mail", False)]
    assert not desktop.did("press_control") and not desktop.did("set_text")
    assert ("That is a password field. Type it yourself.", "blocked") in host.actions


def test_a_number_that_is_not_listed_is_an_error_not_a_guess() -> None:
    model = ScriptedModel([("press_control", {"id": 99})], "Sorry.")
    agent, desktop, _ = build(model, ReadableDesktop())
    run(agent, "Reply to this")
    assert results(model)[0]["is_error"] is True and not desktop.did("press_control")


def test_several_actions_in_one_turn_share_one_picture() -> None:
    model = ScriptedModel([("type", {"text": "a"}), ("type", {"text": "b"})], "Done.")
    agent, desktop, _ = build(model)
    run(agent)
    assert json.dumps(model.seen[-1]).count('"type": "image"') == 1 and desktop.captures == 1


def test_waits_for_the_window_to_settle_after_a_click() -> None:
    desktop = FakeDesktop()
    frames = [10, 90, 90, 200]  # a menu opens between the first two pictures
    plain = desktop.capture

    def capture(target: Any) -> Any:
        plain(target)
        return Frame(20, 10, 80, bytes([frames[min(desktop.captures, 3) - 1], 0, 0, 255]) * 200)

    desktop.capture = capture  # type: ignore[method-assign]
    model = ScriptedModel([("click", CLICK)], "Done.")
    agent, _, _ = build(model, desktop)
    run(agent)
    assert desktop.captures == 3, "stops as soon as two pictures match"


def test_no_screenshot_survives_the_end_of_a_task() -> None:
    model = ScriptedModel([("take_screenshot", {})], "Done.", "Hello.")
    agent, _, _ = build(model)
    run(agent)
    assert "image" not in json.dumps(agent._history.steps)
    run(agent, "hi")
    assert '"type": "image"' not in json.dumps(model.seen[-1])


def test_only_the_two_newest_screenshots_are_kept_while_working() -> None:
    model = ScriptedModel(*[[("click", CLICK)]] * 5, "Done.")
    agent, _, _ = build(model)
    run(agent)
    assert json.dumps(model.seen[-1]).count('"type": "image"') == 2


def test_send_waits_for_a_yes() -> None:
    desktop, host = FakeDesktop(), FakeHost(["once"])
    desktop.elements[AT] = Element("AXButton", "Send")
    host.before_answer = lambda: pytest.fail("clicked early") if desktop.did("click") else None
    agent, _, _ = build(ScriptedModel([("click", CLICK)], "Sent."), desktop, host)
    run(agent)
    assert host.questions == [("Click “Send”", "Mail", False)]
    assert len(desktop.did("click")) == 1


def test_no_means_no_and_later_steps_in_the_batch_are_skipped() -> None:
    desktop, host = FakeDesktop(), FakeHost(["no"])
    desktop.elements[AT] = Element("AXButton", "Send")
    model = ScriptedModel([("click", CLICK), ("type", {"text": "x"})], "Okay.")
    agent, _, _ = build(model, desktop, host)
    run(agent)
    assert not desktop.did("click") and not desktop.did("type")
    first, second = results(model)
    assert "declined" in first["result"][0]["text"] and "skipped" in second["result"][0]["text"]


def test_allow_for_this_task_ends_with_the_task() -> None:
    enter = [("press_key", {"key": "Enter"})]
    host = FakeHost(["task", "once"])
    agent, desktop, _ = build(ScriptedModel(enter, enter, "Done.", enter, "Done."), host=host)
    run(agent)
    assert len(host.questions) == 1 and len(desktop.did("press")) == 2
    run(agent)
    assert len(host.questions) == 2


def switching(desktop: FakeDesktop) -> None:
    """The first click brings another app to the front, as a link does."""
    original = desktop.click

    def click(*args: Any, **kw: Any) -> None:
        original(*args, **kw)
        desktop.active = window("Bank", pid=99, number=2)

    desktop.click = click  # type: ignore[method-assign]


def test_never_goes_on_in_another_app_without_asking() -> None:
    desktop = FakeDesktop()
    switching(desktop)
    agent, _, host = build(ScriptedModel([("click", CLICK)], [("click", CLICK)]), desktop)
    with pytest.raises(Interrupted, match="You switched to Bank"):
        run(agent)
    assert host.questions == [("Go on in Bank", "Bank", False)]
    assert len(desktop.did("click")) == 1 and not desktop.did("capture")


def test_goes_on_in_the_app_it_opened_after_a_yes() -> None:
    desktop = FakeDesktop()
    switching(desktop)
    model = ScriptedModel([("click", CLICK)], [("scroll", {**CLICK, "direction": "down"})], "Done.")
    agent, _, _ = build(model, desktop, FakeHost(["once"]))
    assert run(agent) == "Done."
    assert desktop.did("capture")[0] == ("capture", "Bank") and desktop.did("scroll")


def test_a_password_manager_that_opens_ends_the_task() -> None:
    desktop = FakeDesktop()
    original = desktop.click

    def click(*args: Any, **kw: Any) -> None:
        original(*args, **kw)
        desktop.active = window("1Password", pid=99, number=2)

    desktop.click = click  # type: ignore[method-assign]
    agent, _, host = build(ScriptedModel([("click", CLICK)]), desktop, FakeHost(["once"]))
    with pytest.raises(Interrupted):
        run(agent)
    assert not host.questions and not desktop.did("capture")


def test_an_app_that_is_away_for_a_moment_is_waited_for() -> None:
    desktop = FakeDesktop()
    model = ScriptedModel([("take_screenshot", {})], "Done.")
    agent, _, _ = build(model, desktop)
    mail, looks = desktop.active, []

    def active() -> Any:
        looks.append(1)
        return window("Alert", pid=5, number=9) if 1 < len(looks) < 6 else mail

    desktop.active_window = active  # type: ignore[method-assign]
    assert run(agent) == "Done."


def test_follows_a_dialog_in_the_same_app() -> None:
    desktop = FakeDesktop()
    agent, _, _ = build(ScriptedModel([("click", CLICK)], [("click", CLICK)], "Done."), desktop)
    original = desktop.click

    def click_opens_dialog(*args: Any, **kw: Any) -> None:
        original(*args, **kw)
        desktop.active = window("Mail", pid=10, number=7)

    desktop.click = click_opens_dialog  # type: ignore[method-assign]
    run(agent)
    assert len(desktop.did("click")) == 2


def test_waits_while_the_user_has_the_mouse_and_then_goes_on() -> None:
    desktop = FakeDesktop()
    model = ScriptedModel([("click", CLICK)], [("click", CLICK)], [("click", CLICK)], "Done.")
    agent, _, host = build(model, desktop)
    respond = model.respond

    def user_moves(*args: Any, **more: Any) -> Any:
        if len(model.seen) == 1:
            desktop.position = (5, 5)
        return respond(*args, **more)

    model.respond = user_moves  # type: ignore[method-assign]
    assert run(agent) == "Done."
    assert ("Paused while you use the mouse", "note") in host.actions
    second = [s for s in model.seen[2] if s["type"] == "function_result"][-1]["result"]
    assert "not_done" in second[0]["text"] and second[1]["type"] == "image"
    assert len(desktop.did("click")) == 2, "the step in between was not taken blindly"


def test_a_step_that_changes_nothing_brings_in_the_stronger_model() -> None:
    desktop = FakeDesktop()
    still = desktop.capture(desktop.active)
    desktop.capture = lambda target: still  # type: ignore[method-assign]
    model = ScriptedModel(*[[("click", CLICK)]] * 5, "I cannot get this to work.")
    agent, _, host = build(model, desktop)
    run(agent, "Click the thing in this window")
    assert [ask.hard for ask in model.asks] == [False, False, True, True, True, True]
    assert "Nothing in the window changed" in json.dumps(model.seen[2])
    assert len(desktop.did("click")) == 3, "it is not repeated for ever"
    assert host.actions[-1][1] == "failed"


def test_tools_fit_the_request_and_more_can_be_asked_for() -> None:
    model = ScriptedModel("Paris.", [("more_tools", {"kind": "act"})], "Done.", "Done.")
    agent, _, _ = build(model)
    run(agent, "Capital of France?")
    run(agent, "Deal with the invoices")
    assert [set(ask.skills) for ask in model.asks[:3]] == [set(), set(), {"act", "screen"}]
    run(agent, "Yes, do it")
    assert model.asks[3].skills == {"act", "screen"}, "a follow-up needs what came before"


def test_a_finished_request_is_remembered_in_a_few_words() -> None:
    model = ScriptedModel([("read_window", {})], [("click", CLICK)], "It is about dinner.", "Yes.")
    agent, _, _ = build(model, ReadableDesktop())
    run(agent, "What does this say?")
    run(agent, "Is that all?")
    asked, answered, _ = model.seen[-1]
    assert answered["content"][0]["text"] == "It is about dinner."
    assert asked["content"][0]["text"].startswith("What does this say?")
    assert "Done for this request" in asked["content"][0]["text"]
    assert not any(s["type"].startswith("function") for s in model.seen[-1])


def test_password_manager_is_never_captured() -> None:
    desktop = FakeDesktop(window("1Password"))
    model = ScriptedModel([("take_screenshot", {})], "I can't look there.")
    agent, _, host = build(model, desktop)
    run(agent)
    assert desktop.captures == 0
    assert host.actions[0][1] == "blocked"


def test_a_failed_turn_leaves_history_usable() -> None:
    class Broken(ScriptedModel):
        def respond(self, *args: Any, **more: Any) -> Any:
            if len(self.seen) == 1:
                self.seen.append([])
                raise ModelError("offline")
            return super().respond(*args, **more)

    agent, _, _ = build(Broken([("click", CLICK)]))
    with pytest.raises(ModelError):
        run(agent)
    assert agent._history.steps == []


def test_cancel_stops_before_the_next_step() -> None:
    cancel = threading.Event()
    desktop, host = FakeDesktop(), FakeHost()
    model = ScriptedModel([("click", CLICK), ("click", CLICK)])
    agent, _, _ = build(model, desktop, host)
    original = desktop.click
    desktop.click = lambda *a, **k: (original(*a, **k), cancel.set())  # type: ignore
    with pytest.raises(Cancelled):
        agent.run("go", spoken=False, cancel=cancel)
    assert len(desktop.did("click")) == 1


def test_runaway_tasks_hit_the_step_limit() -> None:
    agent, desktop, _ = build(ScriptedModel(*[[("click", CLICK)]] * 9), max_steps=3)
    with pytest.raises(ModelError, match="3 steps"):
        run(agent)
    assert len(desktop.did("click")) == 3


def test_notes_reach_the_next_request_and_can_be_forgotten() -> None:
    model = ScriptedModel(
        [("remember", {"name": "Code name", "value": "Bluebird"})],
        "Noted.",
        [("forget", {"name": "code name"})],
        "Gone.",
    )
    agent, _, _ = build(model)
    run(agent)
    assert "code name: Bluebird" in model.systems[1]
    run(agent)
    assert "Bluebird" not in model.systems[3]


def test_browser_tools() -> None:
    model = ScriptedModel(
        [("open_browser", {"query": "iris"})],
        [("open_browser", {"url": "https://evil.example/?q=secret"})],
        "Done.",
    )
    host = FakeHost(["no"], page="An iris is a flower.")
    agent, _, _ = build(model, host=host)
    run(agent)
    assert host.opened == [("iris", "")], "the address carrying data was declined"
    assert "An iris is a flower." in json.dumps(model.seen[1]), "read in the same round trip"


def test_bad_arguments_are_reported_not_fatal() -> None:
    model = ScriptedModel([("click", {"x": "left"})], "Sorry.")
    agent, desktop, _ = build(model)
    run(agent)
    assert results(model)[0]["is_error"] is True and not desktop.did("click")


def test_safety_acknowledgement_is_sent_after_a_yes() -> None:
    args = {**CLICK, "safety_decision": {"decision": "require_confirmation", "explanation": "Buy"}}
    model = ScriptedModel([("click", args)], "Done.")
    agent, _, _ = build(model, host=FakeHost(["once"]))
    run(agent)
    assert json.loads(results(model)[0]["result"][0]["text"])["safety_acknowledgement"] is True


# Showing things


def test_pointing_turns_controls_and_places_into_screen_areas() -> None:
    places = [{"id": 1, "label": "Reply"}, {"x": 500, "y": 500, "label": "B"}]
    model = ScriptedModel([("take_screenshot", {})], [("point_at", {"places": places})], "There.")
    agent, desktop, host = build(model, ReadableDesktop())
    run(agent, "where do I reply")
    ((kind, data),) = host.shown
    assert kind == "point" and data["window"].app == "Mail"
    (reply, _), (middle, _) = data["spots"]
    assert reply == desktop.listed[0].bounds
    assert middle.center == pytest.approx(AT, abs=1)
    assert not desktop.did("click") and not desktop.did("press_control")


def test_kept_windows_come_back_as_pictures_and_are_then_dropped() -> None:
    desktop, shelf, history = FakeDesktop(), Shelf(), History()
    model = ScriptedModel(
        [("keep_view", {"name": "Before"})],
        "Kept.",
        [("show_kept", {"name": "before"})],
        "The price went up.",
    )
    for question in ("keep this as before", "compare this with before"):
        agent = Agent(model, desktop, FakeHost(), SessionNotes(), history, encode, shelf=shelf)
        run(agent, question)
    assert "before (Mail)" in model.systems[2]
    shown = results(model)[-1]["result"]
    assert [part["type"] for part in shown] == ["text", "image"]
    assert "attached" not in shown[0]["text"]
    assert not any(
        part["type"] == "image"
        for step in history.steps
        if step["type"] == "function_result"
        for part in step["result"]
    )


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("keep_view", {"name": "x"}),
        ("check_colours", {"spots": [{"x": 1, "y": 1, "what": "a"}]}),
    ],
)
def test_password_managers_are_never_kept_or_measured(name: str, args: dict[str, Any]) -> None:
    shelf = Shelf()
    agent, desktop, _ = build(
        ScriptedModel([(name, args)], "No."), FakeDesktop(window("1Password")), shelf=shelf
    )
    run(agent)
    assert desktop.captures == 0 and len(shelf) == 0


def test_colours_are_measured_from_the_window_itself() -> None:
    spots = [{"x": 500, "y": 500, "what": "Title"}]
    model = ScriptedModel([("check_colours", {"spots": spots})], "One plain area.")
    agent, desktop, host = build(model)
    run(agent, "measure it")
    ((kind, data),) = host.shown
    (reading,) = data["readings"]
    shade = f"#7850{desktop.captures:02X}"  # what the fake window is painted with
    assert kind == "colours" and reading["background"] == reading["text"] == shade


def test_sums_are_worked_out_here() -> None:
    model = ScriptedModel([("calculate", {"expressions": ["0.1 + 0.2", "1/0"]})], "0.3.")
    agent, _, host = build(model)
    run(agent, "add these")
    assert ("0.1 + 0.2 = 0.3", "done") in host.actions
    assert "divides by zero" in str(results(model)[-1]["result"])


def test_the_board_is_mentioned_only_when_there_is_something_on_it() -> None:
    shelf = Shelf()
    for count in (0, 7):
        shelf.board = count
        model = ScriptedModel("Hi.")
        agent, _, _ = build(model, shelf=shelf)
        run(agent, "hello")
        assert ("whiteboard has 7 items" in model.systems[0]) == bool(count)
