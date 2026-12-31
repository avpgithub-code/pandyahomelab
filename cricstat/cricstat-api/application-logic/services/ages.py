"""Ages and the oldest / youngest list (PHL-63). Birth dates are Wikidata's, as the build stored
them; a date that can't be right is treated as unknown here, when it is read."""
from datetime import date
from typing import Optional, Tuple

# The oldest debut in the data is in the sixties and is real, so the upper limit sits above it.
MIN_AGE_AT_FIRST_MATCH, MAX_AGE_AT_LAST_MATCH = 11, 70
ADULT = 18                                  # nothing about the age of anyone younger


def _years(born: str, on: str) -> int:
    """Whole years between a birth date (YYYY, YYYY-MM or YYYY-MM-DD) and a day."""
    parts = [int(x) for x in born.split("-")] + [1, 1]
    day = date.fromisoformat(on)
    return day.year - parts[0] - ((day.month, day.day) < (parts[1], parts[2]))


def known_birth(born: Optional[str], first_match: Optional[str],
                last_match: Optional[str]) -> Optional[str]:
    """The birth date, or None if it is missing or impossible beside the player's matches."""
    if not born or (first_match and _years(born, first_match) < MIN_AGE_AT_FIRST_MATCH) \
            or (last_match and _years(born, last_match) > MAX_AGE_AT_LAST_MATCH):
        return None
    return born


def age(born: Optional[str], on: Optional[str]) -> Optional[int]:
    """Age in whole years on `on`, from a full birth date only, and only for adults."""
    if not born or len(born) != 10 or not on:
        return None
    n = _years(born, on)
    return n if n >= ADULT else None


def window_start(as_of: str) -> str:
    """The day after which a match counts as in the last 12 months."""
    d = date.fromisoformat(as_of)
    return d.replace(year=d.year - 1, day=min(d.day, 28) if d.month == 2 else d.day).isoformat()


def span(scopes: list) -> Tuple[Optional[str], Optional[str]]:
    """First and last match over a player's career rows."""
    return (min((s["first_date"] for s in scopes), default=None),
            max((s["last_date"] for s in scopes), default=None))
