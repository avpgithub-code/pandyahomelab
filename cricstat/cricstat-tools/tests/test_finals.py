"""world_cup_final, over the finals fixture of cricstat-api."""
import pytest

from cricstat_tools import TOOLS, ApiClient


def call(cups, **args):
    return TOOLS.call(ApiClient(http=cups), "world_cup_final", args)


@pytest.mark.parametrize("args,match_id,year", [
    ({}, "o2023", 2023),                                    # men's ODI, latest
    ({"format": "T20"}, "t2026", 2026),
    ({"gender": "female"}, "wo2025", 2025),
    ({"format": "T20I", "gender": "female"}, "wt2026", 2026),
    ({"year": 2003}, "o2003", 2003),
    ({"format": "t20", "year": 2007}, "t2007", 2007),
])
def test_finds_a_final(cups, args, match_id, year):
    r = call(cups, **args)
    assert r.status == "ok"
    assert (r.data["match_id"], r.data["year"]) == (match_id, year)


def test_the_id_opens_the_scorecard(cups):
    d = call(cups, year=2019).data
    m = TOOLS.call(ApiClient(http=cups), "match_summary", {"match_id": d["match_id"]}).data
    assert m["result"] == d["result"] and d["winner"] == "India"


def test_a_year_without_one_lists_the_others(cups):
    r = call(cups, year=2015)
    assert r.status == "not_found" and r.data["years_with_a_final"] == [2023, 2019, 2003]


def test_the_missing_2009_womens_final(cups):
    r = call(cups, gender="female", year=2009)
    assert r.status == "not_found" and "2009 tournament was played" in r.data["reason"]
