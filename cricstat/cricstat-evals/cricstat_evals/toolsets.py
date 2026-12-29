"""The two ways of answering that are compared: typed tools, and text-to-SQL."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from cricstat_agent import tools
from cricstat_agent.loop import SUBMIT_TOOL, Toolset, as_text
from cricstat_agent.tools import COMMON

from cricstat_evals import snapshot

SQL_ONLY = """

Answer with SQL. You can run one SQLite SELECT per turn with run_query; its result is all you get, \
at most 50 rows. The forecast tables start with "forecast.". The tables:

%s"""

def typed(folder: Path, api) -> Toolset:
    """The agent's own tools and instructions, over the snapshot."""
    return tools.typed(Path(folder) / snapshot.FILES[0], api,
                       snapshot.manifest(folder)["data_as_of"])


# ── text-to-SQL ──
WORKER = Path(__file__).with_name("sql_worker.py")
SECONDS = 30
RUN_QUERY = {"name": "run_query", "description": "Run one read-only SQLite SELECT. Once per turn.",
             "input_schema": {"type": "object", "additionalProperties": False,
                              "required": ["query"], "properties": {"query": {"type": "string"}}}}


def layout(folder: Path) -> str:
    """Every table and view that holds anything, as it was created."""
    out = []
    with snapshot.connect(folder) as db:
        for schema, prefix in (("main", ""), ("forecast", "forecast.")):
            for name, sql in db.execute(
                    "SELECT name, sql FROM %s.sqlite_master WHERE type IN ('table', 'view') "
                    "AND name NOT LIKE 'sqlite_%%' ORDER BY type, name" % schema).fetchall():
                try:
                    if db.execute('SELECT 1 FROM %s."%s" LIMIT 1' % (schema, name)).fetchone():
                        out.append(sql.replace(name, prefix + name, 1))
                except sqlite3.Error:
                    continue
    return ";\n".join(out) + ";"


def query(folder: Path, sql: str, seconds: int = SECONDS) -> tuple[str, bool]:
    """In its own process, with limits: the model may write anything at all."""
    from cricstat_tools.result import MAX_DATA_BYTES, fit, size
    files = [str(Path(folder).resolve() / n) for n in snapshot.FILES]
    try:
        done = subprocess.run([sys.executable, "-I", str(WORKER)], env={}, cwd="/",
                              input=json.dumps({"files": files, "sql": sql,
                                                "seconds": seconds}).encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=seconds + 5)
        reply = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        reply = {"error": "The query took too long or needed too much memory."}
    if "error" in reply:
        return as_text(reply), True
    rows, short = fit(reply["rows"], 50, MAX_DATA_BYTES - size(reply["columns"]))
    return as_text({"columns": reply["columns"], "rows": rows, "truncated": short}), False


def text_to_sql(folder: Path) -> Toolset:
    used = []

    def call(name: str, args: dict) -> tuple[str, bool]:
        if name != "run_query" or not isinstance(args.get("query"), str):
            return "The only tool is run_query(query).", True
        if used:
            return "You have used this turn's query. Answer from what you have.", True
        used.append(True)
        return query(folder, args["query"])
    system = COMMON % {"as_of": snapshot.manifest(folder)["data_as_of"]} + SQL_ONLY % layout(folder)
    return Toolset(system, [RUN_QUERY, SUBMIT_TOOL], call, used.clear)
