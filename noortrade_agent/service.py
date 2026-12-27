"""
One entry point for every front door (REST API, Gradio demo, CLI, eval).

ask() wraps the agent loop with everything a deployed service needs, in
this order:

  validate input -> flag suspected injection -> concurrency slot ->
  reserve budget -> run the agent -> settle the real cost ->
  metrics -> audit record

Every path out of ask(), including refusals and failures, writes exactly
one audit record, so the log answers "what happened to request X?" for
all requests, not only the successful ones.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from . import metrics as m
from .agent import run_agent
from .audit import AuditLog, client_fingerprint
from .budget import BudgetExceeded, DailyBudget
from .config import Settings, get_settings
from .guards import QuestionRejected, looks_like_injection, validate_question
from .llm import LLMNotConfigured, make_client

log = logging.getLogger("noortrade.service")


class ServiceBusy(RuntimeError):
    pass


class UpstreamError(RuntimeError):
    pass


class AgentService:
    def __init__(self, settings: Settings | None = None, client=None) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self.budget = DailyBudget(self.settings.budget_path, self.settings.daily_budget_usd)
        self.audit = AuditLog(self.settings.audit_path)
        self._slots = threading.BoundedSemaphore(self.settings.max_concurrency)
        m.BUDGET_CAP.set(self.settings.daily_budget_usd)
        m.BUDGET_SPENT.set(self.budget.spent_today())

    @property
    def client(self):
        if self._client is None:
            self._client = make_client(self.settings)
        return self._client

    def _record(self, channel: str, outcome: str, event: dict) -> None:
        m.REQUESTS.labels(channel, outcome).inc()
        self.audit.append({"channel": channel, "outcome": outcome, **event})

    def ask(
        self,
        question: str,
        lang: str = "auto",
        *,
        channel: str = "api",
        client_id: str | None = None,
    ) -> dict:
        s = self.settings
        request_id = uuid.uuid4().hex[:12]
        base = {
            "request_id": request_id,
            "client": client_fingerprint(client_id),
            "question": str(question)[: s.max_question_chars],
            "lang": lang,
            "model": s.model,
        }

        try:
            question = validate_question(question, s.max_question_chars)
        except QuestionRejected as e:
            self._record(channel, "rejected", {**base, "reason": str(e)})
            raise

        flags = []
        if looks_like_injection(question):
            flags.append("injection_suspected")
            m.GUARD_EVENTS.labels("injection_suspected").inc()

        if not self._slots.acquire(timeout=30):
            self._record(channel, "busy", {**base, "flags": flags})
            raise ServiceBusy("too many questions in progress, try again shortly")
        try:
            try:
                day = self.budget.reserve(s.max_request_usd)
            except BudgetExceeded as e:
                self._record(channel, "budget_exhausted", {**base, "flags": flags})
                raise e

            t0 = time.monotonic()
            try:
                result = run_agent(question, lang, client=self.client, settings=s)
            except LLMNotConfigured:
                self.budget.settle(day, s.max_request_usd, 0.0)
                self._record(channel, "not_configured", {**base, "flags": flags})
                raise
            except Exception as e:  # noqa: BLE001 - recorded, then surfaced
                self.budget.settle(day, s.max_request_usd, 0.0)
                self._record(
                    channel,
                    "error",
                    {**base, "flags": flags, "error": f"{type(e).__name__}: {e}"[:300]},
                )
                log.exception("agent run failed")
                raise UpstreamError(f"{type(e).__name__}") from e
            self.budget.settle(day, s.max_request_usd, result.cost_usd)
        finally:
            self._slots.release()

        if result.stop_reason == "prompt_leak":
            flags.append("prompt_leak")
            m.GUARD_EVENTS.labels("prompt_leak").inc()
        if result.grounding.get("ungrounded"):
            flags.append("ungrounded_numbers")
            m.GUARD_EVENTS.labels("ungrounded_numbers").inc()
        for q in result.queries:
            m.TOOL_CALLS.labels(q.status).inc()
            if q.result_preview.startswith("ERROR: Only") or "not authorized" in q.result_preview:
                m.GUARD_EVENTS.labels("sql_blocked").inc()
        m.LATENCY.observe(time.monotonic() - t0)
        m.TURNS.observe(result.turns)
        m.TOKENS.labels("input").inc(result.input_tokens)
        m.TOKENS.labels("output").inc(result.output_tokens)
        m.COST.inc(result.cost_usd)
        m.BUDGET_SPENT.set(self.budget.spent_today())

        payload = {"request_id": request_id, **result.to_dict(), "flags": flags}
        self._record(
            channel,
            "answered",
            {
                **base,
                "lang": result.lang,
                "flags": flags,
                "stop_reason": result.stop_reason,
                "turns": result.turns,
                "queries": [
                    {"purpose": q.purpose, "sql": q.sql, "status": q.status} for q in result.queries
                ],
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "cost_usd": result.cost_usd,
                "latency_s": result.latency_s,
                "ungrounded": result.grounding.get("ungrounded", []),
                "answer": result.answer[:2000],
            },
        )
        return payload
