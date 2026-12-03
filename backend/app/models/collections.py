"""MongoDB collection names, pipeline states, and helper builders."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any


class CollectionName:
    DOCUMENTS = "documents"
    DOCUMENT_PAGES = "document_pages"
    EXTRACTIONS = "extractions"
    VALIDATION_ERRORS = "validation_errors"
    PROCESSING_HISTORY = "processing_history"
    CORRECTIONS = "corrections"
    CHUNKS = "chunks"
    SPREADSHEET_ROWS = "spreadsheet_rows"
    USERS = "users"
    DEAD_LETTER_JOBS = "dead_letter_jobs"


class DocumentStatus(str, Enum):
    UPLOADED = "uploaded"
    QUEUED = "queued"
    EXTRACTING_TEXT = "extracting_text"
    AI_EXTRACTING = "ai_extracting"
    VALIDATING = "validating"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class FileType(str, Enum):
    PDF = "pdf"
    JPG = "jpg"
    PNG = "png"
    TIFF = "tiff"
    XLSX = "xlsx"
    XLS = "xls"
    CSV = "csv"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_document_record(
    *,
    document_id: str,
    filename: str,
    file_type: str,
    size_bytes: int,
    sha256: str,
    storage_path: str,
    uploaded_by: str,
    status: str = DocumentStatus.UPLOADED.value,
) -> dict[str, Any]:
    now = utc_now()
    return {
        "_id": document_id,
        "filename": filename,
        "file_type": file_type,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "storage_path": storage_path,
        "page_count": 0,
        "pages_done": 0,
        "progress": 0.0,
        "status": status,
        "current_stage": status,
        "error": None,
        "current_extraction_id": None,
        "uploaded_by": uploaded_by,
        "created_at": now,
        "updated_at": now,
    }


def build_history_record(
    *,
    document_id: str,
    stage: str,
    status: str,
    started_at: datetime,
    finished_at: datetime,
    attempt: int = 1,
    error: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    duration_ms = max(0, int((finished_at - started_at).total_seconds() * 1000))
    return {
        "document_id": document_id,
        "stage": stage,
        "status": status,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": duration_ms,
        "attempt": attempt,
        "error": error,
        "metadata": metadata or {},
    }
