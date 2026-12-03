import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as apiClient from "../api/client";
import type {
  DocumentHistoryResponse,
  DocumentResultResponse,
  DocumentSummary,
  DocumentTextResponse,
} from "../types";
import { DocumentInspector } from "./DocumentInspector";

vi.mock("../api/client", () => ({
  approveDocument: vi.fn(),
  fetchAuthorizedFileUrl: vi.fn(),
  fetchDocument: vi.fn(),
  fetchDocumentHistory: vi.fn(),
  fetchDocumentPdfReport: vi.fn(),
  fetchDocumentResult: vi.fn(),
  fetchDocumentText: vi.fn(),
  patchDocumentResult: vi.fn(),
  reprocessDocument: vi.fn(),
}));

const documentSummary: DocumentSummary = {
  _id: "doc-1",
  filename: "invoice.jpg",
  file_type: "jpg",
  size_bytes: 100,
  sha256: "a".repeat(64),
  page_count: 1,
  pages_done: 1,
  progress: 100,
  status: "completed",
  current_stage: "approved",
  uploaded_by: "admin@example.com",
  created_at: "2026-12-03T00:00:00Z",
  updated_at: "2026-12-03T00:00:00Z",
  flag_count: 1,
};

const documentText: DocumentTextResponse = {
  document_id: "doc-1",
  page_count: 1,
  pages: [],
};

const documentHistory: DocumentHistoryResponse = {
  document_id: "doc-1",
  history: [],
};

function documentResult(resolved: boolean): DocumentResultResponse {
  return {
    document_id: "doc-1",
    status: "completed",
    extraction: {
      _id: "ext-1",
      document_id: "doc-1",
      version: 1,
      is_current: true,
      source: "ai",
      invoice_number: "INV-1",
      invoice_date: "2026-12-01",
      supplier_name: "Example Supplies",
      customer_name: null,
      subtotal: "100",
      tax: "10",
      total: "110",
      currency: "USD",
      line_items: [],
      field_confidence: {},
      source_evidence: {},
      uncertain_fields: [],
      created_at: "2026-12-03T00:00:00Z",
    },
    validation_errors: [
      {
        rule_id: "V04",
        severity: "error",
        field: "subtotal",
        message: "Sum of line item amounts does not match subtotal",
        expected: "90",
        actual: "100",
        resolved,
      },
    ],
    corrections: [],
    versions_count: 1,
  };
}

describe("DocumentInspector validation display", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.fetchDocument).mockResolvedValue(documentSummary);
    vi.mocked(apiClient.fetchDocumentResult).mockImplementation(async () => documentResult(true));
    vi.mocked(apiClient.fetchDocumentText).mockResolvedValue(documentText);
    vi.mocked(apiClient.fetchDocumentHistory).mockResolvedValue(documentHistory);
    vi.mocked(apiClient.fetchAuthorizedFileUrl).mockResolvedValue("");
  });

  it("labels resolved findings as resolved instead of showing an active error", async () => {
    render(<DocumentInspector documentId="doc-1" onDelete={async () => {}} />);

    const panel = await screen.findByRole("region", { name: "Validation checks" });
    expect(within(panel).getByText("0 open · 1 resolved")).toBeInTheDocument();
    expect(within(panel).getByText("Resolved")).toBeInTheDocument();
    expect(within(panel).queryByText("error", { exact: true })).not.toBeInTheDocument();
  });

  it("continues to label unresolved findings with their real severity", async () => {
    vi.mocked(apiClient.fetchDocumentResult).mockImplementation(async () => documentResult(false));

    render(<DocumentInspector documentId="doc-1" onDelete={async () => {}} />);

    const panel = await screen.findByRole("region", { name: "Validation checks" });
    expect(within(panel).getByText("1 open · 0 resolved")).toBeInTheDocument();
    expect(within(panel).getByText("error", { exact: true })).toBeInTheDocument();
  });
});
