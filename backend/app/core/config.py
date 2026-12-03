from functools import lru_cache
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    APP_NAME: str = "doc-intel"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    # Security & Auth
    JWT_SECRET_KEY: str = "change-me-to-a-long-random-secret-key-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 120
    AUTH_DISABLED: bool = False
    RATE_LIMIT_PER_MINUTE: int = Field(default=120, ge=1)
    AUTH_RATE_LIMIT_PER_MINUTE: int = Field(default=10, ge=1)
    UPLOAD_RATE_LIMIT_PER_MINUTE: int = Field(default=20, ge=1)

    # Seed users
    SEED_ADMIN_EMAIL: str = "admin@docintel.local"
    SEED_ADMIN_PASSWORD: str = "admin"
    SEED_REVIEWER_EMAIL: str = "reviewer@docintel.local"
    SEED_REVIEWER_PASSWORD: str = "ReviewerPass123!"

    # MongoDB
    MONGODB_URI: str = "mongodb://localhost:27017/?directConnection=true"
    MONGODB_DB: str = "doc_intel"

    # Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"
    CELERY_TASK_ALWAYS_EAGER: bool = False

    # Storage & Validation
    STORAGE_BACKEND: str = "local"
    LOCAL_STORAGE_PATH: str = "./data/uploads"
    MAX_FILE_SIZE_MB: int = Field(default=100, ge=1)
    MAX_ZIP_UNCOMPRESSED_RATIO: int = 50
    MAX_ZIP_UNCOMPRESSED_BYTES: int = 250 * 1024 * 1024

    # Document Processing
    PDF_TEXT_THRESHOLD: int = 20
    PDF_BATCH_SIZE: int = Field(default=25, ge=1)
    OCR_CONFIDENCE_THRESHOLD: float = 60.0
    ENABLE_AI_PIPELINE: bool = False

    # LLM & Embeddings (OpenAI-compatible / Local)
    LLM_PROVIDER: str = "openai_compatible"
    LLM_BASE_URL: str = "http://localhost:11434/v1"
    LLM_API_KEY: str = "ollama"
    LLM_MODEL: str = "qwen2.5:7b-instruct"
    LLM_TEMPERATURE: float = 0.0
    LLM_TIMEOUT_SECONDS: int = 60
    LLM_MAX_CONCURRENCY: int = 4

    # Google AI Studio (used when a reviewer supplies their own key in the workspace)
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    GEMINI_MODEL: str = "gemini-3-flash-preview"

    EMBEDDING_PROVIDER: str = "local"
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    EMBEDDING_DIMENSIONS: int = 384
    EMBEDDING_BASE_URL: str = "http://localhost:11434/v1"
    EMBEDDING_API_KEY: str = "ollama"

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


def with_gemini_api_key(settings: Settings, api_key: Optional[str]) -> tuple[Settings, bool]:
    """Return LLM settings that route extraction through Gemini with ``api_key``.

    When no key is supplied the settings are returned untouched so the configured
    runtime/environment key keeps working. The boolean reports whether a user key
    is in effect, for logging and history metadata.
    """
    key = (api_key or "").strip()
    if not key:
        return settings, False
    return (
        settings.model_copy(
            update={
                "LLM_PROVIDER": "gemini",
                "LLM_BASE_URL": settings.GEMINI_BASE_URL,
                "LLM_API_KEY": key,
                "LLM_MODEL": settings.GEMINI_MODEL,
            }
        ),
        True,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
