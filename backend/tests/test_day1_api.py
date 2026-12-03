from pathlib import Path
from unittest.mock import patch

import fitz
import mongomock
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models.collections import CollectionName
from workers.tasks import process_document_sync


class _AsyncCursorWrapper:
    def __init__(self, cursor) -> None:
        self._cursor = cursor

    def sort(self, *args, **kwargs):
        self._cursor = self._cursor.sort(*args, **kwargs)
        return self

    def skip(self, n: int):
        self._cursor = self._cursor.skip(n)
        return self

    def limit(self, n: int):
        self._cursor = self._cursor.limit(n)
        return self

    def __aiter__(self):
        self._iter = iter(self._cursor)
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class _AsyncCollectionWrapper:
    def __init__(self, coll) -> None:
        self._coll = coll

    async def find_one(self, *args, **kwargs):
        return self._coll.find_one(*args, **kwargs)

    async def insert_one(self, *args, **kwargs):
        return self._coll.insert_one(*args, **kwargs)

    async def update_one(self, *args, **kwargs):
        return self._coll.update_one(*args, **kwargs)

    async def count_documents(self, *args, **kwargs):
        return self._coll.count_documents(*args, **kwargs)

    async def distinct(self, *args, **kwargs):
        return self._coll.distinct(*args, **kwargs)

    async def create_index(self, *args, **kwargs):
        return self._coll.create_index(*args, **kwargs)

    def find(self, *args, **kwargs):
        return _AsyncCursorWrapper(self._coll.find(*args, **kwargs))

    def aggregate(self, pipeline, *args, **kwargs):
        return _AsyncCursorWrapper(self._coll.aggregate(pipeline, *args, **kwargs))


class _AsyncDBWrapper:
    def __init__(self, sync_db) -> None:
        self._db = sync_db

    def __getitem__(self, name: str):
        return _AsyncCollectionWrapper(self._db[name])

    async def command(self, *args, **kwargs):
        return {"ok": 1}


def _make_pdf_bytes(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def test_upload_and_extract_digital_pdf_flow(tmp_path: Path) -> None:
    sync_client = mongomock.MongoClient()
    sync_db = sync_client["doc_intel_test"]
    async_db = _AsyncDBWrapper(sync_db)

    sync_db[CollectionName.USERS].insert_one(
        {
            "email": "admin@docintel.local",
            "password_hash": hash_password("AdminPass123!"),
            "role": "admin",
        }
    )

    test_settings = Settings(
        LOCAL_STORAGE_PATH=str(tmp_path / "uploads"),
        CELERY_TASK_ALWAYS_EAGER=True,
        JWT_SECRET_KEY="test-secret-key",
        # This test covers the extraction-only flow; AI extraction is exercised separately.
        ENABLE_AI_PIPELINE=False,
    )

    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings

    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.documents.get_async_db", return_value=async_db),
        patch("app.api.v1.jobs.get_async_db", return_value=async_db),
        patch("app.api.v1.health.get_async_db", return_value=async_db),
        patch("app.api.v1.documents.extract_document_text_task.delay") as mock_delay,
    ):
        mock_delay.side_effect = lambda doc_id: process_document_sync(
            doc_id, db=sync_db, settings=test_settings
        )
        with TestClient(app) as client:
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "admin@docintel.local", "password": "AdminPass123!"},
            )
            assert login_resp.status_code == 200
            token = login_resp.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            pdf_bytes = _make_pdf_bytes("Invoice #INV-900\nSupplier: Care Guide Ltd\nTotal: 500.00")
            upload_resp = client.post(
                "/api/v1/documents/upload",
                headers=headers,
                files=[
                    ("files", ("invoice.pdf", pdf_bytes, "application/pdf")),
                    ("files", ("bad.exe", b"MZ...", "application/octet-stream")),
                ],
            )
            assert upload_resp.status_code == 202
            body = upload_resp.json()
            assert body["uploaded"] == 1
            assert body["failed"] == 1
            doc_id = body["items"][0]["document_id"]

            doc_resp = client.get(f"/api/v1/documents/{doc_id}", headers=headers)
            assert doc_resp.status_code == 200
            assert doc_resp.json()["status"] == "completed"
            assert doc_resp.json()["page_count"] == 1

            text_resp = client.get(f"/api/v1/documents/{doc_id}/text", headers=headers)
            assert text_resp.status_code == 200
            assert "INV-900" in text_resp.json()["pages"][0]["text"]

            stats_resp = client.get("/api/v1/jobs/stats", headers=headers)
            assert stats_resp.status_code == 200
            assert stats_resp.json()["completed"] == 1
