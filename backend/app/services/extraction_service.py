import uuid
from decimal import Decimal
from typing import Any, Optional

from bson.decimal128 import Decimal128

from app.core.config import Settings, get_settings
from app.models.collections import CollectionName, DocumentStatus, utc_now
from app.schemas.extraction import ExtractionPayload
from workers.validators.rules import (
    ValidationEngine,
    ValidationFinding,
    _norm_token,
    fetch_cross_context_async,
)


def decimal_to_bson(value: Optional[Decimal]) -> Optional[Decimal128]:
    if value is None:
        return None
    return Decimal128(str(value))


def bson_to_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, Decimal128):
        return str(value.to_decimal())
    return str(value)


def serialize_extraction_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convert MongoDB Decimal128 fields into JSON-serializable strings."""
    items = []
    for item in record.get("line_items", []):
        items.append(
            {
                "description": item.get("description"),
                "quantity": bson_to_str(item.get("quantity")),
                "unit_price": bson_to_str(item.get("unit_price")),
                "amount": bson_to_str(item.get("amount")),
            }
        )
    return {
        "_id": record["_id"],
        "document_id": record["document_id"],
        "version": record["version"],
        "is_current": record["is_current"],
        "source": record["source"],
        "invoice_number": record.get("invoice_number"),
        "invoice_date": record.get("invoice_date"),
        "supplier_name": record.get("supplier_name"),
        "customer_name": record.get("customer_name"),
        "subtotal": bson_to_str(record.get("subtotal")),
        "tax": bson_to_str(record.get("tax")),
        "total": bson_to_str(record.get("total")),
        "currency": record.get("currency"),
        "line_items": items,
        "field_confidence": record.get("field_confidence", {}),
        "source_evidence": record.get("source_evidence", {}),
        "uncertain_fields": record.get("uncertain_fields", []),
        "model_name": record.get("model_name"),
        "prompt_version": record.get("prompt_version"),
        "created_at": record["created_at"],
    }


def _build_extraction_and_error_docs(
    *,
    document_id: str,
    version: int,
    payload: ExtractionPayload,
    source: str,
    model_name: Optional[str],
    prompt_version: Optional[str],
    findings: list[ValidationFinding],
    now: Any,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    extraction_id = str(uuid.uuid4())
    extraction_doc = {
        "_id": extraction_id,
        "document_id": document_id,
        "version": version,
        "is_current": True,
        "source": source,
        "invoice_number": payload.invoice_number,
        "invoice_date": payload.invoice_date,
        "supplier_name": payload.supplier_name,
        "customer_name": payload.customer_name,
        "subtotal": decimal_to_bson(payload.subtotal),
        "tax": decimal_to_bson(payload.tax),
        "total": decimal_to_bson(payload.total),
        "currency": payload.currency,
        "line_items": [
            {
                "description": item.description,
                "quantity": decimal_to_bson(item.quantity),
                "unit_price": decimal_to_bson(item.unit_price),
                "amount": decimal_to_bson(item.amount),
            }
            for item in payload.line_items
        ],
        "field_confidence": payload.field_confidence,
        "source_evidence": payload.source_evidence,
        "uncertain_fields": payload.uncertain_fields,
        "model_name": model_name,
        "prompt_version": prompt_version,
        "created_at": now,
    }
    error_docs = [
        {
            "document_id": document_id,
            "extraction_id": extraction_id,
            "rule_id": f.rule_id,
            "severity": f.severity,
            "field": f.field,
            "message": f.message,
            "expected": f.expected,
            "actual": f.actual,
            "resolved": False,
            "created_at": now,
        }
        for f in findings
    ]
    return extraction_id, extraction_doc, error_docs


def save_extraction_and_validate_sync(
    *,
    db: Any,
    document_id: str,
    payload: ExtractionPayload,
    source: str,
    model_name: Optional[str] = None,
    prompt_version: Optional[str] = None,
    avg_ocr_confidence: Optional[float] = None,
    evidence_warnings: Optional[list[dict[str, Any]]] = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Synchronous extraction persistence & V01-V11 validation for Celery workers."""
    cfg = settings or get_settings()
    doc = db[CollectionName.DOCUMENTS].find_one({"_id": document_id})
    if doc is None:
        raise ValueError(f"Document '{document_id}' not found")

    prev_latest = db[CollectionName.EXTRACTIONS].find_one(
        {"document_id": document_id},
        sort=[("version", -1)],
    )
    next_version = (prev_latest["version"] + 1) if prev_latest else 1
    now = utc_now()

    validator = ValidationEngine(cfg)
    findings, needs_review = validator.validate(
        document_id=document_id,
        payload=payload,
        db=db,
        file_type=doc.get("file_type", "pdf"),
        sha256=doc.get("sha256"),
        avg_ocr_confidence=avg_ocr_confidence,
        evidence_warnings=evidence_warnings,
    )

    extraction_id, extraction_doc, error_docs = _build_extraction_and_error_docs(
        document_id=document_id,
        version=next_version,
        payload=payload,
        source=source,
        model_name=model_name,
        prompt_version=prompt_version,
        findings=findings,
        now=now,
    )

    db[CollectionName.EXTRACTIONS].update_many(
        {"document_id": document_id, "is_current": True},
        {"$set": {"is_current": False}},
    )
    db[CollectionName.EXTRACTIONS].insert_one(extraction_doc)
    db[CollectionName.VALIDATION_ERRORS].update_many(
        {"document_id": document_id, "resolved": False},
        {"$set": {"resolved": True}},
    )
    if error_docs:
        db[CollectionName.VALIDATION_ERRORS].insert_many(error_docs)

    final_status = (
        DocumentStatus.NEEDS_REVIEW.value
        if needs_review
        else DocumentStatus.COMPLETED.value
    )
    db[CollectionName.DOCUMENTS].update_one(
        {"_id": document_id},
        {
            "$set": {
                "current_extraction_id": extraction_id,
                "status": final_status,
                "current_stage": final_status,
                "updated_at": now,
            }
        },
    )
    return {
        "extraction_id": extraction_id,
        "version": next_version,
        "status": final_status,
        "needs_review": needs_review,
        "validation_count": len(findings),
    }


