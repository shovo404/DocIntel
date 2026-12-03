import { useState } from "react";
import type { ReactNode } from "react";
import {
  calculateInvoiceTotals,
  createBackorderItem,
  createInvoiceDraft,
  createInvoiceLineItem,
  formatCurrency,
  validateInvoice,
} from "../features/invoiceGenerator/calculations";
import { InvoicePreview } from "../features/invoiceGenerator/InvoicePreview";
import type {
  BackorderItem,
  InvoiceData,
  InvoiceLineItem,
  InvoiceParty,
} from "../features/invoiceGenerator/types";

type ExportKind = "pdf" | "docx" | "xlsx";
type InputType = "text" | "date" | "email" | "number";

interface FieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: InputType;
  required?: boolean;
  step?: string;
  min?: string;
  maxLength?: number;
  wide?: boolean;
  placeholder?: string;
}

function Field({
  label,
  value,
  onChange,
  type = "text",
  required = false,
  step,
  min,
  maxLength,
  wide = false,
  placeholder,
}: FieldProps) {
  return (
    <label className={`invoice-field ${wide ? "wide" : ""}`}>
      <span>{label}{required && <span className="invoice-required"> *</span>}</span>
      <input
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-required={required}
        step={step}
        min={min}
        maxLength={maxLength}
        placeholder={placeholder}
      />
    </label>
  );
}

function TextAreaField({
  label,
  value,
  onChange,
  wide = false,
  rows = 3,
  maxLength = 2000,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  wide?: boolean;
  rows?: number;
  maxLength?: number;
}) {
  return (
    <label className={`invoice-field ${wide ? "wide" : ""}`}>
      <span>{label}</span>
      <textarea
        value={value}
        onChange={(event) => onChange(event.target.value)}
        rows={rows}
        maxLength={maxLength}
      />
    </label>
  );
}

