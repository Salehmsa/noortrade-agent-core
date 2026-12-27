# Operations

[← Back to README](../README.md)

## Run locally (Windows, Python 3.12)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python scripts/build_db.py --check        # verify data version, build data/noortrade.db
pytest                                    # no API key needed
copy .env.example .env                    # add ANTHROPIC_API_KEY
python -m noortrade_agent "Top 3 cities by profit in 2024?"
uvicorn api.main:app --port 8000          # http://localhost:8000/docs
```

`start.bat` opens a PowerShell window with the environment activated.

## Update the data

Edit the CSVs in `data/raw/` (not with Excel: it can add a BOM or reformat dates), then:

```powershell
python scripts/update_data.py --check   # validate only
python scripts/update_data.py           # version, rebuild, recompute golden, test
```

It never commits or pushes. A push to `main` runs CI, the live eval and the deployment.

## Configuration

All settings are environment variables (see `.env.example` and
`noortrade_agent/config.py`): model and backend, loop limits, query time limit and row
caps, spend caps, API keys, rate limits, CORS, state directory, audit salt.

## API

| Method | Path | Auth | Returns |
|---|---|---|---|
| GET | `/health` | – | `{"status": "ok"}` |
| GET | `/ready` | – | database and model checks; 503 if not ready |
| GET | `/budget` | – | today's spend, cap, remaining |
| GET | `/metrics` | – | Prometheus text |
| POST | `/ask` | `X-API-Key` | answer, queries with status, tokens, cost, latency, grounding, flags |

Errors: 400 question rejected, 401 key, 422 validation, 429 rate limit or daily budget,
502 model call failed, 503 not configured or busy.

## Docker

```bash
docker build -t noortrade-agent .
docker run -p 8000:8000 -e LLM_BACKEND=stub noortrade-agent      # no key needed
docker compose up --build                                       # API + Prometheus :9090
```

The image builds the database from the CSVs (failing on a manifest mismatch), makes it
read-only (`0444`), and runs as a non-root user with a health check.

## Monitoring

`/metrics` exposes request outcomes, latency, turns, SQL statuses, tokens, cost, budget
and guard events (see `noortrade_agent/metrics.py`). `monitoring/alerts.yml` defines six
alerts: API down, 80 % of daily budget, model-call errors > 20 %, SQL error rate > 50 %,
prompt-leak attempt, and > 30 % of answers with ungrounded numbers. The compose stack
runs Prometheus with these rules; there is no Grafana dashboard in this project.

## Audit log

`$STATE_DIR/audit.jsonl`: one record per question, whatever the outcome (answered,
rejected, rate limited, budget exhausted, busy, error). Each record holds the request id,
a salted hash of the client, question, language, model, every SQL statement with its
status, tokens, cost, latency, flags, the answer (truncated) and the SHA-256 chain fields.

```python
from noortrade_agent.audit import verify
verify("var/audit.jsonl")        # (True, None) or (False, first_bad_line)
```

## CI/CD

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | push / PR to `main` | ruff, black, data check, pytest; then build the Docker image, run it with the stub backend and an API key, smoke-test response content, check non-root and read-only DB; push to GHCR on `main` |
| `eval.yml` | push to `main` (agent, evals, data), manual | live eval of the real model, $0.50 cap, gate, report artifact |
| `deploy-space.yml` | after green CI on `main`, manual | assemble the Space, set secrets and spend variables, upload, wait for RUNNING, live smoke test (one real question, content check) |

## Deployment — Hugging Face Space

`Salehmsa/noortrade-agent` → https://salehmsa-noortrade-agent.hf.space. One process: the
Gradio form at `/` and the FastAPI app at `/api`. Required GitHub secrets: `HF_TOKEN`,
`ANTHROPIC_API_KEY`, `SPACE_API_KEYS`, `AUDIT_SALT`.

Before making the Space public, set a monthly spend limit on the Anthropic Console
workspace that owns the Space's key — the in-app daily cap resets when the Space restarts.
