"""Gets every question answered by whichever model can answer it soonest.

A free key gives each model its own small allowance, and any of them can be busy, slow or down at
any moment. No single model is reliable. All of them together are, as long as moving on is
instant and nothing ever waits in silence:

- A model that fails is left alone for as long as it asked to be, and the next one takes over.
- A model that says nothing for a couple of seconds gets company: the next one is asked too, on a
  new connection, and whichever starts first is used.
- Limits are learned from the servers' answers and then respected, so requests are not wasted.
- Every request ends: in an answer, or in one sentence that says what is wrong and until when.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apras.core import net as failures
from apras.core.brains import (
    CEREBRAS,
    GEMINI,
    GOOGLE,
    GROQ,
    LOCAL,
    OLLAMA,
    ON_CEREBRAS,
    ON_GROQ,
    PAID,
    Brain,
    Chat,
    Dialect,
    Google,
    find_local,
    on_this_computer,
)
from apras.core.model import Ask, Cancelled, ModelError, Reply
from apras.core.net import Failure, Net

log = logging.getLogger(__name__)

AUTO = "auto"
RUNNERS = 3  # how many models may work on one request at the same time
LONGEST_WAIT = 20.0  # seconds worth waiting for, with a countdown, when every model is resting
GIVE_UP = 25.0  # seconds without a sign of life before a quick model counts as stuck
GIVE_UP_STRONG = 60.0
STALLED = 15.0  # seconds without anything new, once an answer has started
SLOWER = 0.6  # seconds that a model must lose by before the order changes
FORGET = 600.0  # seconds after which a slow model gets another chance
TICK = 0.05
RECONNECT = (0.8, 1.6)  # pauses before trying again without a connection, as after waking up


@dataclass
class State:
    """What has been learned about one model since Apras started."""

    rests_until: float = 0.0
    why: str = ""
    per_minute: int = 0
    troubles: int = 0  # in a row
    # Seconds it has taken to start, smoothed, and when that was learned. Kept apart for requests
    # with and without a picture: a model can be quick at one and slow at the other.
    usual: dict[bool, tuple[float, float]] = field(default_factory=dict)
    asked: deque[tuple[float, int]] = field(default_factory=deque)  # when, and about how much


class _Try:
    """One model working on the request, in a thread of its own.

    A blocked network read cannot be interrupted. So the thread that waits for the answer is never
    the thread that has to react to Stop: one that is no longer wanted is simply left behind, and
    ends by itself.
    """

    def __init__(
        self,
        brain: Brain,
        dialect: Dialect,
        ask: Ask,
        out: queue.SimpleQueue[tuple[_Try, str, Any]],
        *,
        plain: bool,
        fresh: bool,
    ):
        self.brain, self.plain, self.fresh = brain, plain, fresh
        self.began = self.heard = time.monotonic()
        self.answered = False  # the server has said anything at all
        self._dropped = threading.Event()
        self._out = out
        self._work = lambda: dialect.stream(brain, ask, plain=plain, fresh=fresh)
        threading.Thread(target=self._run, name=f"ask-{brain.name}", daemon=True).start()

    def drop(self) -> None:
        self._dropped.set()

    def _run(self) -> None:
        try:
            for kind, value in self._work():
                if self._dropped.is_set():
                    return
                self._out.put((self, kind, value))
        except Failure as exc:
            self._out.put((self, "failed", exc))
        except Exception as exc:
            # The type only: the message could quote the conversation.
            log.warning("%s: unexpected %s", self.brain.name, type(exc).__name__)
            log.debug("Details", exc_info=True)
            self._out.put((self, "failed", Failure(failures.BUSY)))


class Router:
    """Implements ModelClient on top of every model there is a key for."""

    def __init__(
        self,
        keys: dict[str, str],
        model: str = AUTO,
        thinking: str = AUTO,
        *,
        local: bool = False,
        bases: dict[str, str] | None = None,
        notify: Callable[[str], None] | None = None,
        net: Net | None = None,
    ):
        self.model, self.thinking = model, thinking
        self.notify = notify or (lambda text: None)
        self._net = net or Net()
        self._bases = {
            "google": GOOGLE, "groq": GROQ, "cerebras": CEREBRAS, LOCAL: OLLAMA, **(bases or {}),
        }  # fmt: skip
        self._dialects: dict[str, Dialect] = {}
        self._local_allowed = local or model == LOCAL
        self._local: Brain | None = None
        self._local_checked = 0.0
        self._states: dict[str, State] = {}
        self._bad: dict[str, str] = {}  # suppliers that cannot be used at all, and why
        self._plain: set[str] = set()  # suppliers that have refused a conversation sent as steps
        self._warmed = 0.0
        for supplier, key in keys.items():
            if not key or model == LOCAL:
                continue
            if supplier == "google":
                self._dialects[supplier] = Google(self._net, key, self._bases[supplier])
            else:
                self._dialects[supplier] = Chat(self._net, supplier, key, self._bases[supplier])

    # Who to ask

    def state(self, brain: Brain) -> State:
        return self._states.setdefault(f"{brain.supplier}/{brain.id}", State())

    def _brains(self) -> list[Brain]:
        """Every model that could be used, quick ones first."""
        found: list[Brain] = []
        if "cerebras" in self._dialects:
            found.append(ON_CEREBRAS)
        if "google" in self._dialects:
            found.append(GEMINI[0])
        if "groq" in self._dialects:
            found.append(ON_GROQ)
        if "google" in self._dialects:
            found += GEMINI[1:]
        if self._local_allowed and (local := self._find_local()) is not None:
            found.append(local)
        chosen = next((b for b in (*found, *PAID) if b.id == self.model), None)
        if chosen is not None and chosen.supplier in self._dialects:
            found = [chosen, *(b for b in found if b is not chosen)]
        return found

    def _find_local(self) -> Brain | None:
        if self._local is None and time.monotonic() - self._local_checked > 30:
            self._local_checked = time.monotonic()
            try:
                self._local = on_this_computer(find_local(self._net, self._bases[LOCAL]))
                self._dialects[LOCAL] = Chat(self._net, LOCAL, "", f"{self._bases[LOCAL]}/v1")
            except Failure as exc:
                log.info("No local model: %s", exc.kind)
        return self._local

    def _line_up(self, ask: Ask, weight: int) -> list[Brain]:
        """The models to try, best first. Ones that are resting or too small are left out."""
        brains = [b for b in self._brains() if b.supplier not in self._bad]
        if ask.hard and self.model == AUTO:
            brains.sort(key=lambda b: not b.strong)  # stable: otherwise the order stays
        elif self.model == AUTO and "act" not in ask.skills:
            # Tasks keep the order, because the first model also checks windows for injected text.
            brains = self._quickest_first(brains, _has_picture(ask))
        return [b for b in brains if weight < b.tokens and self._rest(b, weight) <= 0]

    def _quickest_first(self, brains: list[Brain], seen: bool) -> list[Brain]:
        """Move models behind the others once they have proved clearly slower at this."""
        known = [t for b in brains if (t := self._usual(b, seen)) and not b.strong]
        if not known:
            return brains
        best = min(known)

        def slow(brain: Brain) -> bool:
            usual = self._usual(brain, seen)
            return not brain.strong and usual > max(best * 2, best + SLOWER)

        front = [b for b in brains if not b.strong]
        front.sort(key=slow)  # stable, so equals keep their order
        return [*front, *(b for b in brains if b.strong)]

    def _usual(self, brain: Brain, seen: bool) -> float:
        """How long this model takes to start, or 0 if that is unknown or long ago."""
        took, when = self.state(brain).usual.get(seen, (0.0, 0.0))
        return took if time.monotonic() - when < FORGET else 0.0

    def _rest(self, brain: Brain, weight: int) -> float:
        """Seconds until this model can be asked again. Zero or less means now."""
        state, now = self.state(brain), time.time()
        rest = state.rests_until - now
        while state.asked and state.asked[0][0] < now - 60:
            state.asked.popleft()
        limit = state.per_minute or brain.per_minute
        spent = sum(tokens for _, tokens in state.asked)
        if state.asked and (len(state.asked) >= limit or spent + weight > brain.tokens):
            rest = max(rest, state.asked[0][0] + 60 - now)
        return rest

    def lineup(self) -> list[Brain]:
        """Every model there is, in the order they are asked."""
        return self._brains()

    def only(self, brain: Brain, ask: Ask, cancel: threading.Event) -> Reply:
        """Ask one model and no other, to measure it. The error's kind says what was wrong."""
        problems: list[Failure] = []
        self.state(brain).rests_until = 0.0
        reply = self._race(iter([brain]), ask, 0, lambda text: None, cancel, problems)
        if reply is None:
            raise ModelError("No answer.", problems[-1].kind if problems else "resting")
        return reply

    # Asking

    def respond(self, ask: Ask, on_text: Callable[[str], None], cancel: threading.Event) -> Reply:
        """Answer one request. Raises ModelError or Cancelled, and always does one of the three."""
        if self.thinking != AUTO:
            ask.effort = self.thinking
            ask.hard = ask.hard or self.thinking == "high"
        weight = _weigh(ask)
        began = time.monotonic()
        waited = False
        pauses = list(RECONNECT)
        while True:
            problems: list[Failure] = []
            line = self._line_up(ask, weight)
            if line:
                reply = self._race(iter(line), ask, weight, on_text, cancel, problems)
                if reply is not None:
                    reply.waited = min(reply.waited or 1e9, time.monotonic() - began)
                    return reply
            if cancel.is_set():
                raise Cancelled
            wait = self._soonest(weight)
            offline = bool(problems) and all(p.kind == failures.NETWORK for p in problems)
            if offline and pauses:
                self.notify("No connection, trying again")
                if cancel.wait(pauses.pop(0)):
                    raise Cancelled
                self._forgive(failures.NETWORK)
                continue
            if waited or offline or wait is None or wait > LONGEST_WAIT:
                raise self._explain(problems, wait)
            waited = True
            self._count_down(wait, cancel)

    def _race(
        self,
        line: Iterator[Brain],
        ask: Ask,
        weight: int,
        on_text: Callable[[str], None],
        cancel: threading.Event,
        problems: list[Failure],
    ) -> Reply | None:
        """Ask one model after another, and at once when one is slow. None if all of them failed."""
        out: queue.SimpleQueue[tuple[_Try, str, Any]] = queue.SimpleQueue()
        running: list[_Try] = []
        winner: _Try | None = None
        said = ""
        first = 0.0
        began = time.monotonic()
        seen = _has_picture(ask)
        retried: set[str] = set()

        def start(brain: Brain, *, plain: bool = False, fresh: bool = False) -> None:
            state = self.state(brain)
            state.asked.append((time.time(), weight))
            log.info("Asking %s", brain.name)
            running.append(
                _Try(
                    brain, self._dialects[brain.supplier], ask, out,
                    plain=plain or brain.supplier in self._plain, fresh=fresh,
                )
            )  # fmt: skip

        def start_next(fresh: bool = False) -> bool:
            for brain in line:
                if brain.supplier not in self._bad and self._rest(brain, weight) <= 0:
                    start(brain, fresh=fresh)
                    return True
            return False

        try:
            if not start_next():
                return None
            while running:
                if cancel.is_set():
                    raise Cancelled
                try:
                    who, kind, value = out.get(timeout=TICK)
                except queue.Empty:
                    now = time.monotonic()
                    if winner is not None:
                        if now - winner.heard > STALLED:
                            out.put((winner, "failed", Failure(failures.TIMEOUT)))
                            winner.heard = now
                        continue
                    newest = running[-1]
                    if (
                        now - newest.heard > self._patience(newest.brain, seen)
                        and len(running) < RUNNERS
                        and start_next(fresh=not newest.answered)
                    ):
                        self.notify(f"{newest.brain.name} is slow, asking {running[-1].brain.name}")
                    for slow in list(running):
                        limit = GIVE_UP_STRONG if slow.brain.strong else GIVE_UP
                        if now - slow.heard > max(limit, slow.brain.patience * 1.5):
                            slow.heard = now
                            out.put((slow, "failed", Failure(failures.TIMEOUT)))
                    continue
                if who not in running:
                    continue
                who.heard = time.monotonic()
                who.answered = who.answered or kind != "failed"

                if kind in ("text", "call", "done") and winner is None:
                    if kind == "done" and not value.text.strip() and not value.calls:
                        kind, value = "failed", Failure(failures.EMPTY)
                    else:
                        winner, first = who, time.monotonic() - began
                        for other in running:
                            if other is not who:
                                other.drop()
                                self._was_slow(other, seen)
                        running[:] = [who]
                if kind == "text":
                    said += value
                    on_text(value)
                elif kind == "done":
                    self._went_well(who, first, began, seen)
                    reply: Reply = value
                    reply.by, reply.waited = who.brain.name, first
                    return reply
                elif kind == "failed":
                    problems.append(value)
                    running.remove(who)
                    who.drop()
                    if who is winner:
                        if said.strip():
                            log.info("%s stopped half way", who.brain.name)
                            return _what_arrived(said, who.brain, first)
                        winner = None
                    again = self._went_wrong(who, value, retried)
                    if again:
                        start(who.brain, plain=again == "plain", fresh=again == "fresh")
                    elif not running and start_next(fresh=value.kind == failures.TIMEOUT):
                        self.notify(f"{who.brain.name} {_short(value)}, asking "
                                    f"{running[-1].brain.name}")  # fmt: skip
            return None
        finally:
            for one in running:
                one.drop()

    def _patience(self, brain: Brain, seen: bool) -> float:
        """How long to wait for a model before asking another one as well."""
        usual = self._usual(brain, seen)
        if self.thinking == "high" or not usual or brain.supplier == LOCAL:
            return brain.patience * (3 if self.thinking == "high" else 1)
        return min(brain.patience * 1.5, max(1.2, usual * 2.5))

    # Learning

    def _went_well(self, who: _Try, first: float, began: float, seen: bool) -> None:
        state = self.state(who.brain)
        took = max(0.001, first - (who.began - began))  # never 0, which means unknown
        before = self._usual(who.brain, seen)
        state.usual[seen] = (before * 0.6 + took * 0.4 if before else took, time.monotonic())
        state.troubles, state.rests_until, state.why = 0, 0.0, ""
        log.info("%s started after %.2fs", who.brain.name, took)

    def _was_slow(self, who: _Try, seen: bool) -> None:
        """It was overtaken. Give it a rest, so the next step goes straight to a quicker one."""
        now = time.monotonic()
        if now - who.heard > self._patience(who.brain, seen):
            state = self.state(who.brain)
            # It would have taken at least this long.
            state.usual[seen] = (max(now - who.began, self._usual(who.brain, seen)), now)
            state.troubles += 1
            state.rests_until = time.time() + min(120.0, 15.0 * 2 ** (state.troubles - 1))
            state.why = failures.TIMEOUT

    def _went_wrong(self, who: _Try, problem: Failure, retried: set[str]) -> str:
        """Remember what a failure means. Returns how to try the same model again, if at all."""
        brain, state, now = who.brain, self.state(who.brain), time.time()
        kind = problem.kind
        log.info("%s failed: %s", brain.name, problem)
        if problem.limit:
            state.per_minute = problem.limit
        if kind == failures.CUT and not who.answered and brain.supplier not in retried:
            # Most often an old connection that the other side has closed. A new one costs little.
            retried.add(brain.supplier)
            return "fresh"
        if kind == failures.NETWORK:
            # Every model of this supplier is behind the same address.
            for other in (*self._brains(), brain):
                if other.supplier == brain.supplier:
                    self.state(other).rests_until = now + 5
                    self.state(other).why = kind
            return ""
        if kind == failures.REJECTED:
            if not who.plain:
                self._plain.add(brain.supplier)
                return "plain"
            state.rests_until, state.why = now + 60, kind
        elif kind in (failures.KEY, failures.CREDIT):
            self._bad[brain.supplier] = kind
        elif kind == failures.NEVER:
            state.rests_until, state.why = now + 6 * 3600, kind
        elif kind == failures.DAY:
            state.rests_until = now + (problem.wait or _until_midnight_pacific())
            state.why = kind
        elif kind == failures.LIMIT:
            oldest = state.asked[0][0] if state.asked else now
            state.rests_until = now + (problem.wait or max(5.0, oldest + 60 - now))
            state.why = kind
        else:  # busy, stuck or empty: likely to pass, so come back soon, then less soon
            state.troubles += 1
            state.rests_until = now + min(240.0, 10.0 * 2 ** (state.troubles - 1))
            state.why = kind
        return ""

    def _forgive(self, why: str) -> None:
        for state in self._states.values():
            if state.why == why:
                state.rests_until, state.why = 0.0, ""

    # When nobody can answer

    def _soonest(self, weight: int) -> float | None:
        rests = [
            max(0.5, self._rest(b, weight))
            for b in self._brains()
            if b.supplier not in self._bad and weight < b.tokens
        ]
        return min(rests) if rests else None

    def _count_down(self, wait: float, cancel: threading.Event) -> None:
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            self.notify(f"Every free model is busy. Trying again in {max(1, round(left))} s")
            if cancel.wait(min(1.0, left)):
                raise Cancelled

    def _explain(self, problems: list[Failure], wait: float | None) -> ModelError:
        """One sentence about what is wrong, and what helps."""
        kinds = {p.kind for p in problems}
        brains = [b for b in self._brains() if b.supplier not in self._bad]
        whys = {self.state(b).why for b in brains if self.state(b).rests_until > time.time()}
        if self.model == LOCAL and self._local is None:
            return ModelError(
                "No model on this computer can see and act yet. Start Ollama and run: "
                "ollama pull qwen3.5:4b", "key",
            )  # fmt: skip
        if not brains:
            if failures.CREDIT in self._bad.values():
                return ModelError("This account has run out of credit. Add a free key in "
                                  "Settings.", "key")  # fmt: skip
            return ModelError("The key was not accepted. Check it in Settings.", "key")
        if kinds == {failures.NETWORK} or (not kinds and whys == {failures.NETWORK}):
            return ModelError(
                "Apras could not reach the internet. Check your connection, then try again.",
                "offline",
            )
        if whys and whys <= {failures.DAY, failures.NEVER}:
            clock = _clock(wait)
            more = "" if "groq" in self._dialects else " A free Groq key in Settings adds more."
            return ModelError(
                f"Today’s free requests are used up on every model until {clock}.{more}", "limit"
            )
        if failures.REJECTED in kinds:
            return ModelError(
                "No model accepted this request. Start a new conversation and try again.", "again"
            )
        if kinds and not kinds - {failures.TIMEOUT, failures.CUT, failures.NETWORK}:
            return ModelError(
                "None of the models answered in time. Your connection may be weak. Try again.",
                "again",
            )
        if wait and wait > LONGEST_WAIT:
            return ModelError(f"Every model is busy. Try again at {_clock(wait)}.", "again")
        return ModelError("Every model is having trouble right now. Try again.", "again")

    # Getting ready

    def warm(self) -> None:
        """Open connections ahead of a question. Sends the keys, and no content."""
        if time.monotonic() - self._warmed < 60 and self._warmed:
            return
        self._warmed = time.monotonic()

        def open_one(brain: Brain) -> None:
            try:
                self._dialects[brain.supplier].warm(brain)
            except Failure as exc:
                log.info("Could not connect to %s ahead of time: %s", brain.supplier, exc.kind)
                if exc.kind == failures.KEY:
                    self._bad[brain.supplier] = exc.kind

        seen: set[str] = set()
        for brain in self._brains():
            if brain.supplier not in seen and brain.supplier != LOCAL:
                seen.add(brain.supplier)
                name = f"warm-{brain.supplier}"
                threading.Thread(target=open_one, name=name, args=(brain,), daemon=True).start()


