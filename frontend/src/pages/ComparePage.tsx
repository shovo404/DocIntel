import { useEffect, useMemo, useState } from "react";
import { fetchDocuments, fetchDocumentResult } from "../api/client";
import type { DocumentSummary, ExtractionResult, LineItem } from "../types";

type CompareMode = "pdf-pdf" | "pdf-spreadsheet";
type MatchStatus = "match" | "different" | "missing";

interface ComparisonRow {
  field: string;
  source: string;
  comparison: string;
  status: MatchStatus;
}

const SCALAR_FIELDS = [
  ["Invoice number", "invoice_number", false],
  ["Invoice date", "invoice_date", false],
  ["Supplier", "supplier_name", false],
  ["Customer", "customer_name", false],
  ["Subtotal", "subtotal", true],
  ["Tax", "tax", true],
  ["Total", "total", true],
  ["Currency", "currency", false],
] as const;

function present(value: unknown): string {
  return value === null || value === undefined || String(value).trim() === "" ? "—" : String(value);
}

function normalized(value: unknown): string {
  return String(value ?? "").trim().toLocaleLowerCase();
}

function valuesMatch(left: unknown, right: unknown, numeric: boolean): boolean {
  if (left === null || left === undefined || String(left).trim() === "") {
    return right === null || right === undefined || String(right).trim() === "";
  }
  if (right === null || right === undefined || String(right).trim() === "") return false;
  if (numeric) {
    const leftNumber = Number(left);
    const rightNumber = Number(right);
    if (Number.isFinite(leftNumber) && Number.isFinite(rightNumber)) {
      return Math.abs(leftNumber - rightNumber) <= 0.01;
    }
  }
  return normalized(left) === normalized(right);
}

function lineItemValue(item: LineItem | undefined): string {
  if (!item) return "—";
  return [
    `Description: ${present(item.description)}`,
    `Qty: ${present(item.quantity)}`,
    `Unit: ${present(item.unit_price)}`,
    `Amount: ${present(item.amount)}`,
  ].join(" · ");
}

function lineItemsMatch(left: LineItem, right: LineItem): boolean {
  return (
    valuesMatch(left.description, right.description, false) &&
    valuesMatch(left.quantity, right.quantity, true) &&
    valuesMatch(left.unit_price, right.unit_price, true) &&
    valuesMatch(left.amount, right.amount, true)
  );
}

export function compareExtractions(
  left: ExtractionResult,
  right: ExtractionResult
): ComparisonRow[] {
  const rows: ComparisonRow[] = SCALAR_FIELDS.map(([label, key, numeric]) => {
    const leftValue = left[key];
    const rightValue = right[key];
    const bothMissing =
      (leftValue === null || String(leftValue).trim() === "") &&
      (rightValue === null || String(rightValue).trim() === "");
    return {
      field: label,
      source: present(leftValue),
      comparison: present(rightValue),
      status: bothMissing ? "missing" : valuesMatch(leftValue, rightValue, numeric) ? "match" : "different",
    };
  });

  const lineCount = Math.max(left.line_items.length, right.line_items.length);
  for (let index = 0; index < lineCount; index += 1) {
    const leftItem = left.line_items[index];
    const rightItem = right.line_items[index];
    rows.push({
      field: `Line item ${index + 1}`,
      source: lineItemValue(leftItem),
      comparison: lineItemValue(rightItem),
      status: !leftItem || !rightItem
        ? "different"
        : lineItemsMatch(leftItem, rightItem)
          ? "match"
          : "different",
    });
  }
  return rows;
}

function isPdf(doc: DocumentSummary): boolean {
  return doc.file_type.toLowerCase() === "pdf";
}

function isSpreadsheet(doc: DocumentSummary): boolean {
  return ["xlsx", "xls", "csv"].includes(doc.file_type.toLowerCase());
}

