import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import fitz
import mongomock
from bson.decimal128 import Decimal128
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models.collections import CollectionName, DocumentStatus, build_document_record, utc_now
from app.schemas.document import LLMConnectionResponse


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

    async def insert_many(self, *args, **kwargs):
        return self._coll.insert_many(*args, **kwargs)

    async def update_one(self, *args, **kwargs):
        return self._coll.update_one(*args, **kwargs)

    async def update_many(self, *args, **kwargs):
        return self._coll.update_many(*args, **kwargs)

    async def delete_many(self, *args, **kwargs):
        return self._coll.delete_many(*args, **kwargs)

    async def count_documents(self, *args, **kwargs):
        return self._coll.count_documents(*args, **kwargs)

    async def distinct(self, *args, **kwargs):
        return self._coll.distinct(*args, **kwargs)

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


def _setup_app(tmp_path: Path):
    sync_db = mongomock.MongoClient()["doc_intel_day4_api"]
    async_db = _AsyncDBWrapper(sync_db)

    sync_db[CollectionName.USERS].insert_one(
        {
            "email": "reviewer@docintel.local",
            "password_hash": hash_password("ReviewerPass123!"),
            "role": "reviewer",
        }
    )

    doc_rec = build_document_record(
        document_id="doc-rev-1",
        filename="inv.pdf",
        file_type="pdf",
        size_bytes=200,
        sha256="d" * 64,
        storage_path="doc-rev-1/inv.pdf",
        uploaded_by="reviewer@docintel.local",
        status=DocumentStatus.NEEDS_REVIEW.value,
    )
    doc_rec["current_extraction_id"] = "ext-v1"
    sync_db[CollectionName.DOCUMENTS].insert_one(doc_rec)

    sync_db[CollectionName.EXTRACTIONS].insert_one(
        {
            "_id": "ext-v1",
            "document_id": "doc-rev-1",
            "version": 1,
            "is_current": True,
            "source": "ai",
            "invoice_number": "INV-404",
            "invoice_date": "2026-01-15",
            "supplier_name": "Acme Ltd",
            "customer_name": "Care Guide",
            "subtotal": Decimal128("100.00"),
            "tax": Decimal128("10.00"),
            "total": Decimal128("125.00"),
            "currency": "USD",
            "line_items": [],
            "field_confidence": {"total": 0.92},
            "source_evidence": {"total": "page 1: 'Total 125.00'"},
            "uncertain_fields": [],
            "model_name": "qwen2.5:7b-instruct",
            "prompt_version": "extract_v1",
            "created_at": utc_now(),
        }
    )
    sync_db[CollectionName.VALIDATION_ERRORS].insert_one(
        {
            "document_id": "doc-rev-1",
            "extraction_id": "ext-v1",
            "rule_id": "V03",
            "severity": "error",
            "field": "total",
            "message": "subtotal + tax does not match total",
            "expected": "110.00",
            "actual": "125.00",
            "resolved": False,
            "created_at": utc_now(),
        }
    )

    test_settings = Settings(
        LOCAL_STORAGE_PATH=str(tmp_path / "uploads"),
        JWT_SECRET_KEY="day4-secret",
    )
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings
    return app, sync_db, async_db


def test_get_result_patch_correction_and_approve_flow(tmp_path: Path) -> None:
    app, sync_db, async_db = _setup_app(tmp_path)

    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.documents.get_async_db", return_value=async_db),
    ):
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "reviewer@docintel.local", "password": "ReviewerPass123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            res1 = client.get("/api/v1/documents/doc-rev-1/result", headers=headers)
            assert res1.status_code == 200
            assert res1.json()["extraction"]["version"] == 1
            assert res1.json()["validation_errors"][0]["rule_id"] == "V03"

            # Fix total to 110.00 -> V03 passes, version increments to 2, corrections logged
            patch_res = client.patch(
                "/api/v1/documents/doc-rev-1/result",
                headers=headers,
                json={"total": "110.00"},
            )
            assert patch_res.status_code == 200
            body = patch_res.json()
            assert body["status"] == "completed"
            assert body["extraction"]["version"] == 2
            assert body["extraction"]["source"] == "manual"
            assert body["extraction"]["total"] == "110.00"
            assert body["versions_count"] == 2
            assert len(body["corrections"]) == 1
            assert body["corrections"][0]["field"] == "total"
            assert body["corrections"][0]["old_value"] == "125.00"
            assert body["corrections"][0]["new_value"] == "110.00"

            # Approve endpoint
            approve_res = client.post(
                "/api/v1/documents/doc-rev-1/approve",
                headers=headers,
                json={"note": "Verified against PDF"},
            )
            assert approve_res.status_code == 200
            assert approve_res.json()["status"] == "completed"
            assert approve_res.json()["approved_by"] == "reviewer@docintel.local"

    old_v1 = sync_db[CollectionName.EXTRACTIONS].find_one({"_id": "ext-v1"})
    assert old_v1["is_current"] is False


