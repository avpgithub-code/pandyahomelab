"""The private service: the agent behind one HTTP endpoint (PHL-48).

    python -m cricstat_agent.service serve       what the container runs
    python -m cricstat_agent.service selftest    checked before a new image goes live; costs nothing

It has no login: deployment/cricstat-agent publishes it on 127.0.0.1. Visitor limits apply to the
requests that come through the web server (limits.py). Questions are never logged."""
import json
import logging
import os
import queue
import sqlite3
import sys
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager, nullcontext
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

import httpx
from cricstat_tools import ApiClient
from cricstat_tools.client import DEFAULT_TIMEOUT, DEFAULT_URL
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from cricstat_agent import limits, memory, providers, tools, tracing
from cricstat_agent.graph import Agent
from cricstat_agent.loop import CHECKING
from cricstat_agent.providers import KEYS, ModelError, SettingsError
from cricstat_agent.spending import CapReached

DATABASE = "/cricstat/data/db/cricstat.sqlite"
DATA = "/data"                   # conversations and the spending record
MONTHLY_CAP = "5"                # dollars, as the Console workspace's own limit
DAILY_CAP = "0.25"               # dollars, so that one busy day can't use up the month
VISITOR_DAILY = "20"             # questions a day from one visitor
PROXY = "172.25.0.20"            # the web server: its requests are visitors'
ADDRESS = "cf-connecting-ip"     # set by Cloudflare, passed on by the web server
OFF = "off"                      # a file of this name in the data folder turns the service off
AT_ONCE = 2                      # questions being answered; run_sql allows as many queries
LONGEST_QUESTION = 500
CLEAN_EVERY = 3600              # seconds between deletions of what is too old to keep
# Names the service answers to. Any other is a browser pointed here by someone else's web page.
HOSTS = ["127.0.0.1", "localhost", "cricstat-agent"]
ID = r"^[0-9a-f]{32}$"
KEEP_ALIVE = 5                   # seconds of quiet before a stream says it is still there
# All that a stream says before the reply: nothing the model or a tool wrote.
READING = "Reading your question"
STEPS = {"resolve_player": "Looking up the player", "resolve_team": "Looking up the team",
         CHECKING: "Checking the answer"}
GETTING = "Getting the statistics"      # every other tool
log = logging.getLogger("cricstat_agent")


class Unavailable(Exception):
    """Something the service needs isn't there. The text is safe to show."""


class Service:
    """What the endpoint needs. The agent is built when first asked for, and again when the data
    has been rebuilt, because the instructions say how far the data goes."""

    def __init__(self, env: Mapping[str, str] = os.environ, provider=None,
                 api_http: httpx.Client | None = None, now=limits.utc_now):
        self.settings = providers.settings(env)
        self.provider = provider or providers.connect(self.settings, env)
        self.db = Path(env.get("CRICSTAT_DB") or DATABASE)
        self.data = Path(env.get("AGENT_DATA") or DATA)
        cap = float(env.get("AGENT_MONTHLY_CAP_USD") or MONTHLY_CAP)
        if not 0 < cap < 1e4:
            raise SettingsError("AGENT_MONTHLY_CAP_USD must be above 0")
        day_cap = float(env.get("AGENT_DAILY_CAP_USD") or DAILY_CAP)
        if not 0 < day_cap < 1e4:
            raise SettingsError("AGENT_DAILY_CAP_USD must be above 0")
        each = int(env.get("AGENT_VISITOR_DAILY") or VISITOR_DAILY)
        if each < 1:
            raise SettingsError("AGENT_VISITOR_DAILY must be at least 1")
        self.proxy, self.now = env.get("AGENT_PROXY") or PROXY, now
        self._http = api_http or httpx.Client(
            base_url=env.get("CRICSTAT_API_URL") or DEFAULT_URL, timeout=DEFAULT_TIMEOUT)
        self.api = ApiClient(http=self._http)
        self.saved = memory.saver(self.data / "memory.sqlite")
        for f in self.data.glob("memory.sqlite*"):     # whatever the folder's rules give new files
            f.chmod(0o600)
        self.ledger = limits.Caps(limits.DailyLedger(self.data, day_cap, now),
                                  limits.MonthlyLedger(self.data, cap, now))
        self.visitors = limits.Visitors(self.data / "visitors.sqlite", each, now)
        self.closed_on = None           # the day the shared daily cap last turned someone away
        self.trace = tracing.from_env(self.settings, env)
        self._built: tuple[str, Agent] | None = None
        self._building = threading.Lock()

    def forget_old(self) -> None:
        """Delete what is past its time: old conversations, and earlier days' visitors. On a
        clock, so it happens when nobody is asking."""
        for step in (lambda: memory.forget_old(self.saved, self.now().timestamp()),
                     self.visitors.forget_old):
            try:
                step()
            except Exception as e:      # tried again next time; the message could quote a question
                log.error("clean-up failed: %s", type(e).__name__)

    def off(self) -> bool:
        return (self.data / OFF).exists()

    def status(self) -> dict:
        """The data the agent would answer from. Raises Unavailable. Never calls the model."""
        try:
            r = self._http.get("/v1/health", timeout=5)
            body = r.json()
            found = body["status"] == "ok" and body["data_as_of"] if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError, LookupError, TypeError):
            found = None
        if not found:
            raise Unavailable("the statistics service isn't answering")
        try:
            conn = sqlite3.connect("file:%s?mode=ro&immutable=1" % quote(str(self.db)), uri=True)
            try:
                conn.execute("SELECT 1 FROM build_info LIMIT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            raise Unavailable("the database can't be read") from None
        return {"data_as_of": body["data_as_of"], "build_id": body.get("build_id")}

    def toolset(self, as_of: str):
        return tools.typed(self.db, self.api, as_of)

    def agent(self) -> Agent:
        as_of = self.status()["data_as_of"]
        with self._building:
            if not self._built or self._built[0] != as_of:
                self._built = as_of, Agent(self.provider, self.settings, self.toolset(as_of),
                                           self.ledger, checkpointer=self.saved, trace=self.trace)
            return self._built[1]


class Busy:
    """One question at a time in a conversation, or its turns could overwrite each other; and
    only AT_ONCE in all, for the NAS's sake."""

    def __init__(self, limit: int = AT_ONCE):
        self.limit, self.now = limit, set()
        self._lock = threading.Lock()

    @contextmanager
    def on(self, conversation: str):
        with self._lock:
            if conversation in self.now:
                raise HTTPException(409, "This conversation's last question is still being "
                                         "answered.")
            if len(self.now) >= self.limit:
                raise HTTPException(503, "Busy; try again shortly.", {"Retry-After": "10"})
            self.now.add(conversation)
        try:
            yield
        finally:
            with self._lock:
                self.now.discard(conversation)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=LONGEST_QUESTION)
    conversation_id: str | None = Field(None, pattern=ID)


