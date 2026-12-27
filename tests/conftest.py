"""
Shared fixtures. No test calls a real model or needs an API key: the
Anthropic client is replaced by FakeClient, which replays a scripted list
of responses and records every request it receives.
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_db  # noqa: E402


@pytest.fixture(scope="session")
def built_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("data") / "noortrade.db"
    build_db.build(path)
    return path


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, built_db):
    """Every test gets the real data, a private state dir, and no API key."""
    monkeypatch.setenv("DB_PATH", str(built_db))
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_KEYS", raising=False)
    monkeypatch.delenv("PRICE_INPUT_PER_MTOK", raising=False)
    monkeypatch.delenv("PRICE_OUTPUT_PER_MTOK", raising=False)
    yield


def city_revenue(db: Path, city: str) -> float:
    conn = sqlite3.connect(db)
    sql = "SELECT ROUND(SUM(Total_SAR),2) FROM v_sales WHERE City = ?"
    return conn.execute(sql, (city,)).fetchone()[0]


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Blk(SimpleNamespace):
    """A content block shaped like the SDK's (type, text / id, name, input)."""


def text(t: str) -> Blk:
    return Blk(type="text", text=t)


def tool(sql: str, purpose: str = "test", id: str = "tu_1", name: str = "run_sql") -> Blk:
    return Blk(type="tool_use", id=id, name=name, input={"sql": sql, "purpose": purpose})


def resp(stop_reason: str, *content, inp: int = 100, out: int = 50):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=list(content),
        usage=SimpleNamespace(input_tokens=inp, output_tokens=out),
    )


class FakeClient:
    """Replays `script` in order; `requests` keeps every create() kwargs."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        # Snapshot messages: the loop mutates the same list afterwards.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        if callable(self.script[0]):
            return self.script[0](kwargs)
        return self.script.pop(0)

    @property
    def calls(self) -> int:
        return len(self.requests)


@pytest.fixture
def fake():
    return FakeClient
