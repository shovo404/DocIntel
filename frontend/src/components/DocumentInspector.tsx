import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  approveDocument,
  fetchAuthorizedFileUrl,
  fetchDocument,
  fetchDocumentHistory,
  fetchDocumentPdfReport,
  fetchDocumentResult,
  fetchDocumentText,
  patchDocumentResult,
  reprocessDocument,
} from "../api/client";
import { looksLikeApiKeyError } from "../api/geminiKey";
import { StatusBadge } from "../components/StatusBadge";
import type {
  DocumentPageText,
  DocumentResultResponse,
  DocumentSummary,
  LineItem,
  ProcessingHistoryItem,
} from "../types";

interface Props {
  documentId: string;
  onChanged?: () => void;
  onDelete: (id: string, label: string, status: string) => Promise<void>;
  onNotify?: (message: string, tone?: "success" | "error") => void;
}

interface ExtractionFormState {
  invoice_number: string;
  invoice_date: string;
  supplier_name: string;
  customer_name: string;
  subtotal: string;
  tax: string;
  total: string;
  currency: string;
}

const SCALAR_FIELDS: Array<{ key: keyof ExtractionFormState; label: string; mono?: boolean; span?: boolean }> = [
  { key: "invoice_number", label: "Invoice number", mono: true },
  { key: "invoice_date", label: "Invoice date", mono: true },
  { key: "supplier_name", label: "Supplier name", span: true },
  { key: "customer_name", label: "Customer name", span: true },
  { key: "subtotal", label: "Subtotal", mono: true },
  { key: "tax", label: "Tax", mono: true },
  { key: "total", label: "Total", mono: true },
  { key: "currency", label: "Currency", mono: true },
];

const ACTIVE = new Set(["uploaded", "queued", "extracting_text", "ai_extracting", "validating"]);

function toInput(v: unknown): string {
  if (v === null || v === undefined) return "";
  return String(v);
}

function normalizeNumInput(v: string): string | null | number {
  const t = v.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : t;
}

function fmtDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtBytes(bytes: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function fmtDuration(ms: number): string {
  if (!ms) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

function confidenceClass(value: number): string {
  if (value >= 0.85) return "conf-good";
  if (value >= 0.6) return "conf-mid";
  return "conf-low";
}

function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatMoney(amount: string | null | undefined, currency: string | null | undefined): string {
  if (!amount) return "—";
  const numeric = Number(String(amount).replace(/[^0-9.-]/g, ""));
  if (!Number.isFinite(numeric)) return amount;
  try {
    return new Intl.NumberFormat(undefined, {
      style: currency ? "currency" : "decimal",
      currency: currency || undefined,
      maximumFractionDigits: 2,
    }).format(numeric);
  } catch {
    return `${currency || ""} ${amount}`.trim();
  }
}

export function DocumentInspector({ documentId, onChanged, onDelete, onNotify }: Props) {
  const [doc, setDoc] = useState<DocumentSummary | null>(null);
  const [result, setResult] = useState<DocumentResultResponse | null>(null);
  const [pages, setPages] = useState<DocumentPageText[]>([]);
  const [history, setHistory] = useState<ProcessingHistoryItem[]>([]);
  const [fileUrl, setFileUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [previewTab, setPreviewTab] = useState<"file" | "text">("file");
  const [deleteArmed, setDeleteArmed] = useState(false);
  const deleteTimerRef = useRef<number | null>(null);

  const [form, setForm] = useState<ExtractionFormState>({
    invoice_number: "",
    invoice_date: "",
    supplier_name: "",
    customer_name: "",
    subtotal: "",
    tax: "",
    total: "",
    currency: "",
  });
  const [lineItems, setLineItems] = useState<LineItem[]>([]);
  const dirtyRef = useRef(false);
  const fileUrlRef = useRef<string | null>(null);
  const activeDocRef = useRef<string | null>(null);

  const hydrateForm = useCallback((res: DocumentResultResponse | null) => {
    const ext = res?.extraction;
    setForm({
      invoice_number: toInput(ext?.invoice_number),
      invoice_date: toInput(ext?.invoice_date),
      supplier_name: toInput(ext?.supplier_name),
      customer_name: toInput(ext?.customer_name),
      subtotal: toInput(ext?.subtotal),
      tax: toInput(ext?.tax),
      total: toInput(ext?.total),
      currency: toInput(ext?.currency),
    });
    setLineItems(
      (ext?.line_items || []).map((li) => ({
        description: toInput(li.description),
        quantity: toInput(li.quantity),
        unit_price: toInput(li.unit_price),
        amount: toInput(li.amount),
      }))
    );
    dirtyRef.current = false;
  }, []);

  const load = useCallback(
    async (withFile = false) => {
      setLoading(true);
      setError(null);
      try {
        const [d, r, t, h] = await Promise.all([
          fetchDocument(documentId),
          fetchDocumentResult(documentId),
          fetchDocumentText(documentId),
          fetchDocumentHistory(documentId),
        ]);
        if (activeDocRef.current !== documentId) return;
        setDoc(d);
        setResult(r);
        setPages(t.pages);
        setHistory(Array.isArray(h.history) ? h.history : []);
        if (!dirtyRef.current) hydrateForm(r);
        if (withFile) {
          const url = await fetchAuthorizedFileUrl(documentId);
          if (activeDocRef.current !== documentId) {
            URL.revokeObjectURL(url);
            return;
          }
          const old = fileUrlRef.current;
          fileUrlRef.current = url;
          setFileUrl(url);
          if (old) URL.revokeObjectURL(old);
        }
      } catch (err) {
        if (activeDocRef.current !== documentId) return;
        setError(err instanceof Error ? err.message : "Failed to load document");
      } finally {
        if (activeDocRef.current === documentId) setLoading(false);
      }
    },
    [documentId, hydrateForm]
  );

  useEffect(() => {
    if (deleteTimerRef.current) window.clearTimeout(deleteTimerRef.current);
    deleteTimerRef.current = null;
    setDeleteArmed(false);
    activeDocRef.current = documentId;
    setDoc(null);
    setResult(null);
    setFileUrl(null);
    dirtyRef.current = false;
    setPreviewTab("file");
    void load(true);
    return () => {
      activeDocRef.current = null;
    };
  }, [documentId, load]);

  useEffect(
    () => () => {
      if (fileUrlRef.current) URL.revokeObjectURL(fileUrlRef.current);
      fileUrlRef.current = null;
      if (deleteTimerRef.current) window.clearTimeout(deleteTimerRef.current);
    },
    []
  );

  useEffect(() => {
    if (!doc || !ACTIVE.has(doc.status)) return;
    const id = window.setInterval(() => void load(), 3500);
    return () => window.clearInterval(id);
  }, [doc, load]);

  function markDirty() {
    dirtyRef.current = true;
  }

  function updateLineItem(index: number, key: keyof LineItem, value: string) {
    markDirty();
    setLineItems((prev) => prev.map((item, i) => (i === index ? { ...item, [key]: value } : item)));
  }
  function addLineItem() {
    markDirty();
    setLineItems((prev) => [...prev, { description: "", quantity: "", unit_price: "", amount: "" }]);
  }
  function removeLineItem(index: number) {
    markDirty();
    setLineItems((prev) => prev.filter((_, i) => i !== index));
  }

  async function persistFields(): Promise<DocumentResultResponse> {
    const updated = await patchDocumentResult(documentId, {
      fields: {
        ...form,
        subtotal: normalizeNumInput(form.subtotal),
        tax: normalizeNumInput(form.tax),
        total: normalizeNumInput(form.total),
      },
      line_items: lineItems.map((li) => ({
        description: li.description || null,
        quantity: normalizeNumInput(toInput(li.quantity)),
        unit_price: normalizeNumInput(toInput(li.unit_price)),
        amount: normalizeNumInput(toInput(li.amount)),
      })),
      reason: "Corrected in workspace inspector",
    });
    setResult(updated);
    hydrateForm(updated);
    return updated;
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await persistFields();
      const freshDoc = await fetchDocument(documentId);
      setDoc(freshDoc);
      setNotice("Corrections saved. Validation reran on the updated extraction.");
      onNotify?.("Corrections saved", "success");
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save corrections");
    } finally {
      setBusy(false);
    }
  }

  async function handleApproveAndSave() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (dirtyRef.current || !result?.extraction) {
        await persistFields();
      }
      await approveDocument(documentId, "Approved and saved in workspace");
      const [d, r, h] = await Promise.all([
        fetchDocument(documentId),
        fetchDocumentResult(documentId),
        fetchDocumentHistory(documentId),
      ]);
      setDoc(d);
      setResult(r);
      setHistory(Array.isArray(h.history) ? h.history : []);
      hydrateForm(r);
      setNotice("Approved & saved. Validation flags marked resolved on this record.");
      onNotify?.(`${d.filename} approved & saved`, "success");
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to approve and save document");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteClick() {
    if (!deleteArmed) {
      setDeleteArmed(true);
      if (deleteTimerRef.current) window.clearTimeout(deleteTimerRef.current);
      deleteTimerRef.current = window.setTimeout(() => {
        deleteTimerRef.current = null;
        setDeleteArmed(false);
      }, 4000);
      return;
    }
    if (deleteTimerRef.current) window.clearTimeout(deleteTimerRef.current);
    deleteTimerRef.current = null;
    setDeleteArmed(false);
    setBusy(true);
    try {
      await onDelete(documentId, doc?.filename ?? "Document", doc?.status ?? "");
    } finally {
      setBusy(false);
    }
  }

  async function handleReprocess() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await reprocessDocument(documentId);
      setNotice("Reprocessing queued.");
      await load(true);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reprocess document");
    } finally {
      setBusy(false);
    }
  }

  function buildExportPayload() {
    if (!doc) return null;
    return {
      document_id: doc._id,
      filename: doc.filename,
      file_type: doc.file_type,
      status: doc.status,
      page_count: doc.page_count,
      size_bytes: doc.size_bytes,
      created_at: doc.created_at,
      extraction_version: extraction?.version ?? null,
      fields: {
        invoice_number: form.invoice_number || null,
        invoice_date: form.invoice_date || null,
        supplier_name: form.supplier_name || null,
        customer_name: form.customer_name || null,
        subtotal: normalizeNumInput(form.subtotal),
        tax: normalizeNumInput(form.tax),
        total: normalizeNumInput(form.total),
        currency: form.currency || null,
      },
      line_items: lineItems.map((item) => ({
        description: item.description || null,
        quantity: item.quantity || null,
        unit_price: item.unit_price || null,
        amount: item.amount || null,
      })),
      validation_errors: issues.map((v) => ({
        rule_id: v.rule_id,
        severity: v.severity,
        field: v.field,
        message: v.message,
        resolved: v.resolved,
      })),
    };
  }

  async function handleCopyJson() {
    const payload = buildExportPayload();
    if (!payload) return;
    setError(null);
    setNotice(null);
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
      setNotice("Extraction JSON copied to clipboard.");
    } catch {
      setError("Clipboard is unavailable in this browser. Use Export JSON instead.");
    }
  }

  function handleExportJson() {
    const payload = buildExportPayload();
    if (!payload || !doc) return;
    setError(null);
    setNotice(null);
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    const base = doc.filename.replace(/\.[^.]+$/, "") || "document";
    anchor.href = url;
    anchor.download = `${base}-extraction.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setNotice("Exported extraction JSON.");
  }

  function buildReportHtml(): string | null {
    if (!doc) return null;
    const generated = new Date();
    const statusLabel = doc.status === "completed" ? "Approved" : doc.status.replace(/_/g, " ");
    const approved = doc.status === "completed";
    const totalChecks = issues.length;
    const resolvedChecks = issues.filter((v) => v.resolved).length;
    const openChecks = totalChecks - resolvedChecks;
    const currency = form.currency || doc.currency || "";
    const rows = lineItems.length
      ? lineItems
          .map(
            (item, index) => `
              <tr>
                <td class="idx">${String(index + 1).padStart(2, "0")}</td>
                <td>${escapeHtml(item.description || "—")}</td>
                <td class="num">${escapeHtml(item.quantity || "—")}</td>
                <td class="num">${escapeHtml(formatMoney(item.unit_price, currency))}</td>
                <td class="num strong">${escapeHtml(formatMoney(item.amount, currency))}</td>
              </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="empty">No line items recorded for this document.</td></tr>`;
    const checks = issues.length
      ? issues
          .map(
            (v) => `
              <li class="check ${v.resolved ? "ok" : "open"}">
                <span class="check-dot"></span>
                <div>
                  <div class="check-msg">${escapeHtml(v.message)}</div>
                  <div class="check-meta">${escapeHtml(v.rule_id)} · ${escapeHtml(v.field)} · ${escapeHtml(
                    v.resolved ? "resolved" : `${v.severity} open`
                  )}</div>
                </div>
              </li>`
          )
          .join("")
      : `<li class="check ok"><span class="check-dot"></span><div><div class="check-msg">No validation issues found.</div><div class="check-meta">All extraction rules passed.</div></div></li>`;
    const confidenceText = avgConfidence === null ? "—" : `${Math.round(avgConfidence * 100)}%`;

    return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escapeHtml(doc.filename)} · Extraction report</title>
<style>
  :root {
    --ink: #0F172A; --muted: #64748B; --faint: #94A3B8;
    --line: #E2E8F0; --soft: #F8FAFC; --accent: #2563EB;
    --good: #047857; --good-soft: #ECFDF5; --warn: #B45309; --warn-soft: #FFFBEB;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 48px 24px 56px;
    background: #F1F5F9; color: var(--ink);
    font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 14px; line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }
  .sheet {
    max-width: 860px; margin: 0 auto; background: #FFFFFF;
    border: 1px solid var(--line); border-radius: 18px; overflow: hidden;
    box-shadow: 0 1px 2px rgba(15,23,42,.05), 0 40px 80px -48px rgba(15,23,42,.35);
  }
  .banner {
    padding: 34px 40px 30px;
    background: linear-gradient(135deg, #0B1220 0%, #152744 58%, #1D3A63 100%);
    color: #F8FAFC;
  }
  .banner-top { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
  .brand { display: flex; align-items: center; gap: 10px; font-size: 12px; letter-spacing: .16em; text-transform: uppercase; color: #CBD5E1; }
  .brand-mark { width: 22px; height: 22px; border-radius: 6px; background: #FFFFFF; display: grid; place-items: center; color: #0B1220; font-weight: 700; font-size: 11px; letter-spacing: 0; }
  .badge {
    display: inline-flex; align-items: center; gap: 8px;
    padding: 6px 12px; border-radius: 999px; font-size: 11px; font-weight: 600;
    letter-spacing: .06em; text-transform: uppercase;
    border: 1px solid rgba(255,255,255,.22); color: #E2E8F0; background: rgba(255,255,255,.08);
  }
  .badge.good { color: #A7F3D0; border-color: rgba(16,185,129,.45); background: rgba(16,185,129,.14); }
  .badge.warn { color: #FDE68A; border-color: rgba(245,158,11,.45); background: rgba(245,158,11,.14); }
  .badge-dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
  h1 { margin: 24px 0 6px; font-size: 26px; line-height: 1.2; letter-spacing: -.03em; font-weight: 600; }
  .banner-sub { margin: 0; font-size: 13px; color: #93A4BC; }
  .banner-meta { margin-top: 22px; display: flex; flex-wrap: wrap; gap: 26px; font-size: 11px; color: #93A4BC; }
  .banner-meta strong { display: block; margin-top: 3px; font-size: 12.5px; font-weight: 500; color: #E2E8F0; }
  .body { padding: 34px 40px 40px; }
  .section-label { font-size: 10.5px; font-weight: 600; letter-spacing: .14em; text-transform: uppercase; color: var(--faint); }
  .kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin: 14px 0 34px; }
  .kpi { border: 1px solid var(--line); border-radius: 12px; padding: 16px 18px; background: var(--soft); }
  .kpi-label { font-size: 10.5px; font-weight: 600; letter-spacing: .11em; text-transform: uppercase; color: var(--faint); }
  .kpi-value { margin-top: 8px; font-size: 22px; font-weight: 600; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
  .kpi-note { margin-top: 4px; font-size: 11.5px; color: var(--muted); }
  .meta-grid { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 0; border-top: 1px solid var(--line); }
  .meta-cell { padding: 13px 0; border-bottom: 1px solid var(--line); }
  .meta-cell:nth-child(odd) { padding-right: 24px; }
  .meta-key { font-size: 11px; color: var(--faint); }
  .meta-val { margin-top: 3px; font-size: 13px; color: var(--ink); word-break: break-word; font-variant-numeric: tabular-nums; }
  table { width: 100%; border-collapse: collapse; margin-top: 14px; }
  thead th {
    padding: 10px 12px; text-align: left; font-size: 10.5px; font-weight: 600;
    letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
    border-bottom: 1px solid var(--line); background: var(--soft);
  }
  thead th:first-child { border-top-left-radius: 10px; border-bottom-left-radius: 10px; width: 40px; }
  thead th:last-child { border-top-right-radius: 10px; border-bottom-right-radius: 10px; }
  tbody td { padding: 12px; border-bottom: 1px solid var(--line); font-size: 13px; vertical-align: top; }
  tbody tr:last-child td { border-bottom: 0; }
  td.idx { color: var(--faint); font-variant-numeric: tabular-nums; font-size: 11.5px; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  td.strong { font-weight: 600; }
  td.empty { text-align: center; color: var(--muted); padding: 22px; }
  .totals { margin-top: 14px; margin-left: auto; width: min(320px, 100%); }
  .totals-row { display: flex; justify-content: space-between; padding: 7px 12px; font-variant-numeric: tabular-nums; }
  .totals-row span:first-child { color: var(--muted); }
  .totals-row.grand { border-top: 1px solid var(--line); margin-top: 4px; padding-top: 10px; font-weight: 600; font-size: 15px; }
  .checks { list-style: none; margin: 14px 0 0; padding: 0; display: grid; gap: 8px; }
  .check { display: flex; gap: 10px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 10px; background: #FFFFFF; }
  .check-dot { margin-top: 6px; width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--good); }
  .check.open .check-dot { background: #D97706; }
  .check-msg { font-size: 13px; }
  .check-meta { margin-top: 2px; font-size: 11px; color: var(--faint); font-variant-numeric: tabular-nums; }
  .divider { height: 1px; background: var(--line); margin: 32px 0 26px; }
  .footer { display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; font-size: 11px; color: var(--faint); }
  .footer strong { color: var(--muted); font-weight: 500; }
  @media print {
    body { background: #FFFFFF; padding: 0; font-size: 12px; }
    .sheet { border: 0; border-radius: 0; box-shadow: none; max-width: none; }
    .banner { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    .kpi, thead th { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    .kpis, table, .checks { break-inside: avoid; }
  }
</style>
</head>
<body>
  <main class="sheet">
    <header class="banner">
      <div class="banner-top">
        <div class="brand"><span class="brand-mark">DI</span> DocIntel · Extraction report</div>
        <span class="badge ${approved ? "good" : "warn"}"><span class="badge-dot"></span>${escapeHtml(statusLabel)}</span>
      </div>
      <h1>${escapeHtml(doc.filename)}</h1>
      <p class="banner-sub">${escapeHtml(supplier)} · ${escapeHtml(invoiceNo)}</p>
      <div class="banner-meta">
        <div>Document type<strong>${escapeHtml(doc.file_type.toUpperCase())}</strong></div>
        <div>Pages<strong>${escapeHtml(doc.page_count || 1)}</strong></div>
        <div>Confidence<strong>${escapeHtml(confidenceText)}</strong></div>
        <div>Generated<strong>${escapeHtml(fmtDate(generated.toISOString()))}</strong></div>
      </div>
    </header>
    <div class="body">
      <div class="section-label">Summary</div>
      <div class="kpis">
        <div class="kpi">
          <div class="kpi-label">Total amount</div>
          <div class="kpi-value">${escapeHtml(formatMoney(form.total, currency))}</div>
          <div class="kpi-note">${escapeHtml(currency || "No currency detected")}</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Line items</div>
          <div class="kpi-value">${escapeHtml(lineItems.length)}</div>
          <div class="kpi-note">Itemized on this document</div>
        </div>
        <div class="kpi">
          <div class="kpi-label">Validation</div>
          <div class="kpi-value">${openChecks === 0 ? "Passed" : `${openChecks} open`}</div>
          <div class="kpi-note">${escapeHtml(resolvedChecks)} of ${escapeHtml(totalChecks)} checks resolved</div>
        </div>
      </div>

      <div class="section-label">Document &amp; supplier</div>
      <div class="meta-grid">
        <div class="meta-cell"><div class="meta-key">Supplier</div><div class="meta-val">${escapeHtml(supplier)}</div></div>
        <div class="meta-cell"><div class="meta-key">Invoice number</div><div class="meta-val">${escapeHtml(invoiceNo)}</div></div>
        <div class="meta-cell"><div class="meta-key">File name</div><div class="meta-val">${escapeHtml(doc.filename)}</div></div>
        <div class="meta-cell"><div class="meta-key">Invoice date</div><div class="meta-val">${escapeHtml(form.invoice_date || "—")}</div></div>
        <div class="meta-cell"><div class="meta-key">Status</div><div class="meta-val">${escapeHtml(statusLabel)}</div></div>
        <div class="meta-cell"><div class="meta-key">File size</div><div class="meta-val">${escapeHtml(fmtBytes(doc.size_bytes))}</div></div>
        <div class="meta-cell"><div class="meta-key">Customer</div><div class="meta-val">${escapeHtml(form.customer_name || "—")}</div></div>
        <div class="meta-cell"><div class="meta-key">Document ID</div><div class="meta-val">${escapeHtml(doc._id)}</div></div>
      </div>

      <div class="divider"></div>
      <div class="section-label">Itemized lines</div>
      <table>
        <thead>
          <tr><th>#</th><th>Description</th><th class="num">Qty</th><th class="num">Unit price</th><th class="num">Amount</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <div class="totals">
        <div class="totals-row"><span>Subtotal</span><span>${escapeHtml(formatMoney(form.subtotal, currency))}</span></div>
        <div class="totals-row"><span>Tax</span><span>${escapeHtml(formatMoney(form.tax, currency))}</span></div>
        <div class="totals-row grand"><span>Total</span><span>${escapeHtml(formatMoney(form.total, currency))}</span></div>
      </div>

      <div class="divider"></div>
      <div class="section-label">Validation checks · ${escapeHtml(openChecks === 0 ? "all clear" : `${openChecks} open`)}</div>
      <ul class="checks">${checks}</ul>

      <div class="divider"></div>
      <div class="footer">
        <span>Generated by <strong>DocIntel</strong> on ${escapeHtml(fmtDate(generated.toISOString()))}</span>
        <span>Extraction ${escapeHtml(extraction?.version ? `v${extraction.version}` : "—")} · ${escapeHtml(extraction?.source || "workspace")} · Report ${escapeHtml(
          generated.getTime().toString(36).toUpperCase()
        )}</span>
      </div>
    </div>
  </main>
</body>
</html>`;
  }

  function handleDownloadReport() {
    if (!doc) return;
    setError(null);
    setNotice(null);
    const html = buildReportHtml();
    if (!html) return;
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    const base = doc.filename.replace(/\.[^.]+$/, "") || "document";
    anchor.href = url;
    anchor.download = `${base}-extraction-report.html`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setNotice("Executive extraction report downloaded.");
    onNotify?.("Report downloaded", "success");
  }

  async function handleDownloadPdfReport() {
    if (!doc) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const blob = await fetchDocumentPdfReport(documentId);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      const base = doc.filename.replace(/\.[^.]+$/, "") || "document";
      anchor.href = url;
      anchor.download = `${base}-extraction-report.pdf`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice("PDF extraction report downloaded.");
      onNotify?.("PDF report downloaded", "success");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not download the PDF report.");
    } finally {
      setBusy(false);
    }
  }

  const issues = result?.validation_errors ?? [];
  const unresolved = issues.filter((v) => !v.resolved);
  const extraction = result?.extraction;
  const isImage = doc ? ["jpg", "png", "tiff"].includes(doc.file_type.toLowerCase()) : false;
  const isPdf = doc ? doc.file_type.toLowerCase() === "pdf" : false;
  const confidence = extraction?.field_confidence ?? {};
  const evidence = extraction?.source_evidence ?? {};

  const supplier = form.supplier_name || doc?.supplier_name || "Unassigned supplier";
  const invoiceNo = form.invoice_number || "No invoice number";
  const amount = form.total ? `${form.currency || doc?.currency || ""} ${form.total}`.trim() : null;

  const checkSummary = useMemo(
    () => ({ open: unresolved.length, resolved: issues.length - unresolved.length }),
    [unresolved.length, issues.length]
  );

  const avgConfidence = useMemo(() => {
    const values = Object.values(confidence).filter(
      (value): value is number => typeof value === "number" && Number.isFinite(value)
    );
    if (values.length === 0) return null;
    return values.reduce((sum, value) => sum + value, 0) / values.length;
  }, [confidence]);

  if (loading && !doc) {
    return (
      <aside className="inspector" aria-label="Document inspector">
        <div className="inspector-empty">
          <span className="eyebrow">Loading document</span>
          <p className="muted">Fetching extraction and validation state…</p>
        </div>
      </aside>
    );
  }

  if (!doc) {
    return (
      <aside className="inspector" aria-label="Document inspector">
        <div className="inspector-empty">
          <span className="eyebrow">Document unavailable</span>
          <p className="muted">{error || "Select a document from the list to inspect it."}</p>
        </div>
      </aside>
    );
  }

  return (
    <aside className="inspector" aria-label="Document inspector">
      <div className="inspector-head">
        <div className="inspector-ident">
          <div className="inspector-tags">
            <StatusBadge status={doc.status} />
            <span className="format-tag">{doc.file_type}</span>
            {doc.flag_count > 0 && (
              <span className="badge badge-warning">
                {doc.flag_count} {doc.flag_count === 1 ? "check" : "checks"}
              </span>
            )}
          </div>
          <h2 className="inspector-title" title={doc.filename}>
            {doc.filename}
          </h2>
          <div className="inspector-sub">
            {invoiceNo} · {supplier}
            {amount ? ` · ${amount}` : ""}
          </div>
        </div>
        <div className="inspector-actions">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void handleCopyJson()}
            disabled={busy}
            title="Copy the current extraction as JSON"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <rect x="9" y="9" width="11" height="11" rx="2" />
              <path d="M15 6.5V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v8.5A1.5 1.5 0 0 0 5 15h1.5" />
            </svg>
            Copy JSON
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={handleExportJson}
            disabled={busy}
            title="Download the current extraction as JSON"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 3.5v11" />
              <path d="m7.5 10 4.5 4.5 4.5-4.5" />
              <path d="M4.5 18.5v.5a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-.5" />
            </svg>
            Export JSON
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm report-btn"
            onClick={handleDownloadReport}
            disabled={busy}
            title="Download an executive, print-ready extraction report"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6.5 3.5h8L18.5 7.5v13a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-16a1 1 0 0 1 1-1Z" />
              <path d="M14 3.5v4h4.5" />
              <path d="M9 13h6M9 16.5h4" />
            </svg>
            Download HTML
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm report-btn"
            onClick={() => void handleDownloadPdfReport()}
            disabled={busy || !extraction}
            title={extraction ? "Download an executive extraction report as PDF" : "PDF reports are available after extraction"}
          >
            Download PDF
          </button>
          <button
            type="button"
            className={`btn btn-ghost btn-sm delete-action ${deleteArmed ? "is-armed" : ""}`}
            onClick={handleDeleteClick}
            disabled={busy}
            title={deleteArmed ? "Click again to permanently remove this document" : "Delete this document"}
            aria-live="polite"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4.5 7h15" />
              <path d="M9.5 7V4.8a1.3 1.3 0 0 1 1.3-1.3h2.4a1.3 1.3 0 0 1 1.3 1.3V7" />
              <path d="M6.5 7 7.4 19a1.5 1.5 0 0 0 1.5 1.4h6.2a1.5 1.5 0 0 0 1.5-1.4L17.5 7" />
              <path d="M10.5 11v5.5M13.5 11v5.5" />
            </svg>
            {deleteArmed ? "Confirm delete" : "Delete"}
          </button>
        </div>
      </div>

      {error && <div className="inline-error">{error}</div>}
      {!error && doc.error && (
        <div className="inline-error">
          Extraction failed{looksLikeApiKeyError(doc.error.message) ? " — API key rejected" : ""}.
          {doc.error.message ? ` ${doc.error.message}` : ""}
          {looksLikeApiKeyError(doc.error.message) && (
            <span className="error-hint">
              Update the API key in the header API Key menu or Admin panel, then choose Reprocess.
              Leaving the key blank uses the workspace default key.
            </span>
          )}
        </div>
      )}
      {notice && <div className="inline-success">{notice}</div>}

      <div className="inspector-body">
        <form className="review-form" id="review-form" onSubmit={handleSave}>
          <div className="section-head">
            <h3>Structured fields</h3>
            <div className="section-meta">
              {avgConfidence !== null && (
                <span className={`conf-summary mono ${confidenceClass(avgConfidence)}`}>
                  Avg confidence {Math.round(avgConfidence * 100)}%
                </span>
              )}
              <span className="small muted mono">
                {extraction ? `v${extraction.version} · ${extraction.source}` : "No extraction"}
              </span>
            </div>
          </div>

          <div className="review-grid">
            {SCALAR_FIELDS.map(({ key, label, mono, span }) => {
              const conf = confidence[key];
              const ev = evidence[key];
              return (
                <label className={`review-field ${span ? "span-2" : ""}`} key={key}>
                  <span className="review-label">
                    {label}
                    {typeof conf === "number" && (
                      <span className={`conf ${confidenceClass(conf)} mono`}>{Math.round(conf * 100)}%</span>
                    )}
                  </span>
                  <input
                    className={mono ? "input-mono" : undefined}
                    value={form[key]}
                    placeholder={key === "invoice_date" ? "YYYY-MM-DD" : undefined}
                    onChange={(e) => {
                      markDirty();
                      setForm((prev) => ({ ...prev, [key]: e.target.value }));
                    }}
                  />
                  {ev && (
                    <span className="review-evidence truncate" title={ev}>
                      “{ev}”
                    </span>
                  )}
                </label>
              );
            })}
          </div>

          <div className="section-head">
            <h3>Line items</h3>
            <button type="button" className="btn btn-ghost btn-sm" onClick={addLineItem}>
              Add row
            </button>
          </div>

          <div className="line-grid" role="table" aria-label="Line items">
            <div className="line-grid-head" role="row">
              <span role="columnheader">Description</span>
              <span role="columnheader">Qty</span>
              <span role="columnheader">Unit price</span>
              <span role="columnheader">Amount</span>
              <span role="columnheader" />
            </div>
            {lineItems.length === 0 ? (
              <div className="line-empty">No line items extracted. Add a row to begin.</div>
            ) : (
              lineItems.map((li, idx) => (
                <div className="line-grid-row" role="row" key={idx}>
                  <input
                    role="cell"
                    aria-label={`Line ${idx + 1} description`}
                    value={toInput(li.description)}
                    onChange={(e) => updateLineItem(idx, "description", e.target.value)}
                  />
                  <input
                    role="cell"
                    aria-label={`Line ${idx + 1} quantity`}
                    className="num"
                    value={toInput(li.quantity)}
                    onChange={(e) => updateLineItem(idx, "quantity", e.target.value)}
                  />
                  <input
                    role="cell"
                    aria-label={`Line ${idx + 1} unit price`}
                    className="num"
                    value={toInput(li.unit_price)}
                    onChange={(e) => updateLineItem(idx, "unit_price", e.target.value)}
                  />
                  <input
                    role="cell"
                    aria-label={`Line ${idx + 1} amount`}
                    className="num"
                    value={toInput(li.amount)}
                    onChange={(e) => updateLineItem(idx, "amount", e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm line-remove"
                    onClick={() => removeLineItem(idx)}
                    aria-label={`Remove line ${idx + 1}`}
                  >
                    ×
                  </button>
                </div>
              ))
            )}
          </div>

          <div className="totals">
            <div className="totals-row">
              <span>Subtotal</span>
              <span>{form.subtotal || "—"}</span>
            </div>
            <div className="totals-row">
              <span>Tax</span>
              <span>{form.tax || "—"}</span>
            </div>
            <div className="totals-row total">
              <span>Total</span>
              <span>{form.total ? `${form.currency || ""} ${form.total}`.trim() : "—"}</span>
            </div>
          </div>
        </form>

        <section className="validation-panel" aria-label="Validation checks">
          <div className="section-head">
            <h3>Validation checks</h3>
            <span className="small muted mono">
              {checkSummary.open} open · {checkSummary.resolved} resolved
            </span>
          </div>
          {issues.length === 0 ? (
            <div className="inspector-empty compact">
              <p className="muted">No validation issues on this extraction.</p>
            </div>
          ) : (
            <div className="validation-list">
              {issues.map((v, i) => (
                <div
                  key={`${v.rule_id}-${i}`}
                  className={`validation-item severity-${v.severity === "error" ? "error" : "warning"} ${
                    v.resolved ? "resolved" : ""
                  }`}
                >
                  <div className="validation-top">
                    <span
                      className={`validation-sev ${
                        v.resolved ? "resolved" : v.severity === "error" ? "error" : "warning"
                      }`}
                    >
                      {v.resolved ? "Resolved" : v.severity}
                    </span>
                    <span className="validation-msg" style={{ margin: 0 }}>
                      {v.message}
                    </span>
                  </div>
                  <div className="validation-values mono">
                    {v.rule_id} · {v.field}
                    {v.resolved ? " · resolved" : ""}
                    {v.expected !== undefined &&
                      ` · expected ${JSON.stringify(v.expected)} · actual ${JSON.stringify(v.actual)}`}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="preview-panel" aria-label="Document preview">
          <div className="section-head">
            <h3>Document</h3>
            <div className="segmented" role="group" aria-label="Preview mode">
              <button
                type="button"
                className={`segmented-btn ${previewTab === "file" ? "active" : ""}`}
                onClick={() => setPreviewTab("file")}
              >
                FILE
              </button>
              <button
                type="button"
                className={`segmented-btn ${previewTab === "text" ? "active" : ""}`}
                onClick={() => setPreviewTab("text")}
              >
                TEXT
              </button>
            </div>
          </div>

          {previewTab === "file" ? (
            fileUrl ? (
              isImage ? (
                <img src={fileUrl} alt={doc.filename} className="preview-image" />
              ) : isPdf ? (
                <iframe title="Document preview" src={fileUrl} className="preview-frame" />
              ) : (
                <div className="preview-placeholder">
                  Inline preview is not available for {doc.file_type.toUpperCase()}. Switch to the
                  text view.
                </div>
              )
            ) : (
              <div className="preview-placeholder">Loading preview…</div>
            )
          ) : pages.length > 0 ? (
            <div className="text-stack">
              {pages.map((p) => (
                <div key={p.page_no}>
                  <div className="small muted mono text-meta">
                    Page {p.page_no}
                    {p.ocr_used ? ` · OCR ${p.ocr_confidence ?? "—"}%` : " · digital"}
                  </div>
                  <pre className="text-preview">{p.text || "(no text extracted)"}</pre>
                </div>
              ))}
            </div>
          ) : (
            <div className="preview-placeholder">No extracted text available.</div>
          )}
        </section>

        <section className="activity-panel" aria-label="Processing history">
          <div className="section-head">
            <h3>Activity</h3>
            <span className="small muted mono">{history.length} events</span>
          </div>
          {history.length === 0 ? (
            <div className="inspector-empty compact">
              <p className="muted">No processing history recorded.</p>
            </div>
          ) : (
            <ol className="timeline">
              {history.map((h, i) => {
                const keySource = h.stage === "ai_extracting" ? h.metadata?.key_source : null;
                const keySourceLabel =
                  keySource === "user"
                    ? "Custom Google AI Studio key"
                    : keySource === "runtime"
                      ? "Configured runtime/environment key"
                      : null;
                return (
                  <li key={`${h.stage}-${h.started_at}-${i}`}>
                    <span className={`timeline-dot ${h.status}`} aria-hidden="true" />
                    <div className="timeline-body">
                      <div className="timeline-top">
                        <span className="mono small">{h.stage}</span>
                        <StatusBadge status={h.status} />
                        <span className="mono small muted">{fmtDuration(h.duration_ms)}</span>
                      </div>
                      <div className="timeline-meta mono">
                        Attempt {h.attempt} · {fmtDate(h.finished_at)}
                        {keySourceLabel && <span className="timeline-key-source"> · {keySourceLabel}</span>}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ol>
          )}

          {result?.corrections && result.corrections.length > 0 && (
            <>
              <div className="section-head">
                <h3>Corrections</h3>
                <span className="small muted mono">{result.corrections.length}</span>
              </div>
              <div className="correction-list">
                {result.corrections.slice(0, 20).map((c, i) => (
                  <div className="correction-row" key={`${c.field}-${c.created_at}-${i}`}>
                    <span className="mono">{c.field}</span>
                    <span className="muted mono truncate">{String(c.old_value ?? "—")}</span>
                    <span className="mono truncate">{String(c.new_value ?? "—")}</span>
                    <span className="muted mono">{fmtDate(c.created_at)}</span>
                  </div>
                ))}
              </div>
            </>
          )}
        </section>
      </div>

      <div className="inspector-foot">
        <div className="doc-facts">
          <span className="mono">{fmtBytes(doc.size_bytes)}</span>
          <span className="mono">
            Pages {doc.pages_done}/{doc.page_count}
          </span>
          <span className="mono" title={doc._id}>
            {doc._id.slice(0, 12)}…
          </span>
        </div>
        <div className="actions">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void handleReprocess()}
            disabled={busy || loading}
          >
            Reprocess
          </button>
          <button type="submit" form="review-form" className="btn btn-ghost btn-sm" disabled={busy}>
            {busy ? "Working…" : "Save edits"}
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm approve-btn"
            onClick={() => void handleApproveAndSave()}
            disabled={busy}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="m4.5 12.5 4.5 4.5L19.5 6.5" />
            </svg>
            {busy ? "Saving…" : doc.status === "completed" ? "Re-approve & save" : "Approve & Save"}
          </button>
        </div>
      </div>
    </aside>
  );
}
