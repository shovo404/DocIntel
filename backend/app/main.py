from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import close_motor_client, get_async_db
from app.core.errors import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.core.rate_limit import ApiRateLimitMiddleware
from db.indexes import ensure_indexes
from db.seed import seed_default_users

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    setup_logging("DEBUG" if settings.DEBUG else "INFO")
    try:
        db = get_async_db(settings)
        await ensure_indexes(db, settings)
        await seed_default_users(db, settings)
        logger.info("Database indexes and seed users initialized")
    except Exception as exc:
        logger.warning(
            "Startup DB initialization skipped/failed",
            extra={"extra_data": {"error": str(exc)}},
        )
    yield
    await close_motor_client()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AI-Powered Document Intelligence API",
        version="1.0.0",
        description="Multi-format document ingestion, OCR, LLM extraction, validation, and search API.",
        lifespan=lifespan,
    )

    app.add_middleware(
        ApiRateLimitMiddleware,
        api_prefix=settings.API_V1_PREFIX,
        api_limit=settings.RATE_LIMIT_PER_MINUTE,
        auth_limit=settings.AUTH_RATE_LIMIT_PER_MINUTE,
        upload_limit=settings.UPLOAD_RATE_LIMIT_PER_MINUTE,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Gemini-Api-Key"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)
    return app


app = create_app()
