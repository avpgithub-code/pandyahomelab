import pytest

from cricstat_evals import snapshot
from cricstat_evals.cases import Case, load

ASK = {"id": "a", "topic": "other", "difficulty": "easy", "ask": "How many?"}
FACT = {"label": "n", "kind": "number", "value": "3"}


def case(**expect):
    return Case.model_validate({**ASK, "expect": expect})


def test_shipped_cases_load_and_cover_every_kind():
    assert {c.kind for c in load()} == {"single", "conversation", "clarify", "refusal"}


def test_shipped_sql_fits_the_schema(snap):
    """CI has no real data, but a misspelled table or column is caught here."""
    with snapshot.connect(snap) as db:
        for c in load():
            for t in c.turns:
                for f in t.expect.facts + t.expect.options:
                    if f.sql:
                        db.execute("EXPLAIN " + f.sql)


@pytest.mark.parametrize("expect", [
    {},                                                          # an answer with nothing to check
    {"facts": [{**FACT, "optional": True}]},                     # the same
    {"facts": [{**FACT, "sql": "SELECT 1"}]},                    # two sources
    {"facts": [{"label": "n", "kind": "number"}]},               # no source
    {"outcome": "refusal", "facts": [FACT]},
    {"outcome": "clarify"},
    {"facts": [FACT], "options": [FACT]},
    {"facts": [FACT], "forbid": ["("]},                          # not a regular expression
    {"outcome": "refusal", "must_say": ["("]},                   # the same
    {"facts": [FACT], "tolerence": 1},                           # an unknown field
    {"outcome": []},
])
def test_bad_expectations_are_refused(expect):
    with pytest.raises(ValueError):
        case(**expect)


ENTRY = """[[case]]
id = "%s"
topic = "other"
difficulty = "easy"
ask = "%s"
expect.outcome = "refusal"
"""


@pytest.mark.parametrize("second, problem", [
    (("one", "Something else?"), "used twice"),
    (("two", "will it  rain"), "asks the same"),
])
def test_repeats_are_refused_and_name_the_file(tmp_path, second, problem):
    (tmp_path / "a.toml").write_text(ENTRY % ("one", "Will it rain?"))
    (tmp_path / "b.toml").write_text(ENTRY % second)
    with pytest.raises(ValueError, match=r"b\.toml.*" + problem):
        load(tmp_path)


def test_an_empty_folder_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no cases"):
        load(tmp_path)