def _has_picture(ask: Ask) -> bool:
    return any(
        isinstance(part, dict) and part.get("type") == "image"
        for step in ask.history
        for part in step.get("result") or step.get("content") or []
    )


def _weigh(ask: Ask) -> int:
    """Roughly how many tokens a request holds. Pictures are counted at a fixed size."""
    pictures = 0
    letters = len(ask.system) + 1200 * (2 + 3 * len(ask.skills))
    for step in ask.history:
        letters += len(str(step.get("arguments") or ""))
        content = step.get("result") or step.get("content") or []
        for part in content if isinstance(content, list) else [{"text": content}]:
            if part.get("type") == "image":
                pictures += 1
            else:
                letters += len(str(part.get("text") or ""))
    return letters // 4 + 1300 * min(pictures, 2)


def _what_arrived(text: str, brain: Brain, first: float) -> Reply:
    step = {
        "type": "model_output",
        "content": [{"type": "text", "text": text}],
        "_by": brain.supplier,
    }
    return Reply([step], text, by=brain.name, waited=first, cut=True)


def _short(problem: Failure) -> str:
    return {
        failures.LIMIT: "is out of requests for this minute",
        failures.DAY: "is used up for today",
        failures.NEVER: "is not available on this key",
        failures.TIMEOUT: "is stuck",
        failures.CUT: "stopped half way",
        failures.REJECTED: "did not accept this",
    }.get(problem.kind, "is having trouble")


def _until_midnight_pacific() -> float:
    """Google's free allowances start again at midnight in California."""
    try:
        now = datetime.now(ZoneInfo("America/Los_Angeles"))
    except ZoneInfoNotFoundError:
        return 6 * 3600.0
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return (tomorrow - now).total_seconds() + 30


def _clock(wait: float | None) -> str:
    then = datetime.now().astimezone() + timedelta(seconds=wait or 60)
    hour = then.strftime("%I:%M %p").lstrip("0")
    return hour if then.date() == datetime.now().astimezone().date() else f"{hour} tomorrow"
