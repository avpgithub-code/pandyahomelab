"""The graph around the loop, with a model that gives prepared replies. No network or real model."""
import json

import pytest
from langsmith import utils as langsmith_utils

from cricstat_agent import checks
from cricstat_agent.graph import Agent
from cricstat_agent.loop import SUBMIT, Toolset
from cricstat_agent.providers import ModelError, Prices, Reply, Settings, ToolCall, Usage
from cricstat_agent.replies import Response
from cricstat_agent.spending import CapReached, Ledger

FREE = Settings(provider="fake", model="fake", base_url="")
PAID = FREE.model_copy(update={"prices": Prices(input=2, output=10, cache_read=0.1,
                                               cache_write=2.5)})
SYSTEM = "Data from 2001 to 2026-12-14. Forecast of the 2027 World Cup."
FOUND = json.dumps({"status": "ok", "data": {"name": "V Kohli", "runs": 15209, "average": 57.8812}})


class Script:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def request(self, system, tools, items):
        return {"items": list(items), "max_tokens": 10}

    def send(self, request, seconds):
        self.seen.append(request["items"])
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def says(*calls):
    return Reply("raw", "", list(calls), "end", Usage(input=100, output=10))


def look_up():
    return says(ToolCall("1", "player_stats", {}))


def submit(*values, outcome="answer"):
    return says(ToolCall("s", SUBMIT, {"outcome": outcome, "values": list(values),
                                       "text": "He has %s." % " and ".join(values)}))


def agent(tmp_path, *replies, settings=FREE, result=(FOUND, False), cap=1.0):
    script = Script(*replies)
    tools = Toolset(SYSTEM, [], lambda name, args: result)
    return Agent(script, settings, tools, Ledger(tmp_path / "s.jsonl", cap),
                 sleep=lambda _: None), script


def test_an_answer_from_the_data_comes_out_unchanged(tmp_path):
    a, _ = agent(tmp_path, look_up(), submit("15209", "57.88"))
    turn = a.ask("t", "Kohli's ODI runs and average?")
    assert turn.attempt.response.values == ["15209", "57.88"] and turn.notes == []


@pytest.mark.parametrize("result", [
    (FOUND, True),                                                    # the tool failed
    (json.dumps({"status": "not_found", "data": {}}), False),
    (json.dumps({"columns": ["runs"], "rows": []}), False)])
def test_figures_with_no_data_behind_them_are_withheld(tmp_path, result):
    a, _ = agent(tmp_path, look_up(), submit("12000"), result=result)
    turn = a.ask("t", "How many runs?")
    given = turn.attempt.response
    assert (given.outcome, given.values, given.text) == ("refusal", [], checks.NO_DATA)
    assert turn.attempt.status == "ok" and "12000" in turn.notes[0]


def test_figures_from_the_instructions_and_replies_without_figures_pass(tmp_path):
    a, _ = agent(tmp_path, submit("2026-12-14"), submit("2027"), submit(outcome="refusal"))
    for n, question in enumerate(["Up to when?", "Next World Cup?", "Will it rain?"]):
        assert a.ask(str(n), question).notes == []


def test_a_follow_up_may_use_data_from_an_earlier_turn(tmp_path):
    a, script = agent(tmp_path, look_up(), submit("15209"), submit("15209"), submit("15209"))
    a.ask("one", "How many runs?")
    assert a.ask("one", "Say that again?").attempt.response.outcome == "answer"
    assert script.seen[-1][0] == ("user", "How many runs?")            # the loop remembers
    assert a.ask("two", "Say that again?").attempt.response.outcome == "refusal"
    assert script.seen[-1] == [("user", "Say that again?")]            # another conversation


def test_a_number_in_no_tool_result_is_only_noted(tmp_path):
    a, _ = agent(tmp_path, look_up(), submit("99"))
    turn = a.ask("t", "How many?")
    assert turn.attempt.response.values == ["99"] and turn.notes == ["in no tool result: 99"]


@pytest.mark.parametrize("values, odd", [
    (["15,209", "57.88", "58", "V Kohli", "2010-01-01"], []), (["57.9", "15210"], ["15210"])])
def test_rounding_is_allowed(values, odd):
    given = Response(outcome="answer", values=values, text="x")
    assert checks.unmatched(given, [json.loads(FOUND)["data"]]) == odd


def test_no_answer_is_left_as_it_is(tmp_path):
    a, _ = agent(tmp_path, says(), says())
    assert a.ask("t", "How many?").attempt.status == "unreadable"


def test_the_cap_and_fatal_errors_go_through(tmp_path):
    a, _ = agent(tmp_path, submit("1"), settings=PAID, cap=0.000001)
    with pytest.raises(CapReached):
        a.ask("t", "How many?")
    a, _ = agent(tmp_path, ModelError("HTTP 401", fatal=True))
    with pytest.raises(ModelError, match="401"):
        a.ask("t", "How many?")


def test_langsmith_stays_off(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    langsmith_utils.get_env_var.cache_clear()
    seen = []

    def call(name, args):
        seen.append(bool(langsmith_utils.tracing_is_enabled()))
        return FOUND, False

    b = Agent(Script(look_up(), submit("15209")), FREE, Toolset(SYSTEM, [], call),
              Ledger(tmp_path / "s.jsonl", 1.0))
    b.ask("t", "How many?")
    assert seen == [False]
    langsmith_utils.get_env_var.cache_clear()