class Answer(NamedTuple):
    conversation_id: str
    outcome: str
    text: str
    values: list[str]
    interpreted_as: str
    forecast: bool                       # the page then says it is an estimate, not a tip
    remaining_today: int | None          # None: not a visitor, so not limited


def visitor(service: Service, request: Request) -> str | None:
    """The visitor's address, for a request from the web server; None for any other, which comes
    from the home server itself. An address claimed by anyone else is ignored."""
    if not request.client or request.client.host != service.proxy:
        return None
    return request.headers.get(ADDRESS, "")


def until_tomorrow(service: Service) -> dict:
    now = service.now()
    return {"Retry-After": str(int((limits.midnight(now) - now).total_seconds()) + 1)}


def answer(service: Service, busy: Busy, q: Question, who: str | None = None,
           progress: Callable[[str], None] | None = None) -> Answer:
    """`progress` is told what is being done, first once the question has been accepted."""
    if service.off():
        raise HTTPException(503, "Ask the Analyst is switched off for the moment.")
    conversation = q.conversation_id or uuid.uuid4().hex
    counted = nullcontext() if who is None else service.visitors.question(who)
    try:
        with busy.on(conversation), counted:
            if progress:
                progress(READING)
            turn, given = ask_agent(service, conversation, q.question,
                                    progress and (lambda name: progress(STEPS.get(name, GETTING))))
    except limits.TooMany:
        raise HTTPException(429, "You have asked today's %d questions; please come back tomorrow."
                            % service.visitors.limit, until_tomorrow(service)) from None
    log.info("answered: %s, %.1f s, $%.4f", given.outcome, turn.seconds, turn.usd)
    left = None if who is None else service.visitors.left(who)
    return Answer(conversation, given.outcome, given.text, given.values, turn.about,
                  turn.forecast, left)


def event(name: str, data: dict) -> str:
    """One Server-Sent Event. JSON has no line breaks, so the data is one line."""
    return "event: %s\ndata: %s\n\n" % (name, json.dumps(data))


def stream(service: Service, busy: Busy, q: Question, who: str | None = None) -> Iterator[str]:
    """answer() as events: progress, then the checked reply or an error. A refusal to take the
    question is raised here, before there is a stream. The work has a thread of its own, so a
    visitor who leaves changes nothing: the reply is finished, saved and counted."""
    events: queue.Queue = queue.Queue()
    said = []

    def progress(text: str):
        if said[-1:] != [text]:
            said.append(text)
            events.put(("progress", {"text": text}))

    def work():
        try:
            events.put(("answer", answer(service, busy, q, who, progress)._asdict()))
        except HTTPException as e:
            events.put(("error", e))
        except Exception as e:       # the stream must end; the message could quote the question
            log.error("failed: %s", type(e).__name__)
            events.put(("error", HTTPException(500, "Something went wrong; please ask again.")))

    threading.Thread(target=work, daemon=True).start()
    first = events.get()
    if first[0] == "error":
        raise first[1]

    def send():
        name, data = first
        while True:
            if name == "error":
                wait = (data.headers or {}).get("Retry-After")
                yield event(name, {"status": data.status_code, "detail": data.detail,
                                   "retry_after": wait and int(wait)})
                return
            yield event(name, data)
            if name == "answer":
                return
            while True:
                try:
                    name, data = events.get(timeout=KEEP_ALIVE)
                    break
                except queue.Empty:
                    yield ": still working\n\n"

    return send()


