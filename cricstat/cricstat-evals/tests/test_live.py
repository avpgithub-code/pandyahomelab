"""A run against the service: the real endpoint in this process, the fake model, and a stand-in
for Phoenix's span API. No network and no real model."""
import uuid

import httpx
import pytest
from cricstat_agent import service as svc
from cricstat_agent import tracing
from cricstat_agent.providers import ModelError
from cricstat_agent.spending import Ledger, whole_lines
from fastapi.testclient import TestClient

from cricstat_evals import gold, live, runs, snapshot
from cricstat_evals.cases import Case
from cricstat_evals.fake import Fake


def case(i, *asks, **expect):
    return Case(id=i, topic="other", difficulty="easy",
                turns=[{"ask": a, "expect": expect or {"facts": [
                    {"label": "matches", "kind": "number", "sql": "SELECT COUNT(*) FROM matches",
                     "tool": {"name": "predictor_info"}}]}} for a in asks])


CASES = [case("a", "How many matches?"), case("b", "How many games?", "Are you sure?"),
         case("c", "Will it rain?", outcome="refusal")]


class Spans:
    """Phoenix, as far as the runner reads it. `keep` False: the traces are lost."""

    def __init__(self):
        self.saved, self.keep = [], True

    def add(self, thread, turn, settings):
        if not self.keep:
            return
        for s in tracing.turn_spans(turn, "question", uuid.uuid4().hex, None, settings,
                                    session__id=thread):
            out = tracing.as_phoenix(s)              # Phoenix gives metadata back flattened
            for k, v in out["attributes"].pop("metadata", {}).items():
                out["attributes"]["metadata." + k] = v
            self.saved.append(out)

    def client(self):
        def get(request):
            q = request.url.params
            found = [s for s in self.saved
                     if q.get("span_kind") in (None, s["span_kind"])
                     and q.get("trace_id") in (None, s["context"]["trace_id"])
                     and ("attribute" not in q or q["attribute"] == 'session.id:"%s"'
                          % s["attributes"].get("session.id"))]
            return httpx.Response(200, json={"data": found})
        return httpx.Client(base_url="http://phoenix", transport=httpx.MockTransport(get))


@pytest.fixture
def agent(snap, tmp_path):
    """The service over the snapshot, answering with the fake model."""
    with snapshot.api(snap) as api:
        (tmp_path / "data").mkdir()
        service = svc.Service(
            {"LLM_PROVIDER": "fake", "AGENT_DATA": str(tmp_path / "data"),
             "CRICSTAT_DB": str(snap / snapshot.FILES[0])},
            provider=Fake(CASES, gold.resolve_all(CASES, snap)), api_http=api._http)
        spans = Spans()
        service.trace = lambda thread, turn: spans.add(thread, turn, service.settings)
        yield service, spans, TestClient(svc.create_app(service), base_url="http://127.0.0.1")


def go(snap, tmp_path, agent, cap=1.0, paid=True):
    _, spans, http = agent
    return live.run(CASES, snap, tmp_path, "r", http, spans.client(), cap, paid,
                    say=lambda _: None, sleep=lambda _: None)


def test_a_full_run(snap, tmp_path, agent):
    assert go(snap, tmp_path, agent) == "finished"
    saved = whole_lines(tmp_path / "r" / "results.jsonl")
    assert [(r["case"], r["verdict"], len(r["turns"])) for r in saved] == [
        ("a", "correct", 1), ("b", "correct", 2), ("c", "correct", 1)]
    first = saved[0]["turns"][0]
    assert first["tools"] == ["predictor_info"] and first["usage"]["input"] > 0
    assert first["traced"] and not first["attempt"]["as_text"] and first["waited"] >= 0
    report = runs.report(CASES, snap, tmp_path / "r")
    assert "3 of   3 right" in report and "not counted as right: none" in report
    assert "waited for the service" in report and "no trace" not in report
    assert Ledger(tmp_path / "spend.jsonl", 1.0).total() == 0          # the fake model is free


def test_a_lost_trace_is_said_and_stays_counted(snap, tmp_path, agent):
    agent[1].keep = False
    assert go(snap, tmp_path, agent) == "finished"
    assert "no trace, so not checked for that: a, b, c" in runs.report(CASES, snap, tmp_path / "r")
    total = Ledger(tmp_path / "spend.jsonl", 1.0).total()
    assert total == pytest.approx(4 * live.MOST_PER_TURN)


def test_the_cap_and_the_paid_flag(snap, tmp_path, agent):
    with pytest.raises(runs.RunError, match="--paid and --cap"):
        go(snap, tmp_path, agent, paid=False)
    agent[1].keep = False
    assert go(snap, tmp_path, agent, cap=0.03).startswith("stopped at the spending cap")
    assert len(whole_lines(tmp_path / "r" / "results.jsonl")) == 1


def test_other_data_stops_the_run(snap, tmp_path, agent, monkeypatch):
    service = agent[0]
    real = service.status
    monkeypatch.setattr(service, "status", lambda: {**real(), "build_id": 999})
    with pytest.raises(runs.RunError, match="build 999"):
        go(snap, tmp_path, agent)


def test_no_answer_and_a_refused_model(snap, tmp_path, agent):
    service, spans, http = agent
    good = service.provider.send

    def fails(error):
        def send(request, seconds):
            raise error
        service.provider.send = send

    talk = live.Service(http, spans.client(), snapshot.manifest(snap),
                        Ledger(tmp_path / "s.jsonl", 1.0), sleep=lambda _: None).conversation()
    fails(ModelError("lost"))
    assert talk.ask("How many matches?").attempt.status == "error"
    fails(ModelError("garbled", garbled=True))          # the model's own fault
    assert talk.ask("How many matches?").attempt.status == "unreadable"
    fails(ModelError("no credit", fatal=True))
    with pytest.raises(runs.RunError, match="can't be used"):
        talk.ask("How many matches?")
    service.provider.send = good
