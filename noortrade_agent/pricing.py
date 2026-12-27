"""
Token prices used to turn API usage into dollars for the spend caps.

Source: Anthropic list prices in USD per million tokens (input, output),
https://platform.claude.com/docs/en/about-claude/pricing, checked 2026-12-08.
Claude Haiku 5.5 is priced by prompt length; the rate below is the band for
prompts up to 100,000 tokens. This agent's prompts are far shorter: the
system prompt plus a few query results, with at most MAX_TURNS calls.

An unknown model id is charged at the most expensive rate in the table, so
the budget errs towards stopping early rather than overspending.
PRICE_INPUT_PER_MTOK / PRICE_OUTPUT_PER_MTOK override the table, if prices
change before this file does.
"""

from __future__ import annotations

import os

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
_FALLBACK = max(PRICES_PER_MTOK.values())


def prices_for(model: str) -> tuple[float, float]:
    if os.getenv("PRICE_INPUT_PER_MTOK") and os.getenv("PRICE_OUTPUT_PER_MTOK"):
        return (
            float(os.environ["PRICE_INPUT_PER_MTOK"]),
            float(os.environ["PRICE_OUTPUT_PER_MTOK"]),
        )
    return PRICES_PER_MTOK.get(model, _FALLBACK)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    p_in, p_out = prices_for(model)
    return (input_tokens * p_in + output_tokens * p_out) / 1_000_000
