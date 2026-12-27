"""
API protection: API key, per-client rate limit, CORS.

API key (X-API-Key header)
    API_KEYS = comma-separated accepted keys. When set, POST /ask rejects a
    missing or wrong key with 401 (constant-time comparison). When unset,
    authentication is OFF and a warning is logged at startup - convenient
    locally, never acceptable in public: the deploy workflow always sets it.

Rate limit
    RATE_LIMIT_PER_MINUTE (default 10) requests per client per rolling 60 s;
    beyond it the API answers 429 with Retry-After. A client is its API key
    when one is used, otherwise its IP. In-process memory: correct for one
    container, not shared across replicas (that would need Redis or the
    gateway). Spend is capped separately and globally by DailyBudget.

CORS
    CORS_ALLOW_ORIGINS = comma-separated origins allowed to call the API
    from a browser. Unset = no CORS headers, so browsers block
    cross-origin calls.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException, Request

log = logging.getLogger("noortrade.security")
WINDOW_SECONDS = 60


def _csv_env(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


def configured_api_keys() -> list[str]:
    return _csv_env("API_KEYS")


def cors_origins() -> list[str]:
    return _csv_env("CORS_ALLOW_ORIGINS")


def rate_limit_per_minute() -> int:
    return int(os.getenv("RATE_LIMIT_PER_MINUTE", "10"))


def log_security_posture() -> None:
    if configured_api_keys():
        log.info("API key authentication ON for POST /ask")
    else:
        log.warning("API key authentication OFF (API_KEYS not set) - local use only")
    log.info("rate limit: %s requests/minute per client", rate_limit_per_minute())


class RateLimiter:
    """Sliding-window counter per client id, safe across threads."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, client_id: str, limit: int) -> int | None:
        """Record one request. None if allowed, else seconds to wait."""
        now = time.monotonic()
        with self._lock:
            window = self._hits[client_id]
            while window and now - window[0] >= WINDOW_SECONDS:
                window.popleft()
            if len(window) >= limit:
                return max(1, int(WINDOW_SECONDS - (now - window[0])) + 1)
            window.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = RateLimiter()


def client_ip(request: Request) -> str:
    # Behind the Hugging Face proxy the socket peer is the proxy; the first
    # X-Forwarded-For entry is the caller. It can be spoofed, which is why
    # spend is capped globally (DailyBudget) and not only per client.
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def require_api_key(request: Request, x_api_key: str | None = Header(default=None)) -> str:
    """FastAPI dependency: auth first, then rate limit. Returns the client id."""
    keys = configured_api_keys()
    if keys:
        if not x_api_key or not any(secrets.compare_digest(x_api_key, k) for k in keys):
            raise HTTPException(
                status_code=401,
                detail="missing or invalid API key (send it as X-API-Key)",
                headers={"WWW-Authenticate": "ApiKey"},
            )
        client_id = "key:" + x_api_key
    else:
        client_id = "ip:" + client_ip(request)

    retry_after = rate_limiter.hit(client_id, rate_limit_per_minute())
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    return client_id
