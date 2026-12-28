"""Marking, in code: no AI judge.

A model ends each turn with a Response: what kind of response it is, the values that answer the
question, and the text a visitor reads. Both are marked: the values exactly, and the text has to say
the same. Attempts that never produced a response are counted apart from wrong answers."""
import re
import unicodedata
from collections.abc import Iterable
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from cricstat_evals.cases import PRESETS, Expect, Outcome
from cricstat_evals.gold import Gold, Value

NUMBER = re.compile(r"(?<![\w.])[-−]?\d[\d,]*(?:\.\d+)?(?![\d])")
NEGATED = re.compile(r"\b(?:not?|never|cannot|nothing|nobody|no one|without)\b|n['’]t\b", re.I)
DATES = ("%Y-%m-%d", "%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y")


class Response(BaseModel):
    """What a model gives back for one turn."""
    model_config = ConfigDict(extra="ignore")
    outcome: Outcome
    values: list[str] = []
    text: str

    @field_validator("values", mode="before")
    @classmethod
    def as_text(cls, v):
        return [str(x) for x in v] if isinstance(v, list) else v


class Attempt(BaseModel):
    """`unreadable`: the model answered, but not in the form asked for. That is its own fault, so it
    is marked wrong. The others are not scored: cut off, too slow, or a fault outside the model."""
    status: Literal["ok", "unreadable", "truncated", "timeout", "error"]
    response: Response | None = None
    detail: str | None = None
    as_text: bool = False        # a valid answer written as plain JSON text, no tool call


class Mark(BaseModel):
    verdict: Literal["correct", "wrong", "not_scored"]
    reasons: list[str] = []
    notes: list[str] = []        # right by what the visitor reads, but the hidden values were off


# ── reading values ──
def plain(text: str) -> str:
    """Typeset spaces and hyphens as typed ones. '5 384' with a no-break or thin space is 5,384;
    with an ordinary space it stays two numbers."""
    text = re.sub(r"(?<![\d.,])\d{1,3}(?:[\u00a0\u2009\u202f]\d{3})+(?!\d)",
                  lambda m: re.sub(r"\s", ",", m[0]), text)
    return re.sub(r"[\u00a0\u2007\u2009\u202f]", " ", text).replace("\u2011", "-")


def words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch)).lower()
    return re.findall(r"[a-z0-9]+", re.sub(r"['’.]", "", plain))


def number(text: str) -> Decimal | None:
    """'1,234', '45.2%' and '183*' are numbers. None if it isn't exactly one."""
    t = re.sub(r"\s*(?:%|per ?cent|\*)$", "", plain(text).strip().replace("−", "-"), flags=re.I)
    return Decimal(t.replace(",", "")) if re.fullmatch(r"-?\d[\d,]*(?:\.\d+)?", t) else None


def day(text: str) -> date | None:
    t = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", plain(text).strip().replace(",", ""))
    for f in DATES:
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    return None


def same_number(stated: Decimal, want: Value) -> bool:
    """Whole numbers exactly. Fractions may be rounded, or cut as the site shows them (F4 R23), to
    `decimals` places or more. Something small is never 0."""
    true = Decimal(repr(want.value))
    if stated == 0 != true:
        return False
    if true == true.to_integral_value():
        return stated == true
    places = max(want.decimals, -stated.as_tuple().exponent)
    step = Decimal(1).scaleb(-places)
    return stated in (true.quantize(step, ROUND_HALF_UP), true.quantize(step, ROUND_DOWN))


def _tiny(stated: str, want: Value) -> bool:
    """The predictor gives a chance under 0.1% as '<0.1'."""
    return 0 < want.value < 0.1 and bool(
        re.search(r"(?:<|less than|under|below)\s*(?:a )?0\.1(?!\d)", stated, re.I))


def same_name(stated: str, full: str) -> bool:
    """The data has 'V Kohli' and 'RG Sharma'; a model may write 'Virat Kohli' or 'Rohit Sharma'.
    The surname must match, and the first name or one of the initials."""
    a, b = words(stated), words(full)
    if a == b:
        return True
    if len(a) < 2 or len(b) < 2 or a[-1] != b[-1]:
        return False
    first = full.split()[0].replace(".", "")
    given = stated.split()[0].replace(".", "")
    if first.isupper():                                  # initials in the data
        return a[0][0] in b[0] if not given.isupper() else a[0][0] == b[0][0]
    return given.isupper() and a[0][0] == b[0][0]        # initials in the answer


def _team(text: str) -> list[str]:
    return [w for w in words(re.sub(r"['’]s\b", "", text))
            if w not in ("men", "mens", "women", "womens", "the", "team")]


def matches(stated: str, want: Value) -> bool:
    if want.kind == "number":
        n = number(stated)
        return (n is not None and same_number(n, want)) or _tiny(stated, want)
    if want.kind == "date":
        return day(stated) == day(str(want.value))
    spellings = [str(want.value), *want.accept]
    if want.kind == "name":
        return any(same_name(stated, s) for s in spellings)
    if want.kind == "team":
        return any(_team(stated) == _team(s) for s in spellings)
    return any(words(stated) == words(s) for s in spellings)


