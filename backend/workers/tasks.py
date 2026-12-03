from typing import Any, Optional

from pymongo import UpdateOne

from app.core.config import get_settings, with_gemini_api_key
from app.core.database import get_sync_db
from app.core.logging import get_logger
from app.models.collections import (
    CollectionName,
    DocumentStatus,
    FileType,
    build_history_record,
    utc_now,
)
from app.services.embedding_service import index_document_chunks_sync
from app.services.extraction_service import save_extraction_and_validate_sync
from app.services.storage import get_storage_backend
from workers.celery_app import celery_app
from workers.extractors.image_extractor import ImageAndTiffExtractor
from workers.extractors.llm_extractor import LLMExtractor, PROMPT_VERSION
from workers.extractors.pdf_extractor import (
    DigitalPDFExtractor,
    DocumentExtractionError,
    ExtractedPage,
)
from workers.extractors.spreadsheet_extractor import SpreadsheetExtractor, SpreadsheetRowRecord
from workers.ocr.ocr_engine import TesseractOCREngine

logger = get_logger(__name__)

NON_RETRYABLE_ERROR_CODES = {
    "CORRUPTED_FILE",
    "PASSWORD_PROTECTED",
    "EMPTY_FILE",
    "FILE_NOT_FOUND",
    "UNSUPPORTED_FILE_TYPE",
    "OCR_ENGINE_UNAVAILABLE",
}

IMAGE_FILE_TYPES = {FileType.JPG.value, FileType.PNG.value, FileType.TIFF.value}
SPREADSHEET_FILE_TYPES = {FileType.XLSX.value, FileType.XLS.value, FileType.CSV.value}


def _page_set_fields(document_id: str, page: ExtractedPage) -> dict[str, Any]:
    return {
        "document_id": document_id,
        "page_no": page.page_no,
        "text": page.text,
        "ocr_used": page.ocr_used,
        "ocr_confidence": page.ocr_confidence,
        "needs_ocr": page.needs_ocr,
    }


def _persist_pages_batch(
    database: Any,
    document_id: str,
    batch: list[ExtractedPage],
    pages_done: int,
    total_pages: int,
) -> None:
    collection = database[CollectionName.DOCUMENT_PAGES]
    ops = [
        UpdateOne(
            {"document_id": document_id, "page_no": p.page_no},
            {"$set": _page_set_fields(document_id, p)},
            upsert=True,
        )
        for p in batch
    ]
    if ops:
        try:
            collection.bulk_write(ops, ordered=False)
        except TypeError as exc:
            # mongomock (used by the test suite and eval harness) does not accept
            # the ``sort`` kwarg that newer pymongo versions pass to ``add_update``.
            if "add_update" not in str(exc):
                raise
            for p in batch:
                collection.update_one(
                    {"document_id": document_id, "page_no": p.page_no},
                    {"$set": _page_set_fields(document_id, p)},
                    upsert=True,
                )

    progress = round((pages_done / total_pages) * 100.0, 2) if total_pages else 100.0
    database[CollectionName.DOCUMENTS].update_one(
        {"_id": document_id},
        {
            "$set": {
                "page_count": total_pages,
                "pages_done": pages_done,
                "progress": progress,
                "updated_at": utc_now(),
            }
        },
    )


def _persist_spreadsheet_rows(
    database: Any,
    document_id: str,
    rows: list[SpreadsheetRowRecord],
) -> None:
    database[CollectionName.SPREADSHEET_ROWS].delete_many({"document_id": document_id})
    if not rows:
        return
    docs = [
        {
            "document_id": document_id,
            "sheet_name": r.sheet_name,
            "row_no": r.row_no,
            "data": r.data,
        }
        for r in rows
    ]
    database[CollectionName.SPREADSHEET_ROWS].insert_many(docs)


