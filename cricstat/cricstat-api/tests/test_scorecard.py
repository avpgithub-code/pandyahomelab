"""One match's scorecard, over matches that end in every way the data has."""
import sqlite3

import pytest

from tests.conftest import AUS, IND, ingest, innings, match, pid, pipeline

TEAMS, SQUADS = ("India", "Australia"), {"India": IND, "Australia": AUS}


def game(date, outcome, match_type="T20", overs=5, n_innings=2, **info):
    doc = match(match_type, "international", "male", date, TEAMS, SQUADS, "Eden Gardens",
                "Kolkata", overs, "India", n_innings=n_innings)
    doc["info"].update(info, outcome=outcome)
    return doc


def super_over(team, seed):
    bat, bowl = SQUADS[team], AUS if team == "India" else IND
    return dict(innings(team, bat[:3], bowl[-1:], bowl[0], 1, seed=seed), super_over=True)


def fixtures():
    so = game("2024-01-01", {"result": "tie", "eliminator": "Australia"})
    so["innings"] += [super_over("Australia", 1), super_over("India", 2)]
    rain = game("2024-01-05", {"winner": "Australia", "by": {"wickets": 4}, "method": "D/L"},
                player_of_match=[AUS[1], IND[2]])
    rain["info"]["event"] = {"name": "Tri-Series", "stage": "Final"}
    rain["innings"][1]["target"] = {"runs": 41, "overs": 4}
    washout = game("2024-01-06", {"result": "no result"}, n_innings=1)
    test = game("2024-01-07", {"winner": "India", "by": {"innings": 1, "runs": 12}}, "Test", 12, 3)
    test["innings"][0]["declared"] = True
    return {"so": so, "tie": game("2024-01-02", {"result": "tie"}),
            "bowlout": game("2024-01-03", {"result": "tie", "bowl_out": "India"}),
            "award": game("2024-01-04", {"winner": "India", "method": "Awarded"}),
            "rain": rain, "washout": washout, "test": test}


@pytest.fixture(scope="module")
def cards(tmp_path_factory):
    from fastapi.testclient import TestClient

    from presentation_logic.api.app import create_app
    from shared.config import Config

    h = tmp_path_factory.mktemp("scorecards")
    ingest(h, fixtures())
    pipeline(h, "build", "--full")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CRICSTAT_HOME", str(h))
        cfg = Config()
    with TestClient(create_app(cfg)) as c:
        c.db_path = cfg.SERVING_DB
        yield c


def card(client, match_id):
    r = client.get("/v1/matches/" + match_id)
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.mark.parametrize("match_id,result,winner,decided_by,margin,n_innings,n_super", [
    ("so", "tie", "Australia", "super_over", None, 2, 2),
    ("tie", "tie", None, "play", None, 2, 0),
    ("bowlout", "tie", "India", "bowl_out", None, 2, 0),
    ("award", "win", "India", "award", None, 2, 0),
    ("rain", "win", "Australia", "play", "4 wickets", 2, 0),
    ("washout", "no_result", None, "play", None, 1, 0),
    ("test", "win", "India", "play", "an innings and 12 runs", 3, 0)])
def test_every_kind_of_ending(cards, match_id, result, winner, decided_by, margin, n_innings,
                              n_super):
    m = card(cards, match_id)
    assert (m["result"], m["winner"], m["decided_by"], m["margin"]) == (
        result, winner, decided_by, margin)
    assert (len(m["innings"]), len(m["super_overs"])) == (n_innings, n_super)
    assert m["super_over"] is bool(n_super)


def test_agrees_with_the_match_list(cards):
    rows = cards.get("/v1/matches?limit=100").json()["data"]
    assert len(rows) == len(fixtures())
    for row in rows:
        m = card(cards, row["match_id"])
        assert {k: m[k] for k in row} == row
        for t in m["teams"]:
            assert t["innings"] == [i["score"] for i in m["innings"]
                                    if i["batting_team"]["slug"] == t["slug"]]


def test_match_details(cards):
    m = card(cards, "rain")
    assert m["method"] == "D/L" and m["stage"] == "Final" and m["competition"] == "Tri-Series"
    assert m["toss"] == {"winner": {"name": "India", "slug": "india-men"}, "decision": "bat"}
    assert {p["player_id"] for p in m["player_of_match"]} == {pid(AUS[1]), pid(IND[2])}
    assert [i["target"] for i in m["innings"]] == [None, {"runs": 41, "overs": 4}]
    assert card(cards, "tie")["player_of_match"] == []
    first = card(cards, "test")["innings"][0]
    assert first["declared"] and first["score"].split(" ")[0].endswith("d")


def test_figures_match_the_deliveries(cards):
    """Recounted from the raw deliveries and dismissals, super overs included."""
    db = sqlite3.connect(cards.db_path)
    bat_sql = ("SELECT p.player_id, SUM(d.runs_batter), SUM(d.wides = 0) FROM deliveries d"
               " JOIN matches m USING (match_key) JOIN players p ON p.player_key = d.batter_key"
               " WHERE m.match_id = ? AND d.innings_no = ? GROUP BY 1")
    bowl_sql = ("SELECT p.player_id, (SELECT COUNT(*) FROM dismissals x WHERE"
                "  x.match_key = d.match_key AND x.innings_no = d.innings_no"
                "  AND x.bowler_key = d.bowler_key AND x.credited_to_bowler = 1),"
                " SUM(d.runs_batter + d.wides + d.noballs), SUM(d.is_legal) FROM deliveries d"
                " JOIN matches m USING (match_key) JOIN players p ON p.player_key = d.bowler_key"
                " WHERE m.match_id = ? AND d.innings_no = ? GROUP BY 1")
    for match_id in fixtures():
        m = card(cards, match_id)
        for i in m["innings"] + m["super_overs"]:
            key = (match_id, i["innings_no"])
            bat = {r[0]: r[1:] for r in db.execute(bat_sql, key)}
            bowl = {r[0]: r[1:] for r in db.execute(bowl_sql, key)}
            got = [(p["player_id"], (p["runs"], p["balls_faced"])) for p in i["top_batters"]]
            assert got and all(bat[p] == figures for p, figures in got)
            assert [f[0] for _, f in got] == sorted((r[0] for r in bat.values()), reverse=True)[:3]
            got = [(p["player_id"], (p["wickets"], p["runs_conceded"], p["legal_balls"]))
                   for p in i["top_bowlers"]]
            assert got and all(bowl[p] == figures for p, figures in got)
            assert [(-f[0], f[1]) for _, f in got] == sorted(
                (-w, r) for w, r, _ in bowl.values())[:3]
    db.close()


def test_unknown_match_and_filters(cards):
    r = cards.get("/v1/matches/nope")
    assert r.status_code == 404 and "nope" in r.json()["detail"]
    r = cards.get("/v1/matches/so?scope=ODI")
    assert r.status_code == 400 and "no filters" in r.json()["detail"]