def test_delete_document_removes_persisted_file_and_related_records(tmp_path: Path) -> None:
    app, sync_db, async_db = _setup_app(tmp_path)
    related_collections = (
        CollectionName.DOCUMENT_PAGES,
        CollectionName.PROCESSING_HISTORY,
        CollectionName.CHUNKS,
        CollectionName.SPREADSHEET_ROWS,
        CollectionName.DEAD_LETTER_JOBS,
    )
    for collection in related_collections:
        sync_db[collection].insert_one({"document_id": "doc-rev-1"})
    sync_db[CollectionName.CORRECTIONS].insert_one({"extraction_id": "ext-v1"})

    file_path = tmp_path / "uploads" / "doc-rev-1" / "inv.pdf"
    file_path.parent.mkdir(parents=True)
    file_path.write_bytes(b"document contents")

    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.documents.get_async_db", return_value=async_db),
    ):
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "reviewer@docintel.local", "password": "ReviewerPass123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            response = client.delete("/api/v1/documents/doc-rev-1", headers=headers)

    assert response.status_code == 204
    assert not file_path.exists()
    assert sync_db[CollectionName.DOCUMENTS].count_documents({"_id": "doc-rev-1"}) == 0
    assert sync_db[CollectionName.EXTRACTIONS].count_documents({"document_id": "doc-rev-1"}) == 0
    assert sync_db[CollectionName.VALIDATION_ERRORS].count_documents({"document_id": "doc-rev-1"}) == 0
    assert sync_db[CollectionName.CORRECTIONS].count_documents({"extraction_id": "ext-v1"}) == 0
    for collection in related_collections:
        assert sync_db[collection].count_documents({"document_id": "doc-rev-1"}) == 0


def test_download_extraction_report_returns_pdf(tmp_path: Path) -> None:
    app, sync_db, async_db = _setup_app(tmp_path)
    sync_db[CollectionName.EXTRACTIONS].update_one(
        {"_id": "ext-v1"},
        {"$set": {"line_items": [{"description": "Consulting", "quantity": "1", "unit_price": "100", "amount": "100"}]}},
    )
    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.documents.get_async_db", return_value=async_db),
    ):
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "reviewer@docintel.local", "password": "ReviewerPass123!"},
            ).json()["access_token"]
            response = client.get(
                "/api/v1/documents/doc-rev-1/report.pdf",
                headers={"Authorization": f"Bearer {token}"},
            )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].endswith(
        'filename="inv-extraction-report.pdf"'
    )
    assert response.content.startswith(b"%PDF")
    report = fitz.open(stream=response.content, filetype="pdf")
    assert "Consulting" in "\n".join(page.get_text() for page in report)
    report.close()


def test_admin_password_login_uses_configured_admin_account(tmp_path: Path) -> None:
    app, sync_db, async_db = _setup_app(tmp_path)
    sync_db[CollectionName.USERS].insert_one(
        {
            "email": "admin@docintel.local",
            "password_hash": hash_password("AdminPass123!"),
            "role": "admin",
        }
    )

    with patch("app.api.v1.auth.get_async_db", return_value=async_db):
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/admin-login",
                json={"password": "AdminPass123!"},
            )
            rejected = client.post(
                "/api/v1/auth/admin-login",
                json={"password": "incorrect"},
            )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert response.json()["email"] == "admin@docintel.local"
    assert rejected.status_code == 401


