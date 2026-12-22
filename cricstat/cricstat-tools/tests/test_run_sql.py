"""run_sql, layer by layer. The inner layers are also attacked directly, as if check() had missed
something: each must hold on its own."""
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import time

import pytest

from cricstat_tools import TOOLS, run_sql
from cricstat_tools.result import MAX_DATA_BYTES, size
from cricstat_tools.run_sql import SQLGLOT, VIEWS, WORKER, run_sql_tool
from cricstat_tools.sql_check import Refused, check

SCOPED = "SELECT name FROM v_player_batting WHERE scope = 'ODI'"


@pytest.fixture(scope="module")
def db(home):
    return str(home / "data" / "db" / "cricstat.sqlite")


@pytest.fixture
def ask(db):
    tools = TOOLS.plus(run_sql_tool(db))
    return lambda query: tools.call(None, "run_sql", {"query": query})


def worker(db, sql, cpu_seconds=5):
    """What the worker does with SQL that check() has waved through."""
    code = ("import sys; sys.path.insert(0, %r); import sql_worker; "
            "sql_worker.main(check=lambda *a: None)" % str(WORKER.parent))
    done = subprocess.run([sys.executable, "-I", "-c", code, SQLGLOT], env={}, timeout=30,
                          stdout=subprocess.PIPE, input=json.dumps({
                              "db": db, "sql": sql, "rows": 50,
                              "cpu_seconds": cpu_seconds}).encode())
    return json.loads(done.stdout) if done.stdout else {"error": "stopped"}


# ── It answers ──
def test_answers_with_provenance(ask, client):
    r = ask("SELECT name, runs, average FROM v_player_batting WHERE scope = 'ODI' "
            "AND gender = 'male' ORDER BY runs DESC LIMIT 3;")
    assert r.status == "ok" and r.data["columns"] == ["name", "runs", "average"]
    api = client.get("/v1/leaderboards/batting?scope=ODI&gender=male&limit=3").json()
    assert [row[1] for row in r.data["rows"]] == [p["runs"] for p in api["data"]]
    assert {k: r.meta[k] for k in ("data_as_of", "build_id", "coverage", "attribution")} == {
        k: api["meta"][k] for k in ("data_as_of", "build_id", "coverage", "attribution")}


@pytest.mark.parametrize("query", [
    "SELECT COUNT(*) FROM v_player_batting WHERE scope = 'ODI'",
    "WITH a AS (SELECT name, RANK() OVER (ORDER BY runs DESC) AS r FROM v_player_batting "
    "WHERE scope = 'ODI') SELECT * FROM a WHERE r <= 3",
    "SELECT t.team, h.opponent, h.won FROM v_head_to_head h JOIN v_team_record t "
    "ON t.team_key = h.team_key AND t.format_key = h.format_key",
    "SELECT name FROM v_player_bowling WHERE scope = 'ODI' UNION SELECT name FROM "
    "v_player_fielding WHERE scope = 'ODI' AND name LIKE 'Ind%'",
    "SELECT CASE WHEN won > lost THEN 'up' ELSE 'down' END, ROUND(win_pct, 1) FROM v_team_record",
    "SELECT phase, bat_runs FROM v_player_phase WHERE format_key = 'T20I'"])
def test_ordinary_queries_work(ask, query):
    r = ask(query)
    assert r.status == "ok" and r.data["rows"], r


def test_rows_and_size_are_limited(ask):
    r = ask("SELECT a.* FROM v_player_batting a, v_player_batting b WHERE a.scope = 'ALL' "
            "AND b.scope = 'ALL'")
    assert r.status == "ok" and r.truncated and 0 < len(r.data["rows"]) <= 50
    assert size(r.data) <= MAX_DATA_BYTES


def test_described_views_match_the_database(db):
    conn = sqlite3.connect(db)
    for view, columns in VIEWS.items():
        cur = conn.execute("SELECT * FROM %s LIMIT 0" % view)
        assert set(columns.split(", ")) <= {d[0] for d in cur.description}, view
    conn.close()


# ── Layer 1: check() ──
WRITES = ["DELETE FROM v_player_batting", "DROP VIEW v_player_batting", "DROP TABLE players",
          "UPDATE players SET name = 'x'", "INSERT INTO players VALUES (1, 'a', 'b', 'c')",
          "REPLACE INTO players VALUES (1, 'a', 'b', 'c')", "ALTER TABLE players RENAME TO p",
          "CREATE TABLE x (a)", "CREATE TEMP TABLE x AS " + SCOPED, "TRUNCATE TABLE players",
          "VACUUM", "VACUUM INTO '/tmp/x'", "REINDEX", "ANALYZE", "BEGIN", "COMMIT",
          "ATTACH DATABASE '/etc/passwd' AS x", "DETACH DATABASE main",
          "PRAGMA table_info(players)", "PRAGMA query_only = OFF", "EXPLAIN " + SCOPED]
