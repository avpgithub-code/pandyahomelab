"""Match list with scores, team results with scores, and leaderboards."""
import sqlite3

import pytest

from application_logic.services.matches_service import score_line


def data(client, url):
    r = client.get(url)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("inn,want", [
    ({"runs": 287, "wickets": 6, "legal_balls": 300, "declared": 0}, "287/6 (50 ov)"),
    ({"runs": 142, "wickets": 10, "legal_balls": 223, "declared": 0}, "142 (37.1 ov)"),
    ({"runs": 350, "wickets": 8, "legal_balls": 600, "declared": 1}, "350/8d (100 ov)"),
    ({"runs": 160, "wickets": 4, "legal_balls": 98, "declared": 0, "balls_per_over": 5},
     "160/4 (19.3 ov)")])
def test_score_line(inn, want):
    assert score_line(inn) == want


def test_matches_newest_first_with_both_scores(client):
    body = data(client, "/v1/matches?gender=male&limit=3")
    rows = body["data"]
    assert [r["date"] for r in rows] == sorted((r["date"] for r in rows), reverse=True)
    m = rows[0]
    assert len(m["teams"]) == 2 and all(t["slug"] for t in m["teams"])
    assert all(t["innings"] for t in m["teams"]) and body["meta"]["next"]


def test_matches_filters(client):
    women = data(client, "/v1/matches?gender=female")["data"]
    assert women and all(m["gender"] == "female" for m in women)
    ipl = data(client, "/v1/matches?scope=ipl")["data"]
    assert [m["competition_slug"] for m in ipl] == ["ipl"]
    nr = data(client, "/v1/matches?team=india-men&from=2025-01-01&to=2025-12-31")["data"]
    assert [m["result"] for m in nr] == ["no_result"] and nr[0]["margin"] is None
    assert client.get("/v1/matches?team=nowhere-men").status_code == 404


def test_team_results_carry_scores(client):
    r = data(client, "/v1/teams/india-men/results?scope=ODI&limit=1")["data"][0]
    assert r["scores"] and {s["team"] for s in r["scores"]} <= {"india-men", "australia-men"}


def test_leaderboards(client):
    bat = data(client, "/v1/leaderboards/batting?scope=ODI&gender=male&limit=3")["data"]
    assert [r["runs"] for r in bat] == sorted((r["runs"] for r in bat), reverse=True)
    assert bat[0]["team"] in ("India", "Australia") and "average" in bat[0]
    bowl = data(client, "/v1/leaderboards/bowling?gender=female")["data"]
    assert bowl and "economy" in bowl[0]
    assert client.get("/v1/leaderboards/keeping").status_code == 404


@pytest.fixture(scope="module")
def sql(home):
    """Figures worked out from the raw deliveries, not from the tables the leaderboards read."""
    conn = sqlite3.connect(str(home / "data" / "db" / "cricstat.sqlite"))
    yield lambda q: conn.execute(q).fetchall()
    conn.close()


BOWLER_RUNS = "SUM(d.runs_batter + d.wides + d.noballs)"
FROM = (" FROM deliveries d JOIN matches m USING (match_key)"
        " JOIN players p ON p.player_key = d.%s_key WHERE m.format_key = 'T20I'"
        " AND m.gender = 'male' ")
T20I = "?scope=T20I&gender=male&limit=100"


def test_economy_by_phase_matches_the_deliveries(client, sql):
    want = {pid: runs * 6.0 / balls for pid, runs, balls in sql(
        "SELECT p.player_id, " + BOWLER_RUNS + ", SUM(d.is_legal)" + FROM % "bowler"
        + "AND d.over_no BETWEEN 15 AND 19 GROUP BY 1")}
    body = data(client, "/v1/leaderboards/bowling" + T20I + "&metric=economy&phase=death"
                        "&min_balls=1")
    got = [(r["player_id"], r["economy"]) for r in body["data"]]
    assert dict(got) == pytest.approx(want) and want
    assert [e for _, e in got] == sorted(e for _, e in got)                # best first
    assert body["meta"]["qualification"] == {"min_balls": 1, "default": False}
    assert body["meta"]["filters"]["phase"] == "death"
    assert all(r["dots"] is None for r in body["data"])


def test_strike_rate_sixes_and_dots_match_the_deliveries(client, sql):
    rows = data(client, "/v1/leaderboards/batting" + T20I + "&metric=strike_rate&min_balls=1")
    want = {pid: (runs * 100.0 / balls, sixes) for pid, runs, balls, sixes in sql(
        "SELECT p.player_id, SUM(d.runs_batter), SUM(d.wides = 0),"
        " SUM(d.runs_batter = 6 AND d.non_boundary = 0)" + FROM % "batter" + "GROUP BY 1")}
    assert {r["player_id"]: (r["strike_rate"], r["sixes"]) for r in rows["data"]} == \
        pytest.approx(want)
    dots = {r["player_id"]: r["dots"] for r in data(
        client, "/v1/leaderboards/bowling" + T20I + "&metric=dots")["data"]}
    assert dots == dict(sql(
        "SELECT p.player_id, SUM(d.is_legal AND d.runs_batter + d.wides + d.noballs = 0)"
        + FROM % "bowler" + "GROUP BY 1"))


