import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import mongomock
from bson.decimal128 import Decimal128

from app.core.config import Settings
from app.models.collections import CollectionName, DocumentStatus, build_document_record
from app.schemas.extraction import ExtractionPayload, LineItemSchema
from workers.tasks import ai_extract_and_validate_sync
from workers.validators.rules import ValidationEngine


def _clean_payload() -> ExtractionPayload:
    return ExtractionPayload(
        invoice_number="INV-2026-01",
        invoice_date="2026-01-15",
        supplier_name="Acme Supplies Ltd",
        customer_name="Care Guide",
        subtotal=Decimal("100.00"),
        tax=Decimal("15.00"),
        total=Decimal("115.00"),
        currency="USD",
        line_items=[
            LineItemSchema(
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            )
        ],
        field_confidence={
            "invoice_number": 0.98,
            "invoice_date": 0.98,
            "supplier_name": 0.98,
            "customer_name": 0.95,
            "subtotal": 0.97,
            "tax": 0.97,
            "total": 0.99,
            "currency": 0.99,
        },
        source_evidence={"total": "page 1: 'Total 115.00'"},
        uncertain_fields=[],
    )


def test_validation_clean_invoice_passes_all_rules() -> None:
    engine = ValidationEngine(Settings())
    findings, needs_review = engine.validate(
        document_id="doc-clean",
        payload=_clean_payload(),
        today=date(2026, 2, 1),
    )
    assert findings == []
    assert needs_review is False


def test_validation_rules_v01_to_v09() -> None:
    engine = ValidationEngine(Settings(OCR_CONFIDENCE_THRESHOLD=70.0))
    bad = ExtractionPayload(
        invoice_number=None,  # V01
        invoice_date="2099-05-01",  # V07 future date
        supplier_name="Bad Corp",
        subtotal=Decimal("100.00"),
        tax=Decimal("-5.00"),  # V02 negative + V03 subtotal+tax != total
        total=Decimal("150.00"),
        currency="ZZZ",  # V08 unknown ISO-4217
        line_items=[
            LineItemSchema(
                description="Item 1",
                quantity=Decimal("2"),
                unit_price=Decimal("40.00"),  # V05 2*40=80 != 90
                amount=Decimal("90.00"),  # V04 sum 90 != subtotal 100
            )
        ],
        field_confidence={"supplier_name": 0.55, "total": 0.95},  # V09 low field conf
    )

    findings, needs_review = engine.validate(
        document_id="doc-bad",
        payload=bad,
        avg_ocr_confidence=55.0,  # V09 low OCR conf
        today=date(2026, 2, 1),
    )
    rule_ids = {f.rule_id for f in findings}
    assert {"V01", "V02", "V03", "V04", "V05", "V07", "V08", "V09"}.issubset(rule_ids)
    assert needs_review is True


def test_validation_rules_v06_v10_v11_cross_document() -> None:
    db = mongomock.MongoClient()["doc_intel_val_cross"]

    # Existing PDF with same invoice_number, fuzzy supplier match, different total
    db[CollectionName.DOCUMENTS].insert_one(
        build_document_record(
            document_id="doc-pdf-1",
            filename="inv1.pdf",
            file_type="pdf",
            size_bytes=100,
            sha256="1" * 64,
            storage_path="doc-pdf-1/inv1.pdf",
            uploaded_by="admin@docintel.local",
        )
    )
    db[CollectionName.EXTRACTIONS].insert_one(
        {
            "_id": "ext-1",
            "document_id": "doc-pdf-1",
            "version": 1,
            "is_current": True,
            "invoice_number": "INV-900",
            "supplier_name": "Acme Supplies Limited",
            "total": Decimal128("115.00"),
        }
    )

    # Uploaded Excel ledger row with conflicting total for INV-900
    db[CollectionName.SPREADSHEET_ROWS].insert_one(
        {
            "document_id": "doc-xlsx-1",
            "sheet_name": "Ledger",
            "row_no": 2,
            "data": {"invoice_no": "INV-900", "total": "120.00"},
        }
    )

    candidate = _clean_payload()
    candidate.invoice_number = "INV-900"
    candidate.supplier_name = "Acme Supplies Ltd"  # fuzzy match
    candidate.total = Decimal("130.00")
    candidate.subtotal = Decimal("115.00")

    engine = ValidationEngine(Settings())
    findings, needs_review = engine.validate(
        document_id="doc-pdf-2",
        payload=candidate,
        db=db,
        file_type="pdf",
        sha256="1" * 64,  # also duplicate sha256
        today=date(2026, 2, 1),
    )

    rule_ids = {f.rule_id for f in findings}
    assert "V06" in rule_ids
    assert "V10" in rule_ids
    assert "V11" in rule_ids
    assert needs_review is True


