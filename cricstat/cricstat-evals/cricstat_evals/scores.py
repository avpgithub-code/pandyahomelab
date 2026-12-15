"""Scores from marks. Attempts that weren't scored are shown, never averaged in."""
from collections import defaultdict
from math import sqrt

from pydantic import BaseModel

from cricstat_evals.cases import Case
from cricstat_evals.marking import Mark


class Score(BaseModel):
    correct: int = 0
    wrong: int = 0
    not_scored: int = 0

    @property
    def accuracy(self) -> float | None:
        n = self.correct + self.wrong
        return self.correct / n if n else None

    @property
    def interval(self) -> tuple[float, float] | None:
        """95% Wilson interval: how far the score could be off with this many questions."""
        n = self.correct + self.wrong
        if not n:
            return None
        z, p = 1.96, self.correct / n
        mid, d = p + z * z / (2 * n), 1 + z * z / n
        half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        return max(0.0, (mid - half) / d), min(1.0, (mid + half) / d)


def score(cases: list[Case], marks: dict[str, Mark]) -> dict[str, Score]:
    """By 'all', 'kind:…', 'topic:…' and 'difficulty:…'. Every case must have a mark."""
    missing = [c.id for c in cases if c.id not in marks]
    if missing:
        raise ValueError("no mark for: %s" % ", ".join(missing[:10]))
    out = defaultdict(Score)
    for c in cases:
        for group in ("all", "kind:" + c.kind, "topic:" + c.topic, "difficulty:" + c.difficulty):
            s, v = out[group], marks[c.id].verdict
            setattr(s, v, getattr(s, v) + 1)
    return dict(out)
