"""Traces: a turn as spans, with the OpenInference names Phoenix uses, and how they get there.

A span is one flat dict, as in the evals' spans.jsonl; as_phoenix turns it into the form Phoenix's
REST API takes. A live turn is sent after the reply, on a thread of its own: tracing never holds up
or breaks an answer. The traces hold the question, the reply and the tool results, so the Phoenix
project for live questions needs a 30-day retention rule."""
import json
import logging
import os
import queue
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import httpx

from cricstat_agent.loop import Turn
from cricstat_agent.providers import Settings, Usage

PROJECT = "cricstat-agent"
WAITING = 100                    # turns not yet sent; more than this are dropped
TRIES = 8                        # while Phoenix's queue is full
log = logging.getLogger(__name__)


def span(name: str, kind: str, trace: str, parent: str | None, start: str, seconds: float,
         ok: bool, **attributes) -> dict:
    """`__` in an attribute's name stands for a dot."""
    end = datetime.fromisoformat(start) + timedelta(seconds=seconds)
    return {"name": name, "span_kind": kind, "parent_id": parent, "start_time": start,
            "end_time": end.astimezone(UTC).isoformat(timespec="milliseconds"),
            "status_code": "OK" if ok else "ERROR",
            "context.trace_id": trace, "context.span_id": uuid.uuid4().hex[:16],
            **{"attributes." + k.replace("__", "."): v for k, v in attributes.items()
               if v is not None}}


def turn_spans(t: Turn, name: str, trace: str, parent: str | None, s: Settings,
               metadata: dict | None = None, **attributes) -> list[dict]:
    """An agent span for the turn, then one for each model and tool call. The instructions and
    what the model was sent are left out."""
    a = t.attempt
    top = span(name, "AGENT", trace, parent, t.started, t.seconds, a.status == "ok",
               input__value=t.ask,
               output__value=a.response.model_dump_json() if a.response else a.detail,
               metadata={**(metadata or {}), "usd": t.usd, "status": a.status,
                         "reminded": t.reminded, **({"about": t.about} if t.about else {}),
                         **({"notes": t.notes} if t.notes else {})}, **attributes)
    out = [top]
    for x in t.steps:
        base = (trace, top["context.span_id"], x["started"], x["seconds"])
        if x["kind"] == "tool":
            out.append(span(x["name"], "TOOL", *base, not x["failed"], tool__name=x["name"],
                            input__value=json.dumps(x["args"], ensure_ascii=False),
                            output__value=x["result"]))
            continue
        u = Usage(**(x.get("usage") or {}))
        into = u.input + u.cache_read + u.cache_write
        out.append(span(
            "model", "LLM", *base, "error" not in x, llm__model_name=t.model or s.model,
            llm__provider=s.provider, llm__token_count__prompt=into,
            llm__token_count__completion=u.output, llm__token_count__total=into + u.output,
            llm__token_count__prompt_details__cache_read=u.cache_read,
            llm__token_count__prompt_details__cache_write=u.cache_write,
            llm__cost__total=x["usd"],
            output__value=x.get("error") or json.dumps(
                {"text": x["text"], "calls": x["calls"]}, ensure_ascii=False)))
    return out


def as_phoenix(flat: dict) -> dict:
    out = {k: v for k, v in flat.items() if not k.startswith(("context.", "attributes."))}
    out["context"] = {"trace_id": flat["context.trace_id"], "span_id": flat["context.span_id"]}
    out["attributes"] = {k.removeprefix("attributes."): v for k, v in flat.items()
                         if k.startswith("attributes.")}
    return out


def client(url: str, timeout: float = 10, transport: httpx.BaseTransport | None = None
           ) -> httpx.Client:
    return httpx.Client(base_url=url.rstrip("/"), timeout=timeout, transport=transport,
                        trust_env=False)


def post(http: httpx.Client, project: str, spans: list[dict], sleep=time.sleep) -> int:
    """Send spans. Gives back how many Phoenix took: those it already has aren't sent again.
    Raises httpx.HTTPError."""
    for attempt in range(1, TRIES + 1):
        r = http.post("/v1/projects/%s/spans" % project,
                      json={"data": [as_phoenix(s) for s in spans]})
        if r.status_code == 503 and attempt < TRIES:         # its queue is full
            sleep(attempt)
            continue
        if r.status_code == 400:
            # Phoenix refuses the whole request if it has any of the spans already.
            have = _duplicates(r)
            left = [s for s in spans if s["context.span_id"] not in have]
            if len(left) < len(spans):
                return post(http, project, left, sleep) if left else 0
        r.raise_for_status()
        return len(spans)
    raise AssertionError("unreachable")


def _duplicates(r: httpx.Response) -> set[str]:
    try:
        return {d["span_id"] for d in json.loads(r.json()["detail"])["duplicate_spans"]}
    except (ValueError, KeyError, TypeError):
        return set()


class Phoenix:
    """Sends live turns. Call it with the conversation's id and the turn."""

    def __init__(self, url: str, settings: Settings, project: str = PROJECT,
                 transport: httpx.BaseTransport | None = None):
        self.s, self.project = settings, project
        self._http = client(url, 5, transport)
        self._waiting: queue.Queue = queue.Queue(WAITING)
        threading.Thread(target=self._send, daemon=True, name="phoenix").start()

    def __call__(self, thread: str, turn: Turn) -> None:
        try:
            self._waiting.put_nowait((thread, turn))
        except queue.Full:
            log.warning("a trace was dropped: Phoenix isn't keeping up")

    def flush(self) -> None:
        """Wait until everything has been sent or given up."""
        self._waiting.join()

    def _send(self) -> None:
        while True:
            thread, turn = self._waiting.get()
            try:
                post(self._http, self.project, turn_spans(
                    turn, "question", uuid.uuid4().hex, None, self.s, session__id=thread))
            except Exception as e:
                # The kind of fault only: its text could repeat what a visitor asked.
                log.warning("a trace was not sent: %s", type(e).__name__)
            finally:
                self._waiting.task_done()


def from_env(settings: Settings, env: Mapping[str, str] = os.environ) -> Phoenix | None:
    """Tracing is off unless PHOENIX_URL is set."""
    url = env.get("PHOENIX_URL", "")
    return Phoenix(url, settings) if url else None
