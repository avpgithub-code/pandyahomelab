import hashlib

import pytest

from cricstat_tools import TOOLS, ApiClient
from cricstat_tools.result import MAX_DATA_BYTES, size
from cricstat_tools.stats import cut, margin, tie_break

KOHLI = hashlib.md5(b"V Kohli").hexdigest()[:8]          # as in the API's test data


def ok(api, tool, **args):
    r = TOOLS.call(api, tool, args)
    assert r.status == "ok", r
    assert r.meta["data_as_of"] and r.meta["attribution"] and size(r.data) <= MAX_DATA_BYTES
    return r


@pytest.fixture
def capi(cards):
    return ApiClient(http=cards)


def test_ratios_are_cut_not_rounded():
    assert [cut(v) for v in (6.5577, 44.5989, 8.29, 0.0, None, 1e30, float("inf"))] == \
        [6.55, 44.59, 8.29, 0.0, None, 1e30, None]


def test_how_a_match_ended():
    assert margin(12, None, 1) == " by an innings and 12 runs"
    assert (margin(1, None, None), margin(None, 4, None), margin(None, None, None)) == (
        " by 1 run", " by 4 wickets", "")
    assert tie_break(None, "play") == "Tied"


# ── player_stats ──
def test_career_and_years_agree_with_the_api(api, client):
    raw = client.get("/v1/players/%s/career?scope=ODI" % KOHLI).json()["data"]
    d = ok(api, "player_stats", player_id=KOHLI, scope="ODI").data
    assert d["matches"] == raw["matches"] and d["batting"]["runs"] == raw["batting"]["runs"]
    assert d["batting"]["average"] == cut(raw["batting"]["average"])
    years = ok(api, "player_stats", player_id=KOHLI, view="years", scope="ODI").data["years"]
    assert [y["year"] for y in years] == sorted((y["year"] for y in years), reverse=True)
    assert sum(y["runs"] for y in years) == d["batting"]["runs"]


def test_phases_and_splits(api):
    phases = ok(api, "player_stats", player_id=KOHLI, view="phases", scope="T20I").data["phases"]
    assert {p["phase"] for p in phases} <= {"powerplay", "middle", "death"}
    for view, key in (("opponents", "opponent"), ("venues", "venue"), ("seasons", "season")):
        d = ok(api, "player_stats", player_id=KOHLI, view=view, scope="ODI").data
        assert d["batting"] and all(r[key] for r in d["batting"])
    d = ok(api, "player_stats", player_id=KOHLI, view="opponents", opponent="australia-men").data
    assert [r["slug"] for r in d["batting"]] == ["australia-men"]


def test_nothing_recorded_says_what_there_is(api):
    r = TOOLS.call(api, "player_stats", {"player_id": KOHLI, "scope": "LIST_A"})
    assert r.status == "not_found" and r.data["scopes_played"]["ODI"] == 3
    r = TOOLS.call(api, "player_stats", {"player_id": KOHLI, "view": "opponents",
                                         "opponent": "england-men"})
    assert r.status == "not_found" and "england-men" in r.data["reason"]


def test_opponent_by_plain_name_or_wrong_side(api):
    d = ok(api, "player_stats", player_id=KOHLI, view="opponents", opponent="australia").data
    assert [r["slug"] for r in d["batting"]] == ["australia-men"]
    r = TOOLS.call(api, "player_stats", {"player_id": KOHLI, "view": "opponents",
                                         "opponent": "australia-women"})
    assert r.status == "not_found" and "Use opponent='australia-men'" in r.data["reason"]
    d = ok(api, "player_stats", player_id=KOHLI, view="opponents", opponent="Australia").data
    assert [r["slug"] for r in d["batting"]] == ["australia-men"]


# ── leaderboard ──
def test_leaderboard(api, client):
    d = ok(api, "leaderboard", kind="bowling", metric="economy", scope="T20I", gender="male",
           phase="death", min_balls=6, date_from="2024", limit=5).data
    assert d["qualification"] == {"min_balls": 6, "default": False} and d["gender"] == "male"
    assert "dots" not in d["players"][0]                     # not recorded by phase
    raw = client.get("/v1/leaderboards/bowling?metric=economy&scope=T20I&gender=male&phase=death"
                     "&min_balls=6&from=2024&limit=5").json()["data"]
    assert [(p["player_id"], p["economy"]) for p in d["players"]] == [
        (r["player_id"], cut(r["economy"])) for r in raw]


def test_equal_values_share_a_rank(api):
    players = ok(api, "leaderboard", kind="batting", metric="hundreds", limit=10).data["players"]
    assert players[0]["rank"] == 1
    for i, (a, b) in enumerate(zip(players, players[1:]), 2):
        assert b["rank"] == (a["rank"] if a["hundreds"] == b["hundreds"] else i)


def test_nobody_qualifies(api):
    r = TOOLS.call(api, "leaderboard", {"kind": "batting", "metric": "average",
                                        "min_innings": 999})
    assert r.status == "not_found" and r.data["qualification"]["min_innings"] == 999


