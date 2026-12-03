import re
from typing import Any, Optional

from bson.decimal128 import Decimal128
from pymongo.errors import OperationFailure

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_mongo_value
from app.models.collections import CollectionName
from app.services.embedding_service import EmbeddingService, cosine_similarity

logger = get_logger(__name__)


def _decimal128_to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, Decimal128):
        return float(val.to_decimal())
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _make_snippet(text: str, query: str, max_len: int = 240) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_len:
        return cleaned
    lowered = cleaned.lower()
    terms = [t for t in query.lower().split() if len(t) >= 2]
    pos = -1
    for term in terms:
        pos = lowered.find(term)
        if pos != -1:
            break
    if pos == -1:
        return cleaned[:max_len] + "..."
    start = max(0, pos - 60)
    end = min(len(cleaned), start + max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(cleaned) else ""
    return f"{prefix}{cleaned[start:end]}{suffix}"


async def _resolve_filtered_doc_ids(
    *,
    db: Any,
    supplier: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    amount_min: Optional[float] = None,
    amount_max: Optional[float] = None,
    status: Optional[str] = None,
    currency: Optional[str] = None,
) -> Optional[set[str]]:
    """
    Resolve the set of document_ids matching structured metadata filters.
    Returns None when no metadata filters are active.
    """
    has_doc_filter = bool(status)
    has_ext_filter = any(
        x is not None and x != ""
        for x in (supplier, date_from, date_to, amount_min, amount_max, currency)
    )
    if not has_doc_filter and not has_ext_filter:
        return None

    candidate_ids: Optional[set[str]] = None

    if has_doc_filter:
        safe_status = sanitize_mongo_value(status)
        doc_ids = {
            doc["_id"]
            async for doc in db[CollectionName.DOCUMENTS].find(
                {"status": safe_status}, {"_id": 1}
            )
        }
        candidate_ids = doc_ids

    if has_ext_filter:
        ext_query: dict[str, Any] = {"is_current": True}
        if supplier:
            safe_sup = re.escape(sanitize_mongo_value(supplier))
            ext_query["supplier_name"] = {"$regex": safe_sup, "$options": "i"}
        if currency:
            ext_query["currency"] = sanitize_mongo_value(currency).upper()
        if date_from or date_to:
            date_filter: dict[str, Any] = {}
            if date_from:
                date_filter["$gte"] = sanitize_mongo_value(date_from)
            if date_to:
                date_filter["$lte"] = sanitize_mongo_value(date_to)
            ext_query["invoice_date"] = date_filter

        matched_ext_ids: set[str] = set()
        async for ext in db[CollectionName.EXTRACTIONS].find(ext_query):
            total_val = _decimal128_to_float(ext.get("total"))
            if amount_min is not None and (total_val is None or total_val < amount_min):
                continue
            if amount_max is not None and (total_val is None or total_val > amount_max):
                continue
            matched_ext_ids.add(ext["document_id"])

        candidate_ids = (
            matched_ext_ids
            if candidate_ids is None
            else candidate_ids.intersection(matched_ext_ids)
        )

    return candidate_ids


async def _keyword_search_candidates(
    *,
    db: Any,
    query: str,
    allowed_doc_ids: Optional[set[str]],
    limit: int = 50,
) -> list[dict[str, Any]]:
    """
    Keyword search on document_pages.
    Uses Atlas Search ($search) first, falling back to MongoDB $text or escaped regex.
    """
    if allowed_doc_ids is not None and len(allowed_doc_ids) == 0:
        return []

    hits: list[dict[str, Any]] = []

    # 1. Try Atlas Search ($search)
    try:
        search_stage: dict[str, Any] = {
            "$search": {
                "index": "pages_text_search",
                "text": {"query": query, "path": "text"},
            }
        }
        pipeline: list[dict[str, Any]] = [search_stage]
        if allowed_doc_ids is not None:
            pipeline.append({"$match": {"document_id": {"$in": list(allowed_doc_ids)}}})
        pipeline.append(
            {
                "$project": {
                    "document_id": 1,
                    "page_no": 1,
                    "text": 1,
                    "score": {"$meta": "searchScore"},
                }
            }
        )
        pipeline.append({"$limit": limit * 3})
        async for row in db[CollectionName.DOCUMENT_PAGES].aggregate(pipeline):
            hits.append(row)
    except Exception:
        hits = []

    # 2. Fallback: MongoDB $text search
    if not hits:
        try:
            text_query: dict[str, Any] = {"$text": {"$search": query}}
            if allowed_doc_ids is not None:
                text_query["document_id"] = {"$in": list(allowed_doc_ids)}
            cursor = (
                db[CollectionName.DOCUMENT_PAGES]
                .find(text_query, {"score": {"$meta": "textScore"}})
                .sort([("score", {"$meta": "textScore"})])
                .limit(limit * 3)
            )
            async for row in cursor:
                hits.append(row)
        except Exception:
            hits = []

    # 3. Fallback: escaped case-insensitive regex (works everywhere including mongomock)
    if not hits:
        terms = [re.escape(t) for t in query.strip().split() if t]
        if terms:
            pattern = "|".join(terms)
            regex_query: dict[str, Any] = {
                "text": {"$regex": pattern, "$options": "i"}
            }
            if allowed_doc_ids is not None:
                regex_query["document_id"] = {"$in": list(allowed_doc_ids)}
            async for row in db[CollectionName.DOCUMENT_PAGES].find(regex_query).limit(limit * 3):
                text_lower = row.get("text", "").lower()
                term_hits = sum(text_lower.count(t.lower()) for t in query.strip().split() if t)
                hits.append(
                    {
                        "document_id": row["document_id"],
                        "page_no": row["page_no"],
                        "text": row.get("text", ""),
                        "score": float(max(1, term_hits)),
                    }
                )
            hits.sort(key=lambda item: item["score"], reverse=True)

    # Deduplicate to highest-scoring page per document
    best_by_doc: dict[str, dict[str, Any]] = {}
    for row in hits:
        doc_id = row["document_id"]
        score = float(row.get("score", 1.0))
        if doc_id not in best_by_doc or score > best_by_doc[doc_id]["score"]:
            best_by_doc[doc_id] = {
                "document_id": doc_id,
                "page_no": row["page_no"],
                "snippet": _make_snippet(row.get("text", ""), query),
                "score": score,
                "matched_modes": ["keyword"],
            }

    ranked = sorted(best_by_doc.values(), key=lambda x: x["score"], reverse=True)
    return ranked[:limit]


async def _semantic_search_candidates(
    *,
    db: Any,
    query: str,
    allowed_doc_ids: Optional[set[str]],
    settings: Settings,
    embedder: Optional[EmbeddingService] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """
    Semantic vector search on chunks.
    Uses Atlas $vectorSearch first, falling back to numpy cosine similarity.
    """
    if allowed_doc_ids is not None and len(allowed_doc_ids) == 0:
        return []

    emb_service = embedder or EmbeddingService(settings)
    query_vec = emb_service.embed_texts([query])[0]
    hits: list[dict[str, Any]] = []

    # 1. Try Atlas $vectorSearch
    try:
        vs_stage: dict[str, Any] = {
            "index": "chunks_vector_index",
            "path": "embedding",
            "queryVector": query_vec,
            "numCandidates": max(100, limit * 4),
            "limit": limit * 3,
        }
        if allowed_doc_ids is not None:
            vs_stage["filter"] = {"document_id": {"$in": list(allowed_doc_ids)}}

        pipeline = [
            {"$vectorSearch": vs_stage},
            {
                "$project": {
                    "document_id": 1,
                    "page_no": 1,
                    "chunk_text": 1,
                    "score": {"$meta": "vectorSearchScore"},
                }
            },
        ]
        async for row in db[CollectionName.CHUNKS].aggregate(pipeline):
            hits.append(row)
    except (OperationFailure, Exception):
        hits = []

    # 2. Fallback: cosine similarity in Python/NumPy
    if not hits:
        chunk_query: dict[str, Any] = {}
        if allowed_doc_ids is not None:
            chunk_query["document_id"] = {"$in": list(allowed_doc_ids)}
        async for row in db[CollectionName.CHUNKS].find(chunk_query):
            vec = row.get("embedding") or []
            sim = cosine_similarity(query_vec, vec)
            if sim > 0.0:
                hits.append(
                    {
                        "document_id": row["document_id"],
                        "page_no": row["page_no"],
                        "chunk_text": row.get("chunk_text", ""),
                        "score": sim,
                    }
                )
        hits.sort(key=lambda x: x["score"], reverse=True)

    best_by_doc: dict[str, dict[str, Any]] = {}
    for row in hits:
        doc_id = row["document_id"]
        score = float(row.get("score", 0.0))
        if doc_id not in best_by_doc or score > best_by_doc[doc_id]["score"]:
            best_by_doc[doc_id] = {
                "document_id": doc_id,
                "page_no": row["page_no"],
                "snippet": _make_snippet(row.get("chunk_text", ""), query),
                "score": round(score, 6),
                "matched_modes": ["semantic"],
            }

    ranked = sorted(best_by_doc.values(), key=lambda x: x["score"], reverse=True)
    return ranked[:limit]


def fuse_rrf(
    keyword_hits: list[dict[str, Any]],
    semantic_hits: list[dict[str, Any]],
    k: int = 60,
) -> list[dict[str, Any]]:
    """Reciprocal Rank Fusion (RRF) combining keyword and semantic ranked lists."""
    fused: dict[str, dict[str, Any]] = {}

    for rank, hit in enumerate(keyword_hits, start=1):
        doc_id = hit["document_id"]
        entry = fused.setdefault(
            doc_id,
            {
                "document_id": doc_id,
                "page_no": hit["page_no"],
                "snippet": hit["snippet"],
                "score": 0.0,
                "matched_modes": [],
            },
        )
        entry["score"] += 1.0 / (k + rank)
        if "keyword" not in entry["matched_modes"]:
            entry["matched_modes"].append("keyword")

    for rank, hit in enumerate(semantic_hits, start=1):
        doc_id = hit["document_id"]
        if doc_id not in fused:
            fused[doc_id] = {
                "document_id": doc_id,
                "page_no": hit["page_no"],
                "snippet": hit["snippet"],
                "score": 0.0,
                "matched_modes": [],
            }
        entry = fused[doc_id]
        entry["score"] += 1.0 / (k + rank)
        if "semantic" not in entry["matched_modes"]:
            entry["matched_modes"].append("semantic")

    for item in fused.values():
        item["score"] = round(item["score"], 6)

    return sorted(fused.values(), key=lambda x: x["score"], reverse=True)


async def execute_search(
    *,
    db: Any,
    query: str,
    mode: str = "hybrid",
    supplier: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    amount_min: Optional[float] = None,
    amount_max: Optional[float] = None,
    status: Optional[str] = None,
    currency: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    settings: Settings | None = None,
    embedder: Optional[EmbeddingService] = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    safe_q = sanitize_mongo_value(query)
    allowed_doc_ids = await _resolve_filtered_doc_ids(
        db=db,
        supplier=supplier,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        status=status,
        currency=currency,
    )

    if mode == "keyword":
        ranked = await _keyword_search_candidates(
            db=db, query=safe_q, allowed_doc_ids=allowed_doc_ids
        )
    elif mode == "semantic":
        ranked = await _semantic_search_candidates(
            db=db, query=safe_q, allowed_doc_ids=allowed_doc_ids, settings=cfg, embedder=embedder
        )
    else:
        kw_hits = await _keyword_search_candidates(
            db=db, query=safe_q, allowed_doc_ids=allowed_doc_ids
        )
        sem_hits = await _semantic_search_candidates(
            db=db, query=safe_q, allowed_doc_ids=allowed_doc_ids, settings=cfg, embedder=embedder
        )
        ranked = fuse_rrf(kw_hits, sem_hits)

    total = len(ranked)
    start = (page - 1) * page_size
    page_slice = ranked[start : start + page_size]

    # Enrich results with document & current extraction summary
    enriched: list[dict[str, Any]] = []
    for item in page_slice:
        doc_id = item["document_id"]
        doc = await db[CollectionName.DOCUMENTS].find_one({"_id": doc_id})
        ext = await db[CollectionName.EXTRACTIONS].find_one(
            {"document_id": doc_id, "is_current": True}
        )
        enriched.append(
            {
                "document_id": doc_id,
                "filename": (doc or {}).get("filename", ""),
                "file_type": (doc or {}).get("file_type", ""),
                "status": (doc or {}).get("status", ""),
                "page_no": item["page_no"],
                "snippet": item["snippet"],
                "score": item["score"],
                "matched_modes": item["matched_modes"],
                "supplier_name": (ext or {}).get("supplier_name"),
                "invoice_number": (ext or {}).get("invoice_number"),
                "invoice_date": (ext or {}).get("invoice_date"),
                "total": str(ext["total"].to_decimal()) if (ext and ext.get("total") is not None) else None,
                "currency": (ext or {}).get("currency"),
            }
        )

    return {
        "query": safe_q,
        "mode": mode,
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": enriched,
    }
