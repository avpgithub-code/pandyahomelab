"""Expected answers, read from the frozen data with each question's own SQL.

The SQL is separate from the tools being tested. Where it can, it counts from the innings and match
tables, not from the career tables and views the API reads, so a fault in those shows up here."""
import sqlite3
import time
from pathlib import Path

from pydantic import BaseModel

from cricstat_evals import snapshot
from cricstat_evals.cases import Case, Expect, Fact

SECONDS = 120


class GoldError(Exception):
    pass


class Value(BaseModel):
    label: str
    kind: str
    value: int | float | str
    accept: list[str] = []
    decimals: int = 1
    optional: bool = False


class Gold(BaseModel):
    """What one turn is marked against."""
    values: list[Value] = []
    options: list[Value] = []


def _values(db: sqlite3.Connection, fact: Fact) -> list[Value]:
    if fact.sql is None:
        rows = [(float(fact.value) if fact.kind == "number" else fact.value,)]
    else:
        stop = time.monotonic() + SECONDS
        db.set_progress_handler(lambda: time.monotonic() > stop, 100_000)
        try:
            rows = db.execute(fact.sql).fetchall()
        except sqlite3.Error as e:
            raise GoldError("%s: %s" % (fact.label, e)) from e
    if not rows or any(r[0] is None for r in rows):
        raise GoldError("%s: the SQL found no value" % fact.label)
    if fact.accept and len(rows) > 1:
        raise GoldError("%s: `accept` is for one value, the SQL found %d" % (fact.label, len(rows)))
    if fact.kind == "number" and any(isinstance(r[0], str) for r in rows):
        raise GoldError("%s: not a number: %r" % (fact.label, rows[0][0]))
    return [Value(label=fact.label, kind=fact.kind, value=r[0], decimals=fact.decimals,
                  optional=fact.optional,
                  accept=[str(x) for x in r[1:] if x is not None] + fact.accept) for r in rows]


def resolve(db: sqlite3.Connection, expect: Expect) -> Gold:
    gold = Gold(values=[v for f in expect.facts for v in _values(db, f)],
                options=[v for f in expect.options for v in _values(db, f)])
    if expect.options and len(gold.options) < 2:
        raise GoldError("a clarifying question needs at least two candidates")
    return gold


def resolve_all(cases: list[Case], folder: Path) -> dict[str, list[Gold]]:
    """Case id → one Gold per turn. Reports every fault at once."""
    out, faults = {}, []
    with snapshot.connect(folder) as db:
        for c in cases:
            out[c.id] = []
            for n, t in enumerate(c.turns, 1):
                try:
                    out[c.id].append(resolve(db, t.expect))
                except GoldError as e:
                    faults.append("%s turn %d: %s" % (c.id, n, e))
    if faults:
        raise GoldError("\n".join(faults))
    return out