def test_leaderboard_in_chases(api, client):
    d = ok(api, "leaderboard", kind="batting", metric="runs", scope="ODI", innings="chase").data
    raw = client.get("/v1/leaderboards/batting?scope=ODI&innings=chase").json()["data"]
    assert d["innings"] == "chase"
    assert [(p["player_id"], p["runs"]) for p in d["players"]] == [
        (r["player_id"], r["runs"]) for r in raw]
    top = d["players"][0]                             # agrees with the one-player tool
    one = ok(api, "innings_split", player_id=top["player_id"], scope="ODI", innings="chase").data
    assert one["batting"]["runs"] == top["runs"]


def test_world_cup_ranking(api, client):
    r = TOOLS.call(api, "leaderboard", {"kind": "fielding", "metric": "stumpings",
                                        "world_cup": True})
    assert r.status == "not_found"                       # this data has no World Cup match


@pytest.mark.parametrize("args, says", [
    ({"kind": "batting", "metric": "runs", "scope": "TEST", "world_cup": True}, "ODI or T20I"),
    ({"kind": "batting", "metric": "stumpings"}, "batting"),
    ({"kind": "fielding", "metric": "stumpings", "innings": "chase"}, "no phase")])
def test_world_cup_refusals(api, args, says):
    r = TOOLS.call(api, "leaderboard", args)
    assert r.status == "unsupported" and says in r.data["reason"]


# ── team_record ──
def test_team_record(api):
    rows = ok(api, "team_record", team="india-men").data["record"]
    assert {r["format"]: r["matches"] for r in rows} == {"TEST": 1, "ODI": 3, "T20I": 1}
    rows = ok(api, "team_record", team="india-men", view="head_to_head", scope="ODI",
              opponent="australia-men").data["head_to_head"]
    assert [(r["opponent"], r["matches"], r["won"], r["no_result"]) for r in rows] == [
        ("Australia", 3, 1, 1)]


def test_head_to_head_over_a_period(api):
    args = dict(team="india-men", view="head_to_head", scope="ODI", opponent="australia-men")
    every = ok(api, "team_record", **args).data["head_to_head"][0]
    last = every["last_played"]
    d = ok(api, "team_record", date_from=last, **args).data
    assert d["date_from"] == last and d["head_to_head"][0]["last_played"] == last
    assert d["head_to_head"][0]["matches"] < every["matches"]
    assert TOOLS.call(api, "team_record", dict(args, date_from="2099-01-01")).status == "not_found"


def test_results_lead_to_a_match(api):
    r = ok(api, "team_record", team="india-men", view="results", scope="ODI", limit=1)
    assert r.truncated and r.data["results"][0]["result"] == "No result"
    r = ok(api, "team_record", team="india-men", view="results", date_from="2024-01-10",
           date_to="2024-01-10")
    row, = r.data["results"]
    assert not r.truncated and row["result"] == "Won by 5 runs"
    d = ok(api, "match_summary", match_id=row["match_id"]).data
    assert d["result"] == "India won by 5 runs"


# ── match_summary ──
@pytest.mark.parametrize("match_id, india, summary", [
    ("so", "Tied; Australia won the tie-break (super over)",
     "Tied; Australia won the tie-break (super over)"),
    ("tie", "Tied", "Tied"),
    ("bowlout", "Tied; India won the tie-break (bowl-out)",
     "Tied; India won the tie-break (bowl-out)"),
    ("award", "Won (awarded)", "India were awarded the match"),
    ("rain", "Lost by 4 wickets (D/L method)", "Australia won by 4 wickets (D/L method)"),
    ("washout", "No result", "No result"),
    ("test", "Won by an innings and 12 runs", "India won by an innings and 12 runs")])
def test_every_ending_in_words(capi, match_id, india, summary):
    assert ok(capi, "match_summary", match_id=match_id).data["result"] == summary
    rows = ok(capi, "team_record", team="india-men", view="results", limit=10).data["results"]
    assert {r["match_id"]: r["result"] for r in rows}[match_id] == india


def test_match_summary(capi):
    d = ok(capi, "match_summary", match_id="rain").data
    assert d["stage"] == "Final" and d["toss"] == "India won it and chose to bat"
    assert len(d["player_of_match"]) == 2 and d["innings"][1]["target"] == {"runs": 41, "overs": 4}
    assert all(len(i["top_batters"]) == 3 for i in d["innings"]) and "super_overs" not in d
    d = ok(capi, "match_summary", match_id="so").data
    assert len(d["innings"]) == 2 and [i["team"] for i in d["super_overs"]] == ["Australia",
                                                                               "India"]


