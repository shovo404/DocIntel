import { FormEvent, useState } from "react";
import { searchDocuments } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import type { SearchItem } from "../types";

interface Props {
  onOpenDocument: (id: string) => void;
}

export function SearchPage({ onOpenDocument }: Props) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"hybrid" | "keyword" | "semantic">("hybrid");
  const [supplier, setSupplier] = useState("");
  const [currency, setCurrency] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [amountMin, setAmountMin] = useState("");
  const [amountMax, setAmountMax] = useState("");
  const [results, setResults] = useState<SearchItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runSearch(e: FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await searchDocuments({
        query: query.trim(),
        mode,
        supplier: supplier || undefined,
        currency: currency || undefined,
        status: statusFilter || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        amount_min: amountMin || undefined,
        amount_max: amountMax || undefined,
      });
      setResults(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Search Documents</h1>
          <p>Find documents by content, supplier, amount, and extracted fields.</p>
        </div>
      </div>

      {error && <div className="banner banner-error">{error}</div>}

      <div className="card card-pad" style={{ marginBottom: "1.25rem" }}>
        <form onSubmit={runSearch}>
          <div className="form-grid">
            <div className="field span-2">
              <label htmlFor="search-query">Search query</label>
              <input
                id="search-query"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search invoices, suppliers, line items or amounts…"
              />
            </div>
            <div className="field">
              <span className="field-label">Mode</span>
              <div className="segmented" role="group" aria-label="Search mode">
                {(["hybrid", "keyword", "semantic"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className={`segmented-btn ${mode === m ? "active" : ""}`}
                    aria-pressed={mode === m}
                    onClick={() => setMode(m)}
                  >
                    {m.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
            <div className="field">
              <label htmlFor="search-status">Status</label>
              <select id="search-status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">Any status</option>
                <option value="completed">completed</option>
                <option value="needs_review">needs_review</option>
                <option value="failed">failed</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="search-supplier">Supplier</label>
              <input id="search-supplier" value={supplier} onChange={(e) => setSupplier(e.target.value)} placeholder="Supplier name" />
            </div>
            <div className="field">
              <label htmlFor="search-currency">Currency</label>
              <input id="search-currency" value={currency} onChange={(e) => setCurrency(e.target.value)} placeholder="USD, BDT…" className="input-mono" />
            </div>
            <div className="field">
              <label htmlFor="search-date-from">Date from</label>
              <input id="search-date-from" type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="search-date-to">Date to</label>
              <input id="search-date-to" type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="search-amount-min">Amount min</label>
              <input id="search-amount-min" value={amountMin} onChange={(e) => setAmountMin(e.target.value)} placeholder="0.00" className="input-mono" />
            </div>
            <div className="field">
              <label htmlFor="search-amount-max">Amount max</label>
              <input id="search-amount-max" value={amountMax} onChange={(e) => setAmountMax(e.target.value)} placeholder="10000.00" className="input-mono" />
            </div>
          </div>
          <div className="actions" style={{ marginTop: "1rem" }}>
            <button type="submit" className="btn btn-primary" disabled={loading || !query.trim()}>
              {loading ? "Searching…" : "Search"}
            </button>
            {results && <span className="small muted mono">{total} result{total === 1 ? "" : "s"}</span>}
          </div>
        </form>
      </div>

      {results && (
        <div className="card">
          <div className="card-header">
            <h2>Results</h2>
            <span className="small muted">Click a row to open the document</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Document</th>
                  <th>Supplier</th>
                  <th className="cell-num">Total</th>
                  <th>Status</th>
                  <th>Page</th>
                  <th>Snippet</th>
                  <th className="cell-num">Score</th>
                </tr>
              </thead>
              <tbody>
                {results.length === 0 ? (
                  <tr><td colSpan={7} className="empty-state">No results found.</td></tr>
                ) : results.map((r, idx) => (
                  <tr key={`${r.document_id}-${r.page_no}-${idx}`} className="row-clickable" onClick={() => onOpenDocument(r.document_id)}
                    tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") onOpenDocument(r.document_id); }}>
                    <td>
                      <div style={{ fontWeight: 500 }}>{r.filename}</div>
                      <div className="small muted"><span className="format-tag">{r.file_type}</span></div>
                    </td>
                    <td className="cell-muted">{r.supplier_name || "—"}</td>
                    <td className="cell-num">{r.total ? `${r.currency ? `${r.currency} ` : ""}${r.total}` : "—"}</td>
                    <td><StatusBadge status={r.status} /></td>
                    <td className="cell-mono">{r.page_no}</td>
                    <td className="small cell-muted" style={{ maxWidth: 360 }}>{r.snippet}</td>
                    <td className="cell-num">{r.score.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
