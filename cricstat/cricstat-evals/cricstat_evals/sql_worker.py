"""Runs one query of the text-to-SQL baseline, in a process of its own: `python -I sql_worker.py`,
with an empty environment. Only for the frozen data on this machine, never for visitors: unlike
run_sql, it can read every table."""
import json
import os
import resource
import sqlite3
import sys
from urllib.parse import quote

MEMORY = 512 * 1024 * 1024
ROWS = 51                        # one more than is shown, to know that there are more
ALLOWED = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE)


def allow(action, _a, b, _db, _source):
    """SELECTs only: no ATTACH, no PRAGMA, no writes, no loading of code."""
    ok = action in ALLOWED or (
        action == sqlite3.SQLITE_FUNCTION and (b or "").lower() != "load_extension")
    return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY


def main() -> None:
    request = json.load(sys.stdin)
    os.nice(10)                  # the site's own work goes first
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (request["seconds"], request["seconds"]))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    stats, forecast = ("file:%s?mode=ro&immutable=1" % quote(f) for f in request["files"])
    db = sqlite3.connect(stats, uri=True)
    try:
        db.execute("ATTACH ? AS forecast", (forecast,))
        db.execute("PRAGMA temp_store=MEMORY")
        db.set_authorizer(allow)
        cur = db.execute(request["sql"])
        rows = cur.fetchmany(ROWS)
        reply = json.dumps({"columns": [d[0] for d in cur.description or ()], "rows": rows})
        if len(reply) > 200_000:
            reply = '{"error": "The answer is too large."}'
    except MemoryError:
        reply = '{"error": "The query needs too much memory."}'
    except (sqlite3.Error, sqlite3.Warning, TypeError) as e:
        reply = json.dumps({"error": "SQLite: %s" % str(e)[:300]})
    sys.stdout.write(reply)


if __name__ == "__main__":
    main()
