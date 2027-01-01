"""PHL-36: a player's team is their country, never a composite XI."""
import csv
import re

import pytest

from .conftest import pid


def test_listed_ids_are_well_formed():
    from application_logic.services import countries
    with open(countries._LIST, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert all(re.fullmatch(r"[0-9a-f]{8}", r["player_id"]) and r["country"] for r in rows)
    assert len({r["player_id"] for r in rows}) == len(rows)


def team(name, kind="international"):
    return {"name": name, "gender": "male", "team_type": kind}


@pytest.mark.parametrize("teams, shown", [
    ([team("ICC World XI"), team("Sussex", "club")], "Sussex"),
    ([team("Asia XI"), team("India")], "India"),
    ([team("World XI")], None),
    ([], None),
])
def test_composite_side_is_never_the_team(teams, shown):
    from application_logic.services import countries
    main = countries.main_team("00000000", "male", teams)
    assert (main and main["name"]) == shown


def test_listed_country(client, monkeypatch):
    from application_logic.services import countries
    player = pid("Mi 2")                                  # club matches only in the fixtures
    monkeypatch.setattr(countries, "listed", lambda: {player: "Afghanistan"})
    found = client.get("/v1/search", params={"q": "Mi 2", "type": "player"}).json()
    row = next(p for p in found["data"]["players"] if p["player_id"] == player)
    assert row["main_team"] == "Afghanistan"
    assert row["coverage_note"] == "Afghanistan men's matches are not in the data."
    data = client.get("/v1/players/" + player).json()["data"]
    assert data["main_team"]["name"] == "Afghanistan" and data["main_team"]["slug"] is None
    assert data["coverage_note"] == row["coverage_note"]
    assert "Afghanistan" not in [t["name"] for t in data["teams"]]


def test_search_skips_a_composite_side(client, home):
    import sqlite3

    from db_logic.repository import meta_repo
    from db_logic.repository.db import ServingDB
    # A copy of the fixture DB in which one player's international side is a composite one.
    copy = home / "composite.sqlite"
    src, dst = sqlite3.connect(str(home / "data" / "db" / "cricstat.sqlite")), \
        sqlite3.connect(str(copy))
    src.backup(dst)
    dst.execute("UPDATE teams SET name = 'ICC World XI' WHERE name = 'Australia'"
                " AND gender = 'male'")
    dst.commit()
    dst.close()
    src.close()
    rows = meta_repo.search_players(ServingDB(str(copy)), "AusM 2", None, 5)
    assert [r["main_team"] for r in rows] == [None]
