"""The one result shape every tool returns (F5 §6.1), and the size limit that goes with it."""
import json
from typing import Any, List, Optional, Tuple

from pydantic import BaseModel
from typing_extensions import Literal

MAX_DATA_BYTES = 6 * 1024

Status = Literal["ok", "ambiguous", "not_found", "unsupported", "unavailable"]


class ToolResult(BaseModel):
    status: Status
    data: Any = None
    meta: Optional[dict] = None      # the API envelope's meta, unchanged; None if no API answer
    truncated: bool = False          # rows were left out


class ToolError(Exception):
    """A call that can't be answered. The registry turns it into a ToolResult."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason

    def result(self) -> ToolResult:
        return ToolResult(status=self.status, data={"reason": self.reason})


def size(data: Any) -> int:
    return len(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def fit(rows: List[Any], max_rows: int, max_bytes: int = MAX_DATA_BYTES) -> Tuple[List[Any], bool]:
    """The leading rows that fit both limits, and whether any were left out."""
    kept, used = [], 2
    for row in rows[:max_rows]:
        used += size(row) + 2
        if used > max_bytes:
            break
        kept.append(row)
    return kept, len(kept) < len(rows)
