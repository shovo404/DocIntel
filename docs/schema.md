# Database Schema & Indexes

![Database Schema Diagram](./schema.svg)

## Entity-Relationship Overview

```mermaid
erDiagram
    DOCUMENTS ||--o{ DOCUMENT_PAGES : "has pages"
    DOCUMENTS ||--o{ EXTRACTIONS : "has versions"
    DOCUMENTS ||--o{ CHUNKS : "has embeddings"
    DOCUMENTS ||--o{ SPREADSHEET_ROWS : "has rows"
    DOCUMENTS ||--o{ PROCESSING_HISTORY : "logs stages"
    DOCUMENTS ||--o{ VALIDATION_ERRORS : "flags issues"
    EXTRACTIONS ||--o{ VALIDATION_ERRORS : "validated by"
    EXTRACTIONS ||--o{ CORRECTIONS : "audited by"
```

## Indexes Summary (`backend/db/indexes.py`)
- `documents.sha256` — Unique index for upload deduplication and duplicate detection (`V06`)
- `documents.status`, `documents.created_at` — Dashboard filtering & sorting
- `document_pages.(document_id, page_no)` — Unique compound index for idempotent page upserts
- `document_pages.text` — MongoDB text index + Atlas Search index (`pages_text_search`)
- `extractions.(supplier_name, invoice_number)` — Compound index for duplicate & `V10` cross-check queries
- `extractions.(document_id, is_current)` — Partial unique index where `is_current: true`
- `chunks.embedding` — Atlas Vector Search cosine index (`chunks_vector_index`)
- `users.email` — Unique index for authentication
