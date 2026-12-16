"""The spending cap: one total for every run in a results folder.

Before each request the most it could cost is written down and counted; afterwards the real cost
replaces it. A request that could pass the cap is never sent. If the program dies in between, or the
provider doesn't say what was used, the larger figure stands."""
import fcntl
import json
import os
import uuid
from contextlib import contextmanager
from pathlib import Path

from cricstat_evals.providers import Prices, Usage

# Providers add their own text around the tools. Tokens are never shorter than a byte, so the size
# of the request in bytes is a safe upper limit for the rest.
OVERHEAD = 2000
# Some models cost more per token in a request over 100,000 tokens. This keeps every request below
# that, so that one set of prices is right.
LONGEST = 200_000


class CapReached(Exception):
    pass


def body_size(request: dict) -> int:
    return len(json.dumps(request, ensure_ascii=False).encode())


def most(request: dict, prices: Prices | None) -> float:
    """The most this request could cost."""
    if prices is None:
        return 0.0
    size = body_size(request) + OVERHEAD
    return (size * max(prices.input, prices.cache_write, prices.cache_read)
            + request["max_tokens"] * prices.output) / 1e6


def whole_lines(path: Path) -> list[dict]:
    """The records in a file of JSON lines. A last line cut short by a crash is removed."""
    if not path.exists():
        return []
    data = path.read_bytes()
    end = data.rfind(b"\n") + 1
    if end < len(data):
        with path.open("r+b") as f:
            f.truncate(end)
    return [json.loads(line) for line in data[:end].splitlines()]


def append(path: Path, *records: dict) -> None:
    """On disk before this returns."""
    with path.open("a", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
        f.flush()
        os.fsync(f.fileno())


class Ledger:
    def __init__(self, path: Path, cap: float, run: str = ""):
        self.path, self.cap, self.run = Path(path), cap, run

    @contextmanager
    def _locked(self):
        with self.path.with_suffix(".lock").open("w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def _total(self) -> float:
        spent = {}
        for r in whole_lines(self.path):
            spent[r["id"]] = r["usd"]                # the real cost comes later and replaces
        return sum(spent.values())

    def total(self) -> float:
        with self._locked():
            return self._total()

    def reserve(self, usd: float) -> str:
        if not usd:
            return ""
        with self._locked():
            spent = self._total()
            if spent + usd > self.cap:
                raise CapReached("spent $%.2f of $%.2f in total; the next request could cost $%.2f"
                                 % (spent, self.cap, usd))
            entry = uuid.uuid4().hex
            append(self.path, {"id": entry, "run": self.run, "usd": usd, "state": "most"})
            return entry

    def settle(self, entry: str, usage: Usage | None, prices: Prices | None) -> float | None:
        """The real cost. None if it isn't known: then the reserved amount stands."""
        if not entry:
            return 0.0
        if usage is None:
            return None
        usd = usage.cost(prices)
        with self._locked():
            append(self.path, {"id": entry, "run": self.run, "usd": usd, "state": "used"})
        return usd
