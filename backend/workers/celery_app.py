from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "doc_intel",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_default_queue="default",
    task_routes={
        "workers.tasks.extract_document_text_task": {"queue": "ocr_queue"},
        "workers.tasks.ai_extract_and_validate_task": {"queue": "ai_queue"},
    },
)