def process_document_sync(
    document_id: str,
    attempt: int = 1,
    db: Any = None,
    settings: Any = None,
) -> dict[str, Any]:
    """
    Idempotent multi-format extraction entrypoint across PDF, JPG, PNG, TIFF, XLSX, XLS, and CSV.
    """
    cfg = settings or get_settings()
    database = db if db is not None else get_sync_db(cfg)
    storage = get_storage_backend(cfg)

    doc = database[CollectionName.DOCUMENTS].find_one({"_id": document_id})
    if doc is None:
        raise DocumentExtractionError(
            code="DOCUMENT_NOT_FOUND",
            message=f"Document '{document_id}' does not exist",
        )

    stage_start = utc_now()
    database[CollectionName.DOCUMENTS].update_one(
        {"_id": document_id},
        {
            "$set": {
                "status": DocumentStatus.EXTRACTING_TEXT.value,
                "current_stage": DocumentStatus.EXTRACTING_TEXT.value,
                "error": None,
                "updated_at": utc_now(),
            }
        },
    )

    try:
        file_type = doc["file_type"]
        file_path = storage.resolve_path(doc["storage_path"])

        def on_batch(batch: list[ExtractedPage], pages_done: int, total_pages: int) -> None:
            _persist_pages_batch(database, document_id, batch, pages_done, total_pages)

        if file_type == FileType.PDF.value:
            extractor = DigitalPDFExtractor(
                text_threshold=cfg.PDF_TEXT_THRESHOLD,
                batch_size=cfg.PDF_BATCH_SIZE,
                ocr_engine=TesseractOCREngine(),
            )
            summary = extractor.extract(file_path, on_batch=on_batch)
        elif file_type in IMAGE_FILE_TYPES:
            img_extractor = ImageAndTiffExtractor(ocr_engine=TesseractOCREngine(), batch_size=10)
            summary = img_extractor.extract(file_path, on_batch=on_batch)
        elif file_type in SPREADSHEET_FILE_TYPES:
            sheet_extractor = SpreadsheetExtractor()
            result = sheet_extractor.extract(file_path, file_type=file_type)
            _persist_spreadsheet_rows(database, document_id, result.rows)
            total_sheets = len(result.pages)
            _persist_pages_batch(database, document_id, result.pages, total_sheets, total_sheets)
            summary = result.summary
        else:
            raise DocumentExtractionError(
                code="UNSUPPORTED_FILE_TYPE",
                message=f"Unsupported file type '{file_type}'",
            )

        try:
            chunk_count = index_document_chunks_sync(
                document_id=document_id,
                db=database,
                settings=cfg,
            )
            summary["chunks_indexed"] = chunk_count
        except Exception as emb_exc:
            logger.warning(
                "Chunk embedding indexing skipped",
                extra={"extra_data": {"document_id": document_id, "error": str(emb_exc)}},
            )

        finished_at = utc_now()
        next_status = (
            DocumentStatus.AI_EXTRACTING.value
            if cfg.ENABLE_AI_PIPELINE
            else DocumentStatus.COMPLETED.value
        )
        database[CollectionName.DOCUMENTS].update_one(
            {"_id": document_id},
            {
                "$set": {
                    "status": next_status,
                    "current_stage": DocumentStatus.EXTRACTING_TEXT.value,
                    "progress": 100.0,
                    "updated_at": finished_at,
                }
            },
        )
        database[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.EXTRACTING_TEXT.value,
                status="success",
                started_at=stage_start,
                finished_at=finished_at,
                attempt=attempt,
                metadata=summary,
            )
        )
        return summary

    except DocumentExtractionError as exc:
        finished_at = utc_now()
        error_payload = {"code": exc.code, "message": exc.message, "details": exc.details}
        database[CollectionName.DOCUMENTS].update_one(
            {"_id": document_id},
            {
                "$set": {
                    "status": DocumentStatus.FAILED.value,
                    "current_stage": DocumentStatus.FAILED.value,
                    "error": error_payload,
                    "updated_at": finished_at,
                }
            },
        )
        database[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.EXTRACTING_TEXT.value,
                status="failed",
                started_at=stage_start,
                finished_at=finished_at,
                attempt=attempt,
                error=error_payload,
            )
        )
        raise


@celery_app.task(bind=True, max_retries=3, name="workers.tasks.extract_document_text_task")
def extract_document_text_task(
    self, document_id: str, gemini_api_key: Optional[str] = None
) -> dict[str, Any]:
    """OCR/extraction queue task with exponential backoff retries (max 3) and dead-letter logging.

    ``gemini_api_key`` is the optional key supplied by the workspace client; when it
    is absent the configured runtime key is used. The key is never written to Mongo.
    """
    attempt = self.request.retries + 1
    try:
        summary = process_document_sync(document_id=document_id, attempt=attempt)
        custom_key = (gemini_api_key or "").strip()
        if get_settings().ENABLE_AI_PIPELINE or custom_key:
            if custom_key:
                ai_extract_and_validate_task.delay(document_id, custom_key)
            else:
                ai_extract_and_validate_task.delay(document_id)
        return summary
    except DocumentExtractionError as exc:
        if exc.code in NON_RETRYABLE_ERROR_CODES:
            logger.warning(
                "Non-retryable document error",
                extra={"extra_data": {"document_id": document_id, "code": exc.code}},
            )
            return {"status": "failed", "code": exc.code, "message": exc.message}
        raise
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            db = get_sync_db()
            now = utc_now()
            error_payload = {"code": "TASK_FAILED", "message": str(exc)}
            db[CollectionName.DOCUMENTS].update_one(
                {"_id": document_id},
                {
                    "$set": {
                        "status": DocumentStatus.FAILED.value,
                        "current_stage": DocumentStatus.FAILED.value,
                        "error": error_payload,
                        "updated_at": now,
                    }
                },
            )
            db[CollectionName.DEAD_LETTER_JOBS].insert_one(
                {
                    "document_id": document_id,
                    "task_name": self.name,
                    "attempts": attempt,
                    "error": error_payload,
                    "failed_at": now,
                }
            )
            raise
        countdown = 2 ** (self.request.retries + 1)
        raise self.retry(exc=exc, countdown=countdown)


