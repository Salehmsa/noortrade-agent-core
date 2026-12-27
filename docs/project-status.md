# Project status

[← Back to README](../README.md)

Definition of done for this project: **agent + evaluation set in CI + FastAPI + Docker +
live deployment with a spend cap + audit log + prompt-injection tests.** Units 2–6 of the
wider Agentic AI series are out of scope here.

| Area | Status | Evidence |
|---|---|---|
| Agent loop from scratch, bilingual, turn cap | Implemented | `noortrade_agent/agent.py`, `tests/test_agent_loop.py` |
| Six-layer SQL guard (incl. time limit, authorizer) | Implemented | `noortrade_agent/sql_guard.py`, `tests/test_sql_guard.py` |
| Prompt-injection defences and tests | Implemented | `guards.py`, `tests/test_prompt_injection.py`, 4 eval security cases |
| Data versioning (CSV + SHA-256 manifest), PII removed | Implemented | `data/`, `scripts/build_db.py --check` |
| Offline test suite (100 tests, no API key) | Implemented | `tests/` |
| Evaluation set + rule-based scorer + gate | Implemented | `evals/`, `tests/test_eval_and_data.py` |
| Live eval in CI | Implemented (results depend on each run) | `.github/workflows/eval.yml` |
| FastAPI service with API key, rate limit, CORS | Implemented | `api/`, `tests/test_api.py` |
| Per-question and daily spend caps | Implemented | `budget.py`, `agent.py`; ledger not persistent on the free Space |
| Hash-chained audit log | Implemented | `audit.py`; tamper-evident, not tamper-proof |
| Docker image (non-root, read-only DB, health check) | Implemented | `Dockerfile`, CI `docker` job |
| Prometheus metrics and alert rules | Implemented | `metrics.py`, `monitoring/` |
| Grafana dashboard | Not implemented | – |
| Live deployment (Gradio + API) with content smoke test | Implemented | `deploy/huggingface/`, `deploy-space.yml` |
| Persistent budget/audit storage for the Space | Planned | needs a persistent volume or external store |
| Shared rate limiting across replicas | Not implemented | single-process design, documented |
| Conversational memory, document tools (RAG) | Planned (Units 2–4) | out of scope |
| LLM-judged answer quality (beyond numbers and rules) | Not implemented | scorer is rule-based by design |

## Changes from the original Unit 1 repository

* `agent.py`, `db_tools.py`, `build_db.py`, `check_setup.py`, `test_loop.py` moved into
  the `noortrade_agent/` package, `scripts/` and `tests/`.
* `test_loop.py` printed "expected …" without assertions; its three scenarios are now
  real tests.
* A runaway recursive query used to hang the agent forever; it is now stopped at 2 s.
* The keyword filter rejected valid queries such as `LIKE '%Update%'`; literals and
  comments are now stripped before matching.
* `check_setup.py` printed 18 characters of the API key; removed.
* The default model is `claude-haiku-5-5` (previously `claude-sonnet-5`), chosen for the
  public demo's cost; any model id can be set with `ANTHROPIC_MODEL`.
