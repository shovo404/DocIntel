import ExcelJS from "exceljs";
import { Document, Packer, Paragraph, TextRun } from "docx";
import { jsPDF } from "jspdf";
import autoTable from "jspdf-autotable";
import {
  centsToNumber,
  formatCurrency,
  parseMoneyCents,
} from "./calculations";
import type { InvoiceData, InvoiceTotals } from "./types";

const PDF_MARGIN = 42;
const PDF_LINE_HEIGHT = 13;

function displayDate(value: string): string {
  if (!value) return "";
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
}

function partyLines(invoice: InvoiceData["business"]): string[] {
  return [
    invoice.name,
    invoice.attention ? `Attn: ${invoice.attention}` : "",
    invoice.address,
    [invoice.city, invoice.state, invoice.zip].filter(Boolean).join(", "),
    invoice.phone,
    invoice.email,
  ].filter(Boolean);
}

function optionalLines(values: Array<[string, string]>): string[] {
  return values.filter(([, value]) => value.trim()).map(([label, value]) => `${label}: ${value}`);
}

function addPdfSection(
  doc: jsPDF,
  title: string,
  lines: string[],
  startY: number,
): number {
  if (!lines.length) return startY;

  const pageHeight = doc.internal.pageSize.getHeight();
  const maxWidth = doc.internal.pageSize.getWidth() - PDF_MARGIN * 2;
  const wrapped = lines.flatMap((line) => doc.splitTextToSize(line, maxWidth));
  let y = startY;
  if (y + (wrapped.length + 2) * PDF_LINE_HEIGHT > pageHeight - PDF_MARGIN) {
    doc.addPage();
    y = PDF_MARGIN;
  }

  doc.setFont("helvetica", "bold");
  doc.setFontSize(10);
  doc.text(title, PDF_MARGIN, y);
  y += PDF_LINE_HEIGHT;
  doc.setFont("helvetica", "normal");
  doc.setFontSize(9);

  for (const line of wrapped) {
    if (y > pageHeight - PDF_MARGIN) {
      doc.addPage();
      y = PDF_MARGIN;
    }
    doc.text(line, PDF_MARGIN, y);
    y += PDF_LINE_HEIGHT;
  }
  return y + 7;
}

