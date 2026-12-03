from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


CORE_EXTRACTION_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
    "line_items",
)


class LineItemSchema(BaseModel):
    description: Optional[str] = None
    quantity: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    amount: Optional[Decimal] = None


class ExtractionPayload(BaseModel):
    """Strict 9-field + metadata extraction schema matching PRD Task 2."""

    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    subtotal: Optional[Decimal] = None
    tax: Optional[Decimal] = None
    total: Optional[Decimal] = None
    currency: Optional[str] = None
    line_items: list[LineItemSchema] = Field(default_factory=list)
    field_confidence: dict[str, float] = Field(default_factory=dict)
    source_evidence: dict[str, str] = Field(default_factory=dict)
    uncertain_fields: list[str] = Field(default_factory=list)

    @field_validator("field_confidence", mode="before")
    @classmethod
    def clamp_confidences(cls, value: Any) -> dict[str, float]:
        if not isinstance(value, dict):
            return {}
        cleaned: dict[str, float] = {}
        for k, v in value.items():
            try:
                num = float(v)
                cleaned[str(k)] = max(0.0, min(1.0, num))
            except (TypeError, ValueError):
                cleaned[str(k)] = 0.0
        return cleaned

    @field_validator("source_evidence", mode="before")
    @classmethod
    def coerce_evidence(cls, value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {str(k): str(v) for k, v in value.items() if v is not None}

    @field_validator("uncertain_fields", mode="before")
    @classmethod
    def coerce_uncertain(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if item is not None]


class ValidationErrorOut(BaseModel):
    rule_id: str
    severity: str
    field: str
    message: str
    expected: Optional[Any] = None
    actual: Optional[Any] = None
    resolved: bool = False
    created_at: Optional[datetime] = None


class ExtractionResultOut(BaseModel):
    id: str = Field(..., alias="_id")
    document_id: str
    version: int
    is_current: bool
    source: str
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    subtotal: Optional[str] = None
    tax: Optional[str] = None
    total: Optional[str] = None
    currency: Optional[str] = None
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    field_confidence: dict[str, float] = Field(default_factory=dict)
    source_evidence: dict[str, str] = Field(default_factory=dict)
    uncertain_fields: list[str] = Field(default_factory=list)
    model_name: Optional[str] = None
    prompt_version: Optional[str] = None
    created_at: datetime

    model_config = {"populate_by_name": True}


class CorrectionRecordOut(BaseModel):
    extraction_id: str
    field: str
    old_value: Optional[Any] = None
    new_value: Optional[Any] = None
    corrected_by: str
    created_at: datetime


class ManualCorrectionLineItem(BaseModel):
    description: Optional[str] = None
    quantity: Optional[Any] = None
    unit_price: Optional[Any] = None
    amount: Optional[Any] = None


class ManualCorrectionRequest(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    subtotal: Optional[Any] = None
    tax: Optional[Any] = None
    total: Optional[Any] = None
    currency: Optional[str] = None
    line_items: Optional[list[ManualCorrectionLineItem]] = None


class DocumentResultResponse(BaseModel):
    document_id: str
    status: str
    extraction: Optional[ExtractionResultOut] = None
    validation_errors: list[ValidationErrorOut] = Field(default_factory=list)
    corrections: list[CorrectionRecordOut] = Field(default_factory=list)
    versions_count: int = 0


class ApproveRequest(BaseModel):
    note: Optional[str] = None


class ApproveResponse(BaseModel):
    document_id: str
    status: str
    approved_by: str
    note: Optional[str] = None

