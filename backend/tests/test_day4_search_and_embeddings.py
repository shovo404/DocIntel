from pathlib import Path
from unittest.mock import patch

import mongomock
from bson.decimal128 import Decimal128
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models.collections import CollectionName, DocumentStatus, build_document_record, utc_now
from app.services.embedding_service import chunk_page_text, index_document_chunks_sync
from app.services.search_service import fuse_rrf
from tests.test_day4_result_correction_approve import _AsyncDBWrapper


def test_chunking_and_rrf_fusion() -> None:
    chunks = chunk_page_text("A" * 1500, chunk_size=800, overlap=120)
    assert len(chunks) >= 2

    kw = [
        {"document_id": "d1", "page_no": 1, "snippet": "kw1", "score": 5.0, "matched_modes": ["keyword"]},
        {"document_id": "d2", "page_no": 1, "snippet": "kw2", "score": 3.0, "matched_modes": ["keyword"]},
    ]
    sem = [
        {"document_id": "d2", "page_no": 1, "snippet": "s2", "score": 0.95, "matched_modes": ["semantic"]},
        {"document_id": "d3", "page_no": 1, "snippet": "s3", "score": 0.80, "matched_modes": ["semantic"]},
    ]
    fused = fuse_rrf(kw, sem)
    # d2 appears in both lists so it ranks first
    assert fused[0]["document_id"] == "d2"
    assert set(fused[0]["matched_modes"]) == {"keyword", "semantic"}


def test_search_endpoint_keyword_semantic_hybrid_and_filters(tmp_path: Path) -> None:
    sync_db = mongomock.MongoClient()["doc_intel_day4_search"]
    async_db = _AsyncDBWrapper(sync_db)

    sync_db[CollectionName.USERS].insert_one(
        {
            "email": "admin@docintel.local",
            "password_hash": hash_password("AdminPass123!"),
            "role": "admin",
        }
    )

    # Doc 1: Cloud hosting invoice from Acme
    doc1 = build_document_record(
        document_id="doc-s1",
        filename="acme_cloud.pdf",
        file_type="pdf",
        size_bytes=120,
        sha256="e" * 64,
        storage_path="doc-s1/acme_cloud.pdf",
        uploaded_by="admin@docintel.local",
        status=DocumentStatus.COMPLETED.value,
    )
    sync_db[CollectionName.DOCUMENTS].insert_one(doc1)
    sync_db[CollectionName.DOCUMENT_PAGES].insert_one(
        {
            "document_id": "doc-s1",
            "page_no": 1,
            "text": "Acme Cloud Services Invoice INV-101 Kubernetes cluster hosting 1200.00 USD",
            "ocr_used": False,
        }
    )
    sync_db[CollectionName.EXTRACTIONS].insert_one(
        {
            "_id": "ext-s1",
            "document_id": "doc-s1",
            "version": 1,
            "is_current": True,
            "source": "ai",
            "invoice_number": "INV-101",
            "invoice_date": "2026-01-10",
            "supplier_name": "Acme Cloud Services",
            "total": Decimal128("1200.00"),
            "currency": "USD",
            "created_at": utc_now(),
        }
    )

    # Doc 2: Office stationery receipt from Beta
    doc2 = build_document_record(
        document_id="doc-s2",
        filename="beta_office.pdf",
        file_type="pdf",
        size_bytes=100,
        sha256="f" * 64,
        storage_path="doc-s2/beta_office.pdf",
        uploaded_by="admin@docintel.local",
        status=DocumentStatus.NEEDS_REVIEW.value,
    )
    sync_db[CollectionName.DOCUMENTS].insert_one(doc2)
    sync_db[CollectionName.DOCUMENT_PAGES].insert_one(
        {
            "document_id": "doc-s2",
            "page_no": 1,
            "text": "Beta Stationery Co paper pens supplies 45.00 BDT",
            "ocr_used": False,
        }
    )
    sync_db[CollectionName.EXTRACTIONS].insert_one(
        {
            "_id": "ext-s2",
            "document_id": "doc-s2",
            "version": 1,
            "is_current": True,
            "source": "ai",
            "invoice_number": "INV-202",
            "invoice_date": "2026-02-01",
            "supplier_name": "Beta Stationery",
            "total": Decimal128("45.00"),
            "currency": "BDT",
            "created_at": utc_now(),
        }
    )

    settings = Settings(
        LOCAL_STORAGE_PATH=str(tmp_path / "uploads"),
        EMBEDDING_PROVIDER="local",
        EMBEDDING_MODEL="nonexistent-triggers-hash-fallback",
        EMBEDDING_DIMENSIONS=128,
        JWT_SECRET_KEY="search-secret",
    )
    assert index_document_chunks_sync(document_id="doc-s1", db=sync_db, settings=settings) == 1
    assert index_document_chunks_sync(document_id="doc-s2", db=sync_db, settings=settings) == 1

    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.search.get_async_db", return_value=async_db),
    ):
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "admin@docintel.local", "password": "AdminPass123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            kw_res = client.get("/api/v1/search?q=Kubernetes&mode=keyword", headers=headers)
            assert kw_res.status_code == 200
            assert kw_res.json()["total"] == 1
            assert kw_res.json()["items"][0]["document_id"] == "doc-s1"

            sem_res = client.get("/api/v1/search?q=cloud%20hosting&mode=semantic", headers=headers)
            assert sem_res.status_code == 200
            assert sem_res.json()["items"][0]["document_id"] == "doc-s1"

            hyb_res = client.get(
                "/api/v1/search?q=Acme&mode=hybrid&currency=USD&amount_min=1000",
                headers=headers,
            )
            assert hyb_res.status_code == 200
            assert hyb_res.json()["total"] == 1
            assert hyb_res.json()["items"][0]["invoice_number"] == "INV-101"

            # Verify NoSQL $ injection guard on filters
            bad_res = client.get("/api/v1/search?q=Acme&supplier=$ne", headers=headers)
            assert bad_res.status_code == 400
            assert bad_res.json()["code"] == "INVALID_QUERY_INPUT"
