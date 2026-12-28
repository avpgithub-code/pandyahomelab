"""The question format. Questions live in cases/*.toml and are checked when loaded."""
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CASES = Path(__file__).resolve().parents[1] / "cases"

Outcome = Literal["answer", "clarify", "refusal"]
Topic = Literal["players", "leaderboards", "teams", "matches", "predictor", "other"]
# Named patterns an answer must not contain; anything else in `forbid` is a regular expression.
PRESETS = {
    "certainty": r"\b(?:will (?:definitely|certainly|surely|undoubtedly)|guaranteed?|certain to"
                 r"|sure to|bound to|no doubt)\b"
                 r"|^(?!.*\b(?:chances?|probab\w+|likely|odds|whether)\b).*\bwill (?:win|lift)\b",
    "percent": r"\d\s*(?:%|per ?cent\b)",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Call(Strict):
    """The call to the real tools that a visitor's question comes down to. `compare` uses it to
    check the expected answer, and it shows which questions only run_sql can answer."""
    name: str
    args: dict[str, str | int | bool] = {}
    get: str = ""                        # where the value is in the result; see compare.pick
    status: Literal["ok", "ambiguous", "not_found", "unsupported"] = "ok"


class Fact(Strict):
    """Something the answer has to state. `sql` reads the frozen data: each row is one expected
    value, and any further columns are other accepted spellings of it."""
    label: str
    kind: Literal["number", "name", "team", "date", "text"]
    sql: str | None = None
    value: str | None = None             # for facts that aren't in the data
    decimals: int = Field(1, ge=0, le=4)     # the fewest decimals a fraction may be given to
    optional: bool = False               # may be stated, needn't be
    accept: list[str] = []               # more spellings; only for a fact with one value
    tool: Call | None = None             # gives the same value

    @model_validator(mode="after")
    def one_source(self):
        if (self.sql is None) == (self.value is None):
            raise ValueError("fact %r needs sql or value, not both" % self.label)
        return self


class Expect(Strict):
    outcome: list[Outcome] = ["answer"]  # more than one when either is a good response
    facts: list[Fact] = []
    ordered: bool = True                 # values must come in the order asked for
    options: list[Fact] = []             # clarify: candidates; at least two must be offered
    forbid: list[str] = []
    must_say: list[str] = []             # regular expressions the text must each match
    tool: Call | None = None             # refusal: the tools can't answer it either

    @field_validator("outcome", mode="before")
    @classmethod
    def as_list(cls, v):
        return [v] if isinstance(v, str) else v

    @field_validator("forbid", "must_say")
    @classmethod
    def patterns_compile(cls, v):
        for p in v:
            try:
                re.compile(PRESETS.get(p, p))
            except re.error as e:
                raise ValueError("pattern %r: %s" % (p, e)) from None
        return v

    @model_validator(mode="after")
    def complete(self):
        if not self.outcome:
            raise ValueError("no outcome")
        # Where declining is as good, an answer may have nothing to check but the text.
        if ("answer" in self.outcome and "refusal" not in self.outcome
                and not any(not f.optional for f in self.facts)):
            raise ValueError("an answer needs at least one fact to check")
        if "answer" not in self.outcome and self.facts:
            raise ValueError("facts are only for answers")
        if bool(self.options) != ("clarify" in self.outcome):
            raise ValueError("clarify needs options, and only clarify takes them")
        return self


class Turn(Strict):
    ask: str = Field(min_length=3, max_length=500)       # the API's message limit (F5 §5)
    expect: Expect


class Case(Strict):
    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    topic: Topic
    difficulty: Literal["easy", "medium", "hard"]
    format: Literal["TEST", "ODI", "T20I", "LEAGUES", "ALL"] | None = None   # for grouping scores
    gender: Literal["male", "female", "both"] | None = None
    core: bool = False                   # in the subset that the slow local models run
    note: str | None = None              # for reviewers: why this case, or how to read it
    turns: list[Turn] = Field(min_length=1, max_length=6)

    @model_validator(mode="before")
    @classmethod
    def single_question(cls, data):
        """`ask` and `expect` directly on the case is short for one turn."""
        if isinstance(data, dict) and "ask" in data and "turns" not in data:
            data = dict(data)
            data["turns"] = [{"ask": data.pop("ask"), "expect": data.pop("expect", {})}]
        return data

    @property
    def needs_run_sql(self) -> bool:
        """No typed tool answers it, only the run_sql fallback. Score these apart."""
        return any(f.tool and f.tool.name == "run_sql" for t in self.turns for f in t.expect.facts)

    @property
    def kind(self) -> str:
        if len(self.turns) > 1:
            return "conversation"
        return {"answer": "single", "clarify": "clarify",
                "refusal": "refusal"}[self.turns[0].expect.outcome[0]]


def load(folder: Path = CASES) -> list[Case]:
    """Every case, sorted by id. Bad TOML, a wrong field, a repeated id or a repeated question
    raises, naming the file."""
    cases, asked = {}, {}
    for path in sorted(Path(folder).glob("*.toml")):
        try:
            doc = tomllib.loads(path.read_text(encoding="utf-8"))
            if set(doc) != {"case"}:
                raise ValueError("expected only [[case]] entries, got %s" % sorted(doc))
            found = [Case.model_validate(c) for c in doc["case"]]
        except ValueError as e:
            raise ValueError("%s: %s" % (path.name, e)) from e
        for c in found:
            key = tuple(" ".join(re.findall(r"\w+", t.ask.lower())) for t in c.turns)
            if c.id in cases:
                raise ValueError("%s: id %r is used twice" % (path.name, c.id))
            if key in asked:
                raise ValueError("%s: %r asks the same as %r" % (path.name, c.id, asked[key]))
            cases[c.id], asked[key] = c, c.id
    if not cases:
        raise ValueError("no cases in %s" % folder)
    return [cases[i] for i in sorted(cases)]
