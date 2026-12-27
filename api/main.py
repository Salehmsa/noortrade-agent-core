"""
FastAPI service for the NoorTrade agent.

    GET  /health    liveness - the process is up
    GET  /ready     readiness - database present and readable, model configured
    GET  /budget    today's spend against the daily cap
    GET  /metrics   Prometheus metrics
    POST /ask       {question, lang} -> answer, queries, tokens, cost, flags
                    (X-API-Key when API_KEYS is set; rate limited; budgeted)

Run locally:  uvicorn api.main:app --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from noortrade_agent import __version__
from noortrade_agent.budget import BudgetExceeded
from noortrade_agent.config import get_settings
from noortrade_agent.guards import QuestionRejected
from noortrade_agent.llm import LLMNotConfigured, llm_configured
from noortrade_agent.service import AgentService, ServiceBusy, UpstreamError
from noortrade_agent.sql_guard import run_select

from .security import cors_origins, log_security_posture, require_api_key

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_security_posture()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="NoorTrade Agent API",
    version=__version__,
    description="Ask business questions about NoorTrade's Saudi retail sales, "
    "in Arabic or English. The agent writes read-only SQL and answers only "
    "with numbers it measured.",
)
if cors_origins():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-API-Key"],
    )

_service: AgentService | None = None


def get_service() -> AgentService:
    global _service
    if _service is None:
        _service = AgentService()
    return _service


def reset_service(service: AgentService | None = None) -> None:
    """Tests swap in a service with a fake client."""
    global _service
    _service = service


class AskRequest(BaseModel):
    question: str = Field(
        ..., min_length=1, max_length=2000, examples=["Top 3 cities by profit in 2024?"]
    )
    lang: Literal["auto", "ar", "en", "both"] = "auto"


class QueryOut(BaseModel):
    turn: int
    purpose: str
    sql: str
    status: str
    result_preview: str


class AskResponse(BaseModel):
    request_id: str
    question: str
    lang: str
    answer: str
    stop_reason: str
    turns: int
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    queries: list[QueryOut]
    grounding: dict
    flags: list[str]


@app.get("/")
def root() -> dict:
    return {"service": "noortrade-agent", "version": __version__, "docs": "docs"}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/ready")
def ready(response: Response) -> dict:
    s = get_settings()
    probe = run_select("SELECT COUNT(*) AS n FROM v_sales", s.db_path, timeout_s=2)
    checks = {
        "database": not probe.startswith(("ERROR", "SQL ERROR")),
        "model_configured": llm_configured(s),
    }
    ok = all(checks.values())
    if not ok:
        response.status_code = 503
    return {"ready": ok, "checks": checks, "backend": s.llm_backend, "model": s.model}


@app.get("/budget")
def budget() -> dict:
    return get_service().budget.status()


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, client_id: str = Depends(require_api_key)) -> dict:
    try:
        return get_service().ask(body.question, body.lang, channel="api", client_id=client_id)
    except QuestionRejected as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except BudgetExceeded as e:
        raise HTTPException(status_code=429, detail=str(e), headers={"Retry-After": "3600"}) from e
    except ServiceBusy as e:
        raise HTTPException(status_code=503, detail=str(e), headers={"Retry-After": "10"}) from e
    except LLMNotConfigured as e:
        raise HTTPException(status_code=503, detail=f"model not configured: {e}") from e
    except UpstreamError as e:
        raise HTTPException(status_code=502, detail=f"model call failed: {e}") from e
