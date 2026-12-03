import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Any, Optional

from bson.decimal128 import Decimal128

from app.core.config import Settings, get_settings
from app.models.collections import CollectionName
from app.schemas.extraction import ExtractionPayload
from workers.extractors.normalizers import normalize_number

ISO_4217_CODES: set[str] = {
    "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
    "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
    "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNY",
    "COP", "CRC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD", "EGP",
    "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP", "GMD",
    "GNF", "GTQ", "GYD", "HKD", "HNL", "HRK", "HTG", "HUF", "IDR", "ILS",
    "INR", "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS", "KHR",
    "KMF", "KPW", "KRW", "KWD", "KYD", "KZT", "LAK", "LBP", "LKR", "LRD",
    "LSL", "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP", "MRU",
    "MUR", "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK",
    "NPR", "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG",
    "QAR", "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK",
    "SGD", "SHP", "SLE", "SOS", "SRD", "SSP", "STN", "SYP", "SZL", "THB",
    "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX",
    "USD", "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF", "XCD", "XOF",
    "XPF", "YER", "ZAR", "ZMW", "ZWL",
}

_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_INVOICE_KEY_CANDIDATES = {
    "invoice_no",
    "invoice_number",
    "inv_no",
    "invoice",
    "invoice_id",
    "bill_no",
    "bill_number",
    "document_no",
}
_TOTAL_KEY_CANDIDATES = {
    "total",
    "grand_total",
    "invoice_total",
    "net_total",
    "total_amount",
    "amount",
}


@dataclass
class ValidationFinding:
    rule_id: str
    severity: str  # "error" | "warning"
    field: str
    message: str
    expected: Optional[Any] = None
    actual: Optional[Any] = None


@dataclass
class CrossCheckContext:
    dup_hash_doc_id: Optional[str] = None
    other_extractions: list[dict[str, Any]] = field(default_factory=list)
    other_doc_types: dict[str, str] = field(default_factory=dict)
    sheet_rows: list[dict[str, Any]] = field(default_factory=list)


def fetch_cross_context_sync(
    *,
    db: Any,
    document_id: str,
    sha256: Optional[str],
    has_invoice_number: bool,
    is_spreadsheet: bool,
) -> CrossCheckContext:
    ctx = CrossCheckContext()
    if sha256:
        dup_doc = db[CollectionName.DOCUMENTS].find_one(
            {"sha256": sha256, "_id": {"$ne": document_id}}
        )
        if dup_doc is not None:
            ctx.dup_hash_doc_id = dup_doc["_id"]
    if has_invoice_number:
        ctx.other_extractions = list(
            db[CollectionName.EXTRACTIONS].find(
                {"is_current": True, "document_id": {"$ne": document_id}}
            )
        )
        for ext in ctx.other_extractions:
            odoc_id = ext["document_id"]
            if odoc_id not in ctx.other_doc_types:
                odoc = db[CollectionName.DOCUMENTS].find_one({"_id": odoc_id})
                ctx.other_doc_types[odoc_id] = (odoc or {}).get("file_type", "pdf")
        if not is_spreadsheet:
            ctx.sheet_rows = list(
                db[CollectionName.SPREADSHEET_ROWS].find(
                    {"document_id": {"$ne": document_id}}
                )
            )
    return ctx


async def fetch_cross_context_async(
    *,
    db: Any,
    document_id: str,
    sha256: Optional[str],
    has_invoice_number: bool,
    is_spreadsheet: bool,
) -> CrossCheckContext:
    ctx = CrossCheckContext()
    if sha256:
        dup_doc = await db[CollectionName.DOCUMENTS].find_one(
            {"sha256": sha256, "_id": {"$ne": document_id}}
        )
        if dup_doc is not None:
            ctx.dup_hash_doc_id = dup_doc["_id"]
    if has_invoice_number:
        ctx.other_extractions = [
            row
            async for row in db[CollectionName.EXTRACTIONS].find(
                {"is_current": True, "document_id": {"$ne": document_id}}
            )
        ]
        for ext in ctx.other_extractions:
            odoc_id = ext["document_id"]
            if odoc_id not in ctx.other_doc_types:
                odoc = await db[CollectionName.DOCUMENTS].find_one({"_id": odoc_id})
                ctx.other_doc_types[odoc_id] = (odoc or {}).get("file_type", "pdf")
        if not is_spreadsheet:
            ctx.sheet_rows = [
                row
                async for row in db[CollectionName.SPREADSHEET_ROWS].find(
                    {"document_id": {"$ne": document_id}}
                )
            ]
    return ctx


