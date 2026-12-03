import time

import redis.asyncio as aioredis
import httpx
from fastapi import APIRouter, Depends, Header
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    OpenAIError,
    PermissionDeniedError,
    RateLimitError,
)

from app.core.config import Settings, get_settings
from app.core.database import get_async_db
from app.core.security import get_current_user
from app.schemas.document import HealthResponse, LLMConnectionResponse

router = APIRouter(tags=["health"])
_GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def _connection_result(
    status: str,
    provider: str,
    model: str,
    source: str,
    message: str,
    *,
    latency_ms: int | None = None,
    credential_valid: bool | None = None,
) -> LLMConnectionResponse:
    return LLMConnectionResponse(
        status=status,
        provider=provider,
        model=model,
        source=source,
        latency_ms=latency_ms,
        credential_valid=credential_valid,
        message=message,
    )


def _google_rejected_api_key(response: httpx.Response) -> bool:
    try:
        payload = response.json()
    except ValueError:
        return False
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return False

    error_parts = [error.get("status"), error.get("message"), error.get("code")]
    details = error.get("details")
    if isinstance(details, list):
        for detail in details:
            if isinstance(detail, dict):
                error_parts.extend((detail.get("reason"), detail.get("message")))

    normalized = " ".join(str(part).casefold() for part in error_parts if part)
    return any(
        marker in normalized
        for marker in (
            "api_key_invalid",
            "api key invalid",
            "invalid api key",
            "api key not valid",
            "api key is not valid",
            "api key was reported as leaked",
        )
    )


async def _check_google_ai_studio(
    api_key: str,
    model: str,
    source: str,
) -> LLMConnectionResponse:
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                _GEMINI_MODELS_URL,
                params={"pageSize": 1000},
                headers={"x-goog-api-key": api_key},
            )
    except httpx.TimeoutException:
        return _connection_result(
            "unreachable",
            "Google AI Studio",
            model,
            source,
            "Google AI Studio did not respond within 5 seconds.",
        )
    except httpx.RequestError:
        return _connection_result(
            "unreachable",
            "Google AI Studio",
            model,
            source,
            "Could not reach the Google AI Studio API.",
        )

    latency_ms = round((time.perf_counter() - started) * 1000)
    if response.status_code in {400, 401}:
        return _connection_result(
            "invalid_key",
            "Google AI Studio",
            model,
            source,
            "Google rejected this key or its API access.",
            latency_ms=latency_ms,
            credential_valid=False,
        )
    if response.status_code == 403:
        if _google_rejected_api_key(response):
            return _connection_result(
                "invalid_key",
                "Google AI Studio",
                model,
                source,
                "Google rejected this API key. Create or select an active Gemini API key.",
                latency_ms=latency_ms,
                credential_valid=False,
            )
        return _connection_result(
            "permission_denied",
            "Google AI Studio",
            model,
            source,
            "Google denied access. Check this key's API restrictions and Gemini API permissions.",
            latency_ms=latency_ms,
        )
    if response.status_code == 429:
        return _connection_result(
            "rate_limited",
            "Google AI Studio",
            model,
            source,
            "Google rate-limited the connection check; key validity was not confirmed.",
            latency_ms=latency_ms,
        )
    if response.status_code >= 500:
        return _connection_result(
            "unreachable",
            "Google AI Studio",
            model,
            source,
            "Google AI Studio is currently unavailable.",
            latency_ms=latency_ms,
        )
    if not response.is_success:
        return _connection_result(
            "error",
            "Google AI Studio",
            model,
            source,
            f"Google returned HTTP {response.status_code} during the connection check.",
            latency_ms=latency_ms,
        )

    try:
        payload = response.json()
    except ValueError:
        return _connection_result(
            "error",
            "Google AI Studio",
            model,
            source,
            "Google returned an unreadable model-list response.",
            latency_ms=latency_ms,
            credential_valid=True,
        )
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return _connection_result(
            "error",
            "Google AI Studio",
            model,
            source,
            "Google returned an unreadable model-list response.",
            latency_ms=latency_ms,
            credential_valid=True,
        )

    model_available = any(
        isinstance(item, dict) and item.get("name", "").rsplit("/", 1)[-1] == model
        for item in models
    )
    if not model_available:
        return _connection_result(
            "model_unavailable",
            "Google AI Studio",
            model,
            source,
            f"The key is valid, but {model} is not available to this account.",
            latency_ms=latency_ms,
            credential_valid=True,
        )
    return _connection_result(
        "connected",
        "Google AI Studio",
        model,
        source,
        "Google accepted the key and the configured model is available.",
        latency_ms=latency_ms,
        credential_valid=True,
    )


