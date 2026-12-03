import { describe, expect, it } from "vitest";
import { compareExtractions } from "./ComparePage";
import type { ExtractionResult } from "../types";

function extraction(overrides: Partial<ExtractionResult> = {}): ExtractionResult {
  return {
    _id: "extraction-1",
    document_id: "document-1",
    version: 1,
    is_current: true,
    source: "ai",
    invoice_number: "INV-4",
    invoice_date: "2025-02-01",
    supplier_name: "Acme",
    customer_name: null,
    subtotal: "100.00",
    tax: "10.00",
    total: "110.00",
    currency: "USD",
    line_items: [{ description: "Service", quantity: "1", unit_price: "100.00", amount: "100.00" }],
    field_confidence: {},
    source_evidence: {},
    uncertain_fields: [],
    created_at: "2025-02-01T00:00:00Z",
    ...overrides,
  };
}

describe("compareExtractions", () => {
  it("treats equivalent numeric formats as matches and reports differing fields", () => {
    const rows = compareExtractions(
      extraction(),
      extraction({
        total: "110",
        invoice_number: "INV-5",
        line_items: [{ description: "Service", quantity: "1.00", unit_price: "100", amount: "100.00" }],
      })
    );

    expect(rows.find((row) => row.field === "Total")?.status).toBe("match");
    expect(rows.find((row) => row.field === "Invoice number")?.status).toBe("different");
    expect(rows.find((row) => row.field === "Line item 1")?.status).toBe("match");
  });

  it("marks fields absent from both extractions for manual review", () => {
    const rows = compareExtractions(extraction(), extraction());
    expect(rows.find((row) => row.field === "Customer")?.status).toBe("missing");
  });
});
