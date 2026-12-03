import { describe, expect, it } from "vitest";
import ExcelJS from "exceljs";
import { calculateInvoiceTotals, createInvoiceDraft } from "./calculations";
import {
  generateInvoiceDocx,
  generateInvoicePdf,
  generateInvoiceXlsx,
} from "./exporters";

function blobToArrayBuffer(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (reader.result instanceof ArrayBuffer) resolve(reader.result);
      else reject(new Error("Could not read the generated workbook."));
    };
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the generated workbook."));
    reader.readAsArrayBuffer(blob);
  });
}

describe("invoice exports", () => {
  it("creates downloadable PDF, Word, and Excel files from the same invoice", async () => {
    const invoice = createInvoiceDraft();
    invoice.business.name = "Northwind Supply";
    invoice.billTo.name = "Example Customer";
    invoice.items[0] = {
      ...invoice.items[0],
      sku: "NW-100",
      description: "Industrial equipment",
      unit: "each",
      orderedQuantity: "2",
      shippedQuantity: "2",
      unitPrice: "100.00",
    };
    invoice.taxRate = "6";
    invoice.shippingHandling = "10.00";
    const totals = calculateInvoiceTotals(invoice);

    const pdf = generateInvoicePdf(invoice, totals);
    const docx = await generateInvoiceDocx(invoice, totals);
    const xlsx = await generateInvoiceXlsx(invoice, totals);

    expect(pdf.type).toBe("application/pdf");
    expect(pdf.size).toBeGreaterThan(100);
    expect(docx.size).toBeGreaterThan(100);
    expect(xlsx.size).toBeGreaterThan(100);

    const workbook = new ExcelJS.Workbook();
    await workbook.xlsx.load(await blobToArrayBuffer(xlsx));
    const sheet = workbook.getWorksheet("Invoice");
    expect(sheet?.getCell("A1").value).toBe("INVOICE");
    expect(sheet?.getCell("G6").value).toBe(200);
    expect(sheet?.getCell("G11").value).toBe(222);
  });
});
