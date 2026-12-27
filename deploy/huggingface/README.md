---
title: NoorTrade Analytics Agent
emoji: 📊
colorFrom: purple
colorTo: indigo
sdk: gradio
sdk_version: 6.33.0
python_version: "3.12"
app_file: app.py
pinned: false
license: mit
short_description: Bilingual SQL analytics agent built without a framework
---

# NoorTrade Analytics Agent

Live deployment of
[Salehmsa/noortrade-agent-core](https://github.com/Salehmsa/noortrade-agent-core):
a tool-using agent that answers business questions about synthetic Saudi
retail sales in Arabic or English, writing its own read-only SQL.

| | Path | Access |
|---|---|---|
| Chat form | `/` | open, 3 questions per minute per visitor |
| REST API docs | `/api/docs` | open |
| Health, readiness, budget, metrics | `/api/health`, `/api/ready`, `/api/budget`, `/api/metrics` | open |
| Ask | `POST /api/ask` | `X-API-Key` header |

Spend is capped per question and per day (UTC); when the daily cap is
reached the demo says so and stops calling the model until midnight UTC.
Every question is written to a hash-chained audit log with a salted hash
of the visitor, never the raw IP.

Deployed automatically by GitHub Actions after every green CI run on
`main` - do not edit files here.
