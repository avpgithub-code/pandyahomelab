import httpx
import pytest

from cricstat_tools import TOOLS, ApiClient
from cricstat_tools.predictor import _changes, pct


def ok(api, tool, **args):
    r = TOOLS.call(api, tool, args)
    assert r.status == "ok", r
    assert r.meta["data_as_of"] and r.meta["attribution"]
    return r


def test_pct():
    assert [pct(p) for p in (0.21377, 0.0, 0.00004, 0.001, 1.0, None)] == \
        [21.4, 0.0, "<0.1", 0.1, 100.0, None]


# ── forecast ──
def test_forecast_favorites(fapi):
    d = ok(fapi, "forecast").data
    assert [(t["slug"], t["win_cup_pct"]) for t in d["teams"]] == [
        ("india-men", 60.0), ("australia-men", 20.0), ("afghanistan-men", 20.0)]
    assert d["results_to"] == "2026-10-07" and "betting" in d["notes"][0]


def test_forecast_team_and_what_moved_it(fapi):
    d = ok(fapi, "forecast", team="india-men").data
    assert d["rank_by_chance"] == 1 and d["already_qualified"] is True
    assert d["chances_pct"] == {"Reach the semi-finals": 70.0, "Win the World Cup": 60.0}
    assert d["recent_changes"] == [{
        "results_to": "2026-10-07", "win_cup_pct": 60.0, "change_points": 10.0,
        "own_matches": ["2026-10-05: India v Australia, India won"]}]


def test_afghanistan_from_name_to_answer(fapi):
    r = ok(fapi, "resolve_team", name="Afghanistan")
    assert "Only forecast" in r.data["note"]
    slug = r.data["team"]["slug"]
    d = ok(fapi, "forecast", team=slug).data
    assert d["chances_pct"]["Win the World Cup"] == 20.0 and d["recent_changes"] == []
    assert any("Cricsheet withholds" in n for n in d["notes"])
    assert ok(fapi, "team_rating", team=slug).data["team"]["rank"] == 3
    assert TOOLS.call(fapi, "resolve_team", {"name": "Afghanistan", "gender": "female"}).status \
        == "not_found"


def run(p, model="elo-v2", moved=()):
    return {"data_as_of": "d", "model_version": model, "probabilities": {"champion": p},
            "moved_by": list(moved)}


def test_changes_skip_noise_and_flag_a_new_model():
    rows = _changes([run(.20, "elo-v1"), run(.22), run(.2249), run(.2180)])
    assert [(r["change_points"], r.get("model_changed")) for r in rows] == [(2.0, True),
                                                                           (-0.7, None)]
    washout = {"date": "2026-01-01", "team1": "A", "team2": "B", "winner": None,
               "result": "no result"}
    assert _changes([run(.2), run(.3, moved=[washout])])[0]["own_matches"] == \
        ["2026-01-01: A v B, no result"]


# ── team_rating ──
def test_ratings(fapi):
    assert [t["team"] for t in ok(fapi, "team_rating").data["teams"]] == [
        "India", "Australia", "Afghanistan"]                # Kenya is inactive
    d = ok(fapi, "team_rating", team="india-men", history=True).data
    assert d["team"]["rating"] == 1615.0 and d["teams_ranked"] == 3
    assert [n["team"] for n in d["neighbors"]] == ["Australia"]
    assert d["recent_matches"] == [{"date": "2026-10-05", "rating": 1615.0, "change": 15.0}]
    assert d["highest"] == {"date": "2026-10-05", "rating": 1615.0}
    d = ok(fapi, "team_rating", team="kenya-men").data
    assert d["team"]["rank"] is None and d["neighbors"] == []


# ── predictor_info ──
BACKTEST = {"data": {
    "champion": {"model_version": "elo-v2"},
    "disclosures": {"model": "m", "not_advice": "a", "not_used": "u"},
    "reliability": [{"test": "test_a", "model": "elo", "n": 302, "predicted": .5528,
                     "observed": .5993}],
    "comparison": [{"model": "Elo", "status": "live"}, {"model": "ML", "status": "planned"}],
    "backtest": {
        "test_a": {"from": "2019-01-01", "elo": {"n": 900, "accuracy": .68989, "log_loss": .60488},
                   "win_rate": {"n": 900, "accuracy": .61149, "log_loss": .66164}},
        "test_c": {"wc2023": {"champion": "Australia", "p_champion": .1628, "teams": [
            {"team": "Australia", "p_champion": .1628}, {"team": "India", "p_champion": .4209}]}}}},
    "meta": {"data_as_of": "2026-12-14", "attribution": "x"}}


