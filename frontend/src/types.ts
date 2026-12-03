export interface ErrorInfo {
  code: string;
  message: string;
  details?: unknown;
}

export interface DocumentSummary {
  _id: string;
  filename: string;
  file_type: string;
  size_bytes: number;
  sha256: string;
  page_count: number;
  pages_done: number;
  progress: number;
  status: string;
  current_stage: string;
  error?: ErrorInfo | null;
  uploaded_by: string;
  created_at: string;
  updated_at: string;
  supplier_name?: string | null;
  invoice_number?: string | null;
  total?: string | null;
  currency?: string | null;
  flag_count: number;
}

export interface DocumentListResponse {
  items: DocumentSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface UploadFileOutcome {
  filename: string;
  document_id?: string | null;
  file_type?: string | null;
  size_bytes?: number | null;
  sha256?: string | null;
  status: string;
  duplicate: boolean;
  error?: ErrorInfo | null;
}

export interface UploadResponse {
  uploaded: number;
  failed: number;
  items: UploadFileOutcome[];
}

export interface LineItem {
  description: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
}

export interface ExtractionResult {
  _id: string;
  document_id: string;
  version: number;
  is_current: boolean;
  source: string;
  invoice_number: string | null;
  invoice_date: string | null;
  supplier_name: string | null;
  customer_name: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  currency: string | null;
  line_items: LineItem[];
  field_confidence: Record<string, number>;
  source_evidence: Record<string, string>;
  uncertain_fields: string[];
  model_name?: string | null;
  prompt_version?: string | null;
  created_at: string;
}

export interface ValidationErrorItem {
  rule_id: string;
  severity: "error" | "warning" | string;
  field: string;
  message: string;
  expected?: unknown;
  actual?: unknown;
  resolved: boolean;
  created_at?: string;
}

export interface CorrectionRecord {
  extraction_id: string;
  field: string;
  old_value: unknown;
  new_value: unknown;
  corrected_by: string;
  created_at: string;
}

export interface DocumentResultResponse {
  document_id: string;
  status: string;
  extraction: ExtractionResult | null;
  validation_errors: ValidationErrorItem[];
  corrections: CorrectionRecord[];
  versions_count: number;
}

export interface DocumentPageText {
  page_no: number;
  text: string;
  ocr_used: boolean;
  ocr_confidence?: number | null;
  needs_ocr: boolean;
}

export interface DocumentTextResponse {
  document_id: string;
  page_count: number;
  pages: DocumentPageText[];
}

export interface DocumentHistoryResponse {
  document_id: string;
  history: ProcessingHistoryItem[];
}

export interface ProcessingHistoryItem {
  stage: string;
  status: string;
  started_at: string;
  finished_at: string;
  duration_ms: number;
  attempt: number;
  error?: unknown;
  metadata: Record<string, unknown>;
}

export interface ApproveResponse {
  document_id: string;
  status: string;
  approved_by: string;
  note?: string | null;
}

export interface JobStats {
  total: number;
  queued: number;
  processing: number;
  completed: number;
  needs_review: number;
  failed: number;
}

export interface LLMConnectionResponse {
  status:
    | "connected"
    | "model_unavailable"
    | "invalid_key"
    | "permission_denied"
    | "rate_limited"
    | "unreachable"
    | "not_configured"
    | "error";
  provider: string;
  model: string;
  source: "browser_key" | "runtime";
  latency_ms: number | null;
  credential_valid: boolean | null;
  message: string;
}

export interface SearchItem {
  document_id: string;
  filename: string;
  file_type: string;
  status: string;
  page_no: number;
  snippet: string;
  score: number;
  matched_modes: string[];
  supplier_name?: string | null;
  invoice_number?: string | null;
  invoice_date?: string | null;
  total?: string | null;
  currency?: string | null;
}

export interface SearchResponse {
  query: string;
  mode: "keyword" | "semantic" | "hybrid";
  total: number;
  page: number;
  page_size: number;
  items: SearchItem[];
}
