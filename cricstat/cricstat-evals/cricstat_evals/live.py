"""A run against the running agent service (PHL-49): each question goes to POST /v1/ask, as a
visitor's would, and the reply is what gets marked. The tool results, tokens and cost aren't in the
reply, so they are read back from the agent's Phoenix project, by the conversation's id."""
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from cricstat_agent import tracing
from cricstat_agent.loop import SUBMIT, Turn, now
from cricstat_agent.providers import Settings, Usage
from cricstat_agent.replies import Attempt, Response
from cricstat_agent.spending import Ledger, append

from cricstat_evals import gold, runs, snapshot, toolsets
from cricstat_evals.cases import Case

# What a turn counts against the cap until its cost is read back; it stays if it never is.
MOST_PER_TURN = 0.02
ANSWER_SECONDS = 330             # the service gives a turn 300
TRACE_TRIES = 30                 # a second apart: traces are sent after the reply
BUSY_TRIES = 30                  # ten seconds apart: someone else may be asking
NO_ANSWER = "No answer came back"


class LiveTurn(Turn):
    waited: float = 0.0          # what the caller waited; `seconds` is the agent's own time
    traced: bool = True


class Service:
    def __init__(self, http: httpx.Client, phoenix: httpx.Client, manifest: dict, ledger: Ledger,
                 sleep=time.sleep, clock=time.monotonic):
        self.http, self.phoenix, self.ledger = http, phoenix, ledger
        self.manifest, self.sleep, self.clock = manifest, sleep, clock

    def health(self) -> dict:
        """The service must be up and answering from the snapshot's build."""
        r = self.http.get("/v1/health", timeout=20)
        if r.status_code != 200:
            raise runs.RunError("the service isn't healthy: HTTP %d" % r.status_code)
        body = r.json()
        want = (self.manifest["data_as_of"], self.manifest["build_id"])
        got = (body["data_as_of"], body["build_id"])
        if got != want:
            raise runs.RunError("the service has data %s, build %s; the snapshot is %s, build %s"
                                % (*got, *want))
        return body

    def conversation(self) -> "Talk":
        self.health()
        return Talk(self)

    # ── one question ──
    def post(self, conversation: str, question: str) -> tuple[httpx.Response, float]:
        body = {"question": question, "conversation_id": conversation}
        for _ in range(BUSY_TRIES):
            began = self.clock()
            r = self.http.post("/v1/ask", json=body, timeout=ANSWER_SECONDS)
            busy = r.status_code == 409 or (r.status_code == 503
                                            and _detail(r).startswith("Busy"))
            if not busy:
                return r, round(self.clock() - began, 3)
            self.sleep(10)
        raise runs.RunError("the service stayed busy")

    def trace(self, conversation: str, seen: set[str]) -> list[dict] | None:
        """The new turn's spans, its own first. They are complete once two reads agree."""
        before = None
        for _ in range(TRACE_TRIES):
            top = [s for s in self._spans(span_kind="AGENT",
                                          attribute='session.id:"%s"' % conversation)
                   if s["context"]["span_id"] not in seen]
            if top:
                found = self._spans(trace_id=top[0]["context"]["trace_id"])
                found.sort(key=lambda s: (s["span_kind"] != "AGENT", s["start_time"]))
                if found and found == before:
                    return found
                before = found
            self.sleep(1)
        return None

    def _spans(self, **params) -> list[dict]:
        r = self.phoenix.get("/v1/projects/%s/spans" % tracing.PROJECT,
                             params={**params, "limit": 500})
        r.raise_for_status()
        return r.json()["data"]


def _detail(r: httpx.Response) -> str:
    try:
        return str(r.json()["detail"])
    except (ValueError, KeyError, TypeError):
        return ""


