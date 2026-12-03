import type {
  BackorderItem,
  InvoiceData,
  InvoiceLineItem,
  InvoiceTotals,
} from "./types";

const MAX_DESCRIPTION_LENGTH = 1000;

let itemSequence = 0;

export function createInvoiceLineItem(): InvoiceLineItem {
  return {
    id: `item-${Date.now()}-${itemSequence++}`,
    sku: "",
    description: "",
    unit: "",
    orderedQuantity: "",
    shippedQuantity: "",
    unitPrice: "",
  };
}

export function createBackorderItem(): BackorderItem {
  return {
    id: `backorder-${Date.now()}-${itemSequence++}`,
    sku: "",
    quantity: "",
    expectedShipDate: "",
    description: "",
    notes: "",
  };
}

function localDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function createInvoiceDraft(): InvoiceData {
  const today = new Date();
  const due = new Date(today);
  due.setDate(due.getDate() + 30);
  const date = localDate(today);

  const emptyParty = (): InvoiceData["business"] => ({
    name: "",
    attention: "",
    address: "",
    city: "",
    state: "",
    zip: "",
    phone: "",
    email: "",
  });

  return {
    invoiceNumber: `INV-${date.replace(/-/g, "")}-001`,
    invoiceDate: date,
    dueDate: localDate(due),
    customerNumber: "",
    customerPoNumber: "",
    currency: "USD",
    business: emptyParty(),
    billTo: emptyParty(),
    shipTo: emptyParty(),
    shipping: {
      shipDate: "",
      trackingNumber: "",
      carrier: "",
      salesOrderNumber: "",
    },
    items: [createInvoiceLineItem()],
    taxRate: "0",
    shippingHandling: "0",
    payment: {
      terms: "Net 30",
      achInstructions: "",
      bankName: "",
      bankAccount: "",
      checkAddress: "",
      contactEmail: "",
    },
    backorders: [],
    returns: {
      policy: "",
      deadline: "",
      conditions: "",
      instructions: "",
    },
    footerNotes: "",
  };
}

interface DecimalValue {
  numerator: bigint;
  denominator: bigint;
}

function parseDecimal(value: string): DecimalValue | null {
  const normalized = value.trim().replace(/,/g, "");
  if (normalized.length > 64) return null;
  const match = normalized.match(/^([+-]?)(\d*)(?:\.(\d*))?$/);
  if (!match || (!match[2] && !match[3])) return null;

  const sign = match[1] === "-" ? -1n : 1n;
  const whole = match[2] || "0";
  const fraction = match[3] || "";
  const denominator = 10n ** BigInt(fraction.length);
  const numerator = BigInt(`${whole}${fraction}` || "0") * sign;
  return { numerator, denominator };
}

function roundRatio(numerator: bigint, denominator: bigint): bigint {
  if (numerator <= 0n) return numerator / denominator;
  return (numerator + denominator / 2n) / denominator;
}

function decimalToCents(value: string): bigint | null {
  const decimal = parseDecimal(value);
  if (!decimal || decimal.numerator < 0n) return null;
  return roundRatio(decimal.numerator * 100n, decimal.denominator);
}

export function parseMoneyCents(value: string): bigint | null {
  return decimalToCents(value);
}

export function calculateLineTotalCents(item: InvoiceLineItem): bigint | null {
  const quantity = parseDecimal(item.shippedQuantity);
  const unitPrice = parseDecimal(item.unitPrice);
  if (
    !quantity ||
    !unitPrice ||
    quantity.numerator < 0n ||
    unitPrice.numerator < 0n
  ) {
    return null;
  }
  return roundRatio(
    quantity.numerator * unitPrice.numerator * 100n,
    quantity.denominator * unitPrice.denominator,
  );
}

export function calculateInvoiceTotals(data: InvoiceData): InvoiceTotals {
  const lineTotalsCents: Record<string, bigint | null> = {};
  let subtotalCents = 0n;

  for (const item of data.items) {
    const lineTotal = calculateLineTotalCents(item);
    lineTotalsCents[item.id] = lineTotal;
    if (lineTotal !== null && !isEmptyLineItem(item)) subtotalCents += lineTotal;
  }

  const taxRate = parseDecimal(data.taxRate || "0");
  const taxCents =
    taxRate && taxRate.numerator >= 0n
      ? roundRatio(
          subtotalCents * taxRate.numerator,
          taxRate.denominator * 100n,
        )
      : 0n;
  const shippingCents = decimalToCents(data.shippingHandling || "0") ?? 0n;
  return {
    lineTotalsCents,
    subtotalCents,
    taxCents,
    shippingCents,
    totalCents: subtotalCents + taxCents + shippingCents,
  };
}

