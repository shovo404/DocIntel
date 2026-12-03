# Master PRD — AI-Powered Document Intelligence System

**Version:** 1.0 | **Timeline:** 5 Days | **Owner:** Candidate (Care Guide Assessment)

## 1. Project Summary

### Problem
Companies receive thousands of documents daily (Invoices, Receipts, Scanned PDFs, Images, Excel, CSV). Employees manually transcribe data, reconcile totals, and cross-verify PDF-PDF and PDF-Excel records, which is slow and error-prone.

### Solution
A system that accepts multi-format document uploads, extracts text via digital parsing / OCR / spreadsheet parsing, extracts structured JSON using an LLM without hallucinating missing values, runs rule-based validation, flags suspicious records as `needs_review`, and makes everything searchable via API + Web UI.

### Goals
- **G1:** Support 7 formats: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV
- **G2:** Process ~1000-page PDFs without crashing (chunk/page-wise)
- **G3:** 9-field extraction + line items; never fabricate missing values (`null` when absent)
- **G4:** Rule-based validation + manual review flag
- **G5:** Async processing, status tracking, retry
- **G6:** Keyword + semantic + hybrid search
- **G7:** Reproducible evaluation report with measured metrics

### Non-Goals
ERP integration, multi-tenant billing, mobile app, high-accuracy handwriting recognition.

## 2. Users & Core Flow
- **Accountant / Data Entry:** Batch upload, view results, correct mistakes
- **Finance Reviewer:** Filter `needs_review` documents, inspect evidence, approve/correct
- **Admin:** Reprocess failed jobs, monitor system

**Core Flow:** Upload -> Queue -> Extract text/OCR -> AI Extraction -> Validation -> (`completed` / `needs_review`) -> Review & Correct -> Search.

## 3. Tech Stack
- **Backend:** FastAPI (Python)
- **Queue:** Celery + Redis
- **Database:** MongoDB 7+ (`mongodb/mongodb-atlas-local` for Atlas Search + Vector Search)
- **PDF Text:** PyMuPDF (`fitz`) / `pdfplumber`
- **OCR:** Tesseract (+ OpenCV preprocessing)
- **Spreadsheets:** `pandas` + `openpyxl` + `xlrd`
- **LLM:** OpenAI-compatible / Local LLM (Ollama / Gemini / OpenRouter) in JSON mode (`temperature = 0`)
- **Embeddings:** Local `sentence-transformers` (or OpenAI-compatible embeddings)
- **Frontend:** React + Vite + TypeScript
- **Storage:** Local volume (dev) / S3-compatible (prod)
- **Deploy:** Docker Compose

## 4. Pipeline States & Validation Rules
States: `uploaded` -> `queued` -> `extracting_text` -> `ai_extracting` -> `validating` -> `completed` | `needs_review` | `failed`

Validation Rules (`V01`–`V11`):
- `V01`: Required fields missing (`invoice_number`, `invoice_date`, `supplier_name`, `total`) -> `error`
- `V02`: Negative / non-numeric / abnormal amounts -> `error`
- `V03`: `subtotal + tax ≈ total` (tolerance `±0.01` or `0.5%`) -> `error`
- `V04`: `Σ line_item.amount ≈ subtotal` -> `error`
- `V05`: Per line: `quantity * unit_price ≈ amount` -> `warning`
- `V06`: Duplicate `(supplier_name + invoice_number)` or `sha256` or fuzzy match -> `error`
- `V07`: Future date or invalid date format -> `warning`
- `V08`: Unknown or missing ISO-4217 currency -> `warning`
- `V09`: Low OCR confidence or low field confidence -> `warning`
- `V10`: Cross-check PDF <-> PDF (same `invoice_number`, different `total`) -> `error`
- `V11`: Cross-check PDF <-> Excel record match -> `error`
