"""Rankings over World Cup matches only (PHL-71), and the two rankings the records need:
highest score and stumpings. Figures are checked against the raw deliveries."""
import sqlite3

import pytest

from tests.conftest import AUS, ENGW, IND, INDW, ingest, match, pipeline

MEN = (("India", "Australia"), {"India": IND, "Australia": AUS}, "male")
WOMEN = (("India", "England"), {"India": INDW, "England": ENGW}, "female")


def game(date, event, fmt="ODI", side=MEN, overs=20):
    teams, squads, gender = side
    doc = match(fmt, "international", gender, date, teams, squads, "Eden Gardens", "Kolkata",
                overs, "India", event)
    for inns in doc["innings"]:                       # every other catch becomes a stumping
        falls = [w for o in inns["overs"] for d in o["deliveries"] for w in d.get("wickets", [])]
        for w in falls[::2]:
            w["kind"] = "stumped"
    return doc


def franchise(date):
    """The same men, later, for club sides."""
    return match("T20", "club", "male", date, ("Mumbai", "Chennai"),
                 {"Mumbai": IND, "Chennai": AUS}, "Eden Gardens", "Kolkata", 20, "Mumbai",
                 "Indian Premier League")


def fixtures():
    return {
        "c2003": game("2003-03-01", "ICC World Cup"),
        "c2019": game("2019-06-09", "World Cup", overs=30),
        "c2023": game("2023-10-08", "ICC Cricket World Cup"),
        "qualifier": game("2023-07-01", "ICC Cricket World Cup Qualifier", overs=50),
        "series": game("2024-01-10", "Australia tour of India", overs=50),
        "t20cup": game("2016-03-27", "World T20", "T20"),
        "women": game("2022-03-06", "ICC Women's World Cup", side=WOMEN),
        "league": franchise("2025-04-01"),
    }


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    h = tmp_path_factory.mktemp("world-cup-rankings")
    ingest(h, fixtures())
    pipeline(h, "build", "--full")
    return h


@pytest.fixture(scope="module")
def client(home):
    from fastapi.testclient import TestClient

    from presentation_logic.api.app import create_app
    from shared.config import Config

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CRICSTAT_HOME", str(home))
        cfg = Config()
    with TestClient(create_app(cfg)) as c:
        yield c


@pytest.fixture(scope="module")
def sql(home):
    conn = sqlite3.connect(str(home / "data" / "db" / "cricstat.sqlite"))
    yield lambda q: conn.execute(q).fetchall()
    conn.close()


def board(client, query):
    r = client.get("/v1/leaderboards/" + query + "&limit=100")
    assert r.status_code == 200, r.text
    return r.json()


def values(client, query, metric):
    return {r["player_id"]: r[metric] for r in board(client, query)["data"]}


def of(*match_ids):
    return " m.match_id IN (%s)" % ", ".join("'%s'" % i for i in match_ids)


CUPS = of("c2003", "c2019", "c2023")
MENS = "?tournament=world-cup&scope=ODI&gender=male"


def by_batter(expr, where):
    return ("SELECT p.player_id, " + expr + " FROM deliveries d JOIN matches m USING (match_key)"
            " JOIN players p ON p.player_key = d.batter_key WHERE" + where)


@pytest.mark.parametrize("query, where", [
    (MENS, CUPS),
    (MENS + "&from=2019&to=2019", of("c2019")),
    ("?tournament=world-cup&scope=T20I&gender=male", of("t20cup")),
    ("?tournament=world-cup&scope=ODI&gender=female", of("women")),
])
def test_only_that_world_cup_counts(client, sql, query, where):
    want = dict(sql(by_batter("SUM(d.runs_batter)", where) + " GROUP BY 1"))
    assert values(client, "batting" + query, "runs") == want and want


def test_without_a_tournament_everything_counts(client, sql):
    want = dict(sql(by_batter("SUM(d.runs_batter)", " m.format_key = 'ODI' AND m.gender = 'male'")
                    + " GROUP BY 1"))
    assert values(client, "batting?scope=ODI&gender=male", "runs") == want


def test_wickets_and_sixes(client, sql):
    sixes = dict(sql(by_batter("SUM(d.runs_batter = 6 AND d.non_boundary = 0)", CUPS)
                     + " GROUP BY 1"))
    assert values(client, "batting" + MENS + "&metric=sixes", "sixes") == sixes
    wickets = dict(sql(
        "SELECT p.player_id, COUNT(*) FROM dismissals x JOIN matches m USING (match_key)"
        " JOIN players p ON p.player_key = x.bowler_key WHERE x.credited_to_bowler = 1 AND"
        + CUPS + " GROUP BY 1"))
    got = values(client, "bowling" + MENS, "wickets")
    assert {k: v for k, v in got.items() if v} == wickets and wickets


def test_highest_score(client, sql):
    want = dict(sql("SELECT player_id, MAX(runs) FROM (" + by_batter(
        "SUM(d.runs_batter) AS runs, d.match_key, d.innings_no", CUPS)
        + " GROUP BY 1, 3, 4) GROUP BY 1"))
    got = [(r["player_id"], r["best"])
           for r in board(client, "batting" + MENS + "&metric=best")["data"]]
    assert dict(got) == want and want
    assert [v for _, v in got] == sorted(want.values(), reverse=True)


def test_stumpings(client, sql):
    want = dict(sql(
        "SELECT p.player_id, COUNT(*) FROM dismissals x JOIN matches m USING (match_key)"
        " JOIN dismissal_fielders f USING (match_key, innings_no, over_no, seq, wicket_seq)"
        " JOIN players p ON p.player_key = f.player_key WHERE x.kind = 'stumped' AND"
        + CUPS + " GROUP BY 1"))
    body = board(client, "fielding" + MENS)
    assert {r["player_id"]: r["stumpings"] for r in body["data"]} == want and want
    assert body["meta"]["filters"] == {"tournament": "world-cup", "scope": "ODI",
                                       "gender": "male", "metric": "stumpings", "limit": "100"}
    assert body["meta"]["qualification"] == {"default": False}
    top = body["data"][0]
    assert top["team"] in ("India", "Australia") and "matches" not in top


@pytest.mark.parametrize("query, status, says", [
    ("batting?tournament=ipl&scope=ODI&gender=male", 400, "tournament is"),
    ("batting?tournament=world-cup&gender=male", 400, "scope ODI or T20I"),
    ("batting?tournament=world-cup&scope=TEST&gender=male", 400, "scope ODI or T20I"),
    ("batting?tournament=world-cup&scope=ODI", 400, "gender"),
    ("fielding?metric=catches", 400, "metric for fielding"),
    ("fielding?innings=chase", 400, "no phase, innings or minimums"),
    ("fielding?scope=T20I&phase=death", 400, "no phase, innings or minimums"),
    ("fielding?min_innings=2", 400, "no phase, innings or minimums"),
    ("batting?scope=T20I&phase=death&metric=best", 422, "best"),
])
def test_refusals(client, query, status, says):
    r = client.get("/v1/leaderboards/" + query)
    assert r.status_code == status and says in r.json()["detail"]


@pytest.mark.parametrize("query", ["batting", "bowling", "fielding"])
def test_team_is_the_one_played_for_in_that_tournament(client, query):
    assert {r["team"] for r in board(client, query + MENS)["data"]} <= {"India", "Australia"}
    everything = board(client, query + "?gender=male")["data"]
    assert {r["team"] for r in everything} & {"Mumbai", "Chennai"}