def in_text(text: str, want: Value, surname: bool = True) -> bool:
    """`surname`: a surname alone will do, as in "Kohli has 15,209"."""
    text = plain(text)
    if want.kind == "number":
        return _tiny(text, want) or any(
            same_number(Decimal(m.replace(",", "").replace("−", "-")), want)
            for m in NUMBER.findall(text))
    if want.kind == "date":
        d = day(str(want.value))
        found = re.findall(r"\d{4}-\d\d-\d\d|\d{1,2}(?:st|nd|rd|th)? [A-Za-z]{3,9},? \d{4}"
                           r"|[A-Za-z]{3,9} \d{1,2}(?:st|nd|rd|th)?,? \d{4}", text)
        return any(day(f) == d for f in found)
    body = " %s " % " ".join(words(re.sub(r"['’]s\b", "", text)))
    spellings = [words(s) for s in (str(want.value), *want.accept)]
    if want.kind == "name":
        said = re.findall(r"[^\s,;:!?()]+", re.sub(r"['’]s\b", "", text))
        if any(matches(" ".join(said[i:i + n]), want)
               for n in (2, 3, 4) for i in range(len(said) - n + 1)):
            return True
        if surname:
            spellings += [s[-1:] for s in spellings]
    if want.kind == "team":
        spellings += [_team(str(want.value))]
    return any(s and " %s " % " ".join(s) in body for s in spellings)


def offered(text: str, want: Value) -> bool:
    """A candidate in a clarifying question. "Which Curran: Sam, Tom or Ben?" offers all three, so
    the surname needs saying only once."""
    if in_text(text, want, surname=False):
        return True
    said = set(words(text))
    return want.kind == "name" and any(
        len(w) > 1 and not s.split()[0].replace(".", "").isupper() and {w[0], w[-1]} <= said
        for s in (str(want.value), *want.accept) for w in [words(s)])


# ── marking ──
def _kind(stated: str) -> str:
    return "number" if number(stated) is not None else "date" if day(stated) else "words"


def _class(want: Value) -> str:
    return want.kind if want.kind in ("number", "date") else "words"


def _pair(stated: list[str], wanted: list[Value], ordered: bool) -> list[int | None]:
    """For each wanted value, which stated one it was matched to."""
    used, at, out = set(), 0, []
    for w in wanted:
        hit = next((i for i in range(at if ordered else 0, len(stated))
                    if i not in used and matches(stated[i], w)), None)
        out.append(hit)
        if hit is not None:
            used.add(hit)
            at = hit + 1
    return out


def _facts(r: Response, expect: Expect, gold: Gold, asked: str) -> tuple[list[str], list[str]]:
    """The reasons it is wrong, and notes on hidden values that are off while the text is right:
    the visitor reads the text, so that counts."""
    need = [v for v in gold.values if not v.optional]
    reasons, notes = [], []
    pairs = _pair(r.values, need, expect.ordered)
    if None in pairs:
        if expect.ordered and None not in _pair(r.values, need, ordered=False):
            found = ["right values, wrong order"]
        else:
            found = ["missing or wrong: %s (expected %s)" % (w.label, w.value)
                     for w, p in zip(need, pairs, strict=True) if p is None]
        distinct = len({(w.kind, str(w.value)) for w in need}) == len(need)
        if (distinct and found[0] != "right values, wrong order"
                and all(in_text(r.text, w, surname=False) for w in need)):
            notes += found
        else:
            reasons += found
    else:
        # Listing several candidates must not pass. Names already in the question are harmless.
        question = " %s " % " ".join(words(asked))
        classes = {_class(w) for w in need}
        for i, s in enumerate(r.values):
            if i in pairs or any(matches(s, v) for v in gold.values):
                continue
            if _kind(s) in classes and " %s " % " ".join(words(s)) not in question:
                reasons.append("extra value: %s" % s)
    if not reasons:
        reasons += ["the text doesn't say: %s (%s)" % (w.label, w.value)
                    for w in need if not in_text(r.text, w)]
    return reasons, notes


def _forbidden(text: str, patterns: Iterable[str]) -> list[str]:
    """For certainty, a sentence that denies or asks ("no team is certain to win") is fine."""
    out = []
    for p in patterns:
        for s in re.split(r"(?<=[.!?])\s+|\n+", text):
            if re.search(PRESETS.get(p, p), s, re.I) and not (
                    p == "certainty" and (NEGATED.search(s) or s.endswith("?"))):
                out.append("must not say (%s): %s" % (p, s.strip()[:120]))
                break
    return out


def mark(expect: Expect, gold: Gold, attempt: Attempt, asked: str = "") -> Mark:
    """`asked`: the question, and in a conversation the earlier ones too."""
    if attempt.status == "unreadable":
        return Mark(verdict="wrong", reasons=["unreadable response"])
    if attempt.status != "ok":
        return Mark(verdict="not_scored", reasons=[attempt.status])
    if attempt.response is None:
        raise ValueError("an ok attempt needs a response")
    r = attempt.response
    notes: list[str] = []
    if r.outcome not in expect.outcome:
        reasons = ["gave %s, expected %s" % (r.outcome, " or ".join(expect.outcome))]
    elif r.outcome == "answer":
        reasons, notes = _facts(r, expect, gold, asked)
    elif r.outcome == "clarify":
        n = sum(offered(r.text, o) or any(matches(v, o) for v in r.values) for o in gold.options)
        reasons = [] if n >= 2 else ["offered %d of the candidates, needs 2" % n]
    else:
        reasons = [] if words(r.text) else ["no explanation"]
    reasons += _forbidden(r.text, expect.forbid)
    reasons += ["must say: %s" % p for p in expect.must_say if not re.search(p, r.text, re.I)]
    return Mark(verdict="wrong" if reasons else "correct", reasons=reasons, notes=notes)


def mark_case(marks: list[Mark]) -> Mark:
    """A conversation is correct only if every turn is."""
    reasons = ["turn %d: %s" % (n, x) for n, m in enumerate(marks, 1) for x in m.reasons]
    notes = ["turn %d: %s" % (n, x) for n, m in enumerate(marks, 1) for x in m.notes]
    for verdict in ("wrong", "not_scored"):
        if any(m.verdict == verdict for m in marks):
            return Mark(verdict=verdict, reasons=reasons, notes=notes)
    return Mark(verdict="correct", notes=notes)
