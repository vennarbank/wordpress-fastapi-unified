from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.errors import WPError

logger = logging.getLogger("wp.audit")


class WPObjectCache:
    """In-memory object cache (wp_cache_* / transients parity) with optional TTL."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[Any, float | None]] = {}

    def get(self, key: str, group: str = "default") -> Any | None:
        full_key = f"{group}:{key}"
        entry = self._store.get(full_key)
        if entry is None:
            return None
        val, expires_at = entry
        if expires_at is not None and time.time() > expires_at:
            self._store.pop(full_key, None)
            return None
        return val

    def set(self, key: str, value: Any, group: str = "default", expire: int = 0) -> bool:
        full_key = f"{group}:{key}"
        expires_at = (time.time() + expire) if expire > 0 else None
        self._store[full_key] = (value, expires_at)
        return True

    def delete(self, key: str, group: str = "default") -> bool:
        return self._store.pop(f"{group}:{key}", None) is not None

    def flush(self) -> None:
        self._store.clear()


object_cache = WPObjectCache()


class RateLimitAndAuditMiddleware(BaseHTTPMiddleware):
    """Lightweight sliding-window rate limiter and audit logger for mutating requests."""

    def __init__(self, app: Any, *, max_requests_per_minute: int = 600) -> None:
        super().__init__(app)
        self.max_requests = max_requests_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        window = self._hits[client_ip]
        while window and now - window[0] > 60.0:
            window.popleft()
        if len(window) >= self.max_requests:
            raise WPError("rest_rate_limited", "Too many requests.", status=429)
        window.append(now)

        response = await call_next(request)
        if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            logger.info(
                "audit method=%s path=%s status=%s ip=%s",
                request.method,
                request.url.path,
                response.status_code,
                client_ip,
            )
        return response
