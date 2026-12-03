import hashlib
import math
import re
from typing import Any, Optional

import numpy as np
from openai import OpenAI

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.collections import CollectionName

logger = get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_LOCAL_MODEL_CACHE: dict[str, Any] = {}


def _deterministic_hash_embedding(text: str, dimensions: int) -> list[float]:
    """
    Lightweight deterministic L2-normalized embedding fallback used when
    sentence-transformers is not installed in the current runtime.
    """
    vec = np.zeros(dimensions, dtype=np.float32)
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec.tolist()

    for idx, tok in enumerate(tokens):
        # Mix unigrams and adjacent bigrams for basic semantic overlap
        grams = [tok]
        if idx + 1 < len(tokens):
            grams.append(f"{tok}_{tokens[idx + 1]}")
        for gram in grams:
            digest = hashlib.sha256(gram.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "little") % dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec.tolist()


class EmbeddingService:
    """Generates embeddings using local sentence-transformers, OpenAI-compatible API, or fallback."""

    def __init__(self, settings: Settings | None = None, openai_client: Any = None) -> None:
        self.settings = settings or get_settings()
        self.openai_client = openai_client

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        provider = self.settings.EMBEDDING_PROVIDER.lower()
        if provider == "openai_compatible":
            client = self.openai_client or OpenAI(
                base_url=self.settings.EMBEDDING_BASE_URL,
                api_key=self.settings.EMBEDDING_API_KEY,
                timeout=self.settings.LLM_TIMEOUT_SECONDS,
            )
            resp = client.embeddings.create(
                model=self.settings.EMBEDDING_MODEL,
                input=texts,
            )
            return [list(item.embedding) for item in resp.data]

        # Local sentence-transformers
        try:
            if self.settings.EMBEDDING_MODEL not in _LOCAL_MODEL_CACHE:
                from sentence_transformers import SentenceTransformer

                _LOCAL_MODEL_CACHE[self.settings.EMBEDDING_MODEL] = SentenceTransformer(
                    self.settings.EMBEDDING_MODEL
                )
            model = _LOCAL_MODEL_CACHE[self.settings.EMBEDDING_MODEL]
            vectors = model.encode(texts, normalize_embeddings=True)
            return [v.tolist() for v in vectors]
        except Exception as exc:
            logger.warning(
                "Local sentence-transformers unavailable, using deterministic hash embedding fallback",
                extra={"extra_data": {"error": str(exc)}},
            )
            return [
                _deterministic_hash_embedding(t, self.settings.EMBEDDING_DIMENSIONS)
                for t in texts
            ]


def chunk_page_text(
    text: str,
    chunk_size: int = 800,
    overlap: int = 120,
) -> list[str]:
    """Split page text into overlapping chunks for semantic search."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    step = max(1, chunk_size - overlap)
    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_size)
        chunks.append(cleaned[start:end])
        if end >= len(cleaned):
            break
        start += step
    return chunks


def index_document_chunks_sync(
    *,
    document_id: str,
    db: Any,
    settings: Settings | None = None,
    embedder: Optional[EmbeddingService] = None,
) -> int:
    """Chunk all pages of a document, generate embeddings, and persist into `chunks`."""
    cfg = settings or get_settings()
    service = embedder or EmbeddingService(cfg)

    pages = list(
        db[CollectionName.DOCUMENT_PAGES]
        .find({"document_id": document_id})
        .sort("page_no", 1)
    )
    chunk_records: list[dict[str, Any]] = []
    texts_to_embed: list[str] = []

    for page in pages:
        page_no = page["page_no"]
        for chunk_idx, chunk_text in enumerate(chunk_page_text(page.get("text", ""))):
            chunk_records.append(
                {
                    "document_id": document_id,
                    "page_no": page_no,
                    "chunk_index": chunk_idx,
                    "chunk_text": chunk_text,
                }
            )
            texts_to_embed.append(chunk_text)

    db[CollectionName.CHUNKS].delete_many({"document_id": document_id})
    if not chunk_records:
        return 0

    embeddings = service.embed_texts(texts_to_embed)
    for rec, vec in zip(chunk_records, embeddings):
        rec["embedding"] = vec

    db[CollectionName.CHUNKS].insert_many(chunk_records)
    return len(chunk_records)


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0 or math.isnan(denom):
        return 0.0
    return float(np.dot(a, b) / denom)