function isEmptyLineItem(item: InvoiceLineItem): boolean {
  return [
    item.sku,
    item.description,
    item.unit,
    item.orderedQuantity,
    item.shippedQuantity,
    item.unitPrice,
  ].every((value) => !value.trim());
}

function isValidDate(value: string): boolean {
  const match = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return false;
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
  return (
    date.getUTCFullYear() === Number(year) &&
    date.getUTCMonth() === Number(month) - 1 &&
    date.getUTCDate() === Number(day)
  );
}

function isValidEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
}

function validateNonnegativeDecimal(
  value: string,
  label: string,
  errors: string[],
  required: boolean,
): void {
  if (!value.trim()) {
    if (required) errors.push(`${label} is required.`);
    return;
  }
  const parsed = parseDecimal(value);
  if (!parsed) {
    errors.push(`${label} must be a valid number.`);
  } else if (parsed.numerator < 0n) {
    errors.push(`${label} cannot be negative.`);
  }
}

export function validateInvoice(data: InvoiceData): string[] {
  const errors: string[] = [];

  if (!data.invoiceNumber.trim()) errors.push("Invoice number is required.");
  if (!isValidDate(data.invoiceDate)) errors.push("Enter a valid invoice date.");
  if (!isValidDate(data.dueDate)) errors.push("Enter a valid due date.");
  if (!data.business.name.trim()) errors.push("Business name is required.");
  if (!data.billTo.name.trim()) errors.push("Customer company name is required.");
  for (const [label, email] of [
    ["Business", data.business.email],
    ["Billing", data.billTo.email],
    ["Shipping", data.shipTo.email],
    ["Payment contact", data.payment.contactEmail],
  ]) {
    if (email && !isValidEmail(email)) {
      errors.push(`${label} email must be a valid email address.`);
    }
  }

  validateNonnegativeDecimal(data.taxRate, "Sales tax rate", errors, true);
  validateNonnegativeDecimal(
    data.shippingHandling,
    "Shipping and handling",
    errors,
    true,
  );

  const items = data.items.filter((item) => !isEmptyLineItem(item));
  if (!items.length) errors.push("Add at least one product line item.");
  for (const [index, item] of items.entries()) {
    const label = `Line ${index + 1}`;
    if (!item.description.trim()) errors.push(`${label}: description is required.`);
    if (item.description.length > MAX_DESCRIPTION_LENGTH) {
      errors.push(`${label}: description must be ${MAX_DESCRIPTION_LENGTH} characters or fewer.`);
    }
    validateNonnegativeDecimal(
      item.orderedQuantity,
      `${label} ordered quantity`,
      errors,
      true,
    );
    validateNonnegativeDecimal(
      item.shippedQuantity,
      `${label} shipped quantity`,
      errors,
      true,
    );
    validateNonnegativeDecimal(item.unitPrice, `${label} unit price`, errors, true);

    const ordered = parseDecimal(item.orderedQuantity);
    const shipped = parseDecimal(item.shippedQuantity);
    if (
      ordered &&
      shipped &&
      ordered.numerator >= 0n &&
      shipped.numerator * ordered.denominator >
        ordered.numerator * shipped.denominator
    ) {
      errors.push(`${label}: shipped quantity cannot exceed ordered quantity.`);
    }
  }

  for (const [index, item] of data.backorders.entries()) {
    const isEmpty = [item.sku, item.quantity, item.expectedShipDate, item.description, item.notes]
      .every((value) => !value.trim());
    if (isEmpty) continue;
    if (!item.sku.trim() && !item.description.trim()) {
      errors.push(`Backorder ${index + 1}: enter an item number or description.`);
    }
    validateNonnegativeDecimal(
      item.quantity,
      `Backorder ${index + 1} quantity`,
      errors,
      true,
    );
    if (item.expectedShipDate && !isValidDate(item.expectedShipDate)) {
      errors.push(`Backorder ${index + 1}: enter a valid expected shipping date.`);
    }
  }

  return errors;
}

export function formatCurrency(cents: bigint, currency: string): string {
  const amount = Number(cents) / 100;
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount);
  } catch {
    return `${currency} ${amount.toFixed(2)}`;
  }
}

export function centsToNumber(cents: bigint): number {
  return Number(cents) / 100;
}
