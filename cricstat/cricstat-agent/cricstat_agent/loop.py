"""One question: the model calls tools until it submits an answer. No agent framework here;
graph.py goes around it, and the evals can run it with or without."""
import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, NamedTuple

from cricstat_tools.resolvers import did_you_mean
from pydantic import BaseModel, Field, ValidationError

from cricstat_agent.providers import ModelError, Reply, Result, Settings, Usage
from cricstat_agent.replies import Attempt, Outcome, Response
from cricstat_agent.spending import LONGEST, Ledger, body_size, most

STEPS = 12                       # requests per turn
CHECKING = ""                    # given to `progress` when the reply is about to be checked
TRIES = 4                        # per request, when the provider is busy
SUBMIT = "submit_answer"
REMINDER = ("This is not a new question. Your last reply wasn't sent, because it didn't come "
            "through %s in the form needed. Call %s now to answer the visitor's question above, "
            "with outcome, values and text." % (SUBMIT, SUBMIT))
# A reply in plain words is quoted back: a small model otherwise answers the reminder instead.
RESEND = " Set text to this reply of yours, unchanged:\n\n%s"
class Submission(BaseModel):
    outcome: Outcome = Field(description="answer: you give the figures. clarify: the question "
                             "could mean more than one player or team, so you ask which. refusal: "
                             "it can't be answered from the data, or isn't for you to answer.")
    values: list[str] = Field(description="answer: only the values asked for, one per item, in the "
                              "order asked: a plain number, a name, or a date as YYYY-MM-DD. "
                              "clarify: the candidates. refusal: empty.")
    text: str = Field(description="The reply the visitor reads: one to three plain sentences that "
                      "state the same values.")


SUBMIT_TOOL = {"name": SUBMIT, "description": "Give your reply to the visitor. Every turn ends "
               "with exactly one call to this.", "input_schema": Submission.model_json_schema()}


def with_follow_up(turn: "Turn", given: Submission) -> Submission:
    """Add the 'Did you mean ...?' line for a player the search chose from several, in code, so a
    model can't forget it. Once per name asked about; never twice; only on an answer, and not
    where the reply already names that player."""
    if given.outcome != "answer" or "did you mean" in given.text.lower():
        return given
    lines = []
    for step in turn.steps:
        if step.get("kind") == "tool" and step.get("name") == "resolve_player":
            try:
                data = json.loads(step["result"]).get("data")
                said = did_you_mean(data)
                if said and _named(said, data, given.text):
                    said = None
            except (ValueError, AttributeError, KeyError):
                said = None
            if said and said not in lines:
                lines.append(said)
    if not lines:
        return given
    return given.model_copy(update={"text": "%s %s" % (given.text.rstrip(), " ".join(lines))})


def _named(line: str, data: dict, text: str) -> bool:
    """Whether the text already has the words that set the offered player apart from the chosen
    one, as "Deepti" does in "Deepti or Ishant Sharma"."""
    offered = next(a["name"] for a in data["alternatives"]
                   if line.startswith("Did you mean " + a["name"]))
    apart = set(re.findall(r"\w+", offered)) - set(re.findall(r"\w+", data["player"]["name"]))
    return bool(apart) and apart <= set(re.findall(r"\w+", text))


