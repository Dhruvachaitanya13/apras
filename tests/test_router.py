"""Asking models over real HTTP, with everything that can go wrong going wrong."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any

import pytest

from apras.core import net, router
from apras.core.brains import GEMINI, check_key, messages
from apras.core.model import Ask, Cancelled, ModelError, Reply
from apras.core.net import Failure, Net, read_failure
from apras.core.router import Router
from apras.core.session import transcript
from fake_gemini import FakeGemini, Fault, call, limited, slow, text, used_up

HELLO = [{"type": "user_input", "content": [{"type": "text", "text": "hi"}]}]
QUICK, SECOND, GEMMA, HELIUM = (b.id for b in GEMINI[:4])
PICTURE = {"type": "image", "mime_type": "image/png", "data": "AAAA"}


def build(server: FakeGemini, keys: dict[str, str] | None = None, **kw: Any) -> Router:
    bases = {"google": server.url, "groq": server.url, "cerebras": server.url, "local": server.url}
    return Router(keys or {"google": "secret-key"}, bases=bases, **kw)


def ask(r: Router, history: Any = None, on_text: Any = lambda t: None, **kw: Any) -> Reply:
    question = Ask(history=list(history or HELLO), system="system", **kw)
    return r.respond(question, on_text, threading.Event())


@pytest.fixture(autouse=True)
def brisk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorter patience, so that slow servers can be tested quickly."""
    brains = tuple(
        type(b)(**{**{f: getattr(b, f) for f in b.__dataclass_fields__}, "patience": 0.25})
        for b in GEMINI
    )
    monkeypatch.setattr(router, "GEMINI", brains)


# What is sent


def test_a_request_is_stateless_and_guarded() -> None:
    with FakeGemini([text("Hello")]) as server:
        ask(build(server), skills=frozenset(("act",)))
    request = server.requests[0]
    assert server.paths == ["/v1/interactions"] and request["model"] == QUICK
    assert request["store"] is False and "previous_interaction_id" not in request
    computer = request["tools"][0]
    assert computer["type"] == "computer_use" and computer["environment"] == "desktop"
    assert computer["enable_prompt_injection_detection"] is True
    assert "secret-key" not in str(request), "the key travels in a header, not the body"
    assert server.headers[0]["x-goog-api-key"] == "secret-key"


def test_a_plain_question_carries_few_tools() -> None:
    with FakeGemini([text("Hi"), text("Hi")]) as server:
        r = build(server)
        ask(r)
        ask(r, skills=frozenset(("act", "screen", "show")), controls=True)
    small, large = (len(json.dumps(q["tools"])) for q in server.requests)
    assert small * 2.5 < large
    names = {t.get("name") for t in server.requests[0]["tools"]}
    assert "more_tools" in names and not names & {"press_control", "draw_on_board"}


@pytest.mark.parametrize(
    ("model", "effort", "sent"),
    [
        ("gemini-3.5-flash-lite", "minimal", "minimal"),
        ("gemini-3.5-flash-lite", "low", "low"),
        ("gemini-4-neon", "minimal", "low"),
        ("gemma-4-26b-a4b-it", "low", "minimal"),
    ],
)
def test_each_model_gets_a_thinking_level_it_has(model: str, effort: str, sent: str) -> None:
    with FakeGemini([text("Hi")]) as server:
        ask(build(server, model=model), effort=effort)
    assert server.requests[0]["generation_config"]["thinking_level"] == sent


def test_models_without_computer_use_get_the_same_actions_as_functions() -> None:
    with FakeGemini([text("Hi")]) as server:
        ask(build(server, model=GEMMA), skills=frozenset(("act",)))
    names = [t.get("name") for t in server.requests[0]["tools"]]
    assert {"click", "type", "hotkey", "scroll", "take_screenshot"} <= set(names)
    assert all(t["type"] == "function" for t in server.requests[0]["tools"])


