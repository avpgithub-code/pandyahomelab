"""What a turn gives back. The evals mark exactly these."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

Outcome = Literal["answer", "clarify", "refusal"]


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
