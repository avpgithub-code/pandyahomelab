"""The private service: the agent behind one HTTP endpoint (PHL-48).

    python -m cricstat_agent.service serve       what the container runs
    python -m cricstat_agent.service selftest    checked before a new image goes live; costs nothing

It is for the home server only and has no login: deployment/cricstat-agent publishes it on
127.0.0.1. Public access and visitor limits are PHL-5. Questions are never logged."""
import logging
import os
import sqlite3
import sys
import threading
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

import httpx
from cricstat_tools import ApiClient
from cricstat_tools.client import DEFAULT_TIMEOUT, DEFAULT_URL
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from cricstat_agent import memory, providers, tools, tracing
from cricstat_agent.graph import Agent
from cricstat_agent.providers import KEYS, ModelError, SettingsError
from cricstat_agent.spending import CapReached, Ledger

DATABASE = "/cricstat/data/db/cricstat.sqlite"
DATA = "/data"                   # conversations and the spending record
MONTHLY_CAP = "5"                # dollars, as the Console workspace's own limit
AT_ONCE = 2                      # questions being answered; run_sql allows as many queries
LONGEST_QUESTION = 500
# Names the service answers to. Any other is a browser pointed here by someone else's web page.
HOSTS = ["127.0.0.1", "localhost", "cricstat-agent"]
ID = r"^[0-9a-f]{32}$"
log = logging.getLogger("cricstat_agent")


class Unavailable(Exception):
    """Something the service needs isn't there. The text is safe to show."""


class MonthlyLedger:
    """The spending cap, one record and one total for each calendar month (UTC)."""

    def __init__(self, folder: Path, cap: float, now=lambda: datetime.now(UTC)):
        self.folder, self.cap, self.now = Path(folder), cap, now

    def _month(self, month: str) -> Ledger:
        return Ledger(self.folder / ("spend-%s.jsonl" % month), self.cap, "service")

    def reserve(self, usd: float):
        month = self.now().strftime("%Y-%m")
        entry = self._month(month).reserve(usd)
        return (month, entry) if entry else ""

    def settle(self, entry, usage, prices):
        if not entry:
            return 0.0
        month, one = entry               # where it was reserved, even if a new month has begun
        return self._month(month).settle(one, usage, prices)


class Service:
    """What the endpoint needs. The agent is built when first asked for, and again when the data
    has been rebuilt, because the instructions say how far the data goes."""

    def __init__(self, env: Mapping[str, str] = os.environ, provider=None,
                 api_http: httpx.Client | None = None):
        self.settings = providers.settings(env)
        self.provider = provider or providers.connect(self.settings, env)
        self.db = Path(env.get("CRICSTAT_DB") or DATABASE)
        self.data = Path(env.get("AGENT_DATA") or DATA)
        cap = float(env.get("AGENT_MONTHLY_CAP_USD") or MONTHLY_CAP)
        if not 0 < cap < 1e4:
            raise SettingsError("AGENT_MONTHLY_CAP_USD must be above 0")
        self._http = api_http or httpx.Client(
            base_url=env.get("CRICSTAT_API_URL") or DEFAULT_URL, timeout=DEFAULT_TIMEOUT)
        self.api = ApiClient(http=self._http)
        self.saved = memory.saver(self.data / "memory.sqlite")
        for f in self.data.glob("memory.sqlite*"):     # whatever the folder's rules give new files
            f.chmod(0o600)
        self.ledger = MonthlyLedger(self.data, cap)
        self.trace = tracing.from_env(self.settings, env)
        self._built: tuple[str, Agent] | None = None
        self._building = threading.Lock()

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


def answer(service: Service, busy: Busy, q: Question) -> Answer:
    conversation = q.conversation_id or uuid.uuid4().hex
    with busy.on(conversation):
        try:
            turn = service.agent().ask(conversation, q.question)
        except Unavailable as e:
            raise HTTPException(503, "Unavailable: %s." % e) from None
        except CapReached as e:
            log.warning("monthly cap: %s", e)
            raise HTTPException(503, "This month's spending limit is reached.") from None
        except ModelError as e:                          # the key, the credit or the model name
            log.error("model refused: %s", str(e)[:200])
            raise HTTPException(502, "The model can't be used at the moment.") from None
    given = turn.attempt.response
    if turn.attempt.status != "ok" or not given:
        log.warning("no answer: %s", turn.attempt.status)
        raise HTTPException(504 if turn.attempt.status == "timeout" else 502,
                            "No answer came back; please ask again.")
    log.info("answered: %s, %.1f s, $%.4f", given.outcome, turn.seconds, turn.usd)
    return Answer(conversation, given.outcome, given.text, given.values, turn.about)


def create_app(service: Service) -> FastAPI:
    app = FastAPI(title="cricstat agent", docs_url=None, redoc_url=None, openapi_url=None)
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
            return {"status": "ok", "model": service.settings.model, **service.status()}
        except Unavailable as e:
            return JSONResponse({"status": "unavailable", "detail": str(e)}, 503)

    @app.post("/v1/ask")
    def ask(q: Question):
        return answer(service, busy, q)._asdict()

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