def ai_extract_and_validate_sync(
    document_id: str,
    attempt: int = 1,
    db: Any = None,
    settings: Any = None,
    llm_client: Any = None,
    gemini_api_key: Optional[str] = None,
) -> dict[str, Any]:
    """Run LLM extraction, evidence verification, and V01-V11 validation synchronously."""
    cfg = settings or get_settings()
    llm_cfg, uses_user_key = with_gemini_api_key(cfg, gemini_api_key)
    database = db if db is not None else get_sync_db(cfg)

    doc = database[CollectionName.DOCUMENTS].find_one({"_id": document_id})
    if doc is None:
        raise ValueError(f"Document '{document_id}' not found")

    ai_start = utc_now()
    database[CollectionName.DOCUMENTS].update_one(
        {"_id": document_id},
        {
            "$set": {
                "status": DocumentStatus.AI_EXTRACTING.value,
                "current_stage": DocumentStatus.AI_EXTRACTING.value,
                "updated_at": ai_start,
            }
        },
    )

    pages = list(
        database[CollectionName.DOCUMENT_PAGES]
        .find({"document_id": document_id})
        .sort("page_no", 1)
    )
    pages_text = [(p["page_no"], p.get("text", "")) for p in pages]
    ocr_confs = [
        float(p["ocr_confidence"])
        for p in pages
        if p.get("ocr_used") and p.get("ocr_confidence") is not None
    ]
    avg_ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 2) if ocr_confs else None

    try:
        extractor = LLMExtractor(settings=llm_cfg, client=llm_client)
        payload, evidence_warnings = extractor.extract_from_pages(pages_text)
        ai_end = utc_now()
        database[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.AI_EXTRACTING.value,
                status="success",
                started_at=ai_start,
                finished_at=ai_end,
                attempt=attempt,
                metadata={
                    "model_name": llm_cfg.LLM_MODEL,
                    "prompt_version": PROMPT_VERSION,
                    "key_source": "user" if uses_user_key else "runtime",
                    "evidence_warnings": evidence_warnings,
                },
            )
        )

        val_start = utc_now()
        database[CollectionName.DOCUMENTS].update_one(
            {"_id": document_id},
            {
                "$set": {
                    "status": DocumentStatus.VALIDATING.value,
                    "current_stage": DocumentStatus.VALIDATING.value,
                    "updated_at": val_start,
                }
            },
        )
        result = save_extraction_and_validate_sync(
            db=database,
            document_id=document_id,
            payload=payload,
            source="ai",
            model_name=llm_cfg.LLM_MODEL,
            prompt_version=PROMPT_VERSION,
            avg_ocr_confidence=avg_ocr_conf,
            evidence_warnings=evidence_warnings,
            settings=cfg,
        )
        val_end = utc_now()
        database[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.VALIDATING.value,
                status="success",
                started_at=val_start,
                finished_at=val_end,
                attempt=attempt,
                metadata=result,
            )
        )
        return result
    except Exception as exc:
        failed_at = utc_now()
        error_payload = {"code": "AI_EXTRACTION_FAILED", "message": str(exc)}
        database[CollectionName.DOCUMENTS].update_one(
            {"_id": document_id},
            {
                "$set": {
                    "status": DocumentStatus.FAILED.value,
                    "current_stage": DocumentStatus.FAILED.value,
                    "error": error_payload,
                    "updated_at": failed_at,
                }
            },
        )
        database[CollectionName.PROCESSING_HISTORY].insert_one(
            build_history_record(
                document_id=document_id,
                stage=DocumentStatus.AI_EXTRACTING.value,
                status="failed",
                started_at=ai_start,
                finished_at=failed_at,
                attempt=attempt,
                error=error_payload,
            )
        )
        raise


@celery_app.task(bind=True, max_retries=3, name="workers.tasks.ai_extract_and_validate_task")
def ai_extract_and_validate_task(
    self, document_id: str, gemini_api_key: Optional[str] = None
) -> dict[str, Any]:
    """AI extraction & validation queue task (routed to ai_queue)."""
    attempt = self.request.retries + 1
    try:
        return ai_extract_and_validate_sync(
            document_id=document_id, attempt=attempt, gemini_api_key=gemini_api_key
        )
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            db = get_sync_db()
            now = utc_now()
            db[CollectionName.DEAD_LETTER_JOBS].insert_one(
                {
                    "document_id": document_id,
                    "task_name": self.name,
                    "attempts": attempt,
                    "error": {"code": "AI_TASK_FAILED", "message": str(exc)},
                    "failed_at": now,
                }
            )
            raise
        countdown = 2 ** (self.request.retries + 1)
        raise self.retry(exc=exc, countdown=countdown)