def test_predictor_info_is_honest_about_2023():
    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=BACKTEST)))
    d = ok(ApiClient(http=http), "predictor_info").data
    assert d["odis_since_2019"]["picked_the_winner_pct"] == 69.0
    assert d["odis_since_2019"]["simple_win_rate_model"]["picked_the_winner_pct"] == 61.1
    assert d["world_cup_matches_2019_and_2023"] is None
    assert d["whole_tournaments"] == [{
        "world_cup": "2023", "champion": "Australia", "champion_chance_before_pct": 16.3,
        "model_favorite": {"team": "India", "chance_pct": 42.1}}]
    assert d["calibration"] == [{"model_said_pct": 55.3, "actually_won_pct": 59.9, "matches": 302}]
    assert d["other_models"] == [{"model": "ML", "status": "planned"}]


def test_predictor_info_from_the_api(fapi):
    d = ok(fapi, "predictor_info").data
    assert d["model"]["version"] == "elo-v1"
    assert d["whole_tournaments"][0]["champion"] == "England"


# ── fixtures ──
def test_fixtures(fapi):
    r = ok(fapi, "fixtures")
    assert [f["match_no"] for f in r.data["fixtures"]] == ["4", "55"] and not r.truncated
    assert r.data["fixtures"][0]["chances_pct"] == {"Australia": 36.0, "India": 56.0, "tie": 1.0,
                                                    "no_result": 7.0}
    assert "S7-1" in r.data["notes"][-1]                     # says what the placeholders mean
    r = ok(fapi, "fixtures", limit=1)
    assert len(r.data["fixtures"]) == 1 and r.truncated
    r = ok(fapi, "fixtures", team="india-men")
    assert [f["match_no"] for f in r.data["fixtures"]] == ["4"]
    r = ok(fapi, "fixtures", team="india-men", opponent="australia-men")
    assert [f["match_no"] for f in r.data["fixtures"]] == ["4"]
    r = ok(fapi, "fixtures", team="india-men", opponent="afghanistan-men")
    assert r.data["fixtures"] == [] and "against each other" in r.data["notes"][-1]
    r = TOOLS.call(fapi, "fixtures", {"opponent": "india-men"})
    assert r.status == "unsupported"
    r = ok(fapi, "fixtures", team="kenya-men")
    assert r.data["fixtures"] == [] and "no decided World Cup match" in r.data["notes"][-1]


# ── What can't be answered ──
@pytest.mark.parametrize("tool, args, status", [
    ("forecast", {"team": "kenya-men"}, "not_found"),
    ("team_rating", {"team": "narnia-men"}, "not_found"),
    ("forecast", {"team": "india-women"}, "unsupported"),
    ("team_rating", {"team": "india-women"}, "unsupported"),
    ("fixtures", {"team": "india-women"}, "unsupported"),
    ("team_rating", {"history": True}, "unsupported"),
    ("forecast", {"team": "India"}, "unsupported"),          # a name, not a slug
    ("team_rating", {"team": "../admin"}, "unsupported"),
    ("fixtures", {"limit": 11}, "unsupported"),
    ("predictor_info", {"team": "india-men"}, "unsupported"),
])
def test_refusals(fapi, tool, args, status):
    r = TOOLS.call(fapi, tool, args)
    assert r.status == status and r.data["reason"]


def test_no_forecast_database(api):
    assert TOOLS.call(api, "forecast", {}).status == "unavailable"
    assert TOOLS.call(api, "resolve_team", {"name": "Afghanistan"}).status == "not_found"


def test_fixtures_say_when_the_tournament_is_played(fapi):
    r = ok(fapi, "fixtures", limit=1)
    assert r.data["tournament"] == {"first_match": "2027-10-02", "last_match": "2027-11-21"}
