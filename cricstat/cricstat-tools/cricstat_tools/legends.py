"""Famous players who finished before the data starts, so the agent can say so (PHL-31).

DRAFT list for the owner to review. A name is matched by its full name, or by the surname alone
only where the surname is distinctive enough that no modern player is likely meant.
"""
import re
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
]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z ]", "", s.lower()).strip()


def legend_for(name: str) -> Optional[tuple]:
    """The (full name, country) of the famous old player this name means, if any."""
    q = _norm(name)
    for full, country, by_surname in LEGENDS:
        if q == _norm(full) or (by_surname and q == _norm(full).split()[-1]):
            return full, country
    return None


def gone(full: str, country: str) -> str:
    return ("%s (%s) played before this data starts in %s, so he or she is not in it. Say that "
            "plainly, and offer players from %s onward." % (full, country, DATA_STARTS,
                                                              DATA_STARTS.split()[-1]))
