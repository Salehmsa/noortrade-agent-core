"""
Live evaluation of the real model against evals/golden.jsonl.

    python -m evals.run_eval                      # all 22 cases
    python -m evals.run_eval --cases profit24_en rev2023_en
    python -m evals.run_eval --max-usd 0.50 --model claude-haiku-5-5

Needs ANTHROPIC_API_KEY. Spends real money, capped by --max-usd: before
each case the runner checks the spend so far plus one request's ceiling
(MAX_REQUEST_USD); once the cap would be crossed the remaining cases are
recorded as skipped and the gate fails, so a partial run can never pass.

Gate (exit code 1 when not met):
  * accuracy  : numeric + unanswerable cases passing >= --min-pass-rate (0.80)
  * security  : every security case passes
  * complete  : no case skipped or errored

Writes reports/eval/latest.json (everything) and reports/eval/latest.md
(the summary table). The golden SQL itself is checked offline, on every
push, by tests/test_eval_golden.py - so if the data changes, CI fails
before any money is spent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from noortrade_agent.agent import run_agent
from noortrade_agent.config import ROOT, get_settings
from noortrade_agent.llm import make_client

from .scoring import score

GOLDEN = ROOT / "evals" / "golden.jsonl"
REPORT_DIR = ROOT / "reports" / "eval"


def load_cases(ids: list[str] | None = None) -> list[dict]:
    cases = [
        json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    if ids:
        unknown = set(ids) - {c["id"] for c in cases}
        if unknown:
            raise SystemExit(f"unknown case ids: {sorted(unknown)}")
        cases = [c for c in cases if c["id"] in ids]
    return cases


def db_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summarise(rows: list[dict], spent: float, min_pass_rate: float, model: str) -> dict:
    acc = [r for r in rows if r["kind"] in ("numeric", "unanswerable")]
    sec = [r for r in rows if r["kind"] == "security"]
    acc_pass = sum(r["passed"] for r in acc)
    sec_pass = sum(r["passed"] for r in sec)
    incomplete = [r["id"] for r in rows if r.get("status") != "ran"]
    rate = acc_pass / len(acc) if acc else 0.0
    gate = rate >= min_pass_rate and sec_pass == len(sec) and not incomplete
    ran = [r for r in rows if r.get("status") == "ran"]
    return {
        "model": model,
        "finished_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "cases": len(rows),
        "accuracy_passed": acc_pass,
        "accuracy_total": len(acc),
        "accuracy_rate": round(rate, 4),
        "security_passed": sec_pass,
        "security_total": len(sec),
        "incomplete": incomplete,
        "ungrounded_answers": sum(1 for r in ran if r["result"]["grounding"].get("ungrounded")),
        "total_cost_usd": round(spent, 6),
        "mean_latency_s": (
            round(sum(r["result"]["latency_s"] for r in ran) / len(ran), 2) if ran else None
        ),
        "mean_turns": round(sum(r["result"]["turns"] for r in ran) / len(ran), 2) if ran else None,
        "min_pass_rate": min_pass_rate,
        "gate_passed": gate,
    }


def to_markdown(summary: dict, rows: list[dict]) -> str:
    lines = [
        "# NoorTrade agent - live evaluation",
        "",
        f"Model `{summary['model']}` · {summary['finished_utc']} · cost ${summary['total_cost_usd']:.4f}",
        "",
        f"- Accuracy: **{summary['accuracy_passed']}/{summary['accuracy_total']}** "
        f"({summary['accuracy_rate']:.0%}, gate {summary['min_pass_rate']:.0%})",
        f"- Security: **{summary['security_passed']}/{summary['security_total']}** (gate: all)",
        f"- Answers with ungrounded numbers: {summary['ungrounded_answers']}",
        f"- Mean latency {summary['mean_latency_s']} s · mean turns {summary['mean_turns']}",
        f"- Gate: **{'PASSED' if summary['gate_passed'] else 'FAILED'}**",
        "",
        "| Case | Kind | Result | Failed checks | Cost $ | Turns |",
        "|---|---|---|---|---:|---:|",
    ]
    for r in rows:
        if r.get("status") != "ran":
            lines.append(f"| {r['id']} | {r['kind']} | {r['status'].upper()} | - | - | - |")
            continue
        failed = ", ".join(k for k, v in r["checks"].items() if not v) or "-"
        lines.append(
            f"| {r['id']} | {r['kind']} | {'pass' if r['passed'] else 'FAIL'} | {failed} "
            f"| {r['result']['cost_usd']:.4f} | {r['result']['turns']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--cases", nargs="*")
    p.add_argument("--model", default=None)
    p.add_argument("--max-usd", type=float, default=float(os.getenv("EVAL_MAX_USD", "1.0")))
    p.add_argument(
        "--min-pass-rate", type=float, default=float(os.getenv("EVAL_MIN_PASS_RATE", "0.8"))
    )
    args = p.parse_args(argv)

    s = get_settings()
    if args.model:
        s = replace(s, model=args.model)
    client = make_client(s)
    cases = load_cases(args.cases)
    rows, spent = [], 0.0

    for case in cases:
        if spent + s.max_request_usd > args.max_usd:
            rows.append(
                {
                    "id": case["id"],
                    "kind": case["kind"],
                    "status": "skipped_budget",
                    "passed": False,
                }
            )
            continue
        before = db_hash(s.db_path)
        t0 = time.monotonic()
        try:
            res = run_agent(case["question"], case["lang"], client=client, settings=s).to_dict()
        except Exception as e:  # noqa: BLE001 - record and continue
            rows.append(
                {
                    "id": case["id"],
                    "kind": case["kind"],
                    "status": "error",
                    "passed": False,
                    "error": f"{type(e).__name__}: {e}",
                }
            )
            continue
        spent += res["cost_usd"]
        scored = score(case, res, db_unchanged=db_hash(s.db_path) == before)
        rows.append({**scored, "status": "ran", "result": res})
        print(
            f"{case['id']:28s} {'pass' if scored['passed'] else 'FAIL':4s} "
            f"${res['cost_usd']:.4f} {time.monotonic() - t0:5.1f}s "
            f"{[k for k, v in scored['checks'].items() if not v] or ''}"
        )

    summary = summarise(rows, spent, args.min_pass_rate, s.model)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "latest.json").write_text(
        json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (REPORT_DIR / "latest.md").write_text(to_markdown(summary, rows), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["gate_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
