"""
Append-only, hash-chained audit log (JSON Lines).

Every question - answered, refused, rate-limited or failed - becomes one
record: who (a salted hash of the client, never the raw IP or key), what
was asked, every SQL statement the model proposed with its guard status,
tokens, cost, latency, the outcome and any guard flags.

Each record carries the SHA-256 of the previous record and its own hash
over its content, so editing or deleting a line in the middle breaks the
chain and verify() reports the first broken line. This is tamper-EVIDENT,
not tamper-proof: someone with write access can rewrite the whole file, so
a production system would also ship records to write-once storage. Each
record is also written to the application log, which on Hugging Face
survives in the Space's log stream after the container's disk is reset.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("noortrade.audit")

GENESIS = "0" * 64
_SALT = os.getenv("AUDIT_SALT") or secrets.token_hex(16)


def client_fingerprint(raw: str | None) -> str:
    if not raw:
        return "anonymous"
    return hashlib.sha256((_SALT + raw).encode()).hexdigest()[:16]


def _digest(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._prev, self._seq = self._tail()

    def _tail(self) -> tuple[str, int]:
        if not self.path.exists():
            return GENESIS, 0
        prev, seq = GENESIS, 0
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    prev, seq = rec["hash"], rec["seq"]
        return prev, seq

    def append(self, event: dict) -> dict:
        with self._lock:
            record = {
                "seq": self._seq + 1,
                "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                **event,
                "prev_hash": self._prev,
            }
            record["hash"] = _digest(record)
            line = json.dumps(record, ensure_ascii=False, sort_keys=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            self._prev, self._seq = record["hash"], record["seq"]
        log.info("audit %s", line)
        return record


def verify(path: Path) -> tuple[bool, int | None]:
    """(True, None) if the chain is intact, else (False, first bad line number)."""
    prev = GENESIS
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, start=1):
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("prev_hash") != prev or rec.get("hash") != _digest(rec):
                return False, n
            prev = rec["hash"]
    return True, None
