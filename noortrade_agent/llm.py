"""
Language-model client factory.

LLM_BACKEND=anthropic (default) returns the real Anthropic client; the API
key comes from ANTHROPIC_API_KEY and is never logged.

LLM_BACKEND=stub returns StubClient: no network, no key, no cost. It runs
one fixed, real query against the real database and answers with that
query's result, clearly labelled as a stub. CI uses it to prove that the
built Docker image serves end-to-end - HTTP -> agent loop -> SQL guard ->
SQLite -> JSON - and checks the numbers in the response body, not just
the status code. It is never a substitute for evaluating the real model:
that is evals/run_eval.py.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

from .config import Settings

STUB_SQL = (
    "SELECT City, ROUND(SUM(Total_SAR),2) AS revenue_sar FROM v_sales "
    "GROUP BY City ORDER BY revenue_sar DESC LIMIT 3"
)


class LLMNotConfigured(RuntimeError):
    pass


class _Block(SimpleNamespace):
    pass


class _StubMessages:
    def create(self, **kwargs):
        messages = kwargs["messages"]
        usage = SimpleNamespace(input_tokens=0, output_tokens=0)
        last = messages[-1]["content"]
        if isinstance(last, list) and last and last[0].get("type") == "tool_result":
            text = (
                "STUB BACKEND - no language model was called.\n\n"
                "Top 3 cities by revenue (SAR), straight from the database:\n\n"
                + last[0]["content"]
                .replace("<tool_output>", "")
                .replace("</tool_output>", "")
                .strip()
            )
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[_Block(type="text", text=text)],
                usage=usage,
            )
        return SimpleNamespace(
            stop_reason="tool_use",
            content=[
                _Block(
                    type="tool_use",
                    id="stub_1",
                    name="run_sql",
                    input={"sql": STUB_SQL, "purpose": "stub: revenue by city"},
                )
            ],
            usage=usage,
        )


class StubClient:
    def __init__(self) -> None:
        self.messages = _StubMessages()


def llm_configured(settings: Settings) -> bool:
    if settings.llm_backend == "stub":
        return True
    return bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


def make_client(settings: Settings):
    if settings.llm_backend == "stub":
        return StubClient()
    if settings.llm_backend != "anthropic":
        raise LLMNotConfigured(f"unknown LLM_BACKEND {settings.llm_backend!r}")
    if not llm_configured(settings):
        raise LLMNotConfigured("ANTHROPIC_API_KEY is not set")
    import anthropic

    return anthropic.Anthropic(max_retries=2, timeout=60.0)
