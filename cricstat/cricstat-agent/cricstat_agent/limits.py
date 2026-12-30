"""Limits for a public page (PHL-51): a day's spending cap beside the month's, so many
questions a day for each visitor, and the counting behind both. Days and months are UTC."""
import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cricstat_agent.providers import Prices, Usage
from cricstat_agent.spending import CapReached, Ledger


def utc_now() -> datetime:
    return datetime.now(UTC)


def midnight(now: datetime) -> datetime:
    """When the day's counts start again."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


class DayCapReached(CapReached):
    pass


class PeriodLedger:
    """A spending cap with one record and one total for each period."""

    def __init__(self, folder: Path, cap: float, name: str, now=utc_now):
        self.folder, self.cap, self.name, self.now = Path(folder), cap, name, now

    def _period(self, period: str) -> Ledger:
        return Ledger(self.folder / ("%s.jsonl" % period), self.cap, "service")

    def reserve(self, usd: float):
        period = self.now().strftime(self.name)
        entry = self._period(period).reserve(usd)
        return (period, entry) if entry else ""

    def settle(self, entry, usage, prices):
        if not entry:
            return 0.0
        period, one = entry              # where it was reserved, even if a new one has begun
        return self._period(period).settle(one, usage, prices)


class MonthlyLedger(PeriodLedger):
    def __init__(self, folder: Path, cap: float, now=utc_now):
        super().__init__(folder, cap, "spend-%Y-%m", now)


class DailyLedger(PeriodLedger):
    def __init__(self, folder: Path, cap: float, now=utc_now):
        super().__init__(folder, cap, "spend-day-%Y-%m-%d", now)

    def reserve(self, usd: float):
        try:
            return super().reserve(usd)
        except CapReached as e:
            raise DayCapReached(str(e)) from None


FREE = Prices(input=0, output=0, cache_read=0, cache_write=0)


class Caps:
    """A request must fit under every cap, and is counted in each."""

    def __init__(self, *ledgers):
        self.ledgers = ledgers

    def reserve(self, usd: float):
        held = []
        try:
            for ledger in self.ledgers:
                held.append(ledger.reserve(usd))
        except CapReached:
            for ledger, entry in zip(self.ledgers, held, strict=False):
                # not sent, so nothing was spent
                ledger.settle(entry, Usage(), FREE)
            raise
        return tuple(held) if any(held) else ""

    def settle(self, entry, usage, prices):
        if not entry:
            return 0.0
        pairs = zip(self.ledgers, entry, strict=True)
        return [ledger.settle(one, usage, prices) for ledger, one in pairs][-1]


class TooMany(Exception):
    pass


def network(address: str) -> str:
    """What is counted as one visitor. An IPv6 user has a whole /64 of addresses to pick from."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return "unknown"
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((ip, 64), strict=False))


class Visitors:
    """Each visitor's questions today. No address is stored: only its hash under a key made for
    the day, and both are deleted once the day is over."""

    def __init__(self, path: Path, limit: int, now=utc_now):
        self.limit, self.now = limit, now
        self._lock, self._open = threading.Lock(), Counter()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        Path(path).chmod(0o600)
        self._db.execute("PRAGMA secure_delete = ON")
        self._db.execute("CREATE TABLE IF NOT EXISTS salt (day TEXT PRIMARY KEY, salt BLOB)")
        self._db.execute("CREATE TABLE IF NOT EXISTS asked (day TEXT, visitor TEXT, n INTEGER,"
                         " PRIMARY KEY (day, visitor))")
        with self._lock:
            self._today("")

    def _today(self, address: str) -> tuple[str, str]:
        """The day and the visitor's name in it. Earlier days are deleted. Hold the lock."""
        day = self.now().strftime("%Y-%m-%d")
        for table in ("salt", "asked"):
            self._db.execute("DELETE FROM %s WHERE day < ?" % table, (day,))
        self._db.execute("INSERT OR IGNORE INTO salt VALUES (?, ?)", (day, secrets.token_bytes(32)))
        salt, = self._db.execute("SELECT salt FROM salt WHERE day = ?", (day,)).fetchone()
        return day, hmac.new(salt, network(address).encode(), hashlib.sha256).hexdigest()

    def _asked(self, key: tuple[str, str]) -> int:
        row = self._db.execute("SELECT n FROM asked WHERE day = ? AND visitor = ?", key).fetchone()
        return row[0] if row else 0

    def forget_old(self) -> None:
        """Delete earlier days' rows without waiting for a visitor."""
        with self._lock:
            self._today("")

    def left(self, address: str) -> int:
        with self._lock:
            return max(0, self.limit - self._asked(self._today(address)))

    @contextmanager
    def question(self, address: str):
        """Holds one of the visitor's questions while it is answered. It counts only if the block
        ends without an exception: a failure of ours costs the visitor nothing."""
        with self._lock:
            key = self._today(address)
            if self._asked(key) + self._open[key] >= self.limit:
                raise TooMany()
            self._open[key] += 1
        answered = False
        try:
            yield
            answered = True
        finally:
            with self._lock:
                self._open[key] -= 1
                if not self._open[key]:
                    del self._open[key]
                if answered:
                    self._db.execute("INSERT INTO asked VALUES (?, ?, 1) ON CONFLICT"
                                     " (day, visitor) DO UPDATE SET n = n + 1", key)
