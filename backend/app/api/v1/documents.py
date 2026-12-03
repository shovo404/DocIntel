import re
import uuid
from datetime import datetime
from typing import Any, Optional

import fitz
from fastapi import APIRouter, Depends, File, Header, Query, UploadFile, status
from fastapi.responses import FileResponse, Response

from app.core.config import Settings, get_settings
from app.core.database import get_async_db
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import get_current_user, require_roles, sanitize_mongo_value
from app.models.collections import (
    CollectionName,
    DocumentStatus,
    build_document_record,
    build_history_record,
    utc_now,
)
from app.schemas.document import (
    DocumentHistoryResponse,
    DocumentListResponse,
    DocumentPageOut,
    DocumentSummary,
    DocumentTextResponse,
    ErrorInfo,
    ProcessingHistoryItem,
    UploadFileOutcome,
    UploadResponse,
)
from app.schemas.extraction import (
    ApproveRequest,
    ApproveResponse,
    CorrectionRecordOut,
    DocumentResultResponse,
    ExtractionPayload,
    ExtractionResultOut,
    ManualCorrectionRequest,
    ValidationErrorOut,
)
from app.services.extraction_service import (
    bson_to_str,
    save_extraction_and_validate_async,
    serialize_extraction_record,
)
from app.services.file_validator import validate_upload_file
from app.services.storage import get_storage_backend
from workers.extractors.normalizers import normalize_extraction_dict
from workers.tasks import extract_document_text_task

logger = get_logger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])

