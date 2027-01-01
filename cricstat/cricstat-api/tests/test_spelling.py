"""Typo-tolerant player search (PHL-62)."""
import pytest

from application_logic.services import spelling

PLAYERS = {                       # key: (matches, names)
    1: (407, ["JJ Bumrah", "Jasprit Bumrah"]),
    2: (844, ["V Kohli", "Virat Kohli"]),
    3: (329, ["PJ Cummins", "Pat Cummins"]),
    4: (300, ["AC Cummins", "Anderson Cummins"]),
    5: (379, ["SA Yadav", "Suryakumar Yadav"]),
    6: (431, ["Mustafizur Rahman"]),
    7: (11, ["RS Gavaskar", "Rohan Gavaskar"]),
    8: (307, ["SR Tendulkar", "Sachin Tendulkar"]),
    9: (13, ["AS Tendulkar", "Arjun Tendulkar"]),
    10: (640, ["RA Jadeja", "Ravindra Jadeja"]),
    11: (45, ["M Koli"]),
    12: (3, ["Zubin Bhumrah"]),
}


@pytest.fixture(scope="module")
def index():
    return spelling.build(((k, n) for k, (_, names) in PLAYERS.items() for n in names),
                          {k: m for k, (m, _) in PLAYERS.items()})


@pytest.mark.parametrize("typed, first", [
    ("jasprit bhumra", 1), ("virat kholi", 2), ("kholi", 2), ("pat cummings", 3),
    ("surya kumar yadav", 5), ("sachin tendulker", 8), ("tendulker", 8),
    ("jadeja ravindra", 10), ("ravindra jadega", 10), ("jasprit bumhra", 1),
])
def test_a_misspelled_name_finds_the_player(index, typed, first):
    assert spelling.close(index, typed, 10)[0] == first


@pytest.mark.parametrize("typed", [
    "bradman", "don bradman", "sunil gavasker", "federer", "roger federer", "elon musk",
    "cricket", "football", "xyzzy", "best batter", "ab", "", "123", "a b c d e f",
])
def test_a_name_that_is_not_there_finds_nobody(index, typed):
    assert spelling.close(index, typed, 10) == []


def test_two_typos_count_only_for_a_prominent_player(index):
    assert spelling.close(index, "jaspritt bumrha", 10) == [1]
    assert spelling.close(index, "mustafizxx", 10) == [6]
    obscure = index._replace(matches={**index.matches, 6: 3})
    assert spelling.close(obscure, "mustafizxx", 10) == []


def test_the_fewest_edits_first_then_most_matches(index):
    assert spelling.close(index, "tendulker", 10) == [8, 9]
    assert spelling.close(index, "tendulker", 1) == [8]


def test_words_come_from_one_name(index):
    assert spelling.close(index, "rohan tendulker", 10) == []


def test_distance_counts_a_swap_as_one():
    assert spelling.distance("smiht", "smith", 2) == 1
    assert spelling.distance("kohli", "kohli", 2) == 0
    assert spelling.distance("rahman", "bradman", 1) == 2
