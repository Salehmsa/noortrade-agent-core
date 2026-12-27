"""
Command line:

    python -m noortrade_agent "ما أعلى ثلاث مدن من حيث الربح في 2024؟"
    python -m noortrade_agent "Top 3 cities by profit in 2024?"
    python -m noortrade_agent --lang both "قارن أداء القنوات الثلاث"
    python -m noortrade_agent                 # interactive; :ar :en :both :auto

Writes answer.md (the answer) and trace.md (every query, purpose, result,
tokens and cost). Runs through the same AgentService as the API, so CLI
questions are budgeted and audited too.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .budget import BudgetExceeded
from .guards import QuestionRejected
from .llm import LLMNotConfigured
from .service import AgentService, ServiceBusy, UpstreamError

ANSWER_FILE = Path("answer.md")
TRACE_FILE = Path("trace.md")


def ask(service: AgentService, question: str, lang: str) -> int:
    try:
        out = service.ask(question, lang, channel="cli", client_id="local-cli")
    except (QuestionRejected, BudgetExceeded, LLMNotConfigured, ServiceBusy, UpstreamError) as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    ANSWER_FILE.write_text(f"# {question}\n\n---\n\n{out['answer']}\n", encoding="utf-8")
    TRACE_FILE.write_text(_trace(out), encoding="utf-8")
    print(
        f"\nturns={out['turns']} queries={len(out['queries'])} "
        f"tokens in={out['input_tokens']} out={out['output_tokens']} "
        f"cost=${out['cost_usd']:.4f} time={out['latency_s']:.1f}s "
        f"stop={out['stop_reason']} flags={out['flags'] or '-'}"
    )
    print(f">>> answer : {ANSWER_FILE.resolve()}")
    print(f">>> trace  : {TRACE_FILE.resolve()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s")
    p = argparse.ArgumentParser(prog="python -m noortrade_agent")
    p.add_argument("--lang", default="auto", choices=["auto", "ar", "en", "both"])
    p.add_argument("question", nargs="*")
    args = p.parse_args(argv)

    service = AgentService()

    if args.question:
        return ask(service, " ".join(args.question), args.lang)

    lang = args.lang
    print("NoorTrade Agent - ask in Arabic or English. Commands: :ar :en :both :auto exit")
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if q.lower() in {"exit", "quit", "q", ""}:
            return 0
        if q.startswith(":"):
            cmd = q[1:].strip().lower()
            if cmd in {"ar", "en", "both", "auto"}:
                lang = cmd
                print(f"language mode -> {lang}")
            else:
                print("unknown command. use :ar :en :both :auto")
            continue
        ask(service, q, lang)


def _trace(out: dict) -> str:
    lines = [
        "# Execution Trace",
        "",
        f"**Question:** {out['question']}",
        f"**Language:** `{out['lang']}` · **Model:** `{out['model']}` · "
        f"**Request:** `{out['request_id']}`",
    ]
    for i, q in enumerate(out["queries"], 1):
        lines += [
            "",
            f"## Query {i} (turn {q['turn']}) - {q['status']}",
            "",
            f"**Purpose:** {q['purpose']}",
            "",
            f"```sql\n{q['sql']}\n```",
            "",
            f"```\n{q['result_preview']}\n```",
        ]
    lines += [
        "",
        "---",
        "",
        f"**Stats:** {out['turns']} turns | {len(out['queries'])} queries | "
        f"in={out['input_tokens']} out={out['output_tokens']} tokens | "
        f"${out['cost_usd']:.4f} | {out['latency_s']:.1f}s | stop={out['stop_reason']}",
        f"**Grounding:** {out['grounding']}",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
