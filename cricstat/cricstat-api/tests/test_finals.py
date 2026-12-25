"""World Cup finals: every name a tournament has had, and nothing that only sounds like one."""
import pytest

from tests.conftest import AUS, IND, ingest, match, pipeline

TEAMS, SQUADS = ("India", "Australia"), {"India": IND, "Australia": AUS}


def final(date, event, fmt="ODI", gender="male", stage="Final", winner="India"):
    doc = match(fmt, "international", gender, date, TEAMS, SQUADS, "Eden Gardens", "Kolkata",
                5, winner)
    doc["info"]["event"] = {"name": event, "stage": stage}
    return doc


def fixtures():
    return {
        "o2003": final("2003-03-23", "ICC World Cup", winner="Australia"),
        "o2019": final("2019-07-14", "World Cup"),
        "o2023": final("2023-11-19", "ICC Cricket World Cup", winner="Australia"),
        "semi": final("2023-11-15", "ICC Cricket World Cup", stage="Semi Final"),
        "qual": final("2026-07-09", "ICC Cricket World Cup Qualifier"),
        "t2007": final("2007-09-24", "ICC World Twenty20", "T20"),
        "t2016": final("2016-04-03", "World T20", "T20"),
        "t2026": final("2026-03-08", "ICC Men's T20 World Cup", "T20"),
        "region": final("2026-05-23", "ICC Men's T20 World Cup Sub Regional Europe Qualifier A",
                        "T20"),
        "wo2025": final("2025-11-02", "ICC Women's World Cup", gender="female"),
        "wt2010": final("2010-05-16", "ICC Women's World Twenty20", "T20", "female"),
        "wt2016": final("2016-04-03", "Women's World T20", "T20", "female"),
        "wt2026": final("2026-07-05", "ICC Women's T20 World Cup", "T20", "female"),
    }


@pytest.fixture(scope="module")
def cups(tmp_path_factory):
    from fastapi.testclient import TestClient

    from presentation_logic.api.app import create_app
    from shared.config import Config

    h = tmp_path_factory.mktemp("finals")
    ingest(h, fixtures())
    pipeline(h, "build", "--full")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CRICSTAT_HOME", str(h))
        cfg = Config()
    with TestClient(create_app(cfg)) as c:
        yield c


def ids(client, query=""):
    r = client.get("/v1/world-cups/finals" + query)
    assert r.status_code == 200, r.text
    return [m["match_id"] for m in r.json()["data"]]


@pytest.mark.parametrize("query,expected", [
    ("", ["o2023", "o2019", "o2003"]),
    ("?format=T20I", ["t2026", "t2016", "t2007"]),
    ("?gender=female", ["wo2025"]),
    ("?format=T20I&gender=female", ["wt2026", "wt2016", "wt2010"]),
    ("?year=2019", ["o2019"]),
    ("?year=2015", []),
])
def test_only_world_cup_finals(cups, query, expected):
    assert ids(cups, query) == expected


@pytest.mark.parametrize("query", ["?format=TEST", "?gender=men", "?year=x", "?team=india-men"])
def test_bad_filters(cups, query):
    assert cups.get("/v1/world-cups/finals" + query).status_code == 400
