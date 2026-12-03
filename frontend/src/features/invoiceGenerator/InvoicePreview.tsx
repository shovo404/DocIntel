import {
  calculateInvoiceTotals,
  formatCurrency,
  parseMoneyCents,
} from "./calculations";
import type { InvoiceData, InvoiceParty } from "./types";

interface Props {
  invoice: InvoiceData;
}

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

function addressLines(party: InvoiceParty): string[] {
  return [
    party.attention ? `Attn: ${party.attention}` : "",
    party.address,
    [party.city, party.state, party.zip].filter(Boolean).join(", "),
    party.phone,
    party.email,
  ].filter(Boolean);
}

function PartyBlock({ title, party }: { title: string; party: InvoiceParty }) {
  const lines = addressLines(party);
  if (!party.name && !lines.length) return null;
  return (
    <section className="invoice-preview-party">
      <h3>{title}</h3>
      {party.name && <strong>{party.name}</strong>}
      {lines.map((line) => <p key={line}>{line}</p>)}
    </section>
  );
}

export function InvoicePreview({ invoice }: Props) {
  const totals = calculateInvoiceTotals(invoice);
  const items = invoice.items.filter((item) =>
    [item.sku, item.description, item.unit, item.orderedQuantity, item.shippedQuantity, item.unitPrice]
      .some((value) => value.trim()),
  );
  const hasShipping =
    invoice.shipping.shipDate ||
    invoice.shipping.trackingNumber ||
    invoice.shipping.carrier ||
    invoice.shipping.salesOrderNumber;
  const hasPayment = Object.values(invoice.payment).some((value) => value.trim());
  const hasReturns = Object.values(invoice.returns).some((value) => value.trim());

  return (
    <article className="invoice-preview" aria-label="Invoice preview">
      <header className="invoice-preview-header">
        <div>
          <div className="invoice-preview-brand">INVOICE</div>
          <h2>{invoice.business.name || "Your business name"}</h2>
          <div className="invoice-preview-business">
            {addressLines(invoice.business).map((line) => <p key={line}>{line}</p>)}
          </div>
        </div>
        <dl className="invoice-preview-meta">
          <div><dt>Invoice no.</dt><dd>{invoice.invoiceNumber || "—"}</dd></div>
          <div><dt>Invoice date</dt><dd>{displayDate(invoice.invoiceDate) || "—"}</dd></div>
          <div><dt>Due date</dt><dd>{displayDate(invoice.dueDate) || "—"}</dd></div>
          {invoice.customerNumber && <div><dt>Customer no.</dt><dd>{invoice.customerNumber}</dd></div>}
          {invoice.customerPoNumber && <div><dt>Customer PO</dt><dd>{invoice.customerPoNumber}</dd></div>}
        </dl>
      </header>

      <div className="invoice-preview-parties">
        <PartyBlock title="Bill to" party={invoice.billTo} />
        <PartyBlock title="Ship to" party={invoice.shipTo} />
      </div>

      {hasShipping && (
        <section className="invoice-preview-section">
          <h3>Shipping details</h3>
          <div className="invoice-preview-detail-grid">
            {invoice.shipping.shipDate && <p><strong>Ship date:</strong> {displayDate(invoice.shipping.shipDate)}</p>}
            {invoice.shipping.carrier && <p><strong>Carrier:</strong> {invoice.shipping.carrier}</p>}
            {invoice.shipping.trackingNumber && <p><strong>Tracking:</strong> {invoice.shipping.trackingNumber}</p>}
            {invoice.shipping.salesOrderNumber && <p><strong>Sales order:</strong> {invoice.shipping.salesOrderNumber}</p>}
          </div>
        </section>
      )}

      <section className="invoice-preview-section invoice-preview-items-section">
        <h3>Products</h3>
        <div className="invoice-preview-table-wrap">
          <table className="invoice-preview-table">
            <thead>
              <tr>
                <th>Item / SKU</th>
                <th>Description</th>
                <th>Unit</th>
                <th className="numeric">Ordered</th>
                <th className="numeric">Shipped</th>
                <th className="numeric">Unit price</th>
                <th className="numeric">Line total</th>
              </tr>
            </thead>
            <tbody>
              {items.length ? items.map((item) => {
                const lineTotal = totals.lineTotalsCents[item.id];
                const unitPriceCents = parseMoneyCents(item.unitPrice);
                return (
                  <tr key={item.id}>
                    <td>{item.sku || "—"}</td>
                    <td className="invoice-preview-description">{item.description || "—"}</td>
                    <td>{item.unit || "—"}</td>
                    <td className="numeric">{item.orderedQuantity || "—"}</td>
                    <td className="numeric">{item.shippedQuantity || "—"}</td>
                    <td className="numeric">
                      {unitPriceCents === null
                        ? "—"
                        : formatCurrency(unitPriceCents, invoice.currency)}
                    </td>
                    <td className="numeric">
                      {lineTotal === null || lineTotal === undefined
                        ? "—"
                        : formatCurrency(lineTotal, invoice.currency)}
                    </td>
                  </tr>
                );
              }) : (
                <tr><td className="invoice-preview-empty" colSpan={7}>Add product rows to preview the invoice.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="invoice-preview-totals" aria-label="Invoice totals">
        <div><span>Subtotal</span><strong>{formatCurrency(totals.subtotalCents, invoice.currency)}</strong></div>
        <div><span>Sales tax ({invoice.taxRate || "0"}%)</span><strong>{formatCurrency(totals.taxCents, invoice.currency)}</strong></div>
        <div><span>Shipping &amp; handling</span><strong>{formatCurrency(totals.shippingCents, invoice.currency)}</strong></div>
        <div className="invoice-preview-grand-total">
          <span>Total due</span><strong data-testid="invoice-preview-total">{formatCurrency(totals.totalCents, invoice.currency)}</strong>
        </div>
      </section>

      {hasPayment && (
        <section className="invoice-preview-section">
          <h3>Payment information</h3>
          {invoice.payment.terms && <p><strong>Terms:</strong> {invoice.payment.terms}</p>}
          {invoice.payment.achInstructions && <p><strong>ACH:</strong> {invoice.payment.achInstructions}</p>}
          {invoice.payment.bankName && <p><strong>Bank:</strong> {invoice.payment.bankName}</p>}
          {invoice.payment.bankAccount && <p><strong>Account:</strong> {invoice.payment.bankAccount}</p>}
          {invoice.payment.checkAddress && <p><strong>Mail checks to:</strong> {invoice.payment.checkAddress}</p>}
          {invoice.payment.contactEmail && <p><strong>Questions:</strong> {invoice.payment.contactEmail}</p>}
        </section>
      )}

      {invoice.backorders.some((item) =>
        [item.sku, item.quantity, item.expectedShipDate, item.description, item.notes]
          .some((value) => value.trim()),
      ) && (
        <section className="invoice-preview-section">
          <h3>Backorders</h3>
          {invoice.backorders.filter((item) =>
            [item.sku, item.quantity, item.expectedShipDate, item.description, item.notes]
              .some((value) => value.trim()),
          ).map((item) => (
            <div className="invoice-preview-backorder" key={item.id}>
              <strong>{[item.sku, item.description].filter(Boolean).join(" — ")}</strong>
              <p>
                {item.quantity && `Quantity: ${item.quantity}`}
                {item.expectedShipDate && ` · Expected: ${displayDate(item.expectedShipDate)}`}
              </p>
              {item.notes && <p>{item.notes}</p>}
            </div>
          ))}
        </section>
      )}

      {hasReturns && (
        <section className="invoice-preview-section">
          <h3>Returns</h3>
          {invoice.returns.policy && <p>{invoice.returns.policy}</p>}
          {invoice.returns.deadline && <p><strong>Return by:</strong> {displayDate(invoice.returns.deadline)}</p>}
          {invoice.returns.conditions && <p><strong>Conditions:</strong> {invoice.returns.conditions}</p>}
          {invoice.returns.instructions && <p>{invoice.returns.instructions}</p>}
        </section>
      )}

      {invoice.footerNotes && (
        <footer className="invoice-preview-notes">
          <h3>Notes</h3>
          <p>{invoice.footerNotes}</p>
        </footer>
      )}
    </article>
  );
}
