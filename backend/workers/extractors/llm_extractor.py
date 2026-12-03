import json
import re
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.schemas.extraction import ExtractionPayload, LineItemSchema
from workers.extractors.normalizers import normalize_extraction_dict, translate_unicode_digits

logger = get_logger(__name__)

PROMPT_VERSION = "extract_v1"
PROMPT_FILE = Path(__file__).resolve().parents[2] / "prompts" / f"{PROMPT_VERSION}.txt"

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)
_PAGE_PREFIX_RE = re.compile(r"^page\s+\d+\s*:\s*", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")

_SCALAR_EVIDENCE_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)


def load_system_prompt(prompt_path: Path = PROMPT_FILE) -> str:
    return prompt_path.read_text(encoding="utf-8")


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    # Extract outermost JSON object if extra prose slipped in
    if not cleaned.startswith("{"):
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return cleaned


def _normalize_search_text(text: str) -> str:
    ascii_text = translate_unicode_digits(text).lower()
    return _WHITESPACE_RE.sub(" ", ascii_text).strip()


def _extract_quote_from_evidence(evidence: str) -> str:
    stripped = _PAGE_PREFIX_RE.sub("", evidence.strip())
    if (stripped.startswith("'") and stripped.endswith("'")) or (
        stripped.startswith('"') and stripped.endswith('"')
    ):
        stripped = stripped[1:-1]
    return stripped.strip()


def _value_variants(field: str, value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, Decimal):
        variants = {str(value), f"{value:.2f}", f"{value:,.2f}"}
        if value == value.to_integral_value():
            int_val = int(value)
            variants.add(str(int_val))
            variants.add(f"{int_val:,}")
        return [v.lower() for v in variants]
    if field == "invoice_date" and isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        yyyy, mm, dd = value.split("-")
        return [
            value,
            f"{dd}/{mm}/{yyyy}",
            f"{dd}-{mm}-{yyyy}",
            f"{mm}/{dd}/{yyyy}",
            f"{int(dd)}/{int(mm)}/{yyyy}",
            f"{yyyy}/{mm}/{dd}",
            dd,
        ]
    return [_normalize_search_text(str(value))]


def verify_evidence(
    payload: ExtractionPayload,
    pages_text: list[tuple[int, str]],
) -> tuple[ExtractionPayload, list[dict[str, Any]]]:
    """
    Hallucination guard (FR2.4): verifies source_evidence quotes and extracted values
    against actual extracted document text. Nullifies unverified fabricated scalar fields.
    """
    full_corpus = _normalize_search_text("\n".join(text for _, text in pages_text))
    compact_corpus = full_corpus.replace(",", "").replace(" ", "")
    warnings: list[dict[str, Any]] = []

    data = payload.model_copy(deep=True)
    uncertain = set(data.uncertain_fields)

    for field in _SCALAR_EVIDENCE_FIELDS:
        val = getattr(data, field)
        if val is None:
            continue

        evidence_raw = data.source_evidence.get(field, "")
        quote = _normalize_search_text(_extract_quote_from_evidence(evidence_raw)) if evidence_raw else ""

        quote_matched = bool(quote and (quote in full_corpus or quote.replace(",", "") in full_corpus))
        val_variants = _value_variants(field, val)
        value_matched = any(
            v in full_corpus or v.replace(",", "").replace(" ", "") in compact_corpus
            for v in val_variants
        )

        if quote_matched:
            continue

        if value_matched:
            # Value exists in text, though quote didn't match verbatim -> keep with capped confidence
            prev_conf = data.field_confidence.get(field, 0.7)
            data.field_confidence[field] = min(prev_conf, 0.65)
            # Only warn when the model actually supplied a quote that failed to match;
            # a missing quote is expected for fields it did not provide evidence for.
            if evidence_raw:
                warnings.append(
                    {
                        "field": field,
                        "type": "EVIDENCE_QUOTE_MISMATCH",
                        "message": "Quoted evidence snippet was not found verbatim, though value appears in text",
                    }
                )
        else:
            # Neither quote nor value exists in document text -> neutralize potential hallucination
            setattr(data, field, None)
            data.field_confidence[field] = 0.0
            data.source_evidence.pop(field, None)
            uncertain.add(field)
            warnings.append(
                {
                    "field": field,
                    "type": "HALLUCINATION_GUARD_NULLIFIED",
                    "message": f"Field '{field}' value '{val}' and its evidence were not found in source text",
                }
            )

    data.uncertain_fields = sorted(uncertain)
    return data, warnings


def chunk_pages(pages_text: list[tuple[int, str]], max_chars: int = 12000) -> list[list[tuple[int, str]]]:
    """Group pages into character-bounded chunks for long documents."""
    if not pages_text:
        return []
    chunks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    current_len = 0

    for page_no, text in pages_text:
        page_block = f"[Page {page_no}]\n{text}\n"
        block_len = len(page_block)
        if current and current_len + block_len > max_chars:
            chunks.append(current)
            current = []
            current_len = 0
        current.append((page_no, text))
        current_len += block_len

    if current:
        chunks.append(current)
    return chunks