def test_gemini_connection_check_distinguishes_valid_invalid_and_unavailable_models() -> None:
    from app.api.v1.health import _check_google_ai_studio

    class FakeResponse:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self.is_success = 200 <= status_code < 300
            self.payload = payload

        def json(self) -> dict:
            return self.payload

    class FakeClient:
        def __init__(self, responses: list[FakeResponse]) -> None:
            self.responses = responses
            self.request: tuple[str, dict, dict] | None = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> bool:
            return False

        async def get(self, url: str, *, params: dict, headers: dict) -> FakeResponse:
            self.request = (url, params, headers)
            return self.responses.pop(0)

    fake_client = FakeClient(
        [
            FakeResponse(200, {"models": [{"name": "models/gemini-3-flash-preview"}]}),
            FakeResponse(200, {"models": []}),
            FakeResponse(400, {"error": {"message": "invalid key"}}),
            FakeResponse(
                403,
                {
                    "error": {
                        "status": "PERMISSION_DENIED",
                        "message": "The request was denied.",
                        "details": [{"reason": "API_KEY_INVALID"}],
                    }
                },
            ),
            FakeResponse(
                403,
                {
                    "error": {
                        "status": "PERMISSION_DENIED",
                        "message": "This API key is restricted from calling this service.",
                    }
                },
            ),
        ]
    )
    with patch("app.api.v1.health.httpx.AsyncClient", return_value=fake_client):
        connected = asyncio.run(
            _check_google_ai_studio("AIzaSyExampleValidLookingKey123", "gemini-3-flash-preview", "browser_key")
        )
        model_missing = asyncio.run(
            _check_google_ai_studio("AIzaSyExampleValidLookingKey123", "gemini-3-flash-preview", "browser_key")
        )
        invalid_key = asyncio.run(
            _check_google_ai_studio("AIzaSyExampleValidLookingKey123", "gemini-3-flash-preview", "browser_key")
        )
        invalid_key_403 = asyncio.run(
            _check_google_ai_studio("AIzaSyExampleValidLookingKey123", "gemini-3-flash-preview", "browser_key")
        )
        restricted_key = asyncio.run(
            _check_google_ai_studio("AIzaSyExampleValidLookingKey123", "gemini-3-flash-preview", "browser_key")
        )

    assert connected.status == "connected"
    assert connected.credential_valid is True
    assert model_missing.status == "model_unavailable"
    assert model_missing.credential_valid is True
    assert invalid_key.status == "invalid_key"
    assert invalid_key.credential_valid is False
    assert invalid_key_403.status == "invalid_key"
    assert invalid_key_403.credential_valid is False
    assert restricted_key.status == "permission_denied"
    assert restricted_key.credential_valid is None
    assert fake_client.request == (
        "https://generativelanguage.googleapis.com/v1beta/models",
        {"pageSize": 1000},
        {"x-goog-api-key": "AIzaSyExampleValidLookingKey123"},
    )


def test_runtime_connection_retrieves_configured_model_instead_of_relying_on_list() -> None:
    from app.api.v1.health import _check_runtime_llm

    requested_models: list[str] = []

    class FakeModels:
        async def retrieve(self, model: str) -> object:
            requested_models.append(model)
            return object()

    class FakeClient:
        models = FakeModels()

        async def close(self) -> None:
            return None

    settings = Settings(
        LLM_PROVIDER="openai_compatible",
        LLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/",
        LLM_API_KEY="test-key",
        LLM_MODEL="gemini-3.5-flash-lite",
    )
    with patch("app.api.v1.health.AsyncOpenAI", return_value=FakeClient()):
        result = asyncio.run(_check_runtime_llm(settings))

    assert requested_models == ["gemini-3.5-flash-lite"]
    assert result.status == "connected"
    assert result.credential_valid is True


def test_llm_connection_endpoint_checks_the_supplied_browser_key(tmp_path: Path) -> None:
    app, _, async_db = _setup_app(tmp_path)
    expected = LLMConnectionResponse(
        status="connected",
        provider="Google AI Studio",
        model="gemini-3-flash-preview",
        source="browser_key",
        latency_ms=27,
        credential_valid=True,
        message="Google accepted the key and the configured model is available.",
    )
    check_mock = AsyncMock(return_value=expected)

    with (
        patch("app.api.v1.auth.get_async_db", return_value=async_db),
        patch("app.api.v1.health._check_google_ai_studio", check_mock),
    ):
        with TestClient(app) as client:
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "reviewer@docintel.local", "password": "ReviewerPass123!"},
            ).json()["access_token"]
            response = client.post(
                "/api/v1/health/llm",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Gemini-Api-Key": "AIzaSyExampleValidLookingKey123",
                },
            )

    assert response.status_code == 200
    assert response.json()["status"] == "connected"
    check_mock.assert_awaited_once_with(
        "AIzaSyExampleValidLookingKey123",
        "gemini-3-flash-preview",
        "browser_key",
    )
