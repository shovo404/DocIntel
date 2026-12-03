from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: Optional[Any] = None


class UploadFileOutcome(BaseModel):
    filename: str
    document_id: Optional[str] = None
    file_type: Optional[str] = None
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    status: str
    duplicate: bool = False
    error: Optional[ErrorInfo] = None


class UploadResponse(BaseModel):
    uploaded: int
    failed: int
    items: list[UploadFileOutcome]


class DocumentSummary(BaseModel):
    id: str = Field(..., alias="_id")
    filename: str
    file_type: str
    size_bytes: int
    sha256: str
    page_count: int = 0
    pages_done: int = 0
    progress: float = 0.0
    status: str
    current_stage: str
    error: Optional[ErrorInfo] = None
    uploaded_by: str
    created_at: datetime
    updated_at: datetime
    supplier_name: Optional[str] = None
    invoice_number: Optional[str] = None
    total: Optional[str] = None
    currency: Optional[str] = None
    flag_count: int = 0

    model_config = {"populate_by_name": True}


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int
    page: int
    page_size: int


class DocumentPageOut(BaseModel):
    page_no: int
    text: str
    ocr_used: bool = False
    ocr_confidence: Optional[float] = None
    needs_ocr: bool = False


class DocumentTextResponse(BaseModel):
    document_id: str
    page_count: int
    pages: list[DocumentPageOut]


class ProcessingHistoryItem(BaseModel):
    stage: str
    status: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    attempt: int = 1
    error: Optional[Any] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentHistoryResponse(BaseModel):
    document_id: str
    history: list[ProcessingHistoryItem]


class JobStatsResponse(BaseModel):
    total: int
    queued: int
    processing: int
    completed: int
    needs_review: int
    failed: int


class HealthResponse(BaseModel):
    status: str
    mongodb: str
    redis: str


class LLMConnectionResponse(BaseModel):
    status: Literal[
        "connected",
        "model_unavailable",
        "invalid_key",
        "permission_denied",
        "rate_limited",
        "unreachable",
        "not_configured",
        "error",
    ]
    provider: str
    model: str
    source: Literal["browser_key", "runtime"]
    latency_ms: Optional[int] = None
    credential_valid: Optional[bool] = None
    message: str


class SearchItemOut(BaseModel):
    document_id: str
    filename: str
    file_type: str
    status: str
    page_no: int
    snippet: str
    score: float
    matched_modes: list[str]
    supplier_name: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    total: Optional[str] = None
    currency: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    mode: str
    total: int
    page: int
    page_size: int
    items: list[SearchItemOut]
