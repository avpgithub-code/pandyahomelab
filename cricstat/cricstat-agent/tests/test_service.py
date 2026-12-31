"""The endpoint, with prepared model replies over cricstat-api's own fixture data. No network."""
import importlib.util
import json
import os
import subprocess
import sys
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_graph import says

from cricstat_agent import limits
from cricstat_agent import service as svc
from cricstat_agent.loop import SUBMIT
from cricstat_agent.providers import ModelError, Prices, ToolCall, Usage
from cricstat_agent.spending import CapReached

CRICSTAT = Path(__file__).resolve().parents[2]
# The fixture database is the tools' tests' one.
_spec = importlib.util.spec_from_file_location(
    "tools_conftest", CRICSTAT / "cricstat-tools" / "tests" / "conftest.py")
_tools = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_tools)
home, client = _tools.home, _tools.client

PAID = {"LLM_PRICE_INPUT": "2", "LLM_PRICE_OUTPUT": "10"}


class Script:
    def __init__(self, *replies):
        self.replies, self.systems = list(replies), []

    def request(self, system, tools, items):
        self.systems.append(system)
        return {"items": list(items), "max_tokens": 10}

    def send(self, request, seconds):
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def refuse(text="I only help with cricket."):
    return says(ToolCall("s", SUBMIT, {"outcome": "refusal", "values": [], "text": text}))


@pytest.fixture
def make(tmp_path, home, client):
    def build(*replies, now=limits.utc_now, **env):
        env = {"LLM_PROVIDER": "fake", "AGENT_DATA": str(tmp_path),
               "CRICSTAT_DB": str(home / "data" / "db" / "cricstat.sqlite"), **env}
        script = Script(*replies)
        return svc.Service(env, provider=script, api_http=client, now=now), script
    return build


def web(service):
    app = svc.create_app(service)
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_a_question_and_its_follow_up(make):
    service, _ = make(refuse("First."), refuse("Second."))
    _, http = web(service)
    first = http.post("/v1/ask", json={"question": "Hello?"}).json()
    assert (first["outcome"], first["text"]) == ("refusal", "First.")
    again = http.post("/v1/ask", json={"question": "And?",
                                       "conversation_id": first["conversation_id"]}).json()
    assert again["conversation_id"] == first["conversation_id"] and again["text"] == "Second."
    saved = service.saved.get({"configurable": {"thread_id": first["conversation_id"]}})
    assert len(saved["channel_values"]["exchanges"]) == 2


@pytest.mark.parametrize("body", [
    {}, {"question": "   "}, {"question": "x" * 501}, {"question": "a", "extra": 1},
    {"question": "a", "conversation_id": "someone-else"}])
def test_bad_requests_never_reach_the_model(make, body):
    service, script = make()
    assert web(service)[1].post("/v1/ask", json=body).status_code == 422
    assert script.systems == []


def test_only_json_from_known_names(make):
    service, script = make()
    app, http = web(service)
    for headers in ({"content-type": "text/plain"}, {}):
        r = http.post("/v1/ask", content=json.dumps({"question": "a"}), headers=headers)
        assert r.status_code == 415
    other = TestClient(app, base_url="http://example.com")
    assert other.get("/v1/health").status_code == 400
    assert script.systems == []


def test_health_says_what_is_wrong_without_asking_the_model(make, tmp_path):
    service, script = make()
    ok = web(service)[1].get("/v1/health")
    assert ok.status_code == 200 and ok.json()["status"] == "ok" and ok.json()["data_as_of"]
    broken, _ = make(CRICSTAT_DB=str(tmp_path / "none.sqlite"))
    r = web(broken)[1].get("/v1/health")
    assert r.status_code == 503 and r.json()["detail"] == "the database can't be read"
    assert script.systems == []


def test_the_instructions_follow_the_data(make):
    service, script = make(refuse(), refuse())
    _, http = web(service)
    http.post("/v1/ask", json={"question": "a"})
    real = service.status()
    service.status = lambda: {**real, "data_as_of": "2099-01-01"}
    http.post("/v1/ask", json={"question": "b"})
    assert real["data_as_of"] in script.systems[0] and "2099-01-01" in script.systems[1]


def test_one_question_at_a_time_in_a_conversation_and_two_in_all(make):
    service, script = make()
    app, http = web(service)
    one = "a" * 32
    with app.state.busy.on(one):
        r = http.post("/v1/ask", json={"question": "a", "conversation_id": one})
        assert r.status_code == 409
        with app.state.busy.on("b" * 32):
            r = http.post("/v1/ask", json={"question": "a"})
            assert r.status_code == 503 and r.headers["retry-after"] == "10"
    assert app.state.busy.now == set() and script.systems == []


@pytest.mark.parametrize("reply, status", [
    (ModelError("HTTP 401", fatal=True), 502),
    (ModelError("no answer in time", timeout=True), 504),
    (ModelError("HTTP 400", billed=False), 502)])
def test_a_model_that_fails(make, reply, status):
    service, _ = make(reply)
    r = web(service)[1].post("/v1/ask", json={"question": "a"})
    assert r.status_code == status and "HTTP" not in r.text


def test_the_monthly_limit_stops_questions_before_they_are_sent(make):
    service, script = make(AGENT_MONTHLY_CAP_USD="0.000001", **PAID)
    r = web(service)[1].post("/v1/ask", json={"question": "a"})
    assert r.status_code == 503 and "spending limit" in r.json()["detail"]