def test_ai_extract_and_validate_sync_persists_decimal128_and_flags_needs_review() -> None:
    db = mongomock.MongoClient()["doc_intel_day3_e2e"]
    db[CollectionName.DOCUMENTS].insert_one(
        build_document_record(
            document_id="doc-e2e",
            filename="invoice.pdf",
            file_type="pdf",
            size_bytes=500,
            sha256="9" * 64,
            storage_path="doc-e2e/invoice.pdf",
            uploaded_by="admin@docintel.local",
        )
    )
    db[CollectionName.DOCUMENT_PAGES].insert_one(
        {
            "document_id": "doc-e2e",
            "page_no": 1,
            "text": "Beta Corp\nINV-777\n2026-01-10\nSubtotal 100.00\nTax 10.00\nTotal 125.00 USD",
            "ocr_used": False,
            "ocr_confidence": None,
        }
    )

    # Intentional math mismatch (100 + 10 != 125) -> V03 error -> needs_review
    llm_json = json.dumps(
        {
            "invoice_number": "INV-777",
            "invoice_date": "2026-01-10",
            "supplier_name": "Beta Corp",
            "customer_name": None,
            "subtotal": "100.00",
            "tax": "10.00",
            "total": "125.00",
            "currency": "USD",
            "line_items": [],
            "field_confidence": {
                "invoice_number": 0.99,
                "invoice_date": 0.99,
                "supplier_name": 0.99,
                "subtotal": 0.98,
                "tax": 0.98,
                "total": 0.99,
                "currency": 0.99,
            },
            "source_evidence": {
                "invoice_number": "page 1: 'INV-777'",
                "invoice_date": "page 1: '2026-01-10'",
                "supplier_name": "page 1: 'Beta Corp'",
                "subtotal": "page 1: 'Subtotal 100.00'",
                "tax": "page 1: 'Tax 10.00'",
                "total": "page 1: 'Total 125.00 USD'",
                "currency": "page 1: 'Total 125.00 USD'",
            },
            "uncertain_fields": ["customer_name"],
        }
    )
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=llm_json))]
                )
            )
        )
    )

    result = ai_extract_and_validate_sync(
        document_id="doc-e2e",
        db=db,
        settings=Settings(LLM_MODEL="qwen2.5:7b-instruct"),
        llm_client=fake_client,
    )

    assert result["status"] == DocumentStatus.NEEDS_REVIEW.value
    assert result["needs_review"] is True

    doc = db[CollectionName.DOCUMENTS].find_one({"_id": "doc-e2e"})
    assert doc["status"] == DocumentStatus.NEEDS_REVIEW.value

    ext = db[CollectionName.EXTRACTIONS].find_one({"document_id": "doc-e2e", "is_current": True})
    assert isinstance(ext["total"], Decimal128)
    assert isinstance(ext["subtotal"], Decimal128)
    assert ext["prompt_version"] == "extract_v1"

    errs = list(db[CollectionName.VALIDATION_ERRORS].find({"document_id": "doc-e2e"}))
    assert any(e["rule_id"] == "V03" and e["severity"] == "error" for e in errs)

    stages = [h["stage"] for h in db[CollectionName.PROCESSING_HISTORY].find({"document_id": "doc-e2e"})]
    assert DocumentStatus.AI_EXTRACTING.value in stages
    assert DocumentStatus.VALIDATING.value in stages
