from pathlib import Path
from unittest.mock import patch

import fitz
import mongomock
from PIL import Image
import pytest

from app.core.config import Settings
from app.models.collections import CollectionName, DocumentStatus, build_document_record
from workers.celery_app import celery_app
from workers.extractors.pdf_extractor import DocumentExtractionError
from workers.ocr.ocr_engine import OCRPageResult
from workers.tasks import process_document_sync


def test_celery_queue_routes_configured() -> None:
    routes = celery_app.conf.task_routes
    assert routes["workers.tasks.extract_document_text_task"]["queue"] == "ocr_queue"
    assert routes["workers.tasks.ai_extract_and_validate_task"]["queue"] == "ai_queue"


def test_process_document_sync_multiframe_tiff_and_csv(tmp_path: Path) -> None:
    sync_db = mongomock.MongoClient()["doc_intel_day2"]
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(LOCAL_STORAGE_PATH=str(uploads_dir), ENABLE_AI_PIPELINE=False)

    # 1. Multi-frame TIFF
    tiff_rel = "doc-tiff/scan.tiff"
    tiff_abs = uploads_dir / tiff_rel
    tiff_abs.parent.mkdir(parents=True, exist_ok=True)
    imgs = [Image.new("RGB", (150, 80), color=(255, 255, 255)) for _ in range(2)]
    imgs[0].save(tiff_abs, save_all=True, append_images=imgs[1:])

    sync_db[CollectionName.DOCUMENTS].insert_one(
        build_document_record(
            document_id="doc-tiff",
            filename="scan.tiff",
            file_type="tiff",
            size_bytes=tiff_abs.stat().st_size,
            sha256="a" * 64,
            storage_path=tiff_rel,
            uploaded_by="admin@docintel.local",
        )
    )

    with patch(
        "workers.tasks.TesseractOCREngine.extract_pil_image",
        side_effect=[
            OCRPageResult(page_no=1, text="Page 1 OCR", ocr_used=True, ocr_confidence=91.0),
            OCRPageResult(page_no=2, text="Page 2 OCR", ocr_used=True, ocr_confidence=89.0),
        ],
    ):
        summary = process_document_sync("doc-tiff", db=sync_db, settings=settings)

    assert summary["total_pages"] == 2
    doc_record = sync_db[CollectionName.DOCUMENTS].find_one({"_id": "doc-tiff"})
    assert doc_record["status"] == DocumentStatus.COMPLETED.value
    assert doc_record["page_count"] == 2
    pages = list(sync_db[CollectionName.DOCUMENT_PAGES].find({"document_id": "doc-tiff"}).sort("page_no", 1))
    assert len(pages) == 2
    assert pages[0]["ocr_confidence"] == 91.0

    # 2. CSV Spreadsheet
    csv_rel = "doc-csv/data.csv"
    csv_abs = uploads_dir / csv_rel
    csv_abs.parent.mkdir(parents=True, exist_ok=True)
    csv_abs.write_text("invoice_no,total\nINV-1,100.00\n", encoding="utf-8")

    sync_db[CollectionName.DOCUMENTS].insert_one(
        build_document_record(
            document_id="doc-csv",
            filename="data.csv",
            file_type="csv",
            size_bytes=csv_abs.stat().st_size,
            sha256="b" * 64,
            storage_path=csv_rel,
            uploaded_by="admin@docintel.local",
        )
    )
    csv_summary = process_document_sync("doc-csv", db=sync_db, settings=settings)
    assert csv_summary["total_rows"] == 1
    rows = list(sync_db[CollectionName.SPREADSHEET_ROWS].find({"document_id": "doc-csv"}))
    assert len(rows) == 1
    assert rows[0]["data"]["invoice_no"] == "INV-1"


def test_process_document_sync_password_protected_pdf_fails_gracefully(tmp_path: Path) -> None:
    sync_db = mongomock.MongoClient()["doc_intel_day2_fail"]
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(LOCAL_STORAGE_PATH=str(uploads_dir))

    pdf_rel = "doc-locked/locked.pdf"
    pdf_abs = uploads_dir / pdf_rel
    pdf_abs.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Secret Invoice")
    doc.save(
        str(pdf_abs),
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="user123",
    )
    doc.close()

    sync_db[CollectionName.DOCUMENTS].insert_one(
        build_document_record(
            document_id="doc-locked",
            filename="locked.pdf",
            file_type="pdf",
            size_bytes=pdf_abs.stat().st_size,
            sha256="c" * 64,
            storage_path=pdf_rel,
            uploaded_by="admin@docintel.local",
        )
    )

    with pytest.raises(DocumentExtractionError) as exc:
        process_document_sync("doc-locked", db=sync_db, settings=settings)
    assert exc.value.code == "PASSWORD_PROTECTED"

    failed_doc = sync_db[CollectionName.DOCUMENTS].find_one({"_id": "doc-locked"})
    assert failed_doc["status"] == DocumentStatus.FAILED.value
    assert failed_doc["error"]["code"] == "PASSWORD_PROTECTED"
