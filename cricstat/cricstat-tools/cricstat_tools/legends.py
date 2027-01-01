"""Famous players who finished before the data starts, so the agent can say so (PHL-31).

List reviewed by the owner (2026-12-24). A name is matched by its full name or another full form
of it, or by the surname alone only where no well-known current player shares that surname.
"""
import re
from difflib import SequenceMatcher
from typing import Optional

DATA_STARTS = "December 2001"

# (full name, country, match by surname alone?)
LEGENDS = [
    ("Don Bradman", "Australia", True), ("Sunil Gavaskar", "India", True),
    ("Kapil Dev", "India", False), ("Garry Sobers", "West Indies", True),
    ("Imran Khan", "Pakistan", False), ("Viv Richards", "West Indies", False),
    ("Ian Botham", "England", True), ("Richard Hadlee", "New Zealand", True),
    ("Allan Border", "Australia", False), ("Javed Miandad", "Pakistan", True),
    ("Greg Chappell", "Australia", False), ("Dennis Lillee", "Australia", True),
    ("Jeff Thomson", "Australia", False), ("Clive Lloyd", "West Indies", False),
    ("Michael Holding", "West Indies", False), ("Malcolm Marshall", "West Indies", False),
    ("Joel Garner", "West Indies", True), ("Jim Laker", "England", True),
    ("Fred Trueman", "England", True), ("Wally Hammond", "England", False),
    ("Jack Hobbs", "England", True), ("Len Hutton", "England", True),
    ("Geoffrey Boycott", "England", True), ("David Gower", "England", True),
    ("Graham Gooch", "England", True), ("Gundappa Viswanath", "India", True),
    ("Bishan Bedi", "India", True), ("Rachael Heyhoe Flint", "England", True),
    ("Betty Wilson", "Australia", False),
    ("Mohammad Azharuddin", "India", True), ("Ravi Shastri", "India", True),
    ("Dilip Vengsarkar", "India", True), ("Mohinder Amarnath", "India", True),
    ("Ajay Jadeja", "India", False), ("Vinoo Mankad", "India", False),
    ("Mansoor Ali Khan Pataudi", "India", True), ("Bhagwath Chandrasekhar", "India", False),
    ("Erapalli Prasanna", "India", False), ("Diana Edulji", "India", True),
    ("Curtly Ambrose", "West Indies", False), ("Courtney Walsh", "West Indies", False),
    ("Gordon Greenidge", "West Indies", True), ("Desmond Haynes", "West Indies", False),
    ("Ian Chappell", "Australia", False), ("Martin Crowe", "New Zealand", False),
    ("Richie Benaud", "Australia", True),
]

# Other full forms of a listed name. A leading "Sir" is dropped before matching.
ALIASES = {
    "donald bradman": "Don Bradman", "vivian richards": "Viv Richards",
    "garfield sobers": "Garry Sobers", "sunny gavaskar": "Sunil Gavaskar",
    "sm gavaskar": "Sunil Gavaskar", "gr viswanath": "Gundappa Viswanath",
    "tiger pataudi": "Mansoor Ali Khan Pataudi",
}
# Short forms, treated like a bare surname.
SHORT_ALIASES = {"kapil": "Kapil Dev", "heyhoe flint": "Rachael Heyhoe Flint"}


def _norm(s: str) -> str:
    q = re.sub(r"[^a-z ]", "", s.lower()).strip()
    return q[len("sir "):] if q.startswith("sir ") else q


def legend_for(name: str) -> Optional[tuple]:
    """The (full name, country) of the famous old player this name means, if any."""
    q = _norm(name)
    meant = _norm(ALIASES.get(q) or SHORT_ALIASES.get(q) or q)
    for full, country, by_surname in LEGENDS:
        if meant == _norm(full) or (by_surname and q == _norm(full).split()[-1]):
            return full, country
    return None


NEAR = 0.85        # "gavasker" for Gavaskar is 0.875


def legend_near(name: str) -> Optional[tuple]:
    """legend_for with a letter or two wrong. Only for a name the search couldn't match as typed."""
    q = _norm(name)
    for full, country, by_surname in LEGENDS:
        forms = [_norm(full)] + ([_norm(full).split()[-1]] if by_surname else [])
        if any(SequenceMatcher(None, q, f).ratio() >= NEAR for f in forms):
            return full, country
    return None


def is_short_name(name: str) -> bool:
    """A surname alone or a short form, which could also find a current namesake."""
    q = _norm(name)
    return q in SHORT_ALIASES or " " not in q


def gone(full: str, country: str) -> str:
    return ("%s (%s) played before this data starts in %s, so he or she is not in it. Say that "
            "plainly, and offer players from %s onward." % (full, country, DATA_STARTS,
                                                              DATA_STARTS.split()[-1]))