export function generateInvoicePdf(invoice: InvoiceData, totals: InvoiceTotals): Blob {
  const doc = new jsPDF({ unit: "pt", format: "a4" });
  const pageWidth = doc.internal.pageSize.getWidth();
  const pageHeight = doc.internal.pageSize.getHeight();
  const rightEdge = pageWidth - PDF_MARGIN;

  doc.setFont("helvetica", "bold");
  doc.setFontSize(22);
  doc.setTextColor(15, 23, 42);
  doc.text("INVOICE", PDF_MARGIN, 48);
  doc.setFontSize(14);
  doc.text(invoice.business.name || "Business", PDF_MARGIN, 72);
  doc.setFont("helvetica", "normal");
  doc.setFontSize(9);
  doc.setTextColor(71, 85, 105);
  let businessY = 88;
  for (const line of partyLines(invoice.business).slice(1)) {
    const wrapped = doc.splitTextToSize(line, pageWidth * 0.43);
    doc.text(wrapped, PDF_MARGIN, businessY);
    businessY += wrapped.length * 11;
  }

  doc.setFont("helvetica", "bold");
  doc.setFontSize(9);
  doc.setTextColor(15, 23, 42);
  const meta = [
    ["Invoice no.", invoice.invoiceNumber],
    ["Invoice date", displayDate(invoice.invoiceDate)],
    ["Due date", displayDate(invoice.dueDate)],
    ["Customer no.", invoice.customerNumber],
    ["Customer PO", invoice.customerPoNumber],
  ].filter(([, value]) => value);
  let metaY = 48;
  for (const [label, value] of meta) {
    doc.text(`${label}:`, pageWidth * 0.59, metaY);
    doc.setFont("helvetica", "normal");
    doc.text(String(value), rightEdge, metaY, { align: "right" });
    doc.setFont("helvetica", "bold");
    metaY += 14;
  }

  let y = Math.max(150, businessY + 10, metaY + 8);
  const billToLines = partyLines(invoice.billTo);
  const shipToLines = partyLines(invoice.shipTo);
  const blockWidth = (pageWidth - PDF_MARGIN * 2 - 24) / 2;
  for (const [title, lines, x] of [
    ["BILL TO", billToLines, PDF_MARGIN],
    ["SHIP TO", shipToLines, PDF_MARGIN + blockWidth + 24],
  ] as const) {
    doc.setFont("helvetica", "bold");
    doc.setFontSize(9);
    doc.setTextColor(37, 99, 235);
    doc.text(title, x, y);
    doc.setFont("helvetica", "normal");
    doc.setFontSize(9);
    doc.setTextColor(51, 65, 85);
    let blockY = y + 13;
    for (const line of lines) {
      const wrapped = doc.splitTextToSize(line, blockWidth);
      doc.text(wrapped, x, blockY);
      blockY += wrapped.length * 11;
    }
  }
  y += Math.max(billToLines.length, shipToLines.length, 2) * 12 + 30;

  const items = invoice.items.filter((item) =>
    [item.sku, item.description, item.unit, item.orderedQuantity, item.shippedQuantity, item.unitPrice]
      .some((value) => value.trim()),
  );
  autoTable(doc, {
    startY: y,
    margin: { left: PDF_MARGIN, right: PDF_MARGIN },
    head: [["SKU", "Description", "Unit", "Ordered", "Shipped", "Unit price", "Line total"]],
    body: items.map((item) => {
      const lineTotal = totals.lineTotalsCents[item.id];
      return [
        item.sku,
        item.description,
        item.unit,
        item.orderedQuantity,
        item.shippedQuantity,
        formatCurrency(parseMoneyCents(item.unitPrice) ?? 0n, invoice.currency),
        lineTotal === null || lineTotal === undefined ? "—" : formatCurrency(lineTotal, invoice.currency),
      ];
    }),
    styles: { font: "helvetica", fontSize: 8, cellPadding: 4, overflow: "linebreak" },
    headStyles: { fillColor: [30, 41, 59], textColor: [255, 255, 255] },
    alternateRowStyles: { fillColor: [248, 250, 252] },
    columnStyles: {
      0: { cellWidth: 48 },
      1: { cellWidth: "auto" },
      2: { cellWidth: 35 },
      3: { cellWidth: 48, halign: "right" },
      4: { cellWidth: 48, halign: "right" },
      5: { cellWidth: 64, halign: "right" },
      6: { cellWidth: 64, halign: "right" },
    },
    didDrawPage: ({ pageNumber }) => {
      doc.setFont("helvetica", "normal");
      doc.setFontSize(8);
      doc.setTextColor(100, 116, 139);
      doc.text(`Page ${pageNumber}`, rightEdge, pageHeight - 18, { align: "right" });
    },
  });

  const lastTable = doc as jsPDF & { lastAutoTable?: { finalY: number } };
  y = (lastTable.lastAutoTable?.finalY ?? y) + 18;
  const totalsLines = [
    `Subtotal: ${formatCurrency(totals.subtotalCents, invoice.currency)}`,
    `Sales tax (${invoice.taxRate || "0"}%): ${formatCurrency(totals.taxCents, invoice.currency)}`,
    `Shipping & handling: ${formatCurrency(totals.shippingCents, invoice.currency)}`,
    `TOTAL DUE: ${formatCurrency(totals.totalCents, invoice.currency)}`,
  ];
  const totalsHeight = totalsLines.length * 17;
  if (y + totalsHeight > pageHeight - PDF_MARGIN) {
    doc.addPage();
    y = PDF_MARGIN;
  }
  doc.setFontSize(10);
  doc.setTextColor(15, 23, 42);
  totalsLines.forEach((line, index) => {
    doc.setFont("helvetica", index === totalsLines.length - 1 ? "bold" : "normal");
    doc.text(line, rightEdge, y + index * 17, { align: "right" });
  });
  y += totalsHeight + 20;

  const shipping = optionalLines([
    ["Ship date", displayDate(invoice.shipping.shipDate)],
    ["Carrier", invoice.shipping.carrier],
    ["Tracking number", invoice.shipping.trackingNumber],
    ["Sales order", invoice.shipping.salesOrderNumber],
  ]);
  y = addPdfSection(doc, "Shipping details", shipping, y);
  const payment = optionalLines([
    ["Terms", invoice.payment.terms],
    ["ACH / bank instructions", invoice.payment.achInstructions],
    ["Bank", invoice.payment.bankName],
    ["Account details", invoice.payment.bankAccount],
    ["Mail checks to", invoice.payment.checkAddress],
    ["Questions", invoice.payment.contactEmail],
  ]);
  y = addPdfSection(doc, "Payment information", payment, y);

  const backorders = invoice.backorders.flatMap((item) => {
    if (![item.sku, item.quantity, item.expectedShipDate, item.description, item.notes].some((value) => value.trim())) {
      return [];
    }
    return [
      `${[item.sku, item.description].filter(Boolean).join(" — ")} · Quantity: ${item.quantity || "—"} · Expected: ${displayDate(item.expectedShipDate) || "—"}`,
      item.notes,
    ].filter(Boolean);
  });
  y = addPdfSection(doc, "Backorders", backorders, y);
  y = addPdfSection(doc, "Returns", optionalLines([
    ["Policy", invoice.returns.policy],
    ["Return deadline", displayDate(invoice.returns.deadline)],
    ["Conditions", invoice.returns.conditions],
    ["Instructions", invoice.returns.instructions],
  ]), y);
  addPdfSection(doc, "Notes", [invoice.footerNotes].filter(Boolean), y);

  return doc.output("blob");
}

