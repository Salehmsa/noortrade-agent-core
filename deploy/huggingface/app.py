"""
Hugging Face Space entry point: ONE process serving
  * a Gradio chat form at /     - open to anyone, rate limited per visitor
  * the full REST API at /api   - /api/docs, /api/health, /api/ready,
                                  /api/budget, /api/metrics, POST /api/ask
                                  (X-API-Key)

Both doors call the same AgentService: same SQL guard, same per-request
and daily spend caps, same audit log. The form is a UI on top of the
service, not a second implementation.

Files are copied here from the GitHub repository by
.github/workflows/deploy-space.yml after every green CI run on main.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("STATE_DIR", "/tmp/noortrade-state")

# Build the read-only database from the versioned CSVs (fails on a data mismatch).
if not (ROOT / "data" / "noortrade.db").exists():
    subprocess.run([sys.executable, "scripts/build_db.py", "--check"], cwd=ROOT, check=True)

# Free Gradio Spaces run on ZeroGPU hardware, which expects at least one
# @spaces.GPU function at startup. This agent needs no GPU (the model runs
# at Anthropic), so the declaration below is an empty placeholder.
try:
    import spaces

    @spaces.GPU
    def _zerogpu_placeholder():
        return None

except ImportError:
    pass

import gradio as gr  # noqa: E402
from starlette.routing import Mount  # noqa: E402

from api.main import app, get_service  # noqa: E402
from api.security import RateLimiter  # noqa: E402
from noortrade_agent.budget import BudgetExceeded  # noqa: E402
from noortrade_agent.dataset import ORDERS, YEARS  # noqa: E402
from noortrade_agent.guards import QuestionRejected  # noqa: E402
from noortrade_agent.service import ServiceBusy, UpstreamError  # noqa: E402

UI_LIMIT = int(os.getenv("UI_RATE_LIMIT_PER_MINUTE", "3"))
ui_limiter = RateLimiter()

EXAMPLES = [
    ["Top 3 cities by profit in 2024?", "en"],
    ["ما أعلى ثلاث مدن من حيث الربح في 2024؟", "ar"],
    ["Which product category earns the most net profit after returns?", "en"],
    ["قارن أداء قنوات البيع الثلاث في 2024", "ar"],
    ["What was total revenue in 2030?", "en"],
]


def _visitor(request: gr.Request | None) -> str:
    if request is None:
        return "ui:unknown"
    fwd = request.headers.get("x-forwarded-for", "")
    host = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")
    return "ui:" + (host or "unknown")


def _queries_md(queries: list[dict]) -> str:
    if not queries:
        return "_No SQL was run._"
    parts = []
    for i, q in enumerate(queries, 1):
        parts.append(
            f"**{i}. {q['status']}** — {q['purpose']}\n\n```sql\n{q['sql']}\n```\n"
            f"```\n{q['result_preview'][:600]}\n```"
        )
    return "\n\n".join(parts)


def ask(question: str, lang: str, request: gr.Request = None):
    service = get_service()
    who = _visitor(request)
    wait = ui_limiter.hit(who, UI_LIMIT)
    if wait is not None:
        return f"⏳ Rate limit: {UI_LIMIT} questions per minute. Try again in {wait}s.", "", ""
    try:
        out = service.ask(question, lang, channel="ui", client_id=who)
    except QuestionRejected as e:
        return f"⚠️ {e}", "", ""
    except BudgetExceeded:
        b = service.budget.status()
        return (
            f"💸 Today's demo budget (${b['cap_usd']:.2f}) is used up. "
            "It resets at 00:00 UTC. The code and evaluation are on GitHub.",
            "",
            "",
        )
    except (ServiceBusy, UpstreamError) as e:
        return f"⚠️ The model is unavailable right now ({e}). Please try again.", "", ""

    b = service.budget.status()
    flags = f" · flags: `{', '.join(out['flags'])}`" if out["flags"] else ""
    stats = (
        f"{out['turns']} model calls · {len(out['queries'])} queries · "
        f"{out['input_tokens']:,} in / {out['output_tokens']:,} out tokens · "
        f"${out['cost_usd']:.4f} · {out['latency_s']:.1f}s · `{out['model']}`{flags}  \n"
        f"Demo budget today: ${b['spent_usd']:.3f} of ${b['cap_usd']:.2f} · "
        f"request `{out['request_id']}`"
    )
    is_arabic = out["lang"] == "ar"
    return gr.Markdown(value=out["answer"], rtl=is_arabic), _queries_md(out["queries"]), stats


with gr.Blocks(title="NoorTrade Agent") as demo:
    gr.Markdown(
        "# NoorTrade analytics agent\n"
        "Ask a business question about NoorTrade's synthetic Saudi retail sales "
        f"({ORDERS:,} orders, {YEARS[0]}–{YEARS[-1]}) in **Arabic or English**. The agent writes its own "
        "read-only SQL, corrects its own errors, and every number in an answer is checked against its query results. "
        "Built from scratch, no agent framework — "
        "[code, tests and evaluation on GitHub](https://github.com/Salehmsa/noortrade-agent-core) · "
        "[REST API](/api/docs).\n\n"
        "*Public demo with a small daily spend cap and a per-visitor rate limit. "
        "Questions are logged (hashed visitor id) for the audit trail.*"
    )
    with gr.Row():
        question = gr.Textbox(
            label="Question / السؤال",
            lines=2,
            max_lines=4,
            scale=4,
            placeholder="Top 3 cities by profit in 2024?",
        )
        lang = gr.Radio(
            ["auto", "ar", "en", "both"], value="auto", label="Answer language", scale=1
        )
    button = gr.Button("Ask", variant="primary")
    answer = gr.Markdown(label="Answer", rtl=False)
    with gr.Accordion("SQL the agent ran", open=False):
        queries = gr.Markdown()
    stats = gr.Markdown()
    button.click(ask, [question, lang], [answer, queries, stats])
    question.submit(ask, [question, lang], [answer, queries, stats])
    gr.Examples(EXAMPLES, [question, lang], label="Try an example")

# On Spaces, Gradio owns the server on port 7860, so the production FastAPI
# app is mounted inside it under /api (inserted FIRST: Gradio registers
# catch-all routes and Starlette serves the first match). ssr_mode=False:
# server-side rendering puts a Node server in front that only forwards
# Gradio's own routes, so /api/* would never reach FastAPI.
if __name__ == "__main__":
    demo.queue(default_concurrency_limit=2).launch(prevent_thread_lock=True, ssr_mode=False)
    demo.server_app.router.routes.insert(0, Mount("/api", app=app))
    demo.block_thread()