async def _check_runtime_llm(settings: Settings) -> LLMConnectionResponse:
    provider = settings.LLM_PROVIDER.strip() or "Runtime LLM"
    model = settings.LLM_MODEL.strip()
    if not settings.LLM_BASE_URL.strip() or not settings.LLM_API_KEY.strip():
        return _connection_result(
            "not_configured",
            provider,
            model,
            "runtime",
            "The runtime LLM provider or its API credential is not configured.",
        )
    if provider.lower() == "gemini":
        return await _check_google_ai_studio(settings.LLM_API_KEY, model, "runtime")

    try:
        client = AsyncOpenAI(
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
            timeout=5.0,
            max_retries=0,
        )
    except OpenAIError:
        return _connection_result(
            "error",
            provider,
            model,
            "runtime",
            "The runtime LLM configuration is invalid.",
        )

    started = time.perf_counter()
    try:
        await client.models.retrieve(model)
    except AuthenticationError:
        return _connection_result(
            "invalid_key",
            provider,
            model,
            "runtime",
            "The runtime provider rejected its configured API credential.",
            latency_ms=round((time.perf_counter() - started) * 1000),
            credential_valid=False,
        )
    except PermissionDeniedError:
        return _connection_result(
            "permission_denied",
            provider,
            model,
            "runtime",
            "The runtime credential does not have permission to access this provider.",
            latency_ms=round((time.perf_counter() - started) * 1000),
            credential_valid=False,
        )
    except RateLimitError:
        return _connection_result(
            "rate_limited",
            provider,
            model,
            "runtime",
            "The runtime provider rate-limited the connection check.",
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
    except (APIConnectionError, APITimeoutError):
        return _connection_result(
            "unreachable",
            provider,
            model,
            "runtime",
            "Could not reach the configured runtime LLM provider.",
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
    except APIStatusError as exc:
        if exc.status_code == 404:
            return _connection_result(
                "model_unavailable",
                provider,
                model,
                "runtime",
                "The runtime endpoint could not find or expose the configured model. Check the model ID and its availability to this credential.",
                latency_ms=round((time.perf_counter() - started) * 1000),
            )
        return _connection_result(
            "error",
            provider,
            model,
            "runtime",
            f"The runtime provider returned HTTP {exc.status_code}.",
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
    finally:
        await client.close()

    latency_ms = round((time.perf_counter() - started) * 1000)
    return _connection_result(
        "connected",
        provider,
        model,
        "runtime",
        "The runtime provider accepted the connection and confirmed access to the configured model.",
        latency_ms=latency_ms,
        credential_valid=True,
    )


@router.get("/health", response_model=HealthResponse)
async def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    mongo_status = "ok"
    redis_status = "ok"

    try:
        db = get_async_db(settings)
        await db.command("ping")
    except Exception:
        mongo_status = "unavailable"

    try:
        client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=2)
        try:
            await client.ping()
        finally:
            await client.aclose()
    except Exception:
        redis_status = "unavailable"

    overall = "ok" if (mongo_status == "ok" and redis_status == "ok") else "degraded"
    return HealthResponse(status=overall, mongodb=mongo_status, redis=redis_status)


@router.post("/health/llm", response_model=LLMConnectionResponse)
async def check_llm_connection(
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    gemini_api_key: str | None = Header(default=None, alias="X-Gemini-Api-Key"),
) -> LLMConnectionResponse:
    custom_key = (gemini_api_key or "").strip()
    if custom_key:
        return await _check_google_ai_studio(
            custom_key,
            settings.GEMINI_MODEL,
            "browser_key",
        )
    return await _check_runtime_llm(settings)