function Section({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className="invoice-editor-section">
      <div className="invoice-section-heading">
        <h2>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function PartyFields({
  party,
  onChange,
  requireName = false,
}: {
  party: InvoiceParty;
  onChange: (key: keyof InvoiceParty, value: string) => void;
  requireName?: boolean;
}) {
  return (
    <div className="invoice-fields">
      <Field label="Company / name" value={party.name} onChange={(value) => onChange("name", value)} required={requireName} />
      <Field label="Attention / contact" value={party.attention} onChange={(value) => onChange("attention", value)} />
      <Field label="Address" value={party.address} onChange={(value) => onChange("address", value)} wide />
      <Field label="City" value={party.city} onChange={(value) => onChange("city", value)} />
      <Field label="State / region" value={party.state} onChange={(value) => onChange("state", value)} />
      <Field label="ZIP / postal code" value={party.zip} onChange={(value) => onChange("zip", value)} />
      <Field label="Phone" value={party.phone} onChange={(value) => onChange("phone", value)} />
      <Field label="Email" value={party.email} onChange={(value) => onChange("email", value)} type="email" />
    </div>
  );
}

function updateParty(
  invoice: InvoiceData,
  section: "business" | "billTo" | "shipTo",
  key: keyof InvoiceParty,
  value: string,
): InvoiceData {
  return { ...invoice, [section]: { ...invoice[section], [key]: value } };
}

function safeFileName(value: string): string {
  return value.trim().replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 80) || "invoice";
}

export function InvoiceGeneratorPage() {
  const [invoice, setInvoice] = useState<InvoiceData>(() => createInvoiceDraft());
  const [errors, setErrors] = useState<string[]>([]);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ExportKind | null>(null);

  function updateInvoice(updater: (current: InvoiceData) => InvoiceData) {
    setInvoice(updater);
    setErrors([]);
    setActionMessage(null);
    setActionError(null);
  }

  function updateItem(id: string, key: keyof Omit<InvoiceLineItem, "id">, value: string) {
    updateInvoice((current) => ({
      ...current,
      items: current.items.map((item) => item.id === id ? { ...item, [key]: value } : item),
    }));
  }

  function updateBackorder(id: string, key: keyof Omit<BackorderItem, "id">, value: string) {
    updateInvoice((current) => ({
      ...current,
      backorders: current.backorders.map((item) => item.id === id ? { ...item, [key]: value } : item),
    }));
  }

  function runValidation(): boolean {
    const validationErrors = validateInvoice(invoice);
    setErrors(validationErrors);
    setActionError(null);
    setActionMessage(null);
    return validationErrors.length === 0;
  }

  async function handleExport(kind: ExportKind) {
    if (busy || !runValidation()) return;
    setBusy(kind);
    try {
      const {
        downloadInvoiceBlob,
        generateInvoiceDocx,
        generateInvoicePdf,
        generateInvoiceXlsx,
      } = await import("../features/invoiceGenerator/exporters");
      const totals = calculateInvoiceTotals(invoice);
      const blob = kind === "pdf"
        ? generateInvoicePdf(invoice, totals)
        : kind === "docx"
          ? await generateInvoiceDocx(invoice, totals)
          : await generateInvoiceXlsx(invoice, totals);
      downloadInvoiceBlob(blob, `${safeFileName(invoice.invoiceNumber)}.${kind}`);
      setActionMessage(
        kind === "pdf" ? "PDF invoice downloaded." :
          kind === "docx" ? "Word invoice downloaded." : "Excel invoice downloaded.",
      );
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "The invoice export failed.");
    } finally {
      setBusy(null);
    }
  }

  function handlePrint() {
    if (busy || !runValidation()) return;
    try {
      window.print();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "The print dialog could not be opened.");
    }
  }

  function resetInvoice() {
    setInvoice(createInvoiceDraft());
    setErrors([]);
    setActionError(null);
    setActionMessage("Started a new invoice. This draft is not saved to the server.");
  }

  const totals = calculateInvoiceTotals(invoice);

  return (
    <div className="invoice-generator-page">
      <div className="page-header invoice-generator-header">
        <div>
          <h1>Invoice generator</h1>
          <p>Create an itemized invoice, preview it live, then download or print it.</p>
        </div>
        <div className="invoice-actions" role="group" aria-label="Invoice actions">
          <button type="button" className="btn btn-ghost btn-sm" onClick={resetInvoice} disabled={busy !== null}>
            New invoice
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleExport("pdf")} disabled={busy !== null}>
            {busy === "pdf" ? "Creating PDF…" : "Download PDF"}
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleExport("docx")} disabled={busy !== null}>
            {busy === "docx" ? "Creating Word file…" : "Download Word"}
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleExport("xlsx")} disabled={busy !== null}>
            {busy === "xlsx" ? "Creating Excel file…" : "Download Excel"}
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={handlePrint} disabled={busy !== null}>
            Print invoice
          </button>
        </div>
      </div>

      <div className="invoice-generator-grid">
        <div className="card invoice-editor invoice-generator-form">
          <div className="card-header">
            <h2>Invoice details</h2>
            <span className="small muted">* Required for export</span>
          </div>

          <Section title="Invoice information">
            <div className="invoice-fields">
              <Field label="Invoice number" value={invoice.invoiceNumber} required onChange={(value) => updateInvoice((current) => ({ ...current, invoiceNumber: value }))} />
              <Field label="Invoice date" type="date" value={invoice.invoiceDate} required onChange={(value) => updateInvoice((current) => ({ ...current, invoiceDate: value }))} />
              <Field label="Due date" type="date" value={invoice.dueDate} required onChange={(value) => updateInvoice((current) => ({ ...current, dueDate: value }))} />
              <Field label="Customer number" value={invoice.customerNumber} onChange={(value) => updateInvoice((current) => ({ ...current, customerNumber: value }))} />
              <Field label="Customer PO number" value={invoice.customerPoNumber} onChange={(value) => updateInvoice((current) => ({ ...current, customerPoNumber: value }))} />
              <label className="invoice-field">
                <span>Currency</span>
                <select value={invoice.currency} onChange={(event) => updateInvoice((current) => ({ ...current, currency: event.target.value }))}>
                  {["USD", "BDT", "CAD", "EUR", "GBP", "AUD", "INR"].map((currency) => (
                    <option key={currency} value={currency}>{currency}</option>
                  ))}
                </select>
              </label>
            </div>
          </Section>

          <Section title="Business information">
            <PartyFields
              party={invoice.business}
              requireName
              onChange={(key, value) => updateInvoice((current) => updateParty(current, "business", key, value))}
            />
          </Section>

          <Section title="Customer · bill to">
            <PartyFields
              party={invoice.billTo}
              requireName
              onChange={(key, value) => updateInvoice((current) => updateParty(current, "billTo", key, value))}
            />
          </Section>

          <Section
            title="Shipping destination"
            action={
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => updateInvoice((current) => ({ ...current, shipTo: { ...current.billTo } }))}
              >
                Copy bill-to
              </button>
            }
          >
            <PartyFields
              party={invoice.shipTo}
              onChange={(key, value) => updateInvoice((current) => updateParty(current, "shipTo", key, value))}
            />
          </Section>

          <Section title="Shipping details">
            <div className="invoice-fields">
              <Field label="Ship date" type="date" value={invoice.shipping.shipDate} onChange={(value) => updateInvoice((current) => ({ ...current, shipping: { ...current.shipping, shipDate: value } }))} />
              <Field label="Carrier / Ship via" value={invoice.shipping.carrier} onChange={(value) => updateInvoice((current) => ({ ...current, shipping: { ...current.shipping, carrier: value } }))} />
              <Field label="Tracking number" value={invoice.shipping.trackingNumber} onChange={(value) => updateInvoice((current) => ({ ...current, shipping: { ...current.shipping, trackingNumber: value } }))} />
              <Field label="Sales order number" value={invoice.shipping.salesOrderNumber} onChange={(value) => updateInvoice((current) => ({ ...current, shipping: { ...current.shipping, salesOrderNumber: value } }))} />
            </div>
          </Section>

          <Section
            title="Products / items"
            action={
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => updateInvoice((current) => ({ ...current, items: [...current.items, createInvoiceLineItem()] }))}
              >
                Add product
              </button>
            }
          >
            <div className="invoice-items-scroll">
              <table className="invoice-editor-table">
                <thead>
                  <tr>
                    <th>SKU</th>
                    <th>Description</th>
                    <th>Unit</th>
                    <th>Ordered</th>
                    <th>Shipped</th>
                    <th>Unit price</th>
                    <th>Line total</th>
                    <th><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {invoice.items.map((item, index) => {
                    const lineTotal = totals.lineTotalsCents[item.id];
                    return (
                      <tr key={item.id}>
                        <td><input aria-label={`Item ${index + 1} SKU`} value={item.sku} onChange={(event) => updateItem(item.id, "sku", event.target.value)} /></td>
                        <td><input aria-label={`Item ${index + 1} description`} value={item.description} maxLength={1000} onChange={(event) => updateItem(item.id, "description", event.target.value)} /></td>
                        <td><input aria-label={`Item ${index + 1} unit`} value={item.unit} onChange={(event) => updateItem(item.id, "unit", event.target.value)} /></td>
                        <td><input aria-label={`Item ${index + 1} ordered quantity`} type="number" min="0" step="any" value={item.orderedQuantity} onChange={(event) => updateItem(item.id, "orderedQuantity", event.target.value)} /></td>
                        <td><input aria-label={`Item ${index + 1} shipped quantity`} type="number" min="0" step="any" value={item.shippedQuantity} onChange={(event) => updateItem(item.id, "shippedQuantity", event.target.value)} /></td>
                        <td><input aria-label={`Item ${index + 1} unit price`} type="number" min="0" step="0.01" value={item.unitPrice} onChange={(event) => updateItem(item.id, "unitPrice", event.target.value)} /></td>
                        <td className="invoice-editor-line-total">
                          {lineTotal === null || lineTotal === undefined ? "—" : formatCurrency(lineTotal, invoice.currency)}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm invoice-remove-row"
                            aria-label={`Remove item ${index + 1}`}
                            onClick={() => updateInvoice((current) => ({ ...current, items: current.items.filter((row) => row.id !== item.id) }))}
                          >
                            ×
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="invoice-helper">Line totals use shipped quantity only. Ordered but unshipped items can be listed under Backorders.</p>
          </Section>

          <Section title="Financial calculations">
            <div className="invoice-fields">
              <Field label="Sales tax rate (%)" type="number" min="0" step="0.01" value={invoice.taxRate} onChange={(value) => updateInvoice((current) => ({ ...current, taxRate: value }))} />
              <Field label="Shipping & handling" type="number" min="0" step="0.01" value={invoice.shippingHandling} onChange={(value) => updateInvoice((current) => ({ ...current, shippingHandling: value }))} />
            </div>
            <div className="invoice-calculation-summary">
              <div><span>Subtotal</span><strong>{formatCurrency(totals.subtotalCents, invoice.currency)}</strong></div>
              <div><span>Tax</span><strong>{formatCurrency(totals.taxCents, invoice.currency)}</strong></div>
              <div><span>Shipping</span><strong>{formatCurrency(totals.shippingCents, invoice.currency)}</strong></div>
              <div className="grand"><span>Total due</span><strong>{formatCurrency(totals.totalCents, invoice.currency)}</strong></div>
            </div>
          </Section>

          <Section title="Payment information">
            <div className="invoice-fields">
              <Field label="Payment terms" value={invoice.payment.terms} placeholder="Net 30" onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, terms: value } }))} />
              <Field label="Questions / contact email" type="email" value={invoice.payment.contactEmail} onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, contactEmail: value } }))} />
              <Field label="Bank name" value={invoice.payment.bankName} onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, bankName: value } }))} />
              <Field label="Bank account details" value={invoice.payment.bankAccount} onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, bankAccount: value } }))} />
              <TextAreaField label="ACH / bank instructions" value={invoice.payment.achInstructions} onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, achInstructions: value } }))} wide />
              <TextAreaField label="Mail check address" value={invoice.payment.checkAddress} onChange={(value) => updateInvoice((current) => ({ ...current, payment: { ...current.payment, checkAddress: value } }))} wide />
            </div>
            <p className="invoice-helper">Payment details remain in this browser draft and are not sent to the server.</p>
          </Section>

          <Section
            title="Backorders"
            action={
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => updateInvoice((current) => ({ ...current, backorders: [...current.backorders, createBackorderItem()] }))}
              >
                Add backorder
              </button>
            }
          >
            {invoice.backorders.length === 0 ? (
              <p className="invoice-helper">Optional. Add any ordered items that have not shipped yet.</p>
            ) : invoice.backorders.map((item, index) => (
              <div className="invoice-repeat-row" key={item.id}>
                <div className="invoice-fields">
                  <Field label={`Backorder ${index + 1} SKU`} value={item.sku} onChange={(value) => updateBackorder(item.id, "sku", value)} />
                  <Field label="Quantity" type="number" min="0" step="any" value={item.quantity} onChange={(value) => updateBackorder(item.id, "quantity", value)} />
                  <Field label="Expected ship date" type="date" value={item.expectedShipDate} onChange={(value) => updateBackorder(item.id, "expectedShipDate", value)} />
                  <Field label="Description" value={item.description} onChange={(value) => updateBackorder(item.id, "description", value)} />
                  <TextAreaField label="Additional notes" value={item.notes} onChange={(value) => updateBackorder(item.id, "notes", value)} wide />
                </div>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => updateInvoice((current) => ({ ...current, backorders: current.backorders.filter((row) => row.id !== item.id) }))}>
                  Remove backorder
                </button>
              </div>
            ))}
          </Section>

          <Section title="Returns">
            <div className="invoice-fields">
              <Field label="Return deadline" type="date" value={invoice.returns.deadline} onChange={(value) => updateInvoice((current) => ({ ...current, returns: { ...current.returns, deadline: value } }))} />
              <TextAreaField label="Return policy" value={invoice.returns.policy} onChange={(value) => updateInvoice((current) => ({ ...current, returns: { ...current.returns, policy: value } }))} wide />
              <TextAreaField label="Return conditions" value={invoice.returns.conditions} onChange={(value) => updateInvoice((current) => ({ ...current, returns: { ...current.returns, conditions: value } }))} wide />
              <TextAreaField label="Additional instructions" value={invoice.returns.instructions} onChange={(value) => updateInvoice((current) => ({ ...current, returns: { ...current.returns, instructions: value } }))} wide />
            </div>
          </Section>

          <Section title="Footer notes">
            <TextAreaField label="Notes shown at the end of the invoice" value={invoice.footerNotes} onChange={(value) => updateInvoice((current) => ({ ...current, footerNotes: value }))} wide />
          </Section>

          {(errors.length > 0 || actionError || actionMessage) && (
            <div className="invoice-feedback">
              {errors.length > 0 && (
                <div className="invoice-errors" role="alert">
                  <strong>Check these fields before exporting:</strong>
                  <ul>{errors.map((error) => <li key={error}>{error}</li>)}</ul>
                </div>
              )}
              {actionError && <p className="inline-error" role="alert">{actionError}</p>}
              {actionMessage && <p className="inline-success" role="status">{actionMessage}</p>}
            </div>
          )}
        </div>

        <section className="invoice-preview-shell" aria-label="Live invoice preview">
          <div className="invoice-preview-toolbar">
            <div>
              <strong>Live preview</strong>
              <span>Updates as you edit</span>
            </div>
            <span className="invoice-preview-total-chip">
              {formatCurrency(totals.totalCents, invoice.currency)}
            </span>
          </div>
          <InvoicePreview invoice={invoice} />
        </section>
      </div>
    </div>
  );
}
