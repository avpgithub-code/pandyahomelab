"""Typo-tolerant player name matching (PHL-62). Used only when the normal search finds nobody.

A typo is a letter missing, added, changed or two neighbours swapped. Every typed word must match a
word of one and the same name, so "Pat Cummings" can't borrow "Pat" from one player's name and
"Cummins" from another's. What comes back is a guess, and the caller marks it as one.
"""
import re
from collections import defaultdict
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

PROMINENT = 50        # matches a player needs before a word two typos away counts
MAX_WORDS = 5
_WORD = re.compile(r"[^\W\d_]+")


class Index(NamedTuple):
    words: Dict[str, Set[Tuple[int, int]]]    # word → {(player_key, which of their names)}
    initials: Dict[str, Set[Tuple[int, int]]]  # first letter of "JJ" in "JJ Bumrah" → the same
    matches: Dict[int, int]                   # player_key → career matches


def build(names: Iterable[Tuple[int, str]], matches: Dict[int, int]) -> Index:
    words, initials = defaultdict(set), defaultdict(set)
    seen: Dict[int, int] = defaultdict(int)
    for key, name in names:
        if key not in matches or not name:
            continue
        found = _WORD.findall(name)
        here = (key, seen[key])
        seen[key] += 1
        for w in found:
            words[w.lower()].add(here)
        if len(found) > 1 and len(found[0]) <= 4 and found[0].isupper():
            initials[found[0][0].lower()].add(here)
    return Index(dict(words), dict(initials), matches)


def distance(a: str, b: str, most: int) -> int:
    """Edits from a to b, a swap of neighbours counting as one; ``most + 1`` once past ``most``."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: List[int] = []
    last = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            v = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                v = min(v, before[j - 2] + 1)
            row.append(v)
        if min(row) > most:
            return most + 1
        before, last = last, row
    return last[-1]


def _edits(typed: str, word: str) -> Optional[int]:
    """How far ``word`` is from what was typed, or None if that is too far to be a typo."""
    if typed == word:
        return 0
    if len(typed) < 3:
        return None
    # Two typos only in a long word that starts right: "bhumra" is Bumrah, "bradman" isn't Rahman.
    most = 2 if len(typed) >= 6 and word[:1] == typed[:1] else 1
    d = distance(typed, word, most)
    if d > most:
        return None
    # A short word one letter off is often another word ("pat", "sam"): the ends must agree.
    if len(typed) == 3 and (word[:1] != typed[:1] or word[-1:] != typed[-1:]):
        return None
    return d


def _match(index: Index, typed: List[str]) -> Dict[int, int]:
    """player_key → edits, for players with one name that holds every typed word."""
    total: Optional[Dict[Tuple[int, int], Tuple[int, int]]] = None   # name → (edits, worst word)
    for position, t in enumerate(typed):
        here: Dict[Tuple[int, int], int] = {}
        for word, names in index.words.items():
            d = _edits(t, word)
            if d is None:
                continue
            for n in names:
                here[n] = min(d, here.get(n, d))
        if position == 0 and len(typed) > 1:
            # A given name against a scorecard's initials ("Jasprit" and "JJ Bumrah").
            for n in index.initials.get(t[:1], ()):
                here.setdefault(n, 1)
        if total is None:
            total = {n: (d, d) for n, d in here.items()}
        else:
            total = {n: (total[n][0] + d, max(total[n][1], d))
                     for n, d in here.items() if n in total}
    best: Dict[int, int] = {}
    for (key, _), (edits, worst) in (total or {}).items():
        if worst > 1 and index.matches[key] < PROMINENT:
            continue
        best[key] = min(edits, best.get(key, edits))
    return best


def close(index: Index, query: str, limit: int) -> List[int]:
    """player_keys whose name is a typo or two from ``query``: the fewest edits only, and among
    those the players with the most matches first."""
    typed = [w.lower() for w in _WORD.findall(query)]
    if not typed or len(typed) > MAX_WORDS or all(len(w) < 3 for w in typed):
        return []
    found = _match(index, typed)
    # "Surya Kumar" for "Suryakumar": try neighbouring words run together.
    for i in range(len(typed) - 1):
        if found:
            break
        found = _match(index, typed[:i] + [typed[i] + typed[i + 1]] + typed[i + 2:])
    if not found:
        return []
    fewest = min(found.values())
    keys = [k for k, d in found.items() if d == fewest]
    return sorted(keys, key=lambda k: (-index.matches[k], k))[:limit]
