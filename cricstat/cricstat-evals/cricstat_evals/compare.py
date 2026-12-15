"""Expected answers against the real tools, on the same frozen data.

The expected answers come from separate SQL, so a difference means that the SQL, the tool or the
question is wrong. Look into every one; never change the SQL just to make it agree."""
import re
from pathlib import Path
from typing import Any

from cricstat_evals import gold, snapshot
from cricstat_evals.cases import Call, Case, Fact
from cricstat_evals.gold import Value
from cricstat_evals.marking import in_text, matches


def pick(data: Any, path: str) -> Any:
    """Follow a dotted path: `batting.average`, `rows.0.1`. In brackets, after a list:
    `players[].name` every row, `teams[:3].team` the first three, `years[year=2019].runs` the first
    that fits, `years[max runs].year` the one with the most."""
    steps = path.split(".") if path else []
    for n, step in enumerate(steps):
        name, choose = re.fullmatch(r"([^\[\]]*)(?:\[(.*)\])?", step).groups()
        if name:
            data = data[int(name)] if isinstance(data, list) else data[name]
        if choose is not None and re.fullmatch(r"(?::\d+)?", choose):
            return [pick(row, ".".join(steps[n + 1:])) for row in data[:int(choose[1:] or 10**9)]]
        if choose and choose.startswith("max "):
            data = max(data, key=lambda row: row.get(choose[4:]) or 0)
        elif choose:
            key, want = choose.split("=")
            data = next(row for row in data if str(row.get(key)) == want)
    return data


def agrees(got: Any, want: Value) -> bool:
    """A tool may put the value in a phrase, such as 'Lost by 6 wickets'."""
    return matches(str(got), want) or (isinstance(got, str) and in_text(got, want, surname=False))


def _call(tools, api, call: Call):
    r = tools.call(api, call.name, call.args)
    if r.status != call.status:
        raise ValueError("%s gave %s, not %s: %s" % (call.name, r.status, call.status, r.data))
    return pick(r.data, call.get)


def _fact(tools, api, fact: Fact, want: list[Value], ordered: bool, options: bool) -> str | None:
    got = _call(tools, api, fact.tool)
    rows = got if isinstance(got, list) else [got]
    if options:                                  # the tool lists players the question rules out
        same = sum(any(agrees(g, w) for g in rows) for w in want) >= 2
    elif ordered:
        same = len(rows) == len(want) and all(map(agrees, rows, want))
    else:
        same = len(rows) == len(want) and all(any(agrees(g, w) for g in rows) for w in want)
    return None if same else "%s: expected %s, the tool gives %s" % (
        fact.label, [w.value for w in want], rows)


def compare(cases: list[Case], folder: Path) -> tuple[int, list[str], list[str]]:
    """How many values and refusals agreed, the differences, and what has no tool call to check."""
    from cricstat_tools import TOOLS
    from cricstat_tools.run_sql import run_sql_tool
    tools = TOOLS.plus(run_sql_tool(str(Path(folder).resolve() / snapshot.FILES[0])))
    agreed, different, unchecked = 0, [], []
    with snapshot.connect(folder) as db, snapshot.api(folder) as api:
        for c in cases:
            for n, t in enumerate(c.turns, 1):
                where, e = "%s turn %d" % (c.id, n), t.expect
                whole = [e] if e.tool or not e.facts + e.options else []
                for f in [*e.facts, *e.options, *whole]:
                    if f.tool is None:
                        unchecked.append(where)
                        continue
                    try:
                        if f is e:
                            problem = _call(tools, api, e.tool) and None
                        else:
                            problem = _fact(tools, api, f, gold.values(db, f), e.ordered,
                                            f in e.options)
                    except (ValueError, LookupError, StopIteration, gold.GoldError) as x:
                        problem = "%s: %s" % (type(x).__name__, x)
                    if problem:
                        different.append("%s: %s" % (where, problem))
                    else:
                        agreed += 1
    return agreed, different, unchecked