_INLINE_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "png": "image/png",
    "tiff": "image/tiff",
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
}


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_documents(
    files: list[UploadFile] = File(...),
    current_user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    gemini_api_key: Optional[str] = Header(
        default=None, alias="X-Gemini-Api-Key", include_in_schema=False
    ),
) -> UploadResponse:
    """Multi-file upload endpoint. Validates each file independently and queues background jobs.

    An optional client-supplied Google AI Studio key is forwarded to the extraction
    tasks; without it the configured runtime LLM key is used.
    """
    if not files:
        raise AppError(
            code="NO_FILES_PROVIDED",
            message="At least one file must be uploaded",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    db = get_async_db(settings)
    storage = get_storage_backend(settings)
    outcomes: list[UploadFileOutcome] = []
    uploaded_count = 0
    failed_count = 0

    for upload in files:
        display_name = upload.filename or "unnamed"
        try:
            validated = await validate_upload_file(upload, settings=settings)
        except AppError as exc:
            failed_count += 1
            outcomes.append(
                UploadFileOutcome(
                    filename=display_name,
                    status=DocumentStatus.FAILED.value,
                    error=ErrorInfo(code=exc.code, message=exc.message, details=exc.details),
                )
            )
            continue

        # Check duplicate SHA-256
        existing = await db[CollectionName.DOCUMENTS].find_one({"sha256": validated.sha256})
        if existing is not None:
            validated.temp_path.unlink(missing_ok=True)
            uploaded_count += 1
            outcomes.append(
                UploadFileOutcome(
                    filename=validated.sanitized_filename,
                    document_id=existing["_id"],
                    file_type=existing["file_type"],
                    size_bytes=existing["size_bytes"],
                    sha256=existing["sha256"],
                    status=existing["status"],
                    duplicate=True,
                )
            )
            continue

        document_id = str(uuid.uuid4())
        try:
            storage_path = storage.save_from_path(
                validated.temp_path,
                document_id=document_id,
                filename=validated.sanitized_filename,
            )
        finally:
            validated.temp_path.unlink(missing_ok=True)

        record = build_document_record(
            document_id=document_id,
            filename=validated.sanitized_filename,
            file_type=validated.file_type.value,
            size_bytes=validated.size_bytes,
            sha256=validated.sha256,
            storage_path=storage_path,
            uploaded_by=current_user["email"],
            status=DocumentStatus.QUEUED.value,
        )
        upload_time = utc_now()
        await db[CollectionName.DOCUMENTS].insert_one(record)
        await db[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.UPLOADED.value,
                status="success",
                started_at=upload_time,
                finished_at=upload_time,
                metadata={
                    "filename": validated.sanitized_filename,
                    "size_bytes": validated.size_bytes,
                },
            )
        )

        # Enqueue background processing task
        try:
            if gemini_api_key:
                extract_document_text_task.delay(document_id, gemini_api_key)
            else:
                extract_document_text_task.delay(document_id)
        except Exception as exc:
            logger.error(
                "Failed to enqueue document task",
                extra={"extra_data": {"document_id": document_id, "error": str(exc)}},
            )
            await db[CollectionName.DOCUMENTS].update_one(
                {"_id": document_id},
                {
                    "$set": {
                        "status": DocumentStatus.FAILED.value,
                        "current_stage": DocumentStatus.QUEUED.value,
                        "error": {"code": "QUEUE_ERROR", "message": "Failed to enqueue job"},
                        "updated_at": utc_now(),
                    }
                },
            )
            failed_count += 1
            outcomes.append(
                UploadFileOutcome(
                    filename=validated.sanitized_filename,
                    document_id=document_id,
                    file_type=validated.file_type.value,
                    size_bytes=validated.size_bytes,
                    sha256=validated.sha256,
                    status=DocumentStatus.FAILED.value,
                    error=ErrorInfo(code="QUEUE_ERROR", message="Failed to enqueue job"),
                )
            )
            continue

        uploaded_count += 1
        outcomes.append(
            UploadFileOutcome(
                filename=validated.sanitized_filename,
                document_id=document_id,
                file_type=validated.file_type.value,
                size_bytes=validated.size_bytes,
                sha256=validated.sha256,
                status=DocumentStatus.QUEUED.value,
                duplicate=False,
            )
        )

    return UploadResponse(uploaded=uploaded_count, failed=failed_count, items=outcomes)


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    needs_review: Optional[bool] = Query(default=None),
    supplier: Optional[str] = Query(default=None),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> DocumentListResponse:
    db = get_async_db(settings)
    query: dict[str, Any] = {}

    if status_filter:
        query["status"] = sanitize_mongo_value(status_filter)
    elif needs_review is True:
        query["status"] = DocumentStatus.NEEDS_REVIEW.value

    if date_from or date_to:
        created_range: dict[str, Any] = {}
        if date_from:
            created_range["$gte"] = date_from
        if date_to:
            created_range["$lte"] = date_to
        query["created_at"] = created_range

    if supplier:
        safe_supplier = re.escape(sanitize_mongo_value(supplier))
        matching_doc_ids = await db[CollectionName.EXTRACTIONS].distinct(
            "document_id",
            {"is_current": True, "supplier_name": {"$regex": safe_supplier, "$options": "i"}},
        )
        query["_id"] = {"$in": matching_doc_ids}

    total = await db[CollectionName.DOCUMENTS].count_documents(query)
    skip = (page - 1) * page_size
    cursor = (
        db[CollectionName.DOCUMENTS]
        .find(query)
        .sort("created_at", -1)
        .skip(skip)
        .limit(page_size)
    )
    raw_docs = [doc async for doc in cursor]
    doc_ids = [doc["_id"] for doc in raw_docs]

    ext_by_doc: dict[str, dict[str, Any]] = {}
    flag_counts: dict[str, int] = {}
    if doc_ids:
        async for ext in db[CollectionName.EXTRACTIONS].find(
            {"document_id": {"$in": doc_ids}, "is_current": True}
        ):
            ext_by_doc[ext["document_id"]] = ext
        async for err in db[CollectionName.VALIDATION_ERRORS].find(
            {"document_id": {"$in": doc_ids}, "resolved": False}
        ):
            did = err["document_id"]
            flag_counts[did] = flag_counts.get(did, 0) + 1

    docs: list[DocumentSummary] = []
    for doc in raw_docs:
        ext = ext_by_doc.get(doc["_id"]) or {}
        doc["supplier_name"] = ext.get("supplier_name")
        doc["invoice_number"] = ext.get("invoice_number")
        doc["total"] = bson_to_str(ext.get("total"))
        doc["currency"] = ext.get("currency")
        doc["flag_count"] = flag_counts.get(doc["_id"], 0)
        docs.append(DocumentSummary(**doc))

    return DocumentListResponse(items=docs, total=total, page=page, page_size=page_size)


@router.get("/{document_id}", response_model=DocumentSummary)
async def get_document(
    document_id: str,
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> DocumentSummary:
    db = get_async_db(settings)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": sanitize_mongo_value(document_id)})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return DocumentSummary(**doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str,
    _: dict = Depends(require_roles("admin", "reviewer")),
    settings: Settings = Depends(get_settings),
) -> None:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    storage = get_storage_backend(settings)
    storage.delete(doc["storage_path"])

    extraction_ids = await db[CollectionName.EXTRACTIONS].distinct(
        "_id", {"document_id": safe_id}
    )
    for collection in (
        CollectionName.DOCUMENT_PAGES,
        CollectionName.EXTRACTIONS,
        CollectionName.VALIDATION_ERRORS,
        CollectionName.PROCESSING_HISTORY,
        CollectionName.CHUNKS,
        CollectionName.SPREADSHEET_ROWS,
        CollectionName.DEAD_LETTER_JOBS,
    ):
        await db[collection].delete_many({"document_id": safe_id})
    if extraction_ids:
        await db[CollectionName.CORRECTIONS].delete_many(
            {"extraction_id": {"$in": extraction_ids}}
        )
    await db[CollectionName.DOCUMENTS].delete_many({"_id": safe_id})


