"""Surnames that mean one particular player, and spellings the data doesn't hold (PHL-41).

List reviewed by the owner (2026-12-28). "Athapaththu" or "Atapattu" alone means Marvan, and the
reply asks about Chamari; any name with "Chamari" in it is Chamari only.
"""
import re
from typing import NamedTuple, Optional, Tuple


class Namesakes(NamedTuple):
    surnames: Tuple[str, ...]   # every spelling, lower case
    team: str
    meant: str                  # who the surname alone means: a name the search finds
    other: str                  # the namesake: a name the search finds
    other_shown: str            # and the name to offer him or her under
    other_gender: str           # surname alone + this gender means the other


# The last two are common misspellings (PHL-62).
SPELLINGS = ("atapattu", "athapaththu", "atapatu", "athapathu")
NAMESAKES = [Namesakes(SPELLINGS, "Sri Lanka", "Marvan Atapattu",
                       "Chamari Atapattu", "Chamari Athapaththu", "female")]


def _words(name: str) -> list:
    return re.findall(r"[a-z]+", name.lower())


def searched_as(name: str, gender: Optional[str],
                team: Optional[str]) -> Tuple[str, Optional[Namesakes]]:
    """What to search for in place of ``name``, and the pair if the other one should be offered."""
    words = _words(name)
    for n in NAMESAKES:
        if not any(w in n.surnames for w in words):
            continue
        for full in (n.other, n.meant):      # the other first: with "Chamari", never Marvan
            if _words(full)[0] in words:
                return full, None
        if len(words) == 1 and (not team or team.lower() == n.team.lower()):
            if gender == n.other_gender:
                return n.other, None
            return n.meant, n
    return name, None
