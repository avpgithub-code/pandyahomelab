"""Checks and runs one query for run_sql, in a process of its own.

Started as `python -I sql_worker.py <folder holding sqlglot>` with an empty environment, so it holds
no keys. Reads a JSON request on stdin, writes a JSON reply on stdout. The limits are set before the
query is looked at: memory, CPU seconds, low priority and no file writes. The parent also kills it
after a wall-clock limit, because SQLite can't be interrupted inside one long operation."""
import json
import os
import resource
import sqlite3
import sys
from urllib.parse import quote

MEMORY = 256 * 1024 * 1024        # an ordinary query needs about 50 MB
MAX_COLUMNS = 40
MAX_REPLY = 200_000


def open_read_only(path: str) -> sqlite3.Connection:
    """immutable, as in cricstat-api: the pipeline replaces the file, it never edits it."""
    conn = sqlite3.connect("file:%s?mode=ro&immutable=1" % quote(path), uri=True)
    for pragma in ("query_only=ON", "trusted_schema=OFF", "temp_store=MEMORY"):
        conn.execute("PRAGMA " + pragma)
    return conn


def guard(conn: sqlite3.Connection, views, functions) -> None:
    """Let SQLite itself refuse everything but SELECTs on the columns `views` read.

    SQLite says which view a read came through, but a WITH clause named after a view looks the same,
    so what each view really reads is recorded first and only that is allowed. On its own this layer
    still lets such a fake view see those columns ungrouped, and lets anyone count the rows of the
    tables behind the views: SQLite reports a count on a view and on its table alike. check() stops
    both. Nothing outside the views' own columns can be read even without it."""
    reads = set()

    def record(action, a, b, _db, source):
        if action == sqlite3.SQLITE_READ:
            reads.add((source, a, b))
        return sqlite3.SQLITE_OK
    conn.set_authorizer(record)
    for view in views:
        conn.execute("EXPLAIN SELECT * FROM " + view).fetchall()
    through_view = {r for r in reads if r[0] in views}
    tables = {table for _, table, _ in through_view}

    def allow(action, a, b, _db, source):
        if action == sqlite3.SQLITE_SELECT:
            ok = True
        elif action == sqlite3.SQLITE_READ:
            ok = a in views or (source, a, b) in through_view or (b == "" and a in tables)
        elif action == sqlite3.SQLITE_FUNCTION:
            ok = (b or "").lower() in functions
        else:
            ok = False                   # writes, ATTACH, PRAGMA, recursion, and anything new
        return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY
    conn.set_authorizer(allow)


def limit_process(cpu_seconds: int) -> None:
    os.nice(10)                          # the site's own work goes first
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run(request: dict, check) -> dict:
    import sql_check
    try:
        conn = open_read_only(request["db"])
        build = conn.execute("SELECT build_id, data_as_of FROM build_info WHERE status = 'success'"
                             " ORDER BY build_id DESC LIMIT 1").fetchone() or (None, None)
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master")]
        guard(conn, frozenset(sql_check.VIEWS), sql_check.FUNCTIONS)
    except sqlite3.Error:
        return {"error": "no_database"}
    try:
        (check or sql_check.check)(request["sql"], names)
        cur = conn.execute(request["sql"])
        columns = [d[0] for d in cur.description or ()]
        if len(columns) > MAX_COLUMNS:
            return {"error": "refused", "detail": "Too many columns; name the ones you need."}
        rows = cur.fetchmany(request["rows"] + 1)
    except sql_check.Refused as e:
        return {"error": "refused", "detail": str(e)}
    except (sqlite3.Error, sqlite3.Warning) as e:
        detail = str(e)
        if "out of memory" in detail or "too big" in detail:
            return {"error": "memory"}
        if "not authorized" in detail or "prohibited" in detail:
            detail = "it reads or does something that is not allowed"
        return {"error": "refused", "detail": "SQLite refused the query: %s." % detail[:200]}
    return {"columns": columns, "rows": rows, "build_id": build[0], "data_as_of": build[1]}


def main(check=None) -> None:
    """`check` replaces layer 1 in the tests, to attack the layers behind it."""
    request = json.load(sys.stdin)
    sys.path += [os.path.dirname(os.path.abspath(__file__)), sys.argv[1]]
    limit_process(request["cpu_seconds"])
    try:
        reply = json.dumps(run(request, check))
    except MemoryError:
        reply = '{"error": "memory"}'
    sys.stdout.write(reply if len(reply) <= MAX_REPLY else '{"error": "size"}')


if __name__ == "__main__":
    main()
