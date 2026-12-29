"""Did the answer come from cricstat? Worked out from a run's saved traces.

A right answer given without any data from the tools came from the model's memory. It isn't counted
as correct: on the site the same model would give old or invented figures with the same ease."""
import json
import re
from pathlib import Path

from cricstat_agent.spending import whole_lines

from cricstat_evals.marking import Attempt, Mark, Value, day, matches, number, words

FROM_MEMORY = "right, but not from cricstat"


def results(run: Path) -> dict[str, dict[int, list]]:
    """Trace id → turn number → the data each successful tool call gave."""
    spans = whole_lines(Path(run) / "spans.jsonl")
    out, turns = {}, {}
    for s in spans:
        if s["span_kind"] == "AGENT":
            n = int(s["name"].split()[-1])
            turns[s["context.span_id"]] = out.setdefault(s["context.trace_id"], {}).setdefault(
                n, [])
    for s in spans:
        if s["span_kind"] == "TOOL" and s["status_code"] == "OK":
            found = data(s["attributes.output.value"])
            if found:
                turns[s["parent_id"]].append(found)
    return out


def data(result: str):
    """What a tool found, without the parts that only repeat the request. None if nothing."""
    reply = json.loads(result)
    found = reply if "status" not in reply else reply["data"] if reply["status"] == "ok" else None
    if not isinstance(found, dict):
        return found
    if found.get("rows") == []:
        return None
    return {k: v for k, v in found.items() if k not in ("query", "columns", "truncated")}


def _leaves(x):
    if isinstance(x, dict):
        x = x.values()
    if isinstance(x, (str, int, float)):
        yield x
    elif x is not None:
        for y in x:
            yield from _leaves(y)


def _in(stated: str, leaf) -> bool:
    """The same value, allowing for rounding and for 'Virat Kohli' where the data has 'V Kohli'."""
    if number(stated) is not None:
        # "won by 79 runs" and "340/5" hold numbers too.
        return any(matches(stated, Value(label="", kind="number", value=float(n), decimals=0))
                   for n in (re.findall(r"\d+(?:\.\d+)?", leaf.replace(",", ""))
                             if isinstance(leaf, str) else [leaf]))
    if not isinstance(leaf, str):
        return False
    if day(stated):
        return day(stated) == day(leaf[:10])
    return any(matches(stated, Value(label="", kind=k, value=leaf))
               for k in ("name", "team", "text")) or (
        " %s " % " ".join(words(stated)) in " %s " % " ".join(words(leaf)))


def check(attempts: list[Attempt], given: list[Mark],
          found: dict[int, list], facts: list[bool] | None = None
          ) -> tuple[list[Mark], list[str]]:
    """The marks, with right answers from memory made wrong; and the values in no tool result, for
    a person to look at: some answers are calculated. Data from earlier turns counts.
    `facts`: for each turn, whether it has any to state. A reply to "describe your guardrails" has
    none, so it needs no data."""
    out, unseen, so_far = [], [], []
    for n, (a, m) in enumerate(zip(attempts, given, strict=True), 1):
        so_far += found.get(n, [])
        if m.verdict == "correct" and a.response.outcome == "answer":
            if not so_far and (facts is None or facts[n - 1]):
                m = Mark(verdict="wrong", reasons=[FROM_MEMORY])
            else:
                leaves = list(_leaves(so_far))
                unseen += ["turn %d: %s" % (n, v) for v in a.response.values
                           if not any(_in(v, x) for x in leaves)]
        out.append(m)
    return out, unseen