def rest() -> None:
    """Wait until no request is being finished in the background.

    An answer is handed over before the last bytes of its connection are read.
    """
    for thread in threading.enumerate():
        if thread.name.startswith(("warm-", "ask-")):
            thread.join(5)


def test_one_connection_serves_every_question() -> None:
    with FakeGemini([text("One"), text("Two"), text("Three")]) as server:
        r = build(server)
        r.warm()
        r.warm()
        rest()
        assert len(server.lookups) == 1, "getting ready twice costs nothing"
        for _ in range(3):
            ask(r)
            rest()
        assert server.connections == 1


def test_after_sleep_a_new_connection_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeGemini([text("One"), text("Two")]) as server:
        r = build(server)
        ask(r)
        awake = time.time
        monkeypatch.setattr(net.time, "time", lambda: awake() + 3600)
        ask(r)
        assert server.connections == 2


# Reading answers


def test_text_streams_in_order() -> None:
    parts: list[str] = []
    with FakeGemini([text("Hello there")]) as server:
        reply = ask(build(server), on_text=parts.append)
    assert "".join(parts) == reply.text == "Hello there" and len(parts) == 2
    assert reply.by == "Flash-Lite" and 0 <= reply.waited < 2


def test_model_steps_round_trip_with_their_signature() -> None:
    with FakeGemini([text("One", signature="c2lnbmF0dXJl"), text("Two")]) as server:
        r = build(server)
        first = ask(r)
        ask(r, [*HELLO, *first.steps, *HELLO])
    thought, answer = server.requests[1]["input"][1:3]
    assert thought == {"type": "thought", "signature": "c2lnbmF0dXJl"}
    assert answer["content"][0]["text"] == "One" and "_by" not in answer


def test_function_calls_are_assembled_from_deltas() -> None:
    with FakeGemini([call("click", {"x": 5, "y": 6, "intent": "Open"})]) as server:
        reply = ask(build(server))
    assert reply.calls[0].name == "click" and reply.calls[0].arguments["x"] == 5


# When a model fails, the next one answers


@pytest.mark.parametrize(
    "trouble",
    [
        limited(), used_up(), limited(value="0"), 404, 500, 503,
        Fault(0), Fault(events=[]), Fault(events=text("Half"), drop_after=1),
        Fault(events=[{"event_type": "error", "error": {"code": "rate_limit_exceeded"}}]),
    ],
)  # fmt: skip
def test_the_next_model_answers_at_once(trouble: Any) -> None:
    began = time.monotonic()
    with FakeGemini(models={QUICK: trouble, SECOND: text("From the second")}) as server:
        reply = ask(build(server))
    assert reply.text == "From the second" and reply.by == "Flash-Lite 3.1"
    assert time.monotonic() - began < 1.0


def test_a_model_that_is_used_up_is_not_asked_again() -> None:
    with FakeGemini(models={QUICK: used_up(), SECOND: text("Hi")}) as server:
        r = build(server)
        for _ in range(4):
            ask(r)
    assert server.asked().count(QUICK) == 1 and server.asked().count(SECOND) == 4


def test_a_silent_model_gets_company_and_the_first_to_start_wins() -> None:
    began = time.monotonic()
    notes: list[str] = []
    with FakeGemini(models={QUICK: slow(5, text("Late")), SECOND: text("Early")}) as server:
        r = build(server, notify=notes.append)
        assert ask(r).text == "Early"
        assert time.monotonic() - began < 1.5
        assert notes == ["Flash-Lite is slow, asking Flash-Lite 3.1"]
        ask(r)
        assert server.asked() == [QUICK, SECOND, SECOND], "the slow one is left alone for a while"


def test_a_slow_answer_still_counts_when_it_comes_first() -> None:
    models = {QUICK: slow(0.6, text("Slow but first")), SECOND: slow(5, text("Late"))}
    models[GEMMA] = slow(5, text("Late too"))
    with FakeGemini(models=models) as server:
        assert ask(build(server)).text == "Slow but first"