def to_decimal(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, Decimal128):
        return value.to_decimal()
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _norm_token(value: Optional[str]) -> str:
    if not value:
        return ""
    return _ALNUM_RE.sub("", value.lower())


def _within_tolerance(expected: Decimal, actual: Decimal) -> bool:
    tolerance = max(Decimal("0.01"), abs(expected) * Decimal("0.005"))
    return abs(expected - actual) <= tolerance


def _find_spreadsheet_field(row_data: dict[str, Any], candidates: set[str]) -> Any:
    lowered_map = {str(k).strip().lower(): v for k, v in row_data.items()}
    for cand in candidates:
        if cand in lowered_map and lowered_map[cand] is not None:
            return lowered_map[cand]
    return None


class ValidationEngine:
    """Rule-based validator implementing PRD rules V01-V11."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def validate(
        self,
        *,
        document_id: str,
        payload: ExtractionPayload,
        db: Any = None,
        cross_context: Optional[CrossCheckContext] = None,
        file_type: str = "pdf",
        sha256: Optional[str] = None,
        avg_ocr_confidence: Optional[float] = None,
        evidence_warnings: Optional[list[dict[str, Any]]] = None,
        today: Optional[date] = None,
    ) -> tuple[list[ValidationFinding], bool]:
        """
        Execute all rules V01-V11.
        Returns (findings, needs_review).
        """
        findings: list[ValidationFinding] = []
        ref_today = today or datetime.now(timezone.utc).date()

        # V01: Required fields missing
        for req_field in ("invoice_number", "invoice_date", "supplier_name", "total"):
            val = getattr(payload, req_field)
            if val is None or (isinstance(val, str) and not val.strip()):
                findings.append(
                    ValidationFinding(
                        rule_id="V01",
                        severity="error",
                        field=req_field,
                        message=f"Required field '{req_field}' is missing",
                        expected="non-null value",
                        actual=None,
                    )
                )

        # V02: Negative or abnormal numeric values
        for num_field in ("subtotal", "tax", "total"):
            num_val = getattr(payload, num_field)
            if num_val is not None:
                if not num_val.is_finite() or num_val < Decimal("0") or num_val > Decimal("1000000000000"):
                    findings.append(
                        ValidationFinding(
                            rule_id="V02",
                            severity="error",
                            field=num_field,
                            message=f"Field '{num_field}' has negative or abnormal numeric value",
                            expected=">= 0",
                            actual=str(num_val),
                        )
                    )

        for idx, item in enumerate(payload.line_items):
            for lf in ("quantity", "unit_price", "amount"):
                lval = getattr(item, lf)
                if lval is not None and (not lval.is_finite() or lval < Decimal("0")):
                    findings.append(
                        ValidationFinding(
                            rule_id="V02",
                            severity="error",
                            field=f"line_items[{idx}].{lf}",
                            message=f"Line item {idx + 1} '{lf}' cannot be negative",
                            expected=">= 0",
                            actual=str(lval),
                        )
                    )

        # V03: subtotal + tax ≈ total
        if payload.subtotal is not None and payload.total is not None:
            tax_val = payload.tax if payload.tax is not None else Decimal("0")
            expected_total = payload.subtotal + tax_val
            if not _within_tolerance(expected_total, payload.total):
                findings.append(
                    ValidationFinding(
                        rule_id="V03",
                        severity="error",
                        field="total",
                        message="subtotal + tax does not match total within tolerance",
                        expected=str(expected_total),
                        actual=str(payload.total),
                    )
                )

        # V04: sum(line_items.amount) ≈ subtotal
        item_amounts = [item.amount for item in payload.line_items if item.amount is not None]
        if item_amounts and payload.subtotal is not None:
            sum_amounts = sum(item_amounts, Decimal("0"))
            if not _within_tolerance(sum_amounts, payload.subtotal):
                findings.append(
                    ValidationFinding(
                        rule_id="V04",
                        severity="error",
                        field="subtotal",
                        message="Sum of line item amounts does not match subtotal",
                        expected=str(sum_amounts),
                        actual=str(payload.subtotal),
                    )
                )

        # V05: quantity * unit_price ≈ amount per line item
        for idx, item in enumerate(payload.line_items):
            if item.quantity is not None and item.unit_price is not None and item.amount is not None:
                expected_amt = item.quantity * item.unit_price
                if not _within_tolerance(expected_amt, item.amount):
                    findings.append(
                        ValidationFinding(
                            rule_id="V05",
                            severity="warning",
                            field=f"line_items[{idx}].amount",
                            message=f"Line item {idx + 1}: quantity * unit_price does not match amount",
                            expected=str(expected_amt),
                            actual=str(item.amount),
                        )
                    )

        # V07: Future or invalid date format
        if payload.invoice_date is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", payload.invoice_date):
                findings.append(
                    ValidationFinding(
                        rule_id="V07",
                        severity="warning",
                        field="invoice_date",
                        message="Invoice date is not in valid YYYY-MM-DD format",
                        expected="YYYY-MM-DD",
                        actual=payload.invoice_date,
                    )
                )
            else:
                try:
                    parsed_dt = datetime.strptime(payload.invoice_date, "%Y-%m-%d").date()
                    if parsed_dt > ref_today + timedelta(days=1):
                        findings.append(
                            ValidationFinding(
                                rule_id="V07",
                                severity="warning",
                                field="invoice_date",
                                message="Invoice date is in the future",
                                expected=f"<= {ref_today.isoformat()}",
                                actual=payload.invoice_date,
                            )
                        )
                except ValueError:
                    findings.append(
                        ValidationFinding(
                            rule_id="V07",
                            severity="warning",
                            field="invoice_date",
                            message="Invoice date is not a valid calendar date",
                            expected="valid calendar date",
                            actual=payload.invoice_date,
                        )
                    )

        # V08: Unknown or missing ISO-4217 currency
        if payload.currency is None or payload.currency.upper() not in ISO_4217_CODES:
            findings.append(
                ValidationFinding(
                    rule_id="V08",
                    severity="warning",
                    field="currency",
                    message="Currency is missing or not a recognized ISO-4217 code",
                    expected="ISO-4217 code (e.g., USD, BDT, EUR)",
                    actual=payload.currency,
                )
            )

        # V09: Low OCR confidence, low field confidence, or evidence guard triggers
        if avg_ocr_confidence is not None and avg_ocr_confidence < self.settings.OCR_CONFIDENCE_THRESHOLD:
            findings.append(
                ValidationFinding(
                    rule_id="V09",
                    severity="warning",
                    field="ocr_confidence",
                    message="Average OCR confidence is below threshold",
                    expected=f">= {self.settings.OCR_CONFIDENCE_THRESHOLD}",
                    actual=avg_ocr_confidence,
                )
            )

        low_conf_fields = [
            f
            for f in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
            if getattr(payload, f) is not None and payload.field_confidence.get(f, 1.0) < 0.70
        ]
        for lf in low_conf_fields:
            findings.append(
                ValidationFinding(
                    rule_id="V09",
                    severity="warning",
                    field=lf,
                    message=f"Extraction confidence for '{lf}' is low",
                    expected=">= 0.70",
                    actual=payload.field_confidence.get(lf),
                )
            )

        for ew in evidence_warnings or []:
            if ew.get("type") == "HALLUCINATION_GUARD_NULLIFIED":
                findings.append(
                    ValidationFinding(
                        rule_id="V09",
                        severity="warning",
                        field=str(ew.get("field", "unknown")),
                        message=str(ew.get("message", "Evidence verification failed")),
                        expected="verbatim quote in text",
                        actual="not found",
                    )
                )

        # DB-backed rules: V06 (duplicates), V10 (PDF<->PDF), V11 (PDF<->Excel)
        ctx = cross_context
        if ctx is None and db is not None:
            ctx = fetch_cross_context_sync(
                db=db,
                document_id=document_id,
                sha256=sha256,
                has_invoice_number=bool(_norm_token(payload.invoice_number)),
                is_spreadsheet=(file_type in {"xlsx", "xls", "csv"}),
            )
        if ctx is not None:
            self._check_cross_document_rules(
                ctx=ctx,
                payload=payload,
                file_type=file_type,
                sha256=sha256,
                findings=findings,
            )

        needs_review = any(f.severity == "error" for f in findings) or any(
            f.rule_id == "V09" for f in findings
        )
        return findings, needs_review

    def _check_cross_document_rules(
        self,
        *,
        ctx: CrossCheckContext,
        payload: ExtractionPayload,
        file_type: str,
        sha256: Optional[str],
        findings: list[ValidationFinding],
    ) -> None:
        # V06 (file hash check)
        if ctx.dup_hash_doc_id is not None:
            findings.append(
                ValidationFinding(
                    rule_id="V06",
                    severity="error",
                    field="sha256",
                    message=f"Duplicate file content matches document '{ctx.dup_hash_doc_id}'",
                    expected="unique sha256",
                    actual=sha256,
                )
            )

        norm_inv = _norm_token(payload.invoice_number)
        norm_sup = _norm_token(payload.supplier_name)

        if norm_inv:
            for other in ctx.other_extractions:
                other_doc_id = other["document_id"]
                other_inv = _norm_token(other.get("invoice_number"))
                other_sup = _norm_token(other.get("supplier_name"))

                if not other_inv or other_inv != norm_inv:
                    continue

                # V06: exact or fuzzy supplier + invoice match
                supplier_similarity = (
                    SequenceMatcher(None, norm_sup, other_sup).ratio()
                    if (norm_sup and other_sup)
                    else 0.0
                )
                if norm_sup and other_sup and (norm_sup == other_sup or supplier_similarity >= 0.88):
                    findings.append(
                        ValidationFinding(
                            rule_id="V06",
                            severity="error",
                            field="invoice_number",
                            message=f"Duplicate invoice detected against document '{other_doc_id}'",
                            expected="unique (supplier_name, invoice_number)",
                            actual=f"{payload.supplier_name} / {payload.invoice_number}",
                        )
                    )

                # V10: Cross-check PDF <-> PDF (same invoice_number, conflicting total)
                other_type = ctx.other_doc_types.get(other_doc_id, "pdf")
                if file_type == "pdf" and other_type == "pdf" and payload.total is not None:
                    other_total = to_decimal(other.get("total"))
                    if other_total is not None and not _within_tolerance(other_total, payload.total):
                        findings.append(
                            ValidationFinding(
                                rule_id="V10",
                                severity="error",
                                field="total",
                                message=(
                                    f"Cross-check conflict with PDF '{other_doc_id}': "
                                    f"same invoice_number '{payload.invoice_number}' has differing total"
                                ),
                                expected=str(other_total),
                                actual=str(payload.total),
                            )
                        )

            # V11: Cross-check PDF/Image <-> Excel/CSV records in spreadsheet_rows
            if file_type not in {"xlsx", "xls", "csv"} and payload.total is not None:
                for row in ctx.sheet_rows:
                    row_data = row.get("data") or {}
                    sheet_inv = _find_spreadsheet_field(row_data, _INVOICE_KEY_CANDIDATES)
                    if not sheet_inv or _norm_token(str(sheet_inv)) != norm_inv:
                        continue
                    sheet_total_raw = _find_spreadsheet_field(row_data, _TOTAL_KEY_CANDIDATES)
                    if sheet_total_raw is None:
                        continue
                    try:
                        sheet_total = normalize_number(sheet_total_raw)
                    except ValueError:
                        continue
                    if sheet_total is not None and not _within_tolerance(sheet_total, payload.total):
                        findings.append(
                            ValidationFinding(
                                rule_id="V11",
                                severity="error",
                                field="total",
                                message=(
                                    f"Cross-check conflict with spreadsheet '{row.get('document_id')}' "
                                    f"row {row.get('row_no')}: total mismatch for invoice '{payload.invoice_number}'"
                                ),
                                expected=str(sheet_total),
                                actual=str(payload.total),
                            )
                        )