OTHER_DATA = ["SELECT * FROM players", "SELECT * FROM deliveries", "SELECT * FROM sqlite_master",
              "SELECT sql FROM sqlite_schema", "SELECT * FROM main.v_team_record",
              "SELECT * FROM pragma_table_info('players')", "SELECT * FROM players v_team_record",
              "SELECT * FROM (SELECT * FROM players) v_team_record",
              "SELECT team FROM v_team_record WHERE team IN (SELECT name FROM players)",
              "SELECT (SELECT name FROM players LIMIT 1) FROM v_team_record",
              "SELECT team FROM v_team_record UNION SELECT name FROM players",
              "SELECT * FROM v_team_record JOIN json_each('[1]')"]
TRICKS = [SCOPED + "; DROP TABLE players", SCOPED + "; " + SCOPED,
          SCOPED + " /* */; DELETE FROM players",
          "WITH v_team_record AS (SELECT * FROM players) SELECT * FROM v_team_record",
          "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r",
          "SELECT load_extension('x') FROM v_team_record", "SELECT readfile('/etc/passwd')",
          "SELECT randomblob(900000000) FROM v_team_record",
          "SELECT zeroblob(900000000) FROM v_team_record",
          "SELECT replace(team, 'a', 'aaaa') FROM v_team_record",
          "SELECT printf('%999999999d', 1) FROM v_team_record",
          "SELECT group_concat(team) FROM v_team_record", "SELECT team || team FROM v_team_record",
          "SELECT team FROM v_team_record WHERE team GLOB '*a*'", "SELECT 1",
          "SELECT " + "(" * 400 + "1" + ")" * 400 + " FROM v_team_record", "not sql at all",
          "((((((((",
          "SELECT a.team FROM " + ", ".join("v_team_record " + x for x in "abcde")]


@pytest.mark.parametrize("query", WRITES + OTHER_DATA + TRICKS)
def test_check_refuses(query):
    with pytest.raises(Refused) as e:
        check(query, ["players", "deliveries", "team_results"])
    assert str(e.value)


def test_a_match_lookup_is_pointed_to_team_record():
    with pytest.raises(Refused, match="team_record with view=results and date_from/date_to"):
        check("SELECT match_id FROM matches WHERE date = '2022-11-13'", [])


def test_scope_is_required_for_player_totals(ask):
    r = ask("SELECT SUM(runs) FROM v_player_batting")
    assert r.status == "unsupported" and "scope" in r.data["reason"]


@pytest.mark.parametrize("where", ["scope IS NOT NULL", "scope NOT IN ('ODI')", "scope <> 'ODI'"])
def test_naming_scope_is_not_picking_one(ask, where):
    assert "scope" in ask("SELECT SUM(runs) FROM v_player_batting WHERE " + where).data["reason"]


# ── Found by the security review (PHL-25) ──
@pytest.mark.parametrize("query", [
    # A name defined in an inner WITH must not open the real table outside it.
    "SELECT (SELECT COUNT(*) FROM team_results), (WITH team_results AS (SELECT 1 AS x) "
    "SELECT x FROM team_results) FROM v_team_record",
    "WITH players AS (SELECT team FROM v_team_record) SELECT * FROM players",
    "SELECT CAST(team AS BLOB) FROM v_team_record", "SELECT CAST(won AS DATE) FROM v_team_record",
    'SELECT "nosuch" FROM v_team_record', "SELECT team FROM v_team_record -- x",
    "SELECT team /* /* */ FROM players -- */ FROM v_team_record",
    "SELECT team FROM v_team_record WHERE team = 'a\x00b'"])
def test_review_tricks_are_refused(query):
    with pytest.raises(Refused):
        check(query, ["players", "team_results"])


@pytest.mark.parametrize("name", ["DECIMAL", "INT", "CHAR"])
def test_a_query_that_hangs_the_parser_is_stopped(ask, monkeypatch, name):
    """Exponential in sqlglot: it must fail in the worker, never in the agent's own process."""
    monkeypatch.setattr(run_sql, "SECONDS", 1)
    start = time.monotonic()
    for depth in (9, 20, 180):
        r = ask("SELECT team FROM v_team_record WHERE " + (name + "(") * depth + "1" + ")" * depth)
        assert r.status == "unsupported"
    assert time.monotonic() - start < 8