class Talk:
    """One conversation, asked like the loop's Conversation. The id is made here, so that a turn
    that gives no reply can still be found in Phoenix."""

    def __init__(self, service: Service):
        self.service, self.id, self.seen = service, uuid.uuid4().hex, set()

    def ask(self, question: str) -> LiveTurn:
        s = self.service
        entry = s.ledger.reserve(MOST_PER_TURN)
        started, began = now(), s.clock()
        response, failed = None, None
        try:
            r, waited = s.post(self.id, question)
            if r.status_code == 200:
                response = Response(**r.json())
            elif r.status_code in (502, 504) and _detail(r).startswith(NO_ANSWER):
                failed = "timeout" if r.status_code == 504 else "error"
            else:                                    # the key, the credit, the cap, the data
                raise runs.RunError("the service refused: HTTP %d: %s"
                                    % (r.status_code, _detail(r)))
        except httpx.HTTPError as e:
            failed = "timeout" if isinstance(e, httpx.TimeoutException) else "error"
            waited = round(s.clock() - began, 3)
        spans = s.trace(self.id, self.seen)
        turn = LiveTurn(ask=question, started=started, seconds=waited, waited=waited,
                        traced=spans is not None, usd=MOST_PER_TURN,
                        attempt=Attempt(status=failed or "ok", response=response))
        if spans:
            self.seen.add(spans[0]["context"]["span_id"])
            _from_trace(turn, spans)
            append(s.ledger.path,
                   {"id": entry, "run": s.ledger.run, "usd": turn.usd, "state": "used"})
        return turn


def _seconds(span: dict) -> float:
    start, end = (datetime.fromisoformat(span[k]) for k in ("start_time", "end_time"))
    return round((end - start).total_seconds(), 3)


def _from_trace(turn: LiveTurn, spans: list[dict]) -> None:
    """What the reply doesn't say, in the form the loop's own turns have."""
    top, rest = spans[0], spans[1:]
    a = top["attributes"]
    turn.started, turn.seconds = top["start_time"], _seconds(top)
    turn.usd = float(a["metadata.usd"])
    turn.reminded = bool(a.get("metadata.reminded"))
    turn.about = a.get("metadata.about") or ""
    notes = [v for k, v in sorted(a.items()) if k.split(".")[:2] == ["metadata", "notes"]]
    turn.notes = [n for v in notes for n in (v if isinstance(v, list) else [v])]
    last: list | None = None
    for s in rest:
        x, when = s["attributes"], {"started": s["start_time"], "seconds": _seconds(s)}
        if s["span_kind"] == "TOOL":
            turn.steps.append({"kind": "tool", "name": x["tool.name"],
                               "args": json.loads(x["input.value"]), "result": x["output.value"],
                               "failed": s["status_code"] != "OK", **when})
            continue
        read, wrote = (x.get("llm.token_count.prompt_details.cache_" + k, 0)
                       for k in ("read", "write"))
        usage = Usage(input=x.get("llm.token_count.prompt", 0) - read - wrote,
                      output=x.get("llm.token_count.completion", 0),
                      cache_read=read, cache_write=wrote)
        step = {"kind": "model", "usd": x.get("llm.cost.total", 0.0),
                "usage": usage.model_dump(), **when}
        if s["status_code"] == "OK":
            said = json.loads(x["output.value"])
            step |= said
            last = said["calls"]
        else:
            step["error"] = x.get("output.value", "")
        turn.steps.append(step)
        turn.usage += usage
        turn.model = x.get("llm.model_name") or turn.model
    status = a.get("metadata.status") or turn.attempt.status
    if status != "ok":                               # unreadable counts as the model's fault
        turn.attempt = Attempt(status=status, detail=a.get("output.value"))
    elif turn.attempt.response:
        turn.attempt.as_text = last is not None and not any(c["name"] == SUBMIT for c in last)


def run(cases: list[Case], folder: Path, results: Path, name: str, http: httpx.Client,
        phoenix: httpx.Client, cap: float | None = None, paid: bool = False, say=print,
        sleep=time.sleep) -> str:
    """Like runs.run, with the running service in place of a model in this process."""
    runs.check_name(name)
    if not (paid and cap and cap > 0):
        raise runs.RunError("the service's model costs money: give --paid and --cap "
                            "<dollars in total>")
    results = Path(results)
    results.mkdir(parents=True, exist_ok=True)
    manifest = snapshot.verify(folder)
    golds = gold.resolve_all(cases, folder)
    service = Service(http, phoenix, manifest, Ledger(results / "spend.jsonl", cap, name), sleep)
    # The provider is the image's default; the health check doesn't say.
    s = Settings(provider="anthropic", model=service.health()["model"],
                 base_url=str(http.base_url))
    tools = toolsets.typed(folder, None)            # for their digest; nothing is called
    out = results / name
    with runs._opened(out, runs.describe(cases, s, "tools", tools, folder, "service")):
        return runs.ask_all(cases, golds, out, s, service.conversation, say)
