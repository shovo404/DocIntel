export interface InvoiceParty {
  name: string;
  attention: string;
  address: string;
  city: string;
  state: string;
  zip: string;
  phone: string;
  email: string;
}

export interface InvoiceLineItem {
  id: string;
  sku: string;
  description: string;
  unit: string;
  orderedQuantity: string;
  shippedQuantity: string;
  unitPrice: string;
}

export interface BackorderItem {
  id: string;
  sku: string;
  quantity: string;
  expectedShipDate: string;
  description: string;
  notes: string;
}

export interface InvoiceData {
  invoiceNumber: string;
  invoiceDate: string;
  dueDate: string;
  customerNumber: string;
  customerPoNumber: string;
  currency: string;
  business: InvoiceParty;
  billTo: InvoiceParty;
  shipTo: InvoiceParty;
  shipping: {
    shipDate: string;
    trackingNumber: string;
    carrier: string;
    salesOrderNumber: string;
  };
  items: InvoiceLineItem[];
  taxRate: string;
  shippingHandling: string;
  payment: {
    terms: string;
    achInstructions: string;
    bankName: string;
    bankAccount: string;
    checkAddress: string;
    contactEmail: string;
  };
  backorders: BackorderItem[];
  returns: {
    policy: string;
    deadline: string;
    conditions: string;
    instructions: string;
  };
  footerNotes: string;
}

export interface InvoiceTotals {
  lineTotalsCents: Record<string, bigint | null>;
  subtotalCents: bigint;
  taxCents: bigint;
  shippingCents: bigint;
  totalCents: bigint;
}