function docParagraph(text: string, bold = false): Paragraph {
  return new Paragraph({ children: [new TextRun({ text, bold })], spacing: { after: 100 } });
}

export async function generateInvoiceDocx(invoice: InvoiceData, totals: InvoiceTotals): Promise<Blob> {
  const children: Paragraph[] = [
    new Paragraph({
      children: [new TextRun({ text: "INVOICE", bold: true, size: 36, color: "1E293B" })],
      spacing: { after: 240 },
    }),
    new Paragraph({
      children: [new TextRun({ text: invoice.business.name || "Business", bold: true, size: 26 })],
      spacing: { after: 100 },
    }),
    ...partyLines(invoice.business).slice(1).map((line) => docParagraph(line)),
    docParagraph(`Invoice no.: ${invoice.invoiceNumber}`, true),
    docParagraph(`Invoice date: ${displayDate(invoice.invoiceDate)}    Due date: ${displayDate(invoice.dueDate)}`),
    invoice.customerNumber ? docParagraph(`Customer no.: ${invoice.customerNumber}`) : new Paragraph({ text: "" }),
    invoice.customerPoNumber ? docParagraph(`Customer PO: ${invoice.customerPoNumber}`) : new Paragraph({ text: "" }),
    docParagraph("BILL TO", true),
    ...partyLines(invoice.billTo).map((line) => docParagraph(line)),
    docParagraph("SHIP TO", true),
    ...partyLines(invoice.shipTo).map((line) => docParagraph(line)),
    docParagraph("PRODUCTS", true),
    docParagraph("SKU | Description | Unit | Ordered | Shipped | Unit price | Line total"),
  ];

  for (const item of invoice.items) {
    if (![item.sku, item.description, item.unit, item.orderedQuantity, item.shippedQuantity, item.unitPrice].some((value) => value.trim())) continue;
    const lineTotal = totals.lineTotalsCents[item.id];
    const unitPriceCents = parseMoneyCents(item.unitPrice) ?? 0n;
    children.push(docParagraph([
      item.sku,
      item.description,
      item.unit,
      item.orderedQuantity,
      item.shippedQuantity,
      formatCurrency(unitPriceCents, invoice.currency),
      lineTotal === null || lineTotal === undefined ? "—" : formatCurrency(lineTotal, invoice.currency),
    ].join(" | ")));
  }

  children.push(
    docParagraph(`Subtotal: ${formatCurrency(totals.subtotalCents, invoice.currency)}`),
    docParagraph(`Sales tax (${invoice.taxRate || "0"}%): ${formatCurrency(totals.taxCents, invoice.currency)}`),
    docParagraph(`Shipping & handling: ${formatCurrency(totals.shippingCents, invoice.currency)}`),
    docParagraph(`TOTAL DUE: ${formatCurrency(totals.totalCents, invoice.currency)}`, true),
  );

  const sections: Array<[string, string[]]> = [
    ["Shipping details", optionalLines([
      ["Ship date", displayDate(invoice.shipping.shipDate)],
      ["Carrier", invoice.shipping.carrier],
      ["Tracking number", invoice.shipping.trackingNumber],
      ["Sales order", invoice.shipping.salesOrderNumber],
    ])],
    ["Payment information", optionalLines([
      ["Terms", invoice.payment.terms],
      ["ACH / bank instructions", invoice.payment.achInstructions],
      ["Bank", invoice.payment.bankName],
      ["Account details", invoice.payment.bankAccount],
      ["Mail checks to", invoice.payment.checkAddress],
      ["Questions", invoice.payment.contactEmail],
    ])],
    ["Backorders", invoice.backorders.flatMap((item) => {
      if (![item.sku, item.quantity, item.expectedShipDate, item.description, item.notes].some((value) => value.trim())) return [];
      return [
        `${[item.sku, item.description].filter(Boolean).join(" — ")} · Qty: ${item.quantity || "—"} · Expected: ${displayDate(item.expectedShipDate) || "—"}`,
        item.notes,
      ].filter(Boolean);
    })],
    ["Returns", optionalLines([
      ["Policy", invoice.returns.policy],
      ["Deadline", displayDate(invoice.returns.deadline)],
      ["Conditions", invoice.returns.conditions],
      ["Instructions", invoice.returns.instructions],
    ])],
    ["Notes", [invoice.footerNotes].filter(Boolean)],
  ];

  for (const [title, lines] of sections) {
    if (!lines.length) continue;
    children.push(docParagraph(title.toUpperCase(), true), ...lines.map((line) => docParagraph(line)));
  }

  const document = new Document({
    sections: [{
      properties: {},
      children,
    }],
  });
  return Packer.toBlob(document);
}