export function ComparePage() {
  const [mode, setMode] = useState<CompareMode>("pdf-pdf");
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [sourceId, setSourceId] = useState("");
  const [comparisonId, setComparisonId] = useState("");
  const [rows, setRows] = useState<ComparisonRow[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [comparing, setComparing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchDocuments({ page: 1, page_size: 100 })
      .then((response) => {
        if (!active) return;
        setDocuments(response.items);
        setTotal(response.total);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load documents.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const pdfDocuments = useMemo(() => documents.filter(isPdf), [documents]);
  const comparisonDocuments = useMemo(
    () => (mode === "pdf-pdf" ? pdfDocuments : documents.filter(isSpreadsheet)),
    [documents, mode, pdfDocuments]
  );

  useEffect(() => {
    if (!pdfDocuments.some((doc) => doc._id === sourceId)) {
      setSourceId(pdfDocuments[0]?._id ?? "");
    }
    if (!comparisonDocuments.some((doc) => doc._id === comparisonId) || comparisonId === sourceId) {
      setComparisonId(comparisonDocuments.find((doc) => doc._id !== sourceId)?._id ?? "");
    }
  }, [comparisonDocuments, comparisonId, pdfDocuments, sourceId]);

  async function loadMore() {
    setLoading(true);
    setError(null);
    try {
      const page = Math.floor(documents.length / 100) + 1;
      const response = await fetchDocuments({ page, page_size: 100 });
      setDocuments((current) => [...current, ...response.items]);
      setTotal(response.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load more documents.");
    } finally {
      setLoading(false);
    }
  }

  async function runComparison() {
    if (!sourceId || !comparisonId) return;
    setComparing(true);
    setError(null);
    setRows(null);
    try {
      const [source, comparison] = await Promise.all([
        fetchDocumentResult(sourceId),
        fetchDocumentResult(comparisonId),
      ]);
      if (!source.extraction || !comparison.extraction) {
        throw new Error("Both documents need a completed extraction before they can be compared.");
      }
      setRows(compareExtractions(source.extraction, comparison.extraction));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not compare these documents.");
    } finally {
      setComparing(false);
    }
  }

  const matchCount = rows?.filter((row) => row.status === "match").length ?? 0;
  const differenceCount = rows?.filter((row) => row.status === "different").length ?? 0;
  const missingCount = rows?.filter((row) => row.status === "missing").length ?? 0;

  return (
    <div className="compare-page">
      <div className="page-header">
        <div>
          <h1>Cross-check documents</h1>
          <p>Compare extracted invoice fields and line items between a PDF and another source.</p>
        </div>
      </div>
      {error && <div className="inline-error" role="alert">{error}</div>}
      <section className="card card-pad compare-controls">
        <div className="form-grid">
          <div className="field">
            <label htmlFor="compare-mode">Comparison type</label>
            <select
              id="compare-mode"
              value={mode}
              onChange={(event) => {
                setMode(event.target.value as CompareMode);
                setRows(null);
              }}
            >
              <option value="pdf-pdf">PDF to PDF</option>
              <option value="pdf-spreadsheet">PDF to Excel / CSV</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="compare-source">Source PDF</label>
            <select
              id="compare-source"
              value={sourceId}
              onChange={(event) => {
                setSourceId(event.target.value);
                setRows(null);
              }}
            >
              <option value="">Select a PDF</option>
              {pdfDocuments.map((doc) => <option key={doc._id} value={doc._id}>{doc.filename}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="compare-target">
              {mode === "pdf-pdf" ? "Comparison PDF" : "Comparison spreadsheet"}
            </label>
            <select
              id="compare-target"
              value={comparisonId}
              onChange={(event) => {
                setComparisonId(event.target.value);
                setRows(null);
              }}
            >
              <option value="">Select a document</option>
              {comparisonDocuments
                .filter((doc) => doc._id !== sourceId)
                .map((doc) => <option key={doc._id} value={doc._id}>{doc.filename}</option>)}
            </select>
          </div>
        </div>
        <div className="actions compare-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void runComparison()}
            disabled={comparing || !sourceId || !comparisonId}
          >
            {comparing ? "Comparing…" : "Compare extracted data"}
          </button>
          <span className="small muted">
            {loading ? "Loading documents…" : `${documents.length} of ${total} documents loaded`}
          </span>
          {documents.length < total && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => void loadMore()} disabled={loading}>
              Load more
            </button>
          )}
        </div>
      </section>

      {rows && (
        <>
          <div className="compare-summary-grid" role="group" aria-label="Comparison summary">
            <article className="compare-summary-card match">
              <span>Matches</span>
              <strong>{matchCount}</strong>
              <small>Values agree</small>
            </article>
            <article className="compare-summary-card different">
              <span>Differences</span>
              <strong>{differenceCount}</strong>
              <small>Review these values</small>
            </article>
            <article className="compare-summary-card missing">
              <span>Missing on both</span>
              <strong>{missingCount}</strong>
              <small>Not available to compare</small>
            </article>
          </div>
          <section className="card compare-results">
            <div className="card-header">
              <h2>Comparison results</h2>
              <span className="small muted">
                {matchCount} match · {differenceCount} difference · {missingCount} missing on both
              </span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Field</th><th>Source PDF</th><th>Comparison</th><th>Result</th></tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.field}>
                      <td>{row.field}</td>
                      <td>{row.source}</td>
                      <td>{row.comparison}</td>
                      <td><span className={`compare-status ${row.status}`}>{row.status}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