def merge_chunk_extractions(results: list[ExtractionPayload]) -> ExtractionPayload:
    """Merge multi-chunk ExtractionPayloads conservatively without inventing values."""
    if not results:
        return ExtractionPayload()
    if len(results) == 1:
        return results[0]

    merged = results[0].model_copy(deep=True)
    seen_items: set[tuple[Any, ...]] = {
        (item.description, item.quantity, item.unit_price, item.amount)
        for item in merged.line_items
    }

    for chunk in results[1:]:
        for field in _SCALAR_EVIDENCE_FIELDS:
            cur_val = getattr(merged, field)
            new_val = getattr(chunk, field)
            cur_conf = merged.field_confidence.get(field, 0.0)
            new_conf = chunk.field_confidence.get(field, 0.0)
            if cur_val is None and new_val is not None:
                setattr(merged, field, new_val)
                merged.field_confidence[field] = new_conf
                if field in chunk.source_evidence:
                    merged.source_evidence[field] = chunk.source_evidence[field]
            elif cur_val is not None and new_val is not None and new_conf > cur_conf:
                setattr(merged, field, new_val)
                merged.field_confidence[field] = new_conf
                if field in chunk.source_evidence:
                    merged.source_evidence[field] = chunk.source_evidence[field]

        for item in chunk.line_items:
            sig = (item.description, item.quantity, item.unit_price, item.amount)
            if sig not in seen_items:
                seen_items.add(sig)
                merged.line_items.append(item)

    merged_uncertain = set(merged.uncertain_fields)
    for chunk in results[1:]:
        merged_uncertain.update(chunk.uncertain_fields)
    # Remove fields from uncertain_fields if resolved confidently in another chunk
    for field in _SCALAR_EVIDENCE_FIELDS:
        if getattr(merged, field) is not None and merged.field_confidence.get(field, 0.0) >= 0.7:
            merged_uncertain.discard(field)
    merged.uncertain_fields = sorted(merged_uncertain)
    return merged


class LLMExtractor:
    """OpenAI-compatible LLM extractor with temperature=0, repair retries, chunking, and evidence guard."""

    _semaphore_lock = threading.Lock()
    _semaphores: dict[int, threading.BoundedSemaphore] = {}

    def __init__(
        self,
        settings: Settings | None = None,
        client: Any = None,
        system_prompt: Optional[str] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.system_prompt = system_prompt or load_system_prompt()
        self.client = client or OpenAI(
            base_url=self.settings.LLM_BASE_URL,
            api_key=self.settings.LLM_API_KEY,
            timeout=self.settings.LLM_TIMEOUT_SECONDS,
        )

    @classmethod
    def _get_semaphore(cls, max_concurrency: int) -> threading.BoundedSemaphore:
        limit = max(1, max_concurrency)
        with cls._semaphore_lock:
            if limit not in cls._semaphores:
                cls._semaphores[limit] = threading.BoundedSemaphore(limit)
            return cls._semaphores[limit]

    def _call_llm(self, messages: list[dict[str, str]]) -> str:
        sem = self._get_semaphore(self.settings.LLM_MAX_CONCURRENCY)
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                with sem:
                    try:
                        response = self.client.chat.completions.create(
                            model=self.settings.LLM_MODEL,
                            temperature=self.settings.LLM_TEMPERATURE,
                            response_format={"type": "json_object"},
                            messages=messages,
                        )
                    except Exception as rf_exc:
                        # Fallback for local OpenAI-compatible servers that don't support response_format
                        if "response_format" in str(rf_exc).lower():
                            response = self.client.chat.completions.create(
                                model=self.settings.LLM_MODEL,
                                temperature=self.settings.LLM_TEMPERATURE,
                                messages=messages,
                            )
                        else:
                            raise
                    return response.choices[0].message.content or "{}"
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                if attempt == max_attempts - 1:
                    raise
                sleep_s = 2 ** attempt
                logger.warning(
                    "LLM transient error, retrying",
                    extra={"extra_data": {"attempt": attempt + 1, "sleep_s": sleep_s, "error": str(exc)}},
                )
                time.sleep(sleep_s)
        return "{}"

    def _extract_chunk_with_repair(
        self,
        chunk_text: str,
        max_repair_retries: int = 2,
    ) -> ExtractionPayload:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": self.system_prompt},
            {
                "role": "user",
                "content": f"Extract invoice fields from the document text below.\n<DOCUMENT_TEXT>\n{chunk_text}\n</DOCUMENT_TEXT>",
            },
        ]

        last_error: Optional[Exception] = None
        for attempt in range(max_repair_retries + 1):
            raw_output = self._call_llm(messages)
            try:
                json_str = _strip_json_fences(raw_output)
                parsed = json.loads(json_str)
                if not isinstance(parsed, dict):
                    raise ValueError("Top-level JSON output must be an object")
                normalized = normalize_extraction_dict(parsed)
                return ExtractionPayload.model_validate(normalized)
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                if attempt >= max_repair_retries:
                    break
                messages.append({"role": "assistant", "content": raw_output})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous JSON output was invalid ({exc}). "
                            "Repair it and return ONLY valid JSON matching the exact schema. "
                            "Use null for missing or uncertain fields."
                        ),
                    }
                )

        raise ValueError(f"LLM failed to produce valid extraction JSON after repair retries: {last_error}")

    def extract_from_pages(
        self,
        pages_text: list[tuple[int, str]],
        max_chars_per_chunk: int = 12000,
    ) -> tuple[ExtractionPayload, list[dict[str, Any]]]:
        chunks = chunk_pages(pages_text, max_chars=max_chars_per_chunk)
        if not chunks:
            return ExtractionPayload(uncertain_fields=list(_SCALAR_EVIDENCE_FIELDS)), []

        chunk_payloads: list[ExtractionPayload] = []
        for chunk in chunks:
            formatted = "\n\n".join(f"[Page {page_no}]\n{text}" for page_no, text in chunk)
            chunk_payloads.append(self._extract_chunk_with_repair(formatted))

        merged = merge_chunk_extractions(chunk_payloads)
        return verify_evidence(merged, pages_text)