export async function generateInvoiceXlsx(invoice: InvoiceData, totals: InvoiceTotals): Promise<Blob> {
  const workbook = new ExcelJS.Workbook();
  workbook.creator = "DocIntel";
  workbook.subject = `Invoice ${invoice.invoiceNumber}`;
  const sheet = workbook.addWorksheet("Invoice", { views: [{ state: "frozen", ySplit: 5 }] });
  sheet.columns = [
    { header: "SKU", key: "sku", width: 18 },
    { header: "Description", key: "description", width: 42 },
    { header: "Unit", key: "unit", width: 12 },
    { header: "Ordered", key: "ordered", width: 14 },
    { header: "Shipped", key: "shipped", width: 14 },
    { header: "Unit price", key: "unitPrice", width: 18 },
    { header: "Line total", key: "lineTotal", width: 18 },
  ];
  sheet.mergeCells("A1:G1");
  sheet.getCell("A1").value = "INVOICE";
  sheet.getCell("A1").font = { bold: true, size: 20, color: { argb: "FF1E293B" } };
  sheet.mergeCells("A2:G2");
  sheet.getCell("A2").value = invoice.business.name || "Business";
  sheet.getCell("A2").font = { bold: true, size: 14 };
  sheet.getCell("A3").value = `Invoice no.: ${invoice.invoiceNumber}`;
  sheet.getCell("C3").value = `Date: ${displayDate(invoice.invoiceDate)}`;
  sheet.getCell("E3").value = `Due: ${displayDate(invoice.dueDate)}`;
  sheet.getCell("A4").value = `Bill to: ${partyLines(invoice.billTo).join(", ")}`;
  sheet.getCell("E4").value = `Ship to: ${partyLines(invoice.shipTo).join(", ")}`;

  const headerRow = sheet.addRow(["SKU", "Description", "Unit", "Ordered", "Shipped", `Unit price (${invoice.currency})`, `Line total (${invoice.currency})`]);
  headerRow.font = { bold: true, color: { argb: "FFFFFFFF" } };
  headerRow.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF1E293B" } };
  const items = invoice.items.filter((item) =>
    [item.sku, item.description, item.unit, item.orderedQuantity, item.shippedQuantity, item.unitPrice]
      .some((value) => value.trim()),
  );
  for (const item of items) {
    const lineTotal = totals.lineTotalsCents[item.id];
    const row = sheet.addRow([
      item.sku,
      item.description,
      item.unit,
      item.orderedQuantity ? Number(item.orderedQuantity) : null,
      item.shippedQuantity ? Number(item.shippedQuantity) : null,
      item.unitPrice ? Number(item.unitPrice) : null,
      lineTotal === null || lineTotal === undefined ? null : centsToNumber(lineTotal),
    ]);
    row.getCell(6).numFmt = "#,##0.00";
    row.getCell(7).numFmt = "#,##0.00";
  }

  sheet.addRow([]);
  sheet.addRow(["", "", "", "", "", "Subtotal", centsToNumber(totals.subtotalCents)]);
  sheet.addRow(["", "", "", "", "", `Sales tax (${invoice.taxRate || "0"}%)`, centsToNumber(totals.taxCents)]);
  sheet.addRow(["", "", "", "", "", "Shipping & handling", centsToNumber(totals.shippingCents)]);
  const totalRow = sheet.addRow(["", "", "", "", "", "TOTAL DUE", centsToNumber(totals.totalCents)]);
  totalRow.font = { bold: true };
  for (const row of sheet.getRows(1, sheet.rowCount) ?? []) {
    row.getCell(7).numFmt = "#,##0.00";
  }

  const sections: Array<[string, string[]]> = [
    ["Shipping details", optionalLines([
      ["Ship date", displayDate(invoice.shipping.shipDate)],
      ["Carrier", invoice.shipping.carrier],
      ["Tracking number", invoice.shipping.trackingNumber],
      ["Sales order", invoice.shipping.salesOrderNumber],
    ])],
    ["Payment information", optionalLines([
      ["Terms", invoice.payment.terms],
      ["ACH / bank instructions", invoice.payment.achInstructions],
      ["Bank", invoice.payment.bankName],
      ["Account details", invoice.payment.bankAccount],
      ["Mail checks to", invoice.payment.checkAddress],
      ["Questions", invoice.payment.contactEmail],
    ])],
    ["Backorders", invoice.backorders.flatMap((item) => {
      if (![item.sku, item.quantity, item.expectedShipDate, item.description, item.notes].some((value) => value.trim())) return [];
      return [
        `${[item.sku, item.description].filter(Boolean).join(" — ")} · Qty: ${item.quantity || "—"} · Expected: ${displayDate(item.expectedShipDate) || "—"}`,
        item.notes,
      ].filter(Boolean);
    })],
    ["Returns", optionalLines([
      ["Policy", invoice.returns.policy],
      ["Deadline", displayDate(invoice.returns.deadline)],
      ["Conditions", invoice.returns.conditions],
      ["Instructions", invoice.returns.instructions],
    ])],
    ["Notes", [invoice.footerNotes].filter(Boolean)],
  ];
  for (const [title, lines] of sections) {
    if (!lines.length) continue;
    sheet.addRow([]);
    const heading = sheet.addRow([title]);
    heading.font = { bold: true };
    for (const line of lines) sheet.addRow([line]);
  }
  sheet.autoFilter = { from: "A5", to: `G${5 + items.length}` };
  sheet.eachRow((row) => {
    row.alignment = { vertical: "top", wrapText: true };
  });

  const buffer = await workbook.xlsx.writeBuffer();
  return new Blob([new Uint8Array(buffer)], {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
}

export function downloadInvoiceBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
