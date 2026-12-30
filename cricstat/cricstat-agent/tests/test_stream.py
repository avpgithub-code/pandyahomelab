"""The streaming endpoint. No network."""
# ruff: noqa: F811 - the imported fixtures are named again by the tests that use them
import json
import time

from test_graph import says
from test_limits import ME, PROXIED
from test_service import client, home, make, refuse, web  # noqa: F401 - fixtures

from cricstat_agent import checks
from cricstat_agent import service as svc
from cricstat_agent.loop import SUBMIT
from cricstat_agent.providers import ModelError, ToolCall


def looks_up(tool, **args):
    return says(ToolCall("t", tool, args))


def ask(http, headers=ME):
    return http.post("/v1/ask/stream", json={"question": "a"}, headers=headers)


def events(body):
    out = []
    for block in body.split("\n\n"):
        if block and not block.startswith(":"):
            name, data = block.split("\n")
            out.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def test_the_steps_then_the_answer(make):
    service, _ = make(looks_up("resolve_team", name="India"),
                      looks_up("run_sql", query="SELECT COUNT(*) FROM v_team_record"),
                      looks_up("run_sql", query="SELECT COUNT(*) FROM v_team_record"),
                      refuse("Done."), **PROXIED)
    r = ask(web(service)[1])
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["x-accel-buffering"] == "no"
    got = events(r.text)
    assert [d["text"] for n, d in got if n == "progress"] == [
        "Reading your question", "Looking up the team", "Getting the statistics",
        "Checking the answer"]
    assert got[-1][0] == "answer" and got[-1][1]["text"] == "Done."
    assert got[-1][1]["remaining_today"] == 19 and len(got) == 5


def test_a_withheld_answer_never_shows_its_figures(make):
    made_up = says(ToolCall("s", SUBMIT, {"outcome": "answer", "values": ["48213"],
                                          "text": "He scored 48213 runs."}))
    service, _ = make(made_up)
    r = ask(web(service)[1])
    assert "48213" not in r.text
    assert events(r.text)[-1][1]["text"] == checks.NO_DATA


def test_refused_before_the_stream_starts(make, tmp_path):
    service, script = make(refuse(), AGENT_VISITOR_DAILY="1", **PROXIED)
    app, http = web(service)
    with app.state.busy.on("a" * 32), app.state.busy.on("b" * 32):
        assert ask(http).status_code == 503
    assert ask(http).status_code == 200
    over = ask(http)
    assert over.status_code == 429 and over.headers["retry-after"]
    (tmp_path / "off").touch()
    assert ask(http).status_code == 503 and len(script.systems) == 1


def test_a_later_failure_is_an_event_and_costs_nothing(make):
    service, _ = make(ModelError("HTTP 500", billed=False), **PROXIED)
    http = web(service)[1]
    name, data = events(ask(http).text)[-1]
    assert (name, data["status"], data["retry_after"]) == ("error", 502, None)
    assert http.get("/v1/quota", headers=ME).json()["remaining_today"] == 20


def test_an_unexpected_fault_ends_the_stream(make, caplog):
    service, _ = make(RuntimeError("the question was: a secret"))
    name, data = events(ask(web(service)[1]).text)[-1]
    assert (name, data["status"]) == ("error", 500)
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_a_visitor_who_leaves_is_still_counted(make):
    service, _ = make(refuse(), **PROXIED)
    busy = svc.Busy()
    sending = svc.stream(service, busy, svc.Question(question="a"), ME["cf-connecting-ip"])
    assert "Reading your question" in next(sending)
    sending.close()
    deadline = time.monotonic() + 10
    while busy.now and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not busy.now and service.visitors.left(ME["cf-connecting-ip"]) == 19


def test_a_quiet_stream_says_it_is_still_there(make, monkeypatch):
    monkeypatch.setattr(svc, "KEEP_ALIVE", 0.01)
    service, script = make(refuse())
    send = script.send
    script.send = lambda *a: (time.sleep(0.2), send(*a))[1]
    body = ask(web(service)[1]).text
    assert ": still working\n\n" in body and events(body)[-1][0] == "answer"