async def save_extraction_and_validate_async(
    *,
    db: Any,
    document_id: str,
    payload: ExtractionPayload,
    source: str,
    model_name: Optional[str] = None,
    prompt_version: Optional[str] = None,
    avg_ocr_confidence: Optional[float] = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Async extraction persistence & V01-V11 validation for FastAPI manual corrections."""
    cfg = settings or get_settings()
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": document_id})
    if doc is None:
        raise ValueError(f"Document '{document_id}' not found")

    prev_latest = await db[CollectionName.EXTRACTIONS].find_one(
        {"document_id": document_id},
        sort=[("version", -1)],
    )
    next_version = (prev_latest["version"] + 1) if prev_latest else 1
    now = utc_now()

    file_type = doc.get("file_type", "pdf")
    cross_ctx = await fetch_cross_context_async(
        db=db,
        document_id=document_id,
        sha256=doc.get("sha256"),
        has_invoice_number=bool(_norm_token(payload.invoice_number)),
        is_spreadsheet=(file_type in {"xlsx", "xls", "csv"}),
    )

    validator = ValidationEngine(cfg)
    findings, needs_review = validator.validate(
        document_id=document_id,
        payload=payload,
        cross_context=cross_ctx,
        file_type=file_type,
        sha256=doc.get("sha256"),
        avg_ocr_confidence=avg_ocr_confidence,
    )

    extraction_id, extraction_doc, error_docs = _build_extraction_and_error_docs(
        document_id=document_id,
        version=next_version,
        payload=payload,
        source=source,
        model_name=model_name,
        prompt_version=prompt_version,
        findings=findings,
        now=now,
    )

    await db[CollectionName.EXTRACTIONS].update_many(
        {"document_id": document_id, "is_current": True},
        {"$set": {"is_current": False}},
    )
    await db[CollectionName.EXTRACTIONS].insert_one(extraction_doc)
    await db[CollectionName.VALIDATION_ERRORS].update_many(
        {"document_id": document_id, "resolved": False},
        {"$set": {"resolved": True}},
    )
    if error_docs:
        await db[CollectionName.VALIDATION_ERRORS].insert_many(error_docs)

    final_status = (
        DocumentStatus.NEEDS_REVIEW.value
        if needs_review
        else DocumentStatus.COMPLETED.value
    )
    await db[CollectionName.DOCUMENTS].update_one(
        {"_id": document_id},
        {
            "$set": {
                "current_extraction_id": extraction_id,
                "status": final_status,
                "current_stage": final_status,
                "updated_at": now,
            }
        },
    )
    return {
        "extraction_id": extraction_id,
        "version": next_version,
        "status": final_status,
        "needs_review": needs_review,
        "validation_count": len(findings),
    }
