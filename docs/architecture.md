# System Architecture

![Architecture Diagram](./architecture.svg)

## Pipeline Flow

```mermaid
flowchart LR
    UI["React + Vite + TS UI"] -->|HTTPS + JWT| API["FastAPI (/api/v1)"]
    API -->|Metadata & Search| DB[("MongoDB 7+ Atlas Local")]
    API -->|Original Files| FS["Storage Volume (Local / S3)"]
    API -->|Dispatch| R[("Redis Broker")]
    R -->|ocr_queue| W1["Celery OCR Worker"]
    R -->|ai_queue| W2["Celery AI Worker"]
    W1 -->|25-page PDF / OpenCV+Tesseract / XLSX-CSV + Embeddings| DB
    W2 -->|LLM temp=0 + Repair + Evidence Guard + Rules V01-V11| DB
    W2 -->|JSON Mode| LLM["OpenAI-Compatible LLM"]
```

## Key Design Choices
1. **1,000-Page Memory Safety:** `DigitalPDFExtractor` streams pages in 25-page batches and stores each page as a separate `document_pages` document to avoid MongoDB's 16MB document limit.
2. **Queue Separation:** CPU-bound OCR/parsing runs on `ocr_queue`, while I/O-bound LLM calls and validation run on `ai_queue` with independent horizontal scaling.
3. **Zero-Hallucination Extraction:** `extract_v1.txt` + `verify_evidence()` cross-checks quoted snippets and values against extracted page text, nullifying fabricated values.
4. **Hybrid Search with Graceful Fallback:** Uses Atlas `$search` + `$vectorSearch` when available and automatically falls back to MongoDB `$text`/regex and NumPy cosine similarity, fused with Reciprocal Rank Fusion (RRF).
