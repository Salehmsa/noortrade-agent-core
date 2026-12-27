# NoorTrade Agent Core

**English** · [العربية](README.ar.md)

[![CI](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/ci.yml/badge.svg)](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/ci.yml)
[![Eval](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/eval.yml/badge.svg)](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/eval.yml)
[![Deploy Space](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/deploy-space.yml/badge.svg)](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/deploy-space.yml)

**▶ [Try it live](https://salehmsa-noortrade-agent.hf.space)** · **[API docs](https://salehmsa-noortrade-agent.hf.space/api/docs)** · **[Project dashboard](https://salehmsa.github.io/demos/noortrade-agent/)** (EN / AR)

A tool-using AI agent, **built from scratch with no agent framework**, that answers
business questions about Saudi retail sales in Arabic or English. It writes its own
SQL, reads its own errors, corrects itself, and checks every number it states against
its query results. It is evaluated in CI, served by FastAPI in Docker, and deployed live with a
spend cap, an audit log and tested prompt-injection defences.

## At a glance

| | |
|---|---|
| **Agent** | Hand-written loop (`noortrade_agent/agent.py`): one `run_sql` tool, 8-turn cap, per-question cost cap, Arabic / English / both |
| **Data** | Synthetic Saudi retail: 8,000 orders · 2,000 customers · 34 products · 400 returns · 2022–2024, versioned as CSV + SHA-256 manifest; no personal data |
| **SQL safety** | 6 layers: 3 text checks + read-only connection + SQLite authorizer allow-list + 2 s query time limit |
| **Evaluation** | 22 golden cases (16 numeric, 2 unanswerable, 4 security), scored by rules; live run in CI with a $0.50 cap and a pass gate |
| **Tests** | 100 offline tests (no API key): loop, SQL layers, prompt injection, budget, audit chain, API, eval set, data version |
| **Serving** | FastAPI `/ask` with API key + rate limit, Gradio demo, Docker (non-root, read-only DB), Prometheus metrics and alerts |
| **Live controls** | Daily budget + per-question cap, hash-chained audit log, system-prompt canary, grounding check on every number |

```mermaid
flowchart LR
    U["Question<br/>(AR / EN)"] --> S["AgentService<br/>validate · budget · audit"]
    S --> L["Agent loop<br/>≤ 8 turns · ≤ $ per question"]
    L <-->|"text / tool call"| M["Claude API<br/>stateless, no data access"]
    L --> G["SQL guard<br/>6 layers"]
    G --> D[("SQLite<br/>read-only, no PII")]
    S --> A[("Audit log<br/>hash-chained")]
    S --> P["/metrics<br/>Prometheus"]
```

## Quick start

```bash
git clone https://github.com/Salehmsa/noortrade-agent-core.git
cd noortrade-agent-core
python -m venv .venv && .venv\Scripts\activate          # Windows (Python 3.12)
pip install -r requirements-dev.txt
python scripts/build_db.py --check                      # verify data version, build SQLite
pytest                                                  # 100 tests, no API key needed

copy .env.example .env                                  # then put your key in .env
python -m noortrade_agent "ما أعلى ثلاث مدن من حيث الربح في 2024؟"
uvicorn api.main:app --port 8000                        # API, docs at /docs
docker compose up --build                               # API + Prometheus
```

Live API (key required for `/ask`):

```bash
curl -X POST https://salehmsa-noortrade-agent.hf.space/api/ask \
  -H "X-API-Key: <key>" -H "Content-Type: application/json" \
  -d '{"question": "Top 3 cities by profit in 2024?", "lang": "en"}'
```

## The case study that shaped the design

Asked *"Top 3 cities by profit in 2024?"*, the first version summed `Gross_Profit_SAR`:
arithmetically right, analytically misleading. 152 returned orders in 2024 carried
SAR 86,380 of profit that never materialised. The fix was **two rules in the tool
description** (report gross *and* net profit, and profit erosion), not a bigger model:

| City | Gross (SAR) | Net (SAR) | Erosion |
|---|---:|---:|---:|
| Riyadh | 621,939.00 | 544,606.85 | 12.43% |
| Jeddah | 411,502.11 | 337,244.66 | **18.05%** |
| Dammam | 194,004.62 | 165,026.92 | 14.94% |

These figures are reproduced from the versioned data by a test on every push
(`tests/test_eval_and_data.py`). Full story: [docs/case-study.md](docs/case-study.md).

## Honest limitations

- **Accuracy is measured by the live eval, not claimed here.** The current numbers are
  in the latest [Eval run](https://github.com/Salehmsa/noortrade-agent-core/actions/workflows/eval.yml) report.
- One tool (SQL), no conversational memory, no documents.
- Rate limits and the daily budget live in one process; a free Space restart resets
  the day's counter. The hard backstop is the spend limit on the Anthropic workspace.
- The audit log is tamper-evident, not tamper-proof, and the free Space disk is not
  persistent (records also go to the Space log stream).
- Injection detection on the question is a heuristic flag; safety rests on the
  structural limits (read-only, one tool, no PII), which the tests prove hold even
  when the model is fully compromised.

## Documentation

| Topic | |
|---|---|
| Architecture: loop, tools, service, request flow | [docs/architecture.md](docs/architecture.md) |
| Security: SQL layers, prompt injection, PII, secrets, spend caps | [docs/security.md](docs/security.md) |
| Evaluation: golden set, scoring rules, CI gate | [docs/evaluation.md](docs/evaluation.md) |
| Operations: local run, API, Docker, monitoring, audit log, CI/CD, deployment | [docs/operations.md](docs/operations.md) |
| Case study and data-quality findings | [docs/case-study.md](docs/case-study.md) |
| Implementation status and roadmap | [docs/project-status.md](docs/project-status.md) |

## Author

**Saleh Mahbub** — [github.com/Salehmsa](https://github.com/Salehmsa) · MIT License
