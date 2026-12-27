# Architecture

[← Back to README](../README.md)

## Components

| Path | Role |
|---|---|
| `noortrade_agent/agent.py` | The loop: system prompt, language rules, turn and cost brakes, canary check, grounding report |
| `noortrade_agent/tools.py` | `SCHEMA_DESCRIPTION` (what the model knows about the data), `TOOLS` (the one tool, `run_sql`), dispatcher |
| `noortrade_agent/sql_guard.py` | Six-layer validation and read-only execution; never raises |
| `noortrade_agent/guards.py` | Input validation, injection flag, `<tool_output>` wrapper, canary, number grounding |
| `noortrade_agent/service.py` | The one entry point for every front door: validate → budget → run → settle → metrics → audit |
| `noortrade_agent/budget.py` | Daily spend ledger (SQLite) with per-request reservation |
| `noortrade_agent/audit.py` | Hash-chained JSON Lines audit log |
| `noortrade_agent/metrics.py` | Prometheus counters, histograms and gauges |
| `noortrade_agent/llm.py` | Client factory: real Anthropic client, or the network-free stub used in CI smoke tests |
| `noortrade_agent/__main__.py` | CLI (`python -m noortrade_agent`), writes `answer.md` and `trace.md` |
| `api/` | FastAPI app (`/ask`, `/health`, `/ready`, `/budget`, `/metrics`) and API-key / rate-limit / CORS controls |
| `deploy/huggingface/` | Space entry point: Gradio form at `/`, the FastAPI app mounted at `/api` |
| `scripts/build_db.py` | Builds SQLite from `data/raw/*.csv`, verifies `data/MANIFEST.json` |
| `scripts/smoke_test.py` | Black-box content check of a running deployment (used by CI, the deploy job and the setup script) |
| `evals/` | Golden set, rule-based scorer, live eval runner |

## The loop

```python
for turn in range(1, MAX_TURNS + 1):                 # stops by construction
    response = client.messages.create(model, system, tools=TOOLS, messages)
    if response.stop_reason != "tool_use":
        return final_text                             # (a) done
    if cost_so_far >= MAX_REQUEST_USD:
        return refusal("request_budget")              # (b) cost brake
    messages.append(assistant_turn)
    messages.append(user_turn_with(                   # (c) tools -> results
        tool_result(id, wrap_tool_output(execute_tool(name, input)))))
```

The model never touches the database. It proposes SQL; the application decides
whether to run it. The client is injected, so tests replace it with a scripted fake.

## Request flow (deployed)

```mermaid
sequenceDiagram
    participant C as Client (API or Gradio)
    participant API as FastAPI / Gradio
    participant S as AgentService
    participant B as DailyBudget
    participant L as Agent loop
    participant M as Claude API
    participant G as SQL guard + SQLite (ro)
    participant A as Audit log
    C->>API: question (+ X-API-Key)
    API->>API: auth, rate limit
    API->>S: ask()
    S->>S: validate length, flag injection
    S->>B: reserve MAX_REQUEST_USD
    S->>L: run_agent()
    loop ≤ 8 turns
        L->>M: messages + tool schema
        M-->>L: text or tool_use(sql, purpose)
        L->>G: run_select(sql)
        G-->>L: table / error text
    end
    L-->>S: answer, queries, tokens, cost, grounding
    S->>B: settle actual cost
    S->>A: one hash-chained record
    S-->>API: JSON
```

## Design decisions

1. **SQLite, not Excel or pandas at query time.** The model writes better SQL than
   pandas, bad SQL fails with a readable error, and a read-only connection is a natural
   security boundary. One file, no server.
2. **Tools never raise.** `SQL ERROR: …` becomes a teaching signal in the same loop; the
   model fixes the query. Self-correction is a consequence of this design.
3. **A `purpose` field the executor ignores.** It forces the model to state intent and
   makes the trace and the audit log readable.
4. **Language is a property of the output.** Logs, SQL and the system prompt are
   English; only the answer is translated. (The schema description and tool description
   are still in Arabic, as written in the original unit — an inconsistency kept on
   purpose until the eval can measure the effect of translating them.)
5. **One joined view (`v_sales`).** Every join removed from the model's responsibility is
   one less thing it can get wrong.
6. **Data minimisation at the data layer.** Customer names and e-mails are not in the
   database at all, so no prompt, model or bug can leak them.
