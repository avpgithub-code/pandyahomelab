"""Snapshot and expected answers."""
import sqlite3

import pytest

from cricstat_evals import gold, snapshot
from cricstat_evals.__main__ import main
from cricstat_evals.cases import Case, Expect


def expect(**fact):
    return Expect(facts=[{"label": "f", "kind": "number", **fact}])


def test_snapshot_is_named_after_the_data_and_verifies(snap):
    m = snapshot.verify(snap)
    assert snap.name == m["name"] == "%(data_as_of)s-b%(build_id)d-f%(forecast_id)d" % m


def test_a_changed_file_is_noticed(source, tmp_path):
    s = snapshot.create(source, tmp_path)
    f = s / "forecast.sqlite"
    f.chmod(0o644)
    with f.open("ab") as out:
        out.write(b"x")
    with pytest.raises(snapshot.SnapshotError, match="forecast.sqlite has changed"):
        snapshot.verify(s)


def test_the_same_build_is_not_copied_over(snap, source):
    with pytest.raises(snapshot.SnapshotError, match="already exists"):
        snapshot.create(source, snap.parent)
    assert [p.name for p in snap.parent.iterdir()] == [snap.name]       # nothing left behind


def test_databases_from_different_days_are_refused(source, tmp_path):
    for n in snapshot.FILES:
        (tmp_path / n).write_bytes((source / n).read_bytes())
    db = sqlite3.connect(tmp_path / "forecast.sqlite")
    db.execute("UPDATE forecast_runs SET data_as_of = '1999-01-01'")
    db.commit()
    db.close()
    with pytest.raises(snapshot.SnapshotError, match="different data"):
        snapshot.create(tmp_path, tmp_path / "out")


def test_the_snapshot_is_read_only(snap):
    with snapshot.connect(snap) as db, pytest.raises(sqlite3.OperationalError, match="readonly"):
        db.execute("DELETE FROM players")


def test_tools_and_expected_answers_agree_on_the_snapshot(snap):
    from cricstat_tools import TOOLS
    with snapshot.connect(snap) as db:
        pid, = db.execute("SELECT player_id FROM batting_innings JOIN players USING (player_key) "
                          "GROUP BY 1 ORDER BY SUM(runs) DESC").fetchone()
        runs = gold.resolve(db, expect(sql="SELECT SUM(runs) FROM batting_innings JOIN players "
                                           "USING (player_key) WHERE player_id = '%s'" % pid))
        chance = gold.resolve(db, expect(
            sql="SELECT 100 * probability FROM forecast.forecast_team WHERE stage = 'champion' "
                "AND team_uid = 'india-men' ORDER BY forecast_id DESC LIMIT 1"))
    with snapshot.api(snap) as api:
        stats = TOOLS.call(api, "player_stats", {"player_id": pid, "scope": "ALL"})
        assert stats.data["batting"]["runs"] == runs.values[0].value > 0
        f = TOOLS.call(api, "forecast", {"team": "india-men"})
        assert f.data["chances_pct"]["Win the World Cup"] == chance.values[0].value == 60


def test_each_row_is_a_value_and_more_columns_are_spellings(snap):
    with snapshot.connect(snap) as db:
        g = gold.resolve(db, expect(kind="name", sql="VALUES ('V Kohli', 'Virat Kohli'), "
                                                     "('MS Dhoni', NULL)"))
    assert [(v.value, v.accept) for v in g.values] == [("V Kohli", ["Virat Kohli"]),
                                                       ("MS Dhoni", [])]


@pytest.mark.parametrize("fact, problem", [
    ({"sql": "SELECT 1 WHERE 0"}, "no value"),
    ({"sql": "SELECT NULL"}, "no value"),
    ({"sql": "SELECT 'x'"}, "not a number"),
    ({"sql": "SELECT nope"}, "nope"),
    ({"sql": "VALUES (1), (2)", "accept": ["one"]}, "for one value"),
])
def test_a_question_without_a_usable_answer_is_an_error(snap, fact, problem):
    with snapshot.connect(snap) as db, pytest.raises(gold.GoldError, match=problem):
        gold.resolve(db, expect(**fact))


def test_every_fault_is_reported_with_its_case(snap):
    cases = [Case(id=i, topic="other", difficulty="easy",
                  turns=[{"ask": "How many?", "expect": expect(sql="SELECT NULL")}])
             for i in ("one", "two")]
    with pytest.raises(gold.GoldError, match="(?s)one turn 1.*two turn 1"):
        gold.resolve_all(cases, snap)


def test_command_line(snap, source, tmp_path, capsys):
    assert main(["snapshot", str(source), str(tmp_path / "s")]) == 0
    assert main(["verify", str(snap)]) == 0
    (tmp_path / "c.toml").write_text("""[[case]]
id = "sum"
topic = "other"
difficulty = "easy"
ask = "How many?"
[[case.expect.facts]]
label = "n"
kind = "number"
sql = "SELECT 41 + 1"
""")
    assert main(["check", str(snap), "--cases", str(tmp_path)]) == 0
    assert "answer: n = 42" in capsys.readouterr().out
    assert main(["verify", str(tmp_path)]) == 1
    assert "not a snapshot" in capsys.readouterr().err