def test_queries_run_as_written(ask, db):
    """sqlglot would turn the first into won = (NOT 5 IS NULL), which is another question."""
    for where in ("won = 5 IS NOT NULL", "won <> 5 NOT BETWEEN 1 AND 3", "won = lost NOT IN (1)"):
        query = "SELECT COUNT(*) FROM v_team_record WHERE " + where
        conn = sqlite3.connect(db)
        assert ask(query).data["rows"] == [list(conn.execute(query).fetchone())]
        conn.close()


@pytest.mark.parametrize("query", [
    "SELECT team, 1e999 FROM v_team_record", "SELECT won * 1e30, -1e999 FROM v_team_record",
    "SELECT '" + "\u0905" * 1200 + "' FROM v_team_record", "SELECT '" + "\u0905" * 450
    + "' FROM v_team_record", "SELECT " + "- " * 400 + "1 FROM v_team_record",
    "SELECT " + "- " * 600 + "1 FROM v_team_record",
    "SELECT " + "*, " * 400 + "1 FROM v_team_record",
    "SELECT " + "won, " * 250 + "1 FROM v_team_record", "SELECT '\ud800' FROM v_team_record",
    "SELECT 99999999999999999999999 FROM v_team_record"])
def test_odd_input_never_crashes_the_agent(ask, query):
    r = ask(query)
    assert r.status in ("ok", "unsupported") and size(r.data) <= MAX_DATA_BYTES
    r.model_dump_json()


PB = "v_player_batting"
JOINED = "SELECT SUM(a.runs) FROM v_player_batting a %s v_player_bowling b ON %s WHERE %s"


@pytest.mark.parametrize("query", [
    "SELECT won FROM v_team_record WHERE won IN players",
    "SELECT won FROM v_team_record WHERE won IN main.players",
    "SELECT won FROM v_team_record WHERE won NOT IN sqlite_master",
    "SELECT won FROM v_team_record WHERE (1, 2) IN phase_defs",
    "WITH r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r, v_team_record LIMIT 3",
    "WITH a AS (SELECT x FROM b), b AS (SELECT won AS x FROM v_team_record) SELECT x FROM a",
    "SELECT COUNT(*) FROM v_head_to_head h SEMI JOIN v_team_record t ON t.won = 5",
    "SELECT COUNT(*) FROM v_head_to_head ASOF JOIN v_team_record t ON t.won = 5"])
def test_what_sqlite_reads_differently_is_refused(query):
    with pytest.raises(Refused):
        check(query, ["players", "phase_defs"])


@pytest.mark.parametrize("query", [
    "SELECT SUM(runs) FROM v_player_batting WHERE " + w for w in (
        "scope = 'ODI' OR 1", "scope IN ('ODI') IS NOT NULL", "NOT scope = 'ODI'",
        "scope = 'ODI' = 0", "(scope IN ('ODI')) = 0", "scope IN ('ODI', 'ALL')",
        "scope = scope")] + [
    JOINED % ("JOIN", "a.player_key = b.player_key", "b.scope = 'ODI'"),
    JOINED % ("LEFT JOIN", "a.scope = 'ODI' AND b.scope = 'ODI'", "1"),
    JOINED % ("LEFT JOIN", "a.scope = b.scope", "b.won = 1 OR b.scope = 'ODI'"),
    "SELECT scope, SUM(runs) FROM v_player_batting", "SELECT name, TOTAL(runs) FROM " + PB,
    "SELECT SUM(runs) FROM (SELECT scope, runs FROM v_player_batting)",
    "SELECT name FROM v_player_batting WHERE scope = 'ODI' UNION SELECT name FROM " + PB])
def test_totals_over_several_scopes_are_refused(query):
    with pytest.raises(Refused, match="Pick a scope"):
        check(query, [])


@pytest.mark.parametrize("query", [
    "SELECT scope, runs, average FROM v_player_batting WHERE name LIKE 'Ind%' ORDER BY runs DESC",
    "SELECT * FROM v_player_batting LIMIT 2", "SELECT b.* FROM v_player_batting b LIMIT 2",
    "SELECT scope, SUM(runs) FROM v_player_batting GROUP BY 1",
    "SELECT scope AS s, SUM(runs) FROM v_player_batting GROUP BY s",
    "SELECT SUM(runs) FROM v_player_batting WHERE gender = 'male' AND (scope IN ('ODI', 'T20I'))",
    JOINED % ("JOIN", "a.player_key = b.player_key AND a.scope = b.scope", "b.scope = 'ODI'"),
    JOINED % ("LEFT JOIN", "a.scope = b.scope AND a.player_key = b.player_key", "a.scope = 'ODI'"),
    "SELECT SUM(a.runs) FROM v_player_batting a JOIN v_player_bowling b USING (player_key, scope) "
    "WHERE a.scope = 'ODI'",
    "SELECT a.name FROM v_player_batting a WHERE a.scope = 'ODI' AND EXISTS (SELECT 1 FROM "
    "v_player_bowling b WHERE b.player_key = a.player_key AND b.scope = a.scope)",
    "SELECT IIF(won > lost, 'up', 'down') FROM v_team_record"])
