import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

# Map Bengali, Arabic-Indic, and Eastern Arabic-Indic digits to ASCII 0-9
_DIGIT_TRANS = str.maketrans(
    "০১২৩৪৫৬৭৮৯٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "012345678901234567890123456789",
)

_NULL_STRINGS = {"", "null", "none", "n/a", "na", "-", "--"}

_CURRENCY_TOKEN_RE = re.compile(
    r"(?:US\$|BDT|USD|EUR|GBP|INR|JPY|CAD|AUD|TK|TAKA|[$€£৳₹¥])",
    re.IGNORECASE,
)

_CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "৳": "BDT",
    "TK": "BDT",
    "TAKA": "BDT",
    "₹": "INR",
    "¥": "JPY",
}

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y.%m.%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%Y%m%d",
)


def translate_unicode_digits(text: str) -> str:
    return text.translate(_DIGIT_TRANS)


def _clean_nullable_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _NULL_STRINGS:
        return None
    return text


def normalize_number(value: Any) -> Optional[Decimal]:
    """
    Normalize numeric strings across US (1,250.00), European (1.250,00),
    Bengali (১,২৫০.০০), and accounting negative ((125.00)) formats to Decimal.
    Raises ValueError on non-numeric strings so schema validation/repair can catch them.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite Decimal value")
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        dec = Decimal(str(value))
        if not dec.is_finite():
            raise ValueError("Non-finite float value")
        return dec

    raw = _clean_nullable_str(value)
    if raw is None:
        return None

    text = translate_unicode_digits(raw).strip()
    is_negative = False
    if text.startswith("(") and text.endswith(")"):
        is_negative = True
        text = text[1:-1].strip()

    text = _CURRENCY_TOKEN_RE.sub("", text).strip()
    text = text.replace(" ", "").replace("\u00a0", "")

    if text.startswith("-"):
        is_negative = not is_negative
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]

    if not text or not re.fullmatch(r"[0-9.,]+", text):
        raise ValueError(f"Invalid numeric format: '{raw}'")

    if "," in text and "." in text:
        # Whichever separator appears last is the decimal mark
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        if text.count(",") > 1 or re.fullmatch(r"\d{1,3}(,\d{3})+", text):
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")

    try:
        result = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Unable to parse Decimal from '{raw}'") from exc

    if is_negative and result != 0:
        result = -result
    return result


def normalize_iso_date(value: Any) -> Optional[str]:
    """
    Normalize common invoice date strings (including Bengali digits and month names)
    to YYYY-MM-DD. Returns raw string if unparseable so V07 can flag invalid format.
    """
    raw = _clean_nullable_str(value)
    if raw is None:
        return None

    text = translate_unicode_digits(raw)
    # Handle ISO timestamp prefix like 2026-01-15T09:30:00Z
    if "T" in text and len(text) >= 10:
        candidate_prefix = text.split("T", 1)[0].strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate_prefix):
            text = candidate_prefix

    normalized_ws = re.sub(r"\s+", " ", text).strip()
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(normalized_ws, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue

    return normalized_ws


def normalize_currency(value: Any) -> Optional[str]:
    raw = _clean_nullable_str(value)
    if raw is None:
        return None
    upper = raw.strip().upper()
    if upper in _CURRENCY_SYMBOL_MAP:
        return _CURRENCY_SYMBOL_MAP[upper]
    return upper


def normalize_extraction_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize raw LLM JSON dict before strict ExtractionPayload validation."""
    data = dict(raw)
    for str_field in ("invoice_number", "supplier_name", "customer_name"):
        data[str_field] = _clean_nullable_str(data.get(str_field))

    data["invoice_date"] = normalize_iso_date(data.get("invoice_date"))
    data["currency"] = normalize_currency(data.get("currency"))

    for num_field in ("subtotal", "tax", "total"):
        data[num_field] = normalize_number(data.get(num_field))

    raw_items = data.get("line_items")
    if isinstance(raw_items, list):
        norm_items = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            norm_items.append(
                {
                    "description": _clean_nullable_str(item.get("description")),
                    "quantity": normalize_number(item.get("quantity")),
                    "unit_price": normalize_number(item.get("unit_price")),
                    "amount": normalize_number(item.get("amount")),
                }
            )
        data["line_items"] = norm_items
    elif raw_items is None:
        data["line_items"] = []

    return data
