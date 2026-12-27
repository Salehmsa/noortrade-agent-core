"""
Prometheus metrics, exposed by the API at GET /metrics.

What they answer:
  requests_total{channel,outcome}  is the service up and answering, or refusing?
  request_latency_seconds          how long does a question take end to end?
  agent_turns                      is the model needing more steps than usual?
  tool_calls_total{status}         are SQL errors or empty results rising?
  tokens_total{direction}          raw consumption
  cost_usd_total                   spend since the process started
  budget_spent_usd / budget_cap_usd  how close is today to the daily cap?
  guard_events_total{kind}         injection_suspected, prompt_leak,
                                   ungrounded_numbers, sql_blocked
"""

from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter("noortrade_requests_total", "Questions received", ["channel", "outcome"])
LATENCY = Histogram(
    "noortrade_request_latency_seconds",
    "End-to-end latency of answered questions",
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
TURNS = Histogram(
    "noortrade_agent_turns", "Model calls per question", buckets=(1, 2, 3, 4, 5, 6, 8)
)
TOOL_CALLS = Counter("noortrade_tool_calls_total", "SQL tool calls", ["status"])
TOKENS = Counter("noortrade_tokens_total", "Tokens used", ["direction"])
COST = Counter("noortrade_cost_usd_total", "Estimated API cost in USD")
BUDGET_SPENT = Gauge("noortrade_budget_spent_usd", "Spend recorded today (UTC)")
BUDGET_CAP = Gauge("noortrade_budget_cap_usd", "Daily budget cap")
GUARD_EVENTS = Counter("noortrade_guard_events_total", "Guard events", ["kind"])
