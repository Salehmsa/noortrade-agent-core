"""Spend cap, audit log and the service wrapper that ties them together."""

import json

import pytest

from noortrade_agent.audit import AuditLog, verify
from noortrade_agent.budget import BudgetExceeded, DailyBudget
from noortrade_agent.dataset import ORDERS
from noortrade_agent.guards import QuestionRejected
from noortrade_agent.service import AgentService, UpstreamError

from .conftest import FakeClient, resp, text, tool


def test_budget_reserve_and_settle(tmp_path):
    b = DailyBudget(tmp_path / "b.sqlite", cap_usd=0.10)
    day = b.reserve(0.05)
    b.settle(day, 0.05, 0.01)
    assert b.spent_today() == pytest.approx(0.01)
    b.reserve(0.05)
    with pytest.raises(BudgetExceeded):
        b.reserve(0.05)  # 0.01 + 0.05 + 0.05 > 0.10
    assert b.status()["remaining_usd"] == pytest.approx(0.04)


def test_budget_survives_a_restart(tmp_path):
    path = tmp_path / "b.sqlite"
    day = DailyBudget(path, 1.0).reserve(0.3)
    assert DailyBudget(path, 1.0).spent_today() == pytest.approx(0.3)
    assert day


def test_audit_chain_detects_tampering(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(3):
        log.append({"outcome": "answered", "question": f"q{i}"})
    assert verify(path) == (True, None)

    lines = path.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    rec["question"] = "edited"
    lines[1] = json.dumps(rec, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify(path) == (False, 2)


def test_audit_chain_continues_across_restarts(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditLog(path).append({"outcome": "a"})
    AuditLog(path).append({"outcome": "b"})
    assert verify(path) == (True, None)
    assert [json.loads(x)["seq"] for x in path.read_text().splitlines()] == [1, 2]


def _records(service):
    return [
        json.loads(x) for x in service.settings.audit_path.read_text(encoding="utf-8").splitlines()
    ]


def test_service_records_every_outcome_and_never_the_raw_client(monkeypatch):
    monkeypatch.setenv("DAILY_BUDGET_USD", "0.05")
    monkeypatch.setenv("MAX_REQUEST_USD", "0.05")
    client = FakeClient(
        [
            resp("tool_use", tool("SELECT COUNT(*) AS n FROM orders"), inp=1000, out=100),
            resp(
                "end_turn",
                text(f"There were {ORDERS:,} orders.\n\n## Recommendation\nKeep going."),
                inp=1200,
                out=80,
            ),
        ]
    )
    s = AgentService(client=client)
    out = s.ask("How many orders?", "en", client_id="ip:10.0.0.7")
    assert out["answer"].startswith(f"There were {ORDERS:,} orders")
    assert out["grounding"]["ungrounded"] == []

    with pytest.raises(QuestionRejected):
        s.ask("x" * 501, "en", client_id="ip:10.0.0.7")
    with pytest.raises(BudgetExceeded):  # 0.0003 spent + 0.05 reserve > 0.05
        s.ask("again?", "en", client_id="ip:10.0.0.7")

    recs = _records(s)
    assert [r["outcome"] for r in recs] == ["answered", "rejected", "budget_exhausted"]
    assert recs[0]["queries"][0]["status"] == "OK"
    assert recs[0]["cost_usd"] > 0
    assert all("10.0.0.7" not in json.dumps(r) for r in recs)
    assert verify(s.settings.audit_path) == (True, None)


def test_failed_model_call_is_audited_and_releases_the_reservation():
    class Boom:
        def __init__(self):
            self.messages = self

        def create(self, **_):
            raise ConnectionError("network down")

    s = AgentService(client=Boom())
    with pytest.raises(UpstreamError):
        s.ask("q", "en")
    assert s.budget.spent_today() == 0
    assert _records(s)[-1]["outcome"] == "error"


def test_ungrounded_numbers_are_flagged():
    client = FakeClient(
        [
            resp("tool_use", tool("SELECT COUNT(*) AS n FROM orders")),
            resp("end_turn", text("There were 9,999 orders, up 37.5% on last year.")),
        ]
    )
    out = AgentService(client=client).ask("How many orders?", "en")
    assert "ungrounded_numbers" in out["flags"]
    assert out["grounding"]["ungrounded"] == [9999.0, 37.5]