def test_each_month_has_its_own_total(tmp_path):
    from datetime import UTC, datetime
    now = [datetime(2027, 1, 31, tzinfo=UTC)]
    ledger = limits.MonthlyLedger(tmp_path, 1.0, lambda: now[0])
    prices = Prices(input=1, output=1, cache_read=1, cache_write=1)
    held = ledger.reserve(0.9)
    with pytest.raises(CapReached):
        ledger.reserve(0.2)
    now[0] = datetime(2027, 2, 1, tzinfo=UTC)
    ledger.reserve(0.9)                                  # a new month
    ledger.settle(held, Usage(input=100_000), prices)    # January's, settled in February
    assert ledger._period("spend-2027-01").total() == pytest.approx(0.1)
    assert ledger._period("spend-2027-02").total() == pytest.approx(0.9)


def test_selftest_uses_the_tools_and_asks_nothing(make):
    service, script = make()
    done = svc.selftest(service)
    assert "resolve_team ok" in done and "run_sql ok" in done and script.systems == []


def test_the_files_are_for_the_service_only(tmp_path):
    """As a program of its own, as the container runs it."""
    # pytest's own path setting doesn't reach another program.
    paths = os.pathsep.join(str(CRICSTAT / p) for p in ("cricstat-agent", "cricstat-tools"))
    env = {**os.environ, "PYTHONPATH": paths, "LLM_PROVIDER": "lmstudio", "LLM_MODEL": "m",
           "PHOENIX_URL": "",
           "AGENT_DATA": str(tmp_path), "CRICSTAT_API_URL": "http://127.0.0.1:9"}
    done = subprocess.run([sys.executable, "-m", "cricstat_agent.service", "selftest"], env=env,
                          capture_output=True, text=True, cwd=CRICSTAT / "cricstat-agent")
    assert done.returncode == 1 and "statistics service" in done.stderr
    assert (tmp_path / "memory.sqlite").stat().st_mode & 0o077 == 0


def test_a_predictor_reply_says_so_and_so_does_a_follow_up_without_a_look_up(make):
    looked = says(ToolCall("t", "predictor_info", {}))
    given = {"outcome": "answer", "values": [], "text": "India are one of the favourites."}
    service, _ = make(looked, says(ToolCall("s", SUBMIT, given)),
                      says(ToolCall("s", SUBMIT, given)), refuse())
    built = service.toolset
    # The fixture data has no forecast, so the look-up is answered here.
    service.toolset = lambda as_of: built(as_of)._replace(
        call=lambda name, args: ('{"status":"ok","data":{}}', False))
    _, http = web(service)
    first = http.post("/v1/ask", json={"question": "Will India win?"}).json()
    assert (first["outcome"], first["forecast"]) == ("answer", True)
    same = {"conversation_id": first["conversation_id"]}
    assert http.post("/v1/ask", json={"question": "Sure?", **same}).json()["forecast"] is True
    assert http.post("/v1/ask", json={"question": "Bet?", **same}).json()["forecast"] is False


MATCH = {"status": "ok", "data": {"fixtures": [
    {"date": "2027-10-17", "venue": "Centurion",
     "chances_pct": {"India": 71.4, "Pakistan": 27.6, "tie": 1.0, "no_result": "<0.1"}}]}}


@pytest.mark.parametrize("text, estimate", [
    ("They meet on 17 October 2027. India have a 71.4% chance.", True),
    ("India are at 71 percent, Pakistan at 28 per cent.", True),
    ("They meet on 17 October 2027 in Centurion.", False)])
def test_match_chances_are_an_estimate_but_dates_and_venues_are_not(make, text, estimate):
    given = {"outcome": "answer", "values": [], "text": text}
    service, _ = make(says(ToolCall("t", "fixtures", {})), says(ToolCall("s", SUBMIT, given)),
                      says(ToolCall("s", SUBMIT, given)))
    built = service.toolset
    service.toolset = lambda as_of: built(as_of)._replace(
        call=lambda name, args: (json.dumps(MATCH), False))
    _, http = web(service)
    first = http.post("/v1/ask", json={"question": "India v Pakistan?"}).json()
    assert (first["outcome"], first["forecast"]) == ("answer", estimate)
    same = {"conversation_id": first["conversation_id"]}       # nothing looked up: as before
    assert http.post("/v1/ask", json={"question": "Sure?", **same}).json()["forecast"] is estimate


def test_old_conversations_and_visitors_are_deleted_with_nobody_asking(make, monkeypatch):
    later = [timedelta(0)]
    service, _ = make(refuse(), now=lambda: limits.utc_now() + later[0])
    with web(service)[1] as http:
        first = http.post("/v1/ask", json={"question": "Hello?"}).json()
    config = {"configurable": {"thread_id": first["conversation_id"]}}
    with service.visitors.question("203.0.113.5"):
        pass
    rows = "SELECT COUNT(*) FROM asked"
    service.forget_old()
    assert service.saved.get(config) and service.visitors._db.execute(rows).fetchone() == (1,)

    later[0] = timedelta(days=31)
    cleaned = threading.Event()
    real = service.forget_old
    monkeypatch.setattr(service, "forget_old", lambda: (real(), cleaned.set()))
    with web(service)[1]:                       # starting the service is enough
        assert cleaned.wait(10)
    assert service.saved.get(config) is None
    assert service.visitors._db.execute(rows).fetchone() == (0,)
