"""Which side a player is shown as belonging to: their country, never a composite XI (PHL-36).

The match data can't supply it for Afghanistan's men, whose matches Cricsheet withholds, so
player_country.csv lists them (player_id, name, country), reviewed by hand."""
import csv
import os
from functools import lru_cache
from typing import Dict, List, Optional

# Composite and invitational sides. Their matches count in the figures, but they are no one's team.
COMPOSITE_SIDES = ("Asia XI", "Africa XI", "ICC World XI", "World XI")

_LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "player_country.csv")


@lru_cache(maxsize=1)
def listed() -> Dict[str, str]:
    """player_id → country, for the players whose country the matches don't show."""
    with open(_LIST, encoding="utf-8", newline="") as f:
        return {r["player_id"]: r["country"] for r in csv.DictReader(f)}


def coverage_note(player_id: str) -> Optional[str]:
    country = listed().get(player_id)
    return "%s men's matches are not in the data." % country if country else None


def main_team(player_id: str, gender: Optional[str], teams: List[dict]) -> Optional[dict]:
    """The listed country, else the side of the most internationals, else of the most matches.
    `teams` is players_repo.teams: international sides first, most matches first."""
    country = listed().get(player_id)
    if country:
        return {"name": country, "gender": gender, "team_type": "international"}
    own = [t for t in teams if t["name"] not in COMPOSITE_SIDES]
    return next((t for t in own if t["team_type"] == "international"), own[0] if own else None)