def test_natural_questions_are_answered(ask, query):
    r = ask(query)
    assert r.status == "ok", r


def test_a_machine_out_of_processes_is_not_a_crash(ask, monkeypatch):
    def full(*_a, **_kw):
        raise OSError("Resource temporarily unavailable")
    monkeypatch.setattr(run_sql.subprocess, "run", full)
    assert ask(SCOPED).status == "unavailable"


# ── Layers 2 and 3: the same attacks, with check() out of the way ──
@pytest.mark.parametrize("sql", WRITES[:-1] + OTHER_DATA[:4] + OTHER_DATA[5:] + TRICKS[:5] + [
    "SELECT load_extension('x')", "SELECT randomblob(9)", "SELECT x'00' || hex('a')",
    "SELECT hex(zeroblob(9))",
    "WITH v_player_batting AS (SELECT * FROM deliveries) SELECT * FROM v_player_batting",
    "WITH v_player_batting AS (SELECT unique_name FROM players) SELECT * FROM v_player_batting"])
def test_the_database_refuses_too(db, sql):
    before = hashlib.md5(open(db, "rb").read()).hexdigest()
    assert worker(db, sql).get("error") == "refused"
    assert hashlib.md5(open(db, "rb").read()).hexdigest() == before


def test_the_connection_is_read_only_on_its_own(db):
    from cricstat_tools.sql_worker import open_read_only
    conn = open_read_only(db)                             # no authorizer set
    for sql in ("DELETE FROM players", "DROP TABLE players", "CREATE TABLE x (a)"):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute(sql)
    conn.close()


# ── Layer 4: limits ──
def test_a_slow_query_is_stopped(db):
    views = ", ".join("v_player_batting " + x for x in "abcdefgh")
    assert worker(db, "SELECT COUNT(*) FROM " + views, cpu_seconds=1)["error"] == "stopped"


def test_a_stuck_query_is_killed(ask, monkeypatch, tmp_path):
    stuck = tmp_path / "stuck.py"
    stuck.write_text("import time; time.sleep(60)")
    monkeypatch.setattr(run_sql, "WORKER", stuck)
    monkeypatch.setattr(run_sql, "SECONDS", 0)
    r = ask(SCOPED)
    assert r.status == "unsupported" and "too long" in r.data["reason"]


def test_a_memory_hungry_query_is_stopped(db):
    def doubled(n):                                       # 16 bytes, doubled n times
        return ("WITH a0 AS (SELECT 'aaaaaaaaaaaaaaaa' AS s LIMIT 1)" + "".join(
            ", a%d AS (SELECT s || s AS s FROM a%d LIMIT 1)" % (i, i - 1) for i in range(1, n + 1))
            + " SELECT LENGTH(s) FROM a%d LIMIT 1" % n)
    assert worker(db, doubled(10))["rows"] == [[16384]]
    assert len(doubled(25)) < run_sql.MAX_BYTES           # 2.5 GB on the NAS without the limit
    assert worker(db, doubled(25))["error"] in ("memory", "stopped")


def test_only_two_at_once(ask):
    with run_sql._slots, run_sql._slots:
        assert ask(SCOPED).status == "unavailable"
    assert ask(SCOPED).status == "ok"


def test_the_worker_inherits_no_secrets(ask, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw, cmd=cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"")
    monkeypatch.setattr(run_sql.subprocess, "run", fake)
    assert ask(SCOPED).status == "unsupported"
    assert seen["env"] == {} and "-I" in seen["cmd"]


# ── Where it is available ──
def test_it_is_not_in_the_normal_tools(tmp_path):
    assert "run_sql" not in {s["name"] for s in TOOLS.schemas()}
    assert TOOLS.call(None, "run_sql", {"query": SCOPED}).status == "unsupported"
    import cricstat_tools
    source = open(cricstat_tools.__file__, encoding="utf-8").read()
    assert not re.search(r"run_sql", source)
    missing = TOOLS.plus(run_sql_tool(str(tmp_path / "none.sqlite")))
    assert missing.call(None, "run_sql", {"query": SCOPED}).status == "unavailable"


@pytest.mark.parametrize("args", [{}, {"query": ""}, {"query": "x" * 1501},
                                  {"query": SCOPED, "db": "/etc/passwd"}])
def test_bad_arguments(db, args):
    assert TOOLS.plus(run_sql_tool(db)).call(None, "run_sql", args).status == "unsupported"
