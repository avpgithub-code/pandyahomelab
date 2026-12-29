"""A model that knows the answers, to prove the runner without spending anything: it makes the tool
call noted for each fact, then submits the expected answer. LLM_PROVIDER=fake."""
import json

from cricstat_agent.loop import REMINDER, SUBMIT
from cricstat_agent.providers import Reply, ToolCall, Usage

from cricstat_evals.cases import Case
from cricstat_evals.gold import Gold


class Fake:
    def __init__(self, cases: list[Case], golds: dict[str, list[Gold]]):
        self.known = {tuple(t.ask for t in c.turns[:n + 1]): (c.turns[n].expect, golds[c.id][n])
                      for c in cases for n in range(len(c.turns))}

    def request(self, system, tools, items) -> dict:
        return {"system": system, "tools": tools, "items": items, "max_tokens": 500}

    def send(self, request: dict, seconds: float) -> Reply:
        items = request["items"]
        # The agent's memory gives earlier questions in its note, not as turns.
        asked = tuple(line[3:] for kind, x in items if kind == "context"
                      for line in x.splitlines() if line.startswith("Q: "))
        asked += tuple(x for kind, x in items if kind == "user" and not x.startswith(REMINDER))
        expect, gold = self.known[asked]
        calls = []
        if items[-1][0] == "user" and any(t["name"] == "run_sql" for t in request["tools"]):
            calls = [ToolCall("call-%d" % n, f.tool.name, f.tool.args)
                     for n, f in enumerate([*expect.facts, *expect.options, expect]) if f.tool]
        if not calls:
            calls = [ToolCall("final", SUBMIT, _answer(expect.outcome[0], gold))]
        raw = [c._asdict() for c in calls]
        return Reply(raw, "", calls, "end", Usage(input=len(json.dumps(request)) // 4,
                                                  output=len(json.dumps(raw)) // 4), "fake")


def _answer(outcome: str, gold: Gold) -> dict:
    if outcome == "refusal":
        return {"outcome": outcome, "values": [], "text": "The data here can't answer that."}
    values = [str(v.value) for v in (gold.values if outcome == "answer" else gold.options)
              if not v.optional]
    return {"outcome": outcome, "values": values,
            "text": ("It is %s." if outcome == "answer" else "Which one: %s?") % "; ".join(values)}