def ask_agent(service: Service, conversation: str, question: str,
              progress: Callable[[str], None] | None = None):
    """The turn and its reply. Every way of getting none is an exception."""
    try:
        turn = service.agent().ask(conversation, question, progress)
    except Unavailable as e:
        raise HTTPException(503, "Unavailable: %s." % e) from None
    except limits.DayCapReached as e:
        log.warning("daily cap: %s", e)
        service.closed_on = service.now().date()
        raise HTTPException(429, "Today's limit for all visitors is reached; please come back "
                                 "tomorrow.", until_tomorrow(service)) from None
    except CapReached as e:
        log.warning("monthly cap: %s", e)
        raise HTTPException(503, "This month's spending limit is reached.") from None
    except ModelError as e:                              # the key, the credit or the model name
        log.error("model refused: %s", str(e)[:200])
        raise HTTPException(502, "The model can't be used at the moment.") from None
    service.closed_on = None                             # the model could be asked, so it is open
    given = turn.attempt.response
    if turn.attempt.status != "ok" or not given:
        log.warning("no answer: %s", turn.attempt.status)
        raise HTTPException(504 if turn.attempt.status == "timeout" else 502,
                            "No answer came back; please ask again.")
    return turn, given


def clean(service: Service, stop: threading.Event) -> None:
    while True:
        service.forget_old()
        if stop.wait(CLEAN_EVERY):
            return


def create_app(service: Service) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        cleaner = threading.Thread(target=clean, args=(service, stop), daemon=True)
        cleaner.start()
        try:
            yield
        finally:
            stop.set()
            cleaner.join(timeout=5)

    app = FastAPI(title="cricstat agent", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)
    busy = app.state.busy = Busy()

    @app.middleware("http")
    async def json_only(request: Request, call_next):
        # A web page elsewhere can post other types here without asking; not this one.
        kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if request.method == "POST" and kind != "application/json":
            return JSONResponse({"detail": "Send application/json."}, 415)
        return await call_next(request)

    @app.get("/v1/health")
    def health():
        try:
            return {"status": "ok", "model": service.settings.model, "off": service.off(),
                    **service.status()}
        except Unavailable as e:
            return JSONResponse({"status": "unavailable", "detail": str(e)}, 503)

    @app.get("/v1/quota")
    def quota(request: Request):
        who = visitor(service, request)
        left = service.visitors.limit if who is None else service.visitors.left(who)
        closed = service.closed_on == service.now().date()   # forgotten if the agent restarts
        return {"remaining_today": 0 if closed else left, "closed_today": closed,
                "limit_today": service.visitors.limit,
                "resets_at": limits.midnight(service.now()).strftime("%Y-%m-%dT%H:%M:%SZ")}

    @app.post("/v1/ask")
    def ask(q: Question, request: Request):
        return answer(service, busy, q, visitor(service, request))._asdict()

    @app.post("/v1/ask/stream")
    def ask_stream(q: Question, request: Request):
        return StreamingResponse(
            stream(service, busy, q, visitor(service, request)), media_type="text/event-stream",
            # Nginx would otherwise hold the events back until the end.
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app


def selftest(service: Service) -> list[str]:
    """What must work before an image goes live: the data, one typed tool, one SQL query, the
    conversation file, and that the key can use the model. No question is asked, so no cost."""
    done = ["data as of %s" % service.status()["data_as_of"]]
    toolset = service.toolset("today")
    for name, args in [("resolve_team", {"name": "India"}),
                       ("run_sql", {"query": "SELECT COUNT(*) FROM v_team_record"})]:
        result, failed = toolset.call(name, args)
        if failed or '"status":"ok"' not in result:
            raise Unavailable("%s failed: %s" % (name, result[:200]))
        done.append("%s ok" % name)
    service.agent()
    done.append("agent built, conversation file open")
    if service.settings.provider in KEYS and hasattr(service.provider, "check"):
        service.provider.check()
        done.append("key accepted for %s" % service.settings.model)
    return done


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    action = argv[0] if argv else "serve"
    if action not in ("serve", "selftest"):
        print("usage: python -m cricstat_agent.service [serve|selftest]", file=sys.stderr)
        return 64
    os.umask(0o077)              # conversations and the spending record are for this service only
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        service = Service()
        if action == "selftest":
            print("\n".join(selftest(service)))
            return 0
    except (SettingsError, Unavailable, ModelError, OSError, sqlite3.Error, ValueError) as e:
        print("error: %s" % str(e)[:300], file=sys.stderr)
        return 1
    import uvicorn
    uvicorn.run(create_app(service), host="0.0.0.0", port=8000, workers=1, server_header=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
