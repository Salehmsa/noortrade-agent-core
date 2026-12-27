"""
Daily spend cap for a public deployment.

Every request reserves MAX_REQUEST_USD before the model is called; if that
would take today's spend (UTC) past DAILY_BUDGET_USD the request is refused
with no API call at all. After the run the reservation is replaced by the
actual cost. With MAX_CONCURRENCY requests in flight, the worst-case
overshoot is MAX_CONCURRENCY x one model call, because the agent loop also
stops itself at MAX_REQUEST_USD.

The ledger is a small SQLite file in STATE_DIR. On a free Hugging Face
Space that disk is not persistent, so a restart resets the day's counter:
that is why the deployment guide also sets a hard monthly spend limit on
the Anthropic Console workspace that owns the Space's key. This cap is the
first line, the Console limit is the backstop.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class DailyBudget:
    def __init__(self, path: Path, cap_usd: float) -> None:
        self.path = Path(path)
        self.cap_usd = float(cap_usd)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS spend (day TEXT PRIMARY KEY, usd REAL NOT NULL)")

    @contextmanager
    def _conn(self):
        """One short-lived connection per operation, committed and CLOSED
        (an open handle would keep the file locked on Windows)."""
        with closing(sqlite3.connect(self.path, timeout=5)) as conn, conn:
            yield conn

    def _add(self, conn: sqlite3.Connection, day: str, usd: float) -> None:
        conn.execute(
            "INSERT INTO spend(day, usd) VALUES (?, ?) "
            "ON CONFLICT(day) DO UPDATE SET usd = usd + excluded.usd",
            (day, usd),
        )

    def spent_today(self) -> float:
        with self._conn() as c:
            row = c.execute("SELECT usd FROM spend WHERE day = ?", (_today(),)).fetchone()
        return round(row[0], 6) if row else 0.0

    def reserve(self, amount_usd: float) -> str:
        """Hold `amount_usd` for one request. Returns the day key, to settle later."""
        with self._lock:
            day = _today()
            with self._conn() as c:
                row = c.execute("SELECT usd FROM spend WHERE day = ?", (day,)).fetchone()
                spent = row[0] if row else 0.0
                if spent + amount_usd > self.cap_usd + 1e-12:
                    raise BudgetExceeded(
                        f"daily budget of ${self.cap_usd:.2f} reached (spent ${spent:.4f})"
                    )
                self._add(c, day, amount_usd)
            return day

    def settle(self, day: str, reserved_usd: float, actual_usd: float) -> None:
        with self._lock, self._conn() as c:
            self._add(c, day, actual_usd - reserved_usd)

    def status(self) -> dict:
        spent = self.spent_today()
        return {
            "day_utc": _today(),
            "spent_usd": spent,
            "cap_usd": self.cap_usd,
            "remaining_usd": round(max(0.0, self.cap_usd - spent), 6),
        }
