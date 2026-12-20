"""run_sql: the guarded fallback for questions no typed tool covers (F5 §6, PHL-25).

INTERNAL ONLY. It is not in TOOLS, so the MCP server and the public API never get it; the agent has
to add it: `TOOLS.plus(run_sql_tool(path))`. Needs the `sql` extra (sqlglot).

Assume a visitor can make the model send any query at all. Everything that touches the query happens
in sql_worker's own process, limited in memory, CPU, time and file writes:
  1. sql_check.check(): parsed, and every part of it must be on a list of what is allowed.
  2. SQLite's authorizer applies the same idea inside the database.
  3. The connection is read-only.
The query runs as written, not as rewritten by the parser: rewriting changed some answers.
The answer is cut to MAX_ROWS rows and the 6 KB every tool is held to."""
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import sqlglot
from pydantic import Field

from cricstat_tools.registry import Args, Tool
from cricstat_tools.result import MAX_DATA_BYTES, ToolError, ToolResult, fit, size
from cricstat_tools.sql_check import MAX_BYTES, VIEWS
from cricstat_tools.stats import cut

MAX_ROWS = 50
SECONDS = 5
WORKER = Path(__file__).with_name("sql_worker.py")
SQLGLOT = str(Path(sqlglot.__file__).resolve().parents[1])      # -I hides per-user installs
# The NAS has four cores and serves the site too: two queries at once, and no queue. This counts
# per process, so an agent with several processes needs a shared limit as well (PHL-4).
_slots = threading.BoundedSemaphore(2)

ATTRIBUTION = ("Match data from Cricsheet (cricsheet.org), used under the Open Data Commons "
               "Attribution License 1.0.")
COVERAGE = ("Cricsheet ball-by-ball, 2001–present (sparser before about 2005 for men and 2016 for "
            "women); Afghanistan men's matches not included")

_PROBLEMS = {"memory": "The query needs too much memory.",
             "size": "The answer is too large. Ask for fewer columns or rows.",
             "stopped": "The query took too long or needed too much memory. Read fewer rows, or "
                        "filter more."}


def _run(db: str, sql: str) -> dict:
    request = json.dumps({"db": db, "sql": sql, "rows": MAX_ROWS, "cpu_seconds": SECONDS})
    if not _slots.acquire(blocking=False):
        raise ToolError("unavailable", "Too many queries are running; try again shortly.")
    try:
        done = subprocess.run([sys.executable, "-I", str(WORKER), SQLGLOT], input=request.encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={}, cwd="/",
                              timeout=SECONDS + 1)
        return json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):      # ValueError: stopped before it answered
        return {"error": "stopped"}
    except OSError:                                      # the machine can't start a process
        raise ToolError("unavailable", "The query could not be started; try again.") from None
    finally:
        _slots.release()


class RunSqlArgs(Args):
    query: str = Field(min_length=8, max_length=MAX_BYTES,
                       description="One SQLite SELECT statement over the views.")


def run_sql_tool(db_path: str) -> Tool:
    """The tool, reading the serving database at `db_path` (cricstat.sqlite)."""
    def run_sql(_client: Any, args: RunSqlArgs) -> ToolResult:
        reply = _run(db_path, args.query)
        error = reply.get("error")
        if error == "no_database":
            raise ToolError("unavailable", "The statistics database can't be opened.")
        if error:
            raise ToolError("unsupported", _PROBLEMS.get(error) or reply["detail"])
        data = {"query": args.query, "columns": reply["columns"], "rows": []}
        rows = [[cut(v) if isinstance(v, float) else v for v in r] for r in reply["rows"]]
        data["rows"], short = fit(rows, MAX_ROWS, MAX_DATA_BYTES - size(data))
        if size(data) > MAX_DATA_BYTES or (rows and not data["rows"]):
            raise ToolError("unsupported", _PROBLEMS["size"])
        meta = {"data_as_of": reply["data_as_of"], "build_id": reply["build_id"],
                "filters": {}, "metrics": {}, "coverage": COVERAGE, "attribution": ATTRIBUTION}
        return ToolResult(status="ok", data=data, meta=meta, truncated=short)
    return Tool("run_sql", DESCRIPTION, RunSqlArgs, run_sql)


DESCRIPTION = (
    "Last resort: one read-only SQLite SELECT, for a question no other tool answers, such as "
    "players who meet two conditions at once. Career and all-time totals only: there are no dates "
    "to filter by, no single matches and no innings. Views:\n"
    + "\n".join("%s(%s)" % v for v in VIEWS.items()) +
    "\nscope is TEST, ODI, T20I, one league slug (ipl, bbl, psl, cpl, sa20, mlc, t20-blast, "
    "the-hundred-men, wpl, wbbl, the-hundred-women), LEAGUES (all leagues pooled) or ALL; "
    "always filter by one "
    "scope, and by gender ('male' or 'female') where it matters. format_key is TEST, ODI or T20I. "
    "phase is powerplay, middle or death; v_player_phase is too slow unless filtered by plain "
    "values: format_key and phase, or a player_key number looked up first. v_head_to_head has no "
    "team name: join v_team_record on team_key and format_key. Averages and rates are already "
    "columns: never average them. Decimals are cut to two places, so multiply small shares by "
    "100. No comments or quoted names. At most %d rows; use ORDER BY and LIMIT. Say in the answer "
    "that it came from a custom query." % MAX_ROWS)
