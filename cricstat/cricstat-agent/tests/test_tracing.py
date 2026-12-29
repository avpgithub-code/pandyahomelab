"""Sending traces, to a pretend Phoenix. No network."""
import json

import httpx
from test_graph import FREE, agent, look_up, submit

from cricstat_agent import tracing


class Pretend:
    """Takes spans as Phoenix does: a request with one it has already is refused whole."""

    def __init__(self, *first):
        self.first, self.spans, self.paths = list(first), {}, []

    def __call__(self, request):
        self.paths.append(request.url.path)
        if self.first:
            return httpx.Response(self.first.pop(0))
        data = json.loads(request.content)["data"]
        have = [s["context"] for s in data if s["context"]["span_id"] in self.spans]
        if have:
            return httpx.Response(400, json={"detail": json.dumps({"duplicate_spans": have})})
        self.spans |= {s["context"]["span_id"]: s for s in data}
        return httpx.Response(202, json={})


def traced(tmp_path, pretend, *replies):
    phoenix = tracing.Phoenix("http://phoenix:6006", FREE, transport=httpx.MockTransport(pretend))
    a, _ = agent(tmp_path, *replies)
    a.trace = phoenix
    return a, phoenix


def test_a_question_arrives_with_its_steps(tmp_path):
    pretend = Pretend()
    a, phoenix = traced(tmp_path, pretend, look_up(), submit("15209"))
    a.ask("talk", "How many runs?")
    phoenix.flush()
    assert pretend.paths == ["/v1/projects/cricstat-agent/spans"]
    top, *under = pretend.spans.values()
    assert (top["name"], top["span_kind"], top["parent_id"]) == ("question", "AGENT", None)
    assert [s["span_kind"] for s in under] == ["LLM", "TOOL", "LLM"]
    assert {s["parent_id"] for s in under} == {top["context"]["span_id"]}
    assert {s["context"]["trace_id"] for s in under} == {top["context"]["trace_id"]}
    assert top["attributes"]["session.id"] == "talk"
    assert top["attributes"]["input.value"] == "How many runs?"
    assert "15209" in top["attributes"]["output.value"]
    assert under[1]["attributes"]["tool.name"] == "player_stats"


def test_a_withheld_reply_shows_why(tmp_path):
    pretend = Pretend()
    a, phoenix = traced(tmp_path, pretend, submit("12000"))
    a.ask("talk", "How many runs?")
    phoenix.flush()
    top = next(iter(pretend.spans.values()))
    assert "12000" in top["attributes"]["metadata"]["notes"][0]


def test_the_answer_comes_even_if_phoenix_is_broken(tmp_path, caplog):
    def down(request):
        raise httpx.ConnectError("How many runs?")

    a, phoenix = traced(tmp_path, down, look_up(), submit("15209"))
    assert a.ask("talk", "How many runs?").attempt.response.values == ["15209"]
    phoenix.flush()
    assert "ConnectError" in caplog.text and "How many" not in caplog.text


def test_a_full_queue_is_tried_again_and_spans_go_once():
    pretend = Pretend(503)
    some = [tracing.span("x", "CHAIN", "t", None, "2026-12-29T00:00:00+00:00", 1, True)
            for _ in range(2)]
    with tracing.client("http://p", transport=httpx.MockTransport(pretend)) as http:
        assert tracing.post(http, "p", some[:1], sleep=lambda _: None) == 1
        assert tracing.post(http, "p", some) == 1          # one was there already
        assert tracing.post(http, "p", some) == 0
    assert len(pretend.spans) == 2


def test_tracing_is_off_unless_an_address_is_set():
    assert tracing.from_env(FREE, {}) is None
    assert isinstance(tracing.from_env(FREE, {"PHOENIX_URL": "http://p:6006"}), tracing.Phoenix)