@router.get("/{document_id}/text", response_model=DocumentTextResponse)
async def get_document_text(
    document_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> DocumentTextResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    skip = (page - 1) * page_size
    cursor = (
        db[CollectionName.DOCUMENT_PAGES]
        .find({"document_id": safe_id})
        .sort("page_no", 1)
        .skip(skip)
        .limit(page_size)
    )
    pages = [
        DocumentPageOut(
            page_no=row["page_no"],
            text=row.get("text", ""),
            ocr_used=row.get("ocr_used", False),
            ocr_confidence=row.get("ocr_confidence"),
            needs_ocr=row.get("needs_ocr", False),
        )
        async for row in cursor
    ]
    return DocumentTextResponse(
        document_id=safe_id,
        page_count=doc.get("page_count", 0),
        pages=pages,
    )


@router.get("/{document_id}/file")
async def download_document_file(
    document_id: str,
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    storage = get_storage_backend(settings)
    file_path = storage.resolve_path(doc["storage_path"])
    media_type = _INLINE_MEDIA_TYPES.get(doc.get("file_type", ""), "application/octet-stream")
    return FileResponse(
        path=str(file_path),
        filename=doc["filename"],
        media_type=media_type,
        content_disposition_type="inline",
    )


@router.get("/{document_id}/result", response_model=DocumentResultResponse)
async def get_document_result(
    document_id: str,
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> DocumentResultResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    current_ext = await db[CollectionName.EXTRACTIONS].find_one(
        {"document_id": safe_id, "is_current": True}
    )
    versions_count = await db[CollectionName.EXTRACTIONS].count_documents({"document_id": safe_id})

    ext_ids = [
        row["_id"]
        async for row in db[CollectionName.EXTRACTIONS].find({"document_id": safe_id}, {"_id": 1})
    ]

    val_errors = [
        ValidationErrorOut(**err)
        async for err in db[CollectionName.VALIDATION_ERRORS]
        .find({"document_id": safe_id})
        .sort("created_at", -1)
    ]

    corrections: list[CorrectionRecordOut] = []
    if ext_ids:
        corrections = [
            CorrectionRecordOut(**corr)
            async for corr in db[CollectionName.CORRECTIONS]
            .find({"extraction_id": {"$in": ext_ids}})
            .sort("created_at", -1)
        ]

    serialized_ext = (
        ExtractionResultOut(**serialize_extraction_record(current_ext))
        if current_ext is not None
        else None
    )
    return DocumentResultResponse(
        document_id=safe_id,
        status=doc["status"],
        extraction=serialized_ext,
        validation_errors=val_errors,
        corrections=corrections,
        versions_count=versions_count,
    )


def _build_extraction_report_pdf(
    filename: str,
    result: DocumentResultResponse,
) -> bytes:
    report = fitz.open()
    page = report.new_page()
    y = 52

    def write_line(value: Any, size: float = 10, bold: bool = False) -> None:
        nonlocal page, y
        text = str(value if value is not None else "—").replace("\r", " ").replace("\n", " ")
        text = text.encode("latin-1", "replace").decode("latin-1")
        lines = [text[index : index + 95] for index in range(0, len(text), 95)] or [""]
        for line in lines:
            line_height = size * 1.55
            if y + line_height > page.rect.height - 44:
                page = report.new_page()
                y = 52
            page.insert_text(
                (48, y),
                line,
                fontsize=size,
                fontname="hebo" if bold else "helv",
            )
            y += line_height

    try:
        extraction = result.extraction
        write_line("DocIntel — Extraction Report", 18, True)
        write_line(filename, 12, True)
        write_line(f"Processing status: {result.status}")
        write_line("")
        write_line("Invoice fields", 14, True)
        for label, value in (
            ("Invoice number", extraction.invoice_number if extraction else None),
            ("Invoice date", extraction.invoice_date if extraction else None),
            ("Supplier", extraction.supplier_name if extraction else None),
            ("Customer", extraction.customer_name if extraction else None),
            ("Subtotal", extraction.subtotal if extraction else None),
            ("Tax", extraction.tax if extraction else None),
            ("Total", extraction.total if extraction else None),
            ("Currency", extraction.currency if extraction else None),
        ):
            write_line(f"{label}: {value if value not in (None, '') else '—'}")

        write_line("")
        write_line("Line items", 14, True)
        items = extraction.line_items if extraction else []
        if not items:
            write_line("No line items extracted.")
        for index, item in enumerate(items, start=1):
            write_line(
                f"{index}. {item.get('description') or '—'} | Qty: {item.get('quantity') or '—'} | "
                f"Unit price: {item.get('unit_price') or '—'} | Amount: {item.get('amount') or '—'}"
            )

        write_line("")
        write_line("Validation checks", 14, True)
        if not result.validation_errors:
            write_line("No validation checks were recorded.")
        for issue in result.validation_errors:
            state = "Resolved" if issue.resolved else "Open"
            write_line(f"{issue.severity.upper()} · {state} · {issue.field}: {issue.message}")
        return report.tobytes()
    finally:
        report.close()


@router.get("/{document_id}/report.pdf")
async def download_extraction_report_pdf(
    document_id: str,
    current_user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    result = await get_document_result(document_id, current_user, settings)
    pdf_content = _build_extraction_report_pdf(doc["filename"], result)
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", doc["filename"].rsplit(".", 1)[0])[:100] or "document"
    return Response(
        content=pdf_content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{base}-extraction-report.pdf"'},
    )


@router.patch("/{document_id}/result", response_model=DocumentResultResponse)
async def patch_document_result(
    document_id: str,
    patch_body: ManualCorrectionRequest,
    current_user: dict = Depends(require_roles("admin", "reviewer")),
    settings: Settings = Depends(get_settings),
) -> DocumentResultResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    current_ext = await db[CollectionName.EXTRACTIONS].find_one(
        {"document_id": safe_id, "is_current": True}
    )
    base_data = serialize_extraction_record(current_ext) if current_ext else {}

    merged_raw: dict[str, Any] = {
        "invoice_number": base_data.get("invoice_number"),
        "invoice_date": base_data.get("invoice_date"),
        "supplier_name": base_data.get("supplier_name"),
        "customer_name": base_data.get("customer_name"),
        "subtotal": base_data.get("subtotal"),
        "tax": base_data.get("tax"),
        "total": base_data.get("total"),
        "currency": base_data.get("currency"),
        "line_items": base_data.get("line_items", []),
        "field_confidence": dict(base_data.get("field_confidence", {})),
        "source_evidence": dict(base_data.get("source_evidence", {})),
        "uncertain_fields": list(base_data.get("uncertain_fields", [])),
    }

    provided_fields = patch_body.model_fields_set
    for field_name in provided_fields:
        val = getattr(patch_body, field_name)
        if field_name == "line_items" and val is not None:
            merged_raw["line_items"] = [item.model_dump() for item in val]
        else:
            merged_raw[field_name] = val
        # Human-reviewed field gets full confidence and leaves uncertain_fields
        merged_raw["field_confidence"][field_name] = 1.0
        if field_name in merged_raw["uncertain_fields"]:
            merged_raw["uncertain_fields"].remove(field_name)

    try:
        normalized = normalize_extraction_dict(merged_raw)
        new_payload = ExtractionPayload.model_validate(normalized)
    except Exception as exc:
        raise AppError(
            code="INVALID_CORRECTION_VALUE",
            message=f"Invalid correction value: {exc}",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        ) from exc

    # Compute OCR confidence from pages if applicable
    ocr_confs = [
        float(p["ocr_confidence"])
        async for p in db[CollectionName.DOCUMENT_PAGES].find({"document_id": safe_id})
        if p.get("ocr_used") and p.get("ocr_confidence") is not None
    ]
    avg_ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 2) if ocr_confs else None

    stage_start = utc_now()
    save_summary = await save_extraction_and_validate_async(
        db=db,
        document_id=safe_id,
        payload=new_payload,
        source="manual",
        model_name=base_data.get("model_name"),
        prompt_version=base_data.get("prompt_version"),
        avg_ocr_confidence=avg_ocr_conf,
        settings=settings,
    )

    new_ext_id = save_summary["extraction_id"]
    now = utc_now()
    correction_docs: list[dict[str, Any]] = []
    for field_name in provided_fields:
        old_val = base_data.get(field_name)
        new_val_raw = getattr(new_payload, field_name)
        if field_name == "line_items":
            new_val = [
                {
                    "description": it.description,
                    "quantity": str(it.quantity) if it.quantity is not None else None,
                    "unit_price": str(it.unit_price) if it.unit_price is not None else None,
                    "amount": str(it.amount) if it.amount is not None else None,
                }
                for it in new_payload.line_items
            ]
        elif new_val_raw is not None:
            new_val = str(new_val_raw)
        else:
            new_val = None

        if old_val != new_val:
            correction_docs.append(
                {
                    "extraction_id": new_ext_id,
                    "field": field_name,
                    "old_value": old_val,
                    "new_value": new_val,
                    "corrected_by": current_user["email"],
                    "created_at": now,
                }
            )

    if correction_docs:
        await db[CollectionName.CORRECTIONS].insert_many(correction_docs)

    await db[CollectionName.PROCESSING_HISTORY].insert_one(
        build_history_record(
            document_id=safe_id,
            stage="manual_correction",
            status="success",
            started_at=stage_start,
            finished_at=now,
            metadata={
                "corrected_by": current_user["email"],
                "fields": sorted(provided_fields),
                "version": save_summary["version"],
            },
        )
    )

    return await get_document_result(document_id=safe_id, _=current_user, settings=settings)


@router.post("/{document_id}/approve", response_model=ApproveResponse)
async def approve_document(
    document_id: str,
    body: Optional[ApproveRequest] = None,
    current_user: dict = Depends(require_roles("admin", "reviewer")),
    settings: Settings = Depends(get_settings),
) -> ApproveResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    now = utc_now()
    note = body.note if body else None
    await db[CollectionName.VALIDATION_ERRORS].update_many(
        {"document_id": safe_id, "resolved": False},
        {"$set": {"resolved": True}},
    )
    await db[CollectionName.DOCUMENTS].update_one(
        {"_id": safe_id},
        {
            "$set": {
                "status": DocumentStatus.COMPLETED.value,
                "current_stage": "approved",
                "updated_at": now,
            }
        },
    )
    await db[CollectionName.PROCESSING_HISTORY].insert_one(
        build_history_record(
            document_id=safe_id,
            stage="approved",
            status="success",
            started_at=now,
            finished_at=now,
            metadata={"approved_by": current_user["email"], "note": note},
        )
    )
    return ApproveResponse(
        document_id=safe_id,
        status=DocumentStatus.COMPLETED.value,
        approved_by=current_user["email"],
        note=note,
    )


@router.get("/{document_id}/history", response_model=DocumentHistoryResponse)
async def get_document_history(
    document_id: str,
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> DocumentHistoryResponse:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    cursor = (
        db[CollectionName.PROCESSING_HISTORY]
        .find({"document_id": safe_id})
        .sort("started_at", 1)
    )
    history = [ProcessingHistoryItem(**item) async for item in cursor]
    return DocumentHistoryResponse(document_id=safe_id, history=history)


@router.post("/{document_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
async def reprocess_document(
    document_id: str,
    _: dict = Depends(require_roles("admin", "reviewer")),
    settings: Settings = Depends(get_settings),
    gemini_api_key: Optional[str] = Header(
        default=None, alias="X-Gemini-Api-Key", include_in_schema=False
    ),
) -> dict[str, str]:
    db = get_async_db(settings)
    safe_id = sanitize_mongo_value(document_id)
    doc = await db[CollectionName.DOCUMENTS].find_one({"_id": safe_id})
    if doc is None:
        raise AppError(
            code="DOCUMENT_NOT_FOUND",
            message="Document not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    await db[CollectionName.DOCUMENT_PAGES].delete_many({"document_id": safe_id})
    await db[CollectionName.SPREADSHEET_ROWS].delete_many({"document_id": safe_id})
    await db[CollectionName.CHUNKS].delete_many({"document_id": safe_id})
    await db[CollectionName.DOCUMENTS].update_one(
        {"_id": safe_id},
        {
            "$set": {
                "status": DocumentStatus.QUEUED.value,
                "current_stage": DocumentStatus.QUEUED.value,
                "progress": 0.0,
                "pages_done": 0,
                "error": None,
                "updated_at": utc_now(),
            }
        },
    )
    if gemini_api_key:
        extract_document_text_task.delay(safe_id, gemini_api_key)
    else:
        extract_document_text_task.delay(safe_id)
    return {"document_id": safe_id, "status": DocumentStatus.QUEUED.value}
