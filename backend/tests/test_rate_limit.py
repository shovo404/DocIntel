from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.rate_limit import ApiRateLimitMiddleware, RateLimitStore


def test_rate_limit_store_expires_requests(monkeypatch) -> None:
    now = [100.0]
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: now[0])
    store = RateLimitStore()

    assert store.consume("client:api", 2, 60) == (True, 1, 0)
    assert store.consume("client:api", 2, 60) == (True, 0, 0)
    assert store.consume("client:api", 2, 60) == (False, 0, 60)

    now[0] += 61
    assert store.consume("client:api", 2, 60) == (True, 1, 0)


def test_api_rate_limit_returns_retry_headers() -> None:
    app = FastAPI()
    app.add_middleware(
        ApiRateLimitMiddleware,
        api_prefix="/api/v1",
        api_limit=1,
        auth_limit=1,
        upload_limit=1,
    )

    @app.get("/api/v1/test")
    async def test_endpoint() -> dict[str, str]:
        return {"status": "ok"}

    with TestClient(app) as client:
        first = client.get("/api/v1/test")
        limited = client.get("/api/v1/test")

    assert first.status_code == 200
    assert first.headers["x-ratelimit-limit"] == "1"
    assert limited.status_code == 429
    assert limited.headers["retry-after"]
    assert limited.headers["x-ratelimit-remaining"] == "0"
