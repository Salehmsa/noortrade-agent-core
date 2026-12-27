"""HTTP contract of the FastAPI service. Responses are checked by content -
the numbers in the body must be the real ones from the database - not only
by status code."""

import pytest
from fastapi.testclient import TestClient

import api.main as main
from api.security import rate_limiter
from noortrade_agent.service import AgentService

from .conftest import FakeClient, city_revenue, resp, text, tool


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "stub")
    rate_limiter.reset()
    main.reset_service(None)
    yield TestClient(main.app)
    main.reset_service(None)


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    r = client.get("/ready").json()
    assert r["ready"] is True and r["checks"] == {"database": True, "model_configured": True}


def test_ready_is_503_without_a_model_key(client, monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    r = client.get("/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["model_configured"] is False


def test_ask_end_to_end_returns_real_numbers(client, built_db):
    r = client.post("/ask", json={"question": "Top cities by revenue?", "lang": "en"})
    assert r.status_code == 200
    body = r.json()
    assert f"Riyadh | {city_revenue(built_db, 'Riyadh')}" in body["answer"]
    assert f"Jeddah | {city_revenue(built_db, 'Jeddah')}" in body["answer"]
    assert body["queries"][0]["status"] == "OK"
    assert body["stop_reason"] == "final"
    assert body["grounding"]["ungrounded"] == []


def test_api_key_required_when_configured(client, monkeypatch, built_db):
    monkeypatch.setenv("API_KEYS", "k1,k2")
    assert client.post("/ask", json={"question": "q"}).status_code == 401
    assert (
        client.post("/ask", json={"question": "q"}, headers={"X-API-Key": "nope"}).status_code
        == 401
    )
    r = client.post("/ask", json={"question": "q"}, headers={"X-API-Key": "k2"})
    assert r.status_code == 200 and str(city_revenue(built_db, "Riyadh")) in r.json()["answer"]


def test_rate_limit(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    codes = [client.post("/ask", json={"question": "q"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_daily_budget_exhausted_is_429(client, monkeypatch):
    monkeypatch.setenv("DAILY_BUDGET_USD", "0.01")
    monkeypatch.setenv("MAX_REQUEST_USD", "0.05")
    r = client.post("/ask", json={"question": "q"})
    assert r.status_code == 429 and "daily budget" in r.json()["detail"]


def test_validation_errors(client):
    assert client.post("/ask", json={"question": ""}).status_code == 422
    assert client.post("/ask", json={"question": "q", "lang": "fr"}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 600}).status_code == 400


def test_model_failure_is_502(client):
    class Boom:
        def __init__(self):
            self.messages = self

        def create(self, **_):
            raise TimeoutError("upstream timeout")

    main.reset_service(AgentService(client=Boom()))
    assert client.post("/ask", json={"question": "q"}).status_code == 502


def test_metrics_and_budget_endpoints(client):
    main.reset_service(
        AgentService(
            client=FakeClient(
                [
                    resp("tool_use", tool("SELECT 1 AS one")),
                    resp("end_turn", text("one"), inp=1000, out=10),
                ]
            )
        )
    )
    client.post("/ask", json={"question": "q"})
    metrics = client.get("/metrics").text
    assert 'noortrade_requests_total{channel="api",outcome="answered"}' in metrics
    assert "noortrade_cost_usd_total" in metrics
    b = client.get("/budget").json()
    assert b["spent_usd"] > 0 and b["cap_usd"] == 1.0