def test_pictures_go_to_the_model_that_is_quick_at_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured on a real key: Flash-Lite took 0.5 s for a question and 4.8 s for a picture."""

    def uneven(body: dict[str, Any]) -> Any:
        return slow(1.6 if "AAAA" in json.dumps(body["input"]) else 0.0, text("From the first"))

    monkeypatch.setattr(router, "SLOWER", 0.05)  # everything here is quicker than in real life
    look = [{"type": "user_input", "content": [PICTURE, {"type": "text", "text": "What is it?"}]}]
    with FakeGemini(models={QUICK: uneven, SECOND: text("From the second")}) as server:
        r = build(server)
        assert ask(r, look).text == "From the second", "it is overtaken the first time"
        r.state(router.GEMINI[0]).rests_until = 0.0  # its short rest is over
        assert ask(r, look).by == "Flash-Lite 3.1" and server.asked() == [QUICK, SECOND, SECOND]
        assert ask(r).by == "Flash-Lite", "plain questions still go to the first"
        ask(r, look, skills=frozenset(("act",)))
        assert server.asked()[4] == QUICK, "a task starts with the model that spots injected text"


def test_a_minute_limit_is_learned_and_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeGemini(models={QUICK: text("Quick"), SECOND: text("Second")}) as server:
        r = build(server)
        r.state(router.GEMINI[0]).per_minute = 3
        for _ in range(5):
            ask(r)
    assert server.asked() == [QUICK] * 3 + [SECOND] * 2, "no request is wasted on a full model"
    with FakeGemini(models={QUICK: limited(value="7"), SECOND: text("Hi")}) as server:
        r = build(server)
        ask(r)
        assert r.state(router.GEMINI[0]).per_minute == 7


def test_a_dead_connection_is_replaced_without_a_word() -> None:
    with FakeGemini(models={QUICK: [Fault(0), text("Fine")]}) as server:
        reply = ask(build(server))
    assert reply.text == "Fine" and server.asked() == [QUICK, QUICK]


def test_an_answer_that_breaks_off_is_kept_and_marked() -> None:
    with FakeGemini([Fault(events=text("The answer is long"), drop_after=6)]) as server:
        reply = ask(build(server))
    assert reply.cut and reply.text == "The answe"


def test_a_refused_conversation_is_sent_again_as_text() -> None:
    history = [
        *HELLO,
        {"type": "function_call", "id": "c1", "name": "click", "arguments": {"x": 1}},
        {"type": "function_result", "call_id": "c1", "name": "click", "result": [PICTURE]},
    ]
    with FakeGemini([400, text("Fine"), text("Again")]) as server:
        r = build(server)
        assert ask(r, history).text == "Fine"
        ask(r, history)
    assert server.asked() == [QUICK] * 3, "once is enough to learn this"
    (only,) = server.requests[1]["input"]
    assert only["type"] == "user_input" and only["content"][0] == PICTURE
    assert "You used click" in only["content"][1]["text"]


def test_hard_requests_go_to_a_stronger_model_first() -> None:
    with FakeGemini([text("Hi")]) as server:
        ask(build(server), hard=True)
    assert server.asked() == [HELIUM]


# Other suppliers


def test_a_task_moves_to_another_supplier_half_way() -> None:
    keys = {"google": "g", "groq": "q"}
    picture = [PICTURE, {"type": "text", "text": "ok"}]
    with FakeGemini([call("click", {"x": 1, "y": 2})]) as server:
        r = build(server, keys)
        first = ask(r, skills=frozenset(("act",)))
        history = [*HELLO, *first.steps]
        history.append(
            {"type": "function_result", "call_id": "call-1", "name": "click", "result": picture}
        )
        server.models = {b.id: 503 for b in GEMINI} | {
            "qwen/qwen3.8-27b": call("type", {"text": "x"}, "q9")
        }
        second = ask(r, history, skills=frozenset(("act",)))
        assert second.by == "Qwen on Groq" and second.calls[0].arguments == {"text": "x"}
        sent = server.requests[-1]
        assert server.paths[-1] == "/chat/completions"
        assert server.headers[-1]["authorization"] == "Bearer q"
        assert [m["role"] for m in sent["messages"]] == [
            "system", "user", "assistant", "tool", "user",
        ]  # fmt: skip
        assert sent["messages"][2]["tool_calls"][0]["id"] == "call-1"
        assert sent["messages"][4]["content"][0]["image_url"]["url"].startswith("data:image/png")
        assert sent["reasoning_effort"] == "none"

        # And back again: Google gets the other supplier's steps as words, without signatures.
        history += [
            *second.steps,
            {"type": "function_result", "call_id": "q9", "name": "type", "result": picture},
        ]
        server.models = {}
        server.replies = [text("Done")]
        back = build(server, keys)
        assert ask(back, history).text == "Done"
        kinds = [s["type"] for s in server.requests[-1]["input"]]
        assert kinds == ["user_input", "thought", "function_call", "function_result", "user_input"]
        assert "You used type" in server.requests[-1]["input"][-1]["content"][-1]["text"]


def test_only_the_newest_pictures_go_to_models_with_a_limit() -> None:
    def result(n: str) -> dict[str, Any]:
        return {"type": "function_result", "call_id": n, "result": [{**PICTURE, "data": n}]}

    history = [*HELLO, result("a"), result("b"), result("c")]
    sent = json.dumps(messages(history, "s", 1))
    assert "base64,c" in sent and "base64,a" not in sent and "base64,b" not in sent


def test_a_local_model_is_found_and_used_alone_when_chosen() -> None:
    with FakeGemini([text("From here")]) as server:
        server.local = {"llama3": ["tools"], "big:70b": ["tools", "vision"]}
        server.local["qwen3.5:4b"] = ["tools", "vision"]
        r = build(server, {"google": "g"}, model="local")
        reply = ask(r)
        assert reply.text == "From here" and server.asked() == ["qwen3.5:4b"]
        assert server.paths == ["/v1/chat/completions"]
        assert "authorization" not in server.headers[0]
        server.models = {"qwen3.5:4b": 503}
        with pytest.raises(ModelError):
            ask(r)
        assert set(server.asked()) == {"qwen3.5:4b"}, "nothing ever leaves the computer"


def test_no_local_model_is_explained() -> None:
    with FakeGemini() as server, pytest.raises(ModelError, match="ollama pull"):
        ask(build(server, model="local"))


# When nothing works


def test_everything_used_up_says_until_when() -> None:
    with FakeGemini(models={b.id: used_up() for b in GEMINI}) as server:
        with pytest.raises(ModelError, match=r"used up on every model until \d+:\d\d [AP]M") as e:
            ask(build(server))
        assert e.value.kind == "limit" and "Groq" in str(e.value)


def test_a_short_wait_is_counted_down_and_then_works(monkeypatch: pytest.MonkeyPatch) -> None:
    notes: list[str] = []
    busy: dict[str, Any] = {b.id: [limited(retry="1.2s"), text("Now")] for b in GEMINI}
    began = time.monotonic()
    with FakeGemini(models=busy) as server:
        assert ask(build(server, notify=notes.append)).text == "Now"
    assert 1.0 < time.monotonic() - began < 4 and any("Trying again in 1 s" in n for n in notes)


def test_a_wrong_key_is_named() -> None:
    with FakeGemini([401]) as server, pytest.raises(ModelError, match="key was not") as e:
        ask(build(server))
    assert e.value.kind == "key" and len(server.requests) == 1


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> int:
    """A port that cannot be reached, as when Wi-Fi is off: every system says so at once.

    Windows spends two seconds on each refused local connection, which is not what being offline
    looks like there.
    """
    connect, dead = socket.create_connection, 9

    def create_connection(address: Any, *args: Any, **kw: Any) -> socket.socket:
        if address[1] == dead:
            raise OSError("Network is unreachable")
        return connect(address, *args, **kw)

    monkeypatch.setattr(socket, "create_connection", create_connection)
    return dead


def test_offline_is_explained_quickly(no_network: int) -> None:
    began = time.monotonic()
    r = Router({"google": "k"}, bases={"google": f"http://127.0.0.1:{no_network}"})
    with pytest.raises(ModelError, match="reach the internet") as e:
        ask(r)
    assert e.value.kind == "offline" and time.monotonic() - began < 4


def test_a_connection_that_comes_back_is_used(no_network: int) -> None:
    """As after opening a laptop, when the network needs a second."""
    notes: list[str] = []
    bases = {"google": f"http://127.0.0.1:{no_network}"}
    r = Router({"google": "k"}, bases=bases, notify=notes.append)
    with FakeGemini([text("Back")]) as server:
        r._bases["google"] = server.url
        google = r._dialects["google"]
        threading.Timer(0.5, setattr, (google, "_base", server.url)).start()
        assert ask(r).text == "Back" and notes == ["No connection, trying again"]


def test_stop_works_while_nothing_answers() -> None:
    cancel = threading.Event()
    with FakeGemini(models={b.id: slow(8, text("Late")) for b in GEMINI}) as server:
        threading.Timer(0.4, cancel.set).start()
        began = time.monotonic()
        with pytest.raises(Cancelled):
            build(server).respond(Ask(HELLO, "s"), lambda t: None, cancel)
        assert time.monotonic() - began < 0.7


def test_stop_works_in_the_middle_of_an_answer() -> None:
    cancel = threading.Event()
    with FakeGemini([text("Hello there")]) as server, pytest.raises(Cancelled):
        build(server).respond(Ask(HELLO, "s"), lambda t: cancel.set(), cancel)


# Words for failures


@pytest.mark.parametrize(
    ("status", "headers", "body", "kind", "wait"),
    [
        (429, {}, limited().body, net.LIMIT, 26.0),
        (429, {}, used_up().body, net.DAY, 26001.0),
        (429, {"retry-after": "26001"}, {}, net.DAY, 26001.0),
        (429, {"retry-after": "7"}, {}, net.LIMIT, 7.0),
        (429, {"x-ratelimit-remaining-requests": "0"}, {}, net.DAY, None),
        (429, {}, {"error": {"code": "quota_exceeded", "message": "x"}}, net.DAY, None),
        (429, {}, {"error": {"message": "Please try again in 7.66s."}}, net.LIMIT, 7.66),
        (400, {}, {"error": {"message": "API key not valid."}}, net.KEY, None),
        (402, {}, {}, net.CREDIT, None),
        (413, {}, {}, net.REJECTED, None),
        (529, {}, {}, net.BUSY, None),
    ],
)
def test_failures_are_told_apart(
    status: int, headers: dict[str, str], body: Any, kind: str, wait: float | None
) -> None:
    failure = read_failure(status, headers, json.dumps(body))
    assert (failure.kind, failure.wait) == (kind, wait)
    assert read_failure(status, {}, "<html>").kind in (kind, net.LIMIT, net.REJECTED)


def test_checking_a_key_uses_up_nothing() -> None:
    with FakeGemini() as server:
        check_key(Net(), "google", "k", server.url)
        assert server.requests == [] and server.lookups == [f"/v1/models/{QUICK}"]
        server.bad_key = True
        with pytest.raises(Failure) as e:
            check_key(Net(), "google", "k", server.url)
        assert e.value.kind == net.KEY


def test_a_transcript_reads_like_the_conversation() -> None:
    told = transcript(
        [*HELLO, {"type": "model_output", "content": [{"type": "text", "text": "A"}]}]
    )
    assert told["content"][0]["text"].splitlines()[1:] == ["User: hi", "You: A"]
    assert transcript(HELLO) == HELLO[0], "one question stays what it is"
