import { describe, expect, it } from "vitest";
import {
  calculateInvoiceTotals,
  createInvoiceDraft,
  validateInvoice,
} from "./calculations";

describe("invoice calculations", () => {
  it("uses integer cents and matches the PRD example", () => {
    const invoice = createInvoiceDraft();
    invoice.items = [
      {
        ...invoice.items[0],
        id: "first",
        description: "Equipment",
        orderedQuantity: "1",
        shippedQuantity: "1",
        unitPrice: "1000.00",
      },
      {
        ...invoice.items[0],
        id: "second",
        description: "Accessories",
        orderedQuantity: "1",
        shippedQuantity: "1",
        unitPrice: "220.85",
      },
    ];
    invoice.taxRate = "6";
    invoice.shippingHandling = "45.00";

    const totals = calculateInvoiceTotals(invoice);
    expect(totals.subtotalCents).toBe(122085n);
    expect(totals.taxCents).toBe(7325n);
    expect(totals.shippingCents).toBe(4500n);
    expect(totals.totalCents).toBe(133910n);
  });

  it("bills shipped quantity and ignores empty rows", () => {
    const invoice = createInvoiceDraft();
    invoice.items = [
      {
        ...invoice.items[0],
        id: "partial",
        description: "Partially shipped",
        orderedQuantity: "10",
        shippedQuantity: "2",
        unitPrice: "5.00",
      },
      {
        ...invoice.items[0],
        id: "empty",
      },
    ];

    const totals = calculateInvoiceTotals(invoice);
    expect(totals.lineTotalsCents.partial).toBe(1000n);
    expect(totals.lineTotalsCents.empty).toBeNull();
    expect(totals.subtotalCents).toBe(1000n);
  });

  it("rejects negative values and invalid dates before export", () => {
    const invoice = createInvoiceDraft();
    invoice.items[0] = {
      ...invoice.items[0],
      description: "Invalid item",
      orderedQuantity: "1",
      shippedQuantity: "-1",
      unitPrice: "2.00",
    };
    invoice.invoiceDate = "2026-02-30";

    const errors = validateInvoice(invoice);
    expect(errors).toContain("Enter a valid invoice date.");
    expect(errors).toContain("Line 1 shipped quantity cannot be negative.");
  });
});