# ── What can't be answered ──
@pytest.mark.parametrize("tool, args, status, says", [
    ("player_stats", {"player_id": KOHLI, "date_from": "2020"}, "unsupported", "date_from"),
    ("player_stats", {"player_id": KOHLI, "view": "phases", "scope": "ALL"}, "unsupported",
     "limited-overs"),
    ("player_stats", {"player_id": KOHLI, "opponent": "india-men"}, "unsupported", "opponents"),
    ("player_stats", {"player_id": KOHLI, "scope": "odi"}, "unsupported", "ODI"),
    ("player_stats", {"player_id": "Kohli"}, "unsupported", "player_id"),
    ("player_stats", {"player_id": "00000000"}, "not_found", "00000000"),
    ("leaderboard", {"kind": "batting", "metric": "economy"}, "unsupported", "batting"),
    ("leaderboard", {"kind": "batting", "metric": "runs", "venue": "x"}, "unsupported", "venue"),
    ("leaderboard", {"kind": "batting", "metric": "sixes", "scope": "T20I", "phase": "death"},
     "unsupported", "phase"),
    ("team_record", {"team": "India"}, "unsupported", "team"),
    ("team_record", {"team": "narnia-men"}, "not_found", "narnia-men"),
    ("team_record", {"team": "india-men", "opponent": "australia-men"}, "unsupported",
     "head_to_head"),
    ("team_record", {"team": "india-men", "date_from": "2020"}, "unsupported", "scope"),
    ("team_record", {"team": "india-men", "limit": 3}, "unsupported", "results"),
    ("match_summary", {"match_id": "999"}, "not_found", "999"),
    ("match_summary", {"match_id": "../status"}, "unsupported", "match_id")])
def test_refusals_say_why(api, tool, args, status, says):
    r = TOOLS.call(api, tool, args)
    assert r.status == status and says in r.data["reason"]


def test_results_with_dates_points_to_record(api):
    r = ok(api, "team_record", team="india-men", view="results", date_from="2024-01-10")
    assert "view=record" in r.data["note"]
    r = ok(api, "team_record", team="india-men", view="results", scope="ODI", limit=1)
    assert "note" not in r.data


def test_scope_all_carries_a_note_and_a_format_does_not(api):
    pooled = ok(api, "player_stats", player_id=KOHLI, scope="ALL").data
    assert "pools internationals and league matches" in pooled["note"]
    assert "note" not in ok(api, "player_stats", player_id=KOHLI, scope="ODI").data
    board = ok(api, "leaderboard", kind="batting", metric="runs", scope="ALL").data
    assert "call again with that scope" in board["note"]
    assert "note" not in ok(api, "leaderboard", kind="batting", metric="runs", scope="ODI").data


def test_no_scope_means_odi(api):
    for tool, args in (("player_stats", {"player_id": KOHLI}),
                       ("leaderboard", {"kind": "batting", "metric": "runs"})):
        left_out = ok(api, tool, **args).data
        assert left_out == ok(api, tool, scope="ODI", **args).data and "note" not in left_out


# ── innings_split (PHL-61) ──
def test_innings_split_agrees_with_the_api(api, client):
    raw = client.get("/v1/players/%s/innings-split?scope=ODI&innings=chase&result=lost"
                     % KOHLI).json()["data"]["batting"]
    r = ok(api, "innings_split", player_id=KOHLI, innings="chase", result="lost")
    assert r.data["batting"]["runs"] == raw["runs"]
    assert r.data["batting"]["average"] == cut(raw["average"])
    assert r.data["scope"] == "ODI" and r.data["filters"] == {"innings": "chase", "result": "lost"}


def test_innings_split_wickets_say_what_top_order_means(api):
    board = ok(api, "leaderboard", kind="bowling", metric="wickets", gender="male", limit=1)
    r = ok(api, "innings_split", player_id=board.data["players"][0]["player_id"], kind="bowling")
    assert r.data["bowling"]["by_position"][0]["positions"] == "1-3"
    assert "1-3" in r.data["note"]


def test_innings_split_with_nothing_to_count(api):
    r = TOOLS.call(api, "innings_split", {"player_id": KOHLI, "position": "9-11"})
    assert r.status == "not_found" and "no batting innings" in r.data["reason"]
    r = TOOLS.call(api, "innings_split", {"player_id": KOHLI, "kind": "bowling",
                                          "position": "1-3"})
    assert r.status == "unsupported"


# ── ages (PHL-63) ──
def test_age_when_no_birth_date_is_held(api):
    r = TOOLS.call(api, "player_age", {"player_id": KOHLI})
    assert r.status == "ok" and "age" not in r.data and "not known" in r.data["note"]
    assert TOOLS.call(api, "age_list", {}).status == "not_found"
    assert TOOLS.call(api, "age_list", {"order": "youngest", "team": "india-men"}).status \
        == "not_found"


def test_world_cup_says_what_it_counted(cups):
    from cricstat_tools import ApiClient
    api = ApiClient(http=cups)
    d = ok(api, "leaderboard", kind="batting", metric="best", world_cup=True).data
    assert d["gender"] == "male" and "2003" in d["note"] and "Afghanistan" in d["note"]
    assert "best" in d["players"][0]
    d = ok(api, "leaderboard", kind="batting", metric="runs", scope="T20I", gender="female",
           world_cup=True).data
    assert "2009" in d["note"] and "Afghanistan" not in d["note"]
