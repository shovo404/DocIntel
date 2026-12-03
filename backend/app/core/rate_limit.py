import math
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware


class RateLimitStore:
    def __init__(self) -> None:
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()
        self._last_cleanup = 0.0

    def consume(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            requests = self._requests[key]
            while requests and requests[0] <= cutoff:
                requests.popleft()
            if len(requests) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - requests[0])))
                return False, 0, retry_after

            requests.append(now)
            remaining = max(0, limit - len(requests))
            if now - self._last_cleanup >= window_seconds:
                self._requests = defaultdict(
                    deque,
                    {
                        bucket_key: timestamps
                        for bucket_key, timestamps in self._requests.items()
                        if timestamps and timestamps[-1] > cutoff
                    },
                )
                self._last_cleanup = now
            return True, remaining, 0


class ApiRateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        *,
        api_prefix: str,
        api_limit: int,
        auth_limit: int,
        upload_limit: int,
        window_seconds: int = 60,
    ) -> None:
        super().__init__(app)
        self.api_prefix = api_prefix.rstrip("/")
        self.api_limit = api_limit
        self.auth_limit = auth_limit
        self.upload_limit = upload_limit
        self.window_seconds = window_seconds
        self.store = RateLimitStore()

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path.rstrip("/")
        if (
            request.method == "OPTIONS"
            or not path.startswith(f"{self.api_prefix}/")
            or path == f"{self.api_prefix}/health"
        ):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        limits = [(f"{client_ip}:api", self.api_limit)]
        if path in {f"{self.api_prefix}/auth/login", f"{self.api_prefix}/auth/admin-login"}:
            limits.append((f"{client_ip}:auth", self.auth_limit))
        if path == f"{self.api_prefix}/documents/upload":
            limits.append((f"{client_ip}:upload", self.upload_limit))

        api_remaining = self.api_limit
        for key, limit in limits:
            allowed, remaining, retry_after = self.store.consume(
                key, limit, self.window_seconds
            )
            if key.endswith(":api"):
                api_remaining = remaining
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests. Please retry after the indicated delay."},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self.api_limit)
        response.headers["X-RateLimit-Remaining"] = str(api_remaining)
        return response