def as_written(text: str) -> Submission | None:
    """A complete, valid answer the model wrote as plain JSON text instead of calling SUBMIT.
    Only the whole message counts (a code fence around it is fine), never JSON inside a sentence."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    if not t.startswith("{"):
        return None
    try:
        return Submission.model_validate_json(t)
    except ValidationError:
        return None


class Toolset(NamedTuple):
    """What the model is given. `call` gives back the text for the model and whether it failed."""
    system: str
    schemas: list[dict]
    call: Callable[[str, dict], tuple[str, bool]]
    new_turn: Callable[[], None] = lambda: None


class Turn(BaseModel):
    """What happened in one turn."""
    ask: str
    attempt: Attempt
    started: str
    seconds: float
    usage: Usage = Usage()
    usd: float = 0.0             # the most it could have been, where the provider didn't say
    reminded: bool = False
    notes: list[str] = []          # what the agent's checks found
    about: str = ""              # "Interpreted as", from the agent's memory
    forecast: bool = False       # the reply's figures are the predictor's estimates
    model: str = ""              # as the provider names it
    steps: list[dict[str, Any]] = []


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Conversation:
    def __init__(self, provider, settings: Settings, tools: Toolset, ledger: Ledger,
                 clock=time.monotonic, sleep=time.sleep, context: str = "",
                 progress: Callable[[str], None] | None = None):
        """`context`: what came before, when a conversation is taken up again. It goes before the
        first question. `progress`: told each tool's name before it is called."""
        self.provider, self.s, self.tools, self.ledger = provider, settings, tools, ledger
        self.clock, self.sleep = clock, sleep
        self.items: list[tuple] = []
        self.context = context
        self.progress = progress or (lambda name: None)

    def ask(self, question: str) -> Turn:
        """CapReached and a fatal ModelError go through: they stop the run."""
        if self.context:
            self.items.append(("context", self.context))
            self.context = ""
        self.items.append(("user", question))
        self.tools.new_turn()
        began = self.clock()
        turn = Turn(ask=question, started=now(), seconds=0,
                    attempt=Attempt(status="unreadable"))
        turn.attempt = self._answer(turn, began + self.s.turn_seconds)
        turn.seconds = round(self.clock() - began, 3)
        return turn

    def _answer(self, turn: Turn, deadline: float) -> Attempt:
        for _ in range(STEPS):
            try:
                reply = self._send(turn, deadline)
            except ModelError as e:
                if e.fatal:
                    raise
                if e.garbled:
                    if turn.reminded:
                        return Attempt(status="unreadable", detail=str(e))
                    turn.reminded = True
                    self.items.append(("user", REMINDER))
                    continue
                return Attempt(status="timeout" if e.timeout else
                               "truncated" if e.too_long else "error", detail=str(e))
            self.items.append(("assistant", reply.raw))
            if reply.stop == "length":
                return Attempt(status="truncated", detail="reached the token limit")
            if reply.stop == "declined":
                return Attempt(status="unreadable", detail="the provider's safety filter declined")
            final = next((c for c in reply.calls if c.name == SUBMIT), None)
            problem = None
            if final:
                try:
                    given = Submission.model_validate(final.args)
                    self._results(reply, "Not run.", {final.id: Result(final.id, "Received.")})
                    return Attempt(status="ok", response=Response(
                        **with_follow_up(turn, given).model_dump()))
                except ValidationError as e:
                    problem = "; ".join("%s: %s" % (".".join(map(str, x["loc"])) or "input",
                                                    x["msg"]) for x in e.errors())
            elif not reply.calls:
                written = as_written(reply.text)
                if written:
                    return Attempt(status="ok", as_text=True, response=Response(
                        **with_follow_up(turn, written).model_dump()))
                problem = "no call to " + SUBMIT
            if problem:
                if turn.reminded:
                    return Attempt(status="unreadable", detail=problem)
                turn.reminded = True
                if final:
                    self._results(reply, "Not run.", {final.id: Result(
                        final.id, "%s %s" % (problem, REMINDER), True)})
                else:
                    said = (reply.text or "").strip()
                    self.items.append(("user", REMINDER + (RESEND % said if said else "")))
                continue
            done = {}
            for c in reply.calls:
                self.progress(c.name)
                start, began = now(), self.clock()
                if c.args is None:
                    content, failed = "The arguments aren't a JSON object.", True
                else:
                    try:
                        content, failed = self.tools.call(c.name, c.args)
                    except Exception as e:           # a fault in a tool, not the model's
                        return Attempt(status="error", detail="%s: %s: %s" % (
                            c.name, type(e).__name__, e))
                done[c.id] = Result(c.id, content, failed)
                turn.steps.append({"kind": "tool", "name": c.name, "args": c.args,
                                   "result": content, "failed": failed, "started": start,
                                   "seconds": round(self.clock() - began, 3)})
            self._results(reply, "", done)
        return Attempt(status="unreadable", detail="no answer after %d steps" % STEPS)

    def _results(self, reply: Reply, other: str, done: dict[str, Result]) -> None:
        """Every call needs a result, or the next request is refused."""
        self.items.append(("tools", [done.get(c.id) or Result(c.id, other) for c in reply.calls]))

    def _send(self, turn: Turn, deadline: float) -> Reply:
        request = self.provider.request(self.tools.system, self.tools.schemas, self.items)
        if body_size(request) > LONGEST:
            raise ModelError("the conversation got too long", too_long=True)
        ceiling = most(request, self.s.prices)
        for attempt in range(1, TRIES + 1):
            left = deadline - self.clock()
            if left <= 0:
                raise ModelError("out of time", timeout=True)
            entry = self.ledger.reserve(ceiling)
            start, began = now(), self.clock()
            step = {"kind": "model", "started": start}
            try:
                reply = self.provider.send(request, left)
            except ModelError as e:
                # An error answer isn't charged for; a lost one may be.
                usd = self.ledger.settle(entry, None if e.billed else Usage(), self.s.prices)
                usd = ceiling if usd is None else usd
                turn.usd += usd
                turn.steps.append({**step, "seconds": round(self.clock() - began, 3),
                                   "error": str(e), "usd": usd})
                wait = max(e.wait, 2.0 ** attempt)
                if not e.retry or attempt == TRIES:
                    raise
                if wait >= deadline - self.clock():
                    raise ModelError("out of time; the last try gave: %s" % e,
                                     timeout=True) from e
                self.sleep(wait)
                continue
            usd = self.ledger.settle(entry, reply.usage, self.s.prices)
            usd = ceiling if usd is None else usd
            turn.usd += usd
            turn.usage += reply.usage or Usage()
            turn.model = reply.model or turn.model
            turn.steps.append({
                **step, "seconds": round(self.clock() - began, 3), "usd": usd, "stop": reply.stop,
                "usage": reply.usage and reply.usage.model_dump(), "text": reply.text,
                "calls": [{"name": c.name, "args": c.args} for c in reply.calls]})
            return reply
        raise AssertionError("unreachable")


def as_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
