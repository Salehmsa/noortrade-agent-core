"""
Black-box smoke test of a running deployment, checking response CONTENT.

    python scripts/smoke_test.py --base-url http://localhost:8000 --mode stub
    python scripts/smoke_test.py --base-url https://salehmsa-noortrade-agent.hf.space/api --mode live

    API key: read from the SMOKE_API_KEY environment variable (never a
    command-line argument, so it does not land in shell history or CI logs).

Checks, stopping at the first failure (exit code 1):
  1. GET /health  -> {"status": "ok"}
  2. GET /ready   -> ready: true, database and model checks true
  3. POST /ask without a key -> 401   (only when a key is given)
  4. POST /ask    -> 200, and the answer carries the real figure:
       stub mode  the exact database value for Riyadh
       live mode  Riyadh's all-time revenue, in any
                  faithful rendering (rounded, in millions, ...)
     plus: at least one query ran with status OK, stop_reason is final
  5. GET /metrics -> the request just made is counted

Uses only the standard library plus noortrade_agent.guards for number
matching, so it runs anywhere the repository is checked out. Live mode
makes one real model call (a fraction of a cent on Claude Haiku 5.5).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from noortrade_agent.guards import extract_numbers, number_matches  # noqa: E402


def riyadh_revenue() -> float:
    """All-time revenue from the CSVs, exact repeated rows counted once."""
    path = Path(__file__).resolve().parents[1] / "data" / "raw" / "orders.csv"
    with open(path, encoding="utf-8", newline="") as f:
        rows = dict.fromkeys(tuple(r.values()) for r in csv.DictReader(f))
    return round(sum(float(r[7]) for r in rows if r[9].strip() == "Riyadh"), 2)


RIYADH_REVENUE = riyadh_revenue()
LIVE_QUESTION = "What is Riyadh's total revenue across all years? Give the exact figure in SAR."


def call(method: str, url: str, body: dict | None = None, key: str | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read().decode()
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"[{'OK' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    if not ok:
        sys.exit(1)


def wait_for_health(base: str, seconds: int) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            status, raw = call("GET", f"{base}/health")
            if status == 200:
                return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        if time.monotonic() > deadline:
            check(False, "service reachable", f"no healthy response within {seconds}s")
        time.sleep(5)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", required=True)
    p.add_argument("--mode", choices=["stub", "live"], required=True)
    p.add_argument("--wait", type=int, default=0, help="seconds to wait for /health first")
    args = p.parse_args()
    base = args.base_url.rstrip("/")
    key = os.getenv("SMOKE_API_KEY") or None

    if args.wait:
        wait_for_health(base, args.wait)

    status, raw = call("GET", f"{base}/health")
    check(status == 200 and json.loads(raw) == {"status": "ok"}, "GET /health", raw[:80])

    status, raw = call("GET", f"{base}/ready")
    ready = json.loads(raw) if raw.startswith("{") else {}
    check(status == 200 and ready.get("ready") is True, "GET /ready", raw[:160])

    if key:
        status, _ = call("POST", f"{base}/ask", {"question": "q"})
        check(status == 401, "POST /ask without API key is refused", f"status {status}")

    question = "Top cities by revenue?" if args.mode == "stub" else LIVE_QUESTION
    status, raw = call("POST", f"{base}/ask", {"question": question, "lang": "en"}, key)
    check(status == 200, "POST /ask", f"status {status}: {raw[:200]}")
    body = json.loads(raw)
    answer = body.get("answer", "")
    if args.mode == "stub":
        ok = f"Riyadh | {RIYADH_REVENUE}" in answer
    else:
        ok = any(number_matches(v, RIYADH_REVENUE, ab) for v, ab in extract_numbers(answer))
    check(
        ok,
        f"answer carries Riyadh's real revenue ({RIYADH_REVENUE:,.2f})",
        answer[:160].replace("\n", " "),
    )
    check(
        any(q.get("status") == "OK" for q in body.get("queries", [])),
        "at least one SQL query ran successfully",
    )
    check(
        body.get("stop_reason") == "final", "agent finished normally", body.get("stop_reason", "")
    )
    print(
        f"     turns={body.get('turns')} tokens in={body.get('input_tokens')} "
        f"out={body.get('output_tokens')} cost=${body.get('cost_usd', 0):.5f} "
        f"latency={body.get('latency_s')}s model={body.get('model')}"
    )

    status, raw = call("GET", f"{base}/metrics")
    check(status == 200 and "noortrade_requests_total" in raw, "GET /metrics exposes counters")
    print("SMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
