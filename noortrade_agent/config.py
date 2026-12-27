"""
Runtime settings, read from environment variables (and an optional .env).

Everything that changes between a laptop, CI, the Docker image and the
public Hugging Face Space is here, so the code itself never branches on
"where am I running". Settings are read on every call to get_settings(),
which lets the tests change one variable with monkeypatch and see it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


@dataclass(frozen=True)
class Settings:
    # Model and loop limits
    model: str
    llm_backend: str  # "anthropic" (real) or "stub" (no network, for CI smoke tests)
    max_turns: int
    max_tokens: int
    max_question_chars: int
    # Data and tool limits
    db_path: Path
    query_timeout_s: float
    max_rows: int
    max_chars: int
    # Cost controls
    max_request_usd: float
    daily_budget_usd: float
    max_concurrency: int
    # State (budget ledger, audit log)
    state_dir: Path

    @property
    def audit_path(self) -> Path:
        return self.state_dir / "audit.jsonl"

    @property
    def budget_path(self) -> Path:
        return self.state_dir / "budget.sqlite"


def get_settings() -> Settings:
    return Settings(
        model=os.getenv("ANTHROPIC_MODEL", "").strip() or "claude-haiku-5-5",
        llm_backend=os.getenv("LLM_BACKEND", "anthropic").strip().lower(),
        max_turns=_int("MAX_TURNS", 8),
        max_tokens=_int("MAX_TOKENS", 2048),
        max_question_chars=_int("MAX_QUESTION_CHARS", 500),
        db_path=Path(os.getenv("DB_PATH", str(ROOT / "data" / "noortrade.db"))),
        query_timeout_s=_float("QUERY_TIMEOUT_S", 2.0),
        max_rows=_int("MAX_ROWS", 200),
        max_chars=_int("MAX_CHARS", 6000),
        max_request_usd=_float("MAX_REQUEST_USD", 0.05),
        daily_budget_usd=_float("DAILY_BUDGET_USD", 1.0),
        max_concurrency=_int("MAX_CONCURRENCY", 2),
        state_dir=Path(os.getenv("STATE_DIR", str(ROOT / "var"))),
    )