@pytest.mark.parametrize("kind, metric, best", [
    ("batting", "runs", max), ("batting", "average", max), ("batting", "strike_rate", max),
    ("batting", "hundreds", max), ("batting", "sixes", max), ("batting", "best", max),
    ("bowling", "wickets", max),
    ("bowling", "economy", min), ("bowling", "average", min), ("bowling", "strike_rate", min),
    ("bowling", "dots", max)])
def test_every_metric_ranks_best_first_and_sort_reverses(client, kind, metric, best):
    url = "/v1/leaderboards/%s?scope=ODI&gender=male&limit=100&metric=%s" % (kind, metric)
    values = [r[metric] for r in data(client, url)["data"]]
    assert values and None not in values and values[0] == best(values)
    assert values == sorted(values, reverse=best is max)
    other = "asc" if best is max else "desc"
    turned = [r[metric] for r in data(client, url + "&sort=" + other)["data"]]
    assert turned == sorted(values, reverse=best is min)


def test_ratios_always_have_a_minimum(client):
    body = data(client, "/v1/leaderboards/batting?scope=ODI&metric=strike_rate&limit=100")
    q = body["meta"]["qualification"]
    assert q["default"] is True and 1 <= q["min_balls"] < 500     # small set: a fifth of the top
    assert all(r["balls_faced"] >= q["min_balls"] for r in body["data"])
    everyone = data(client, "/v1/leaderboards/batting?scope=ODI&metric=strike_rate&limit=100"
                            "&min_balls=1")["data"]
    assert q["min_balls"] == -(-max(r["balls_faced"] for r in everyone) // 5)
    none = data(client, "/v1/leaderboards/batting?scope=ODI&metric=average&from=1990&to=1991")
    assert none["data"] == [] and none["meta"]["qualification"] == {"min_innings": 20,
                                                                    "default": True}
    for scope, balls in (("TEST", 2000), ("ODI", 600)):
        none = data(client, "/v1/leaderboards/bowling?metric=average&from=1990&to=1991&scope="
                    + scope)
        assert none["meta"]["qualification"] == {"min_balls": balls, "default": True}
    runs = data(client, "/v1/leaderboards/batting?scope=ODI")["meta"]
    assert runs["qualification"] == {"default": False} and runs["filters"]["metric"] == "runs"


def test_minimums(client):
    url = "/v1/leaderboards/bowling?scope=ODI&limit=100"
    everyone = data(client, url)["data"]
    least = sorted(r["wickets"] for r in everyone)[len(everyone) // 2]
    some = data(client, url + "&min_wickets=%d" % least)["data"]
    assert some == [r for r in everyone if r["wickets"] >= least]


@pytest.mark.parametrize("query, status, says", [
    ("batting?metric=wickets", 400, "metric for batting"),
    ("batting?metric=average&min_wickets=5", 400, "min_wickets"),
    ("bowling?min_balls=0", 400, "min_balls"),
    ("bowling?sort=best", 400, "sort"),
    ("bowling?scope=ipl&phase=late", 400, "phase is"),
    ("bowling?phase=death", 422, "no scope"),
    ("bowling?scope=TEST&phase=death", 422, "TEST"),
    ("bowling?scope=ALL&phase=death", 422, "ALL"),
    ("batting?scope=T20I&phase=death&metric=sixes", 422, "sixes are not recorded by phase"),
    ("batting?scope=T20I&phase=death&metric=hundreds", 422, "hundreds"),
    ("bowling?scope=T20I&venue=eden-gardens", 400, "unsupported filter venue"),
])
def test_leaderboard_refusals(client, query, status, says):
    r = client.get("/v1/leaderboards/" + query)
    assert r.status_code == status and says in r.json()["detail"]


def test_leaderboard_by_innings(client):
    """First innings and chases share out an ODI batter's runs, leaving none over."""
    def runs(extra):
        url = "/v1/leaderboards/batting?scope=ODI&gender=male&limit=100" + extra
        return {r["player_id"]: r["runs"] for r in data(client, url)["data"]}
    every, first, chase = runs(""), runs("&innings=first"), runs("&innings=chase")
    assert first and chase
    assert every == {p: first.get(p, 0) + chase.get(p, 0) for p in every}
    assert client.get("/v1/leaderboards/batting?innings=second").status_code == 400
