import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchDocuments, fetchJobStats, searchDocuments } from "../api/client";
import { DocumentRow } from "./DocumentRow";
import type { DocumentSummary, JobStats, SearchItem } from "../types";

export type FeedMode = "browse" | "search";
export type SortKey = "created_at" | "filename" | "total" | "status";

export interface FeedFilters {
  status: string;
  format: string;
  supplier: string;
  query: string;
  sort: SortKey;
  sortAsc: boolean;
  page: number;
  pageSize: number;
}

interface Props {
  mode: FeedMode;
  filters: FeedFilters;
  searchQuery: string;
  selectedId: string | null;
  onFiltersChange: (patch: Partial<FeedFilters>) => void;
  onOpen: (id: string) => void;
  onSearch: () => void;
  onClearSearch: () => void;
  reloadToken: number;
  /** Document ids removed in this session, mapped to their last known status. */
  deletedIds: Record<string, string>;
  onDelete: (doc: DocumentSummary) => Promise<void>;
  hideStatusFilter?: boolean;
  hideStateTabs?: boolean;
}

type MetricKey = "all" | "processing" | "needs_review" | "completed" | "failed";

const ACTIVE_STATES = new Set(["uploaded", "queued", "extracting_text", "ai_extracting", "validating"]);
const STATUS_OPTIONS = [
  ["", "All statuses"],
  ["queued", "Queued"],
  ["extracting_text", "Extracting text"],
  ["ai_extracting", "AI extraction"],
  ["validating", "Validating"],
  ["needs_review", "Needs review"],
  ["completed", "Completed"],
  ["failed", "Failed"],
];

function mapSearchItem(item: SearchItem): DocumentSummary {
  return {
    _id: item.document_id,
    filename: item.filename,
    file_type: item.file_type,
    size_bytes: 0,
    sha256: "",
    page_count: 0,
    pages_done: 0,
    progress: 0,
    status: item.status,
    current_stage: "",
    uploaded_by: "",
    created_at: item.invoice_date || "",
    updated_at: item.invoice_date || "",
    supplier_name: item.supplier_name,
    invoice_number: item.invoice_number,
    total: item.total,
    currency: item.currency,
    flag_count: 0,
  };
}

export function DocumentFeed({
  mode,
  filters,
  searchQuery,
  selectedId,
  onFiltersChange,
  onOpen,
  onSearch,
  onClearSearch,
  reloadToken,
  deletedIds,
  onDelete,
  hideStatusFilter = false,
  hideStateTabs = false,
}: Props) {
  const [items, setItems] = useState<DocumentSummary[]>([]);
  const [searchHits, setSearchHits] = useState<Record<string, SearchItem>>({});
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<JobStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [metric, setMetric] = useState<MetricKey>("all");
  const searchRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      if (mode === "search") {
        const res = await searchDocuments({
          query: searchQuery,
          supplier: filters.supplier || undefined,
          status: filters.status || undefined,
          page: filters.page,
          page_size: filters.pageSize,
        });
        const hits: Record<string, SearchItem> = {};
        res.items.forEach((item) => {
          hits[item.document_id] = item;
        });
        setSearchHits(hits);
        setItems(res.items.map(mapSearchItem));
        setTotal(res.total);
      } else {
        const [docRes, statsRes] = await Promise.all([
          fetchDocuments({
            page: filters.page,
            page_size: filters.pageSize,
            status: filters.status || undefined,
            supplier: filters.supplier || undefined,
          }),
          fetchJobStats(),
        ]);
        setSearchHits({});
        setItems(docRes.items);
        setTotal(docRes.total);
        setStats(statsRes);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load documents");
    } finally {
      setLoading(false);
    }
  }, [mode, filters.page, filters.pageSize, filters.status, filters.supplier, searchQuery]);

  useEffect(() => {
    void load();
  }, [load, reloadToken]);

  // Keyboard shortcut: "/" focuses search from anywhere on the page.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      event.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const hasActive = useMemo(
    () => mode === "browse" && items.some((item) => ACTIVE_STATES.has(item.status)),
    [mode, items]
  );

  useEffect(() => {
    if (!hasActive) return;
    const id = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(id);
  }, [hasActive, load]);

  const metrics = useMemo(() => {
    const totals = stats
      ? {
          total: stats.total,
          processing: stats.processing + stats.queued,
          needs_review: stats.needs_review,
          completed: stats.completed,
          failed: stats.failed,
        }
      : null;
    return [
      { key: "all" as MetricKey, label: "All", count: totals?.total },
      { key: "processing" as MetricKey, label: "Processing", count: totals?.processing },
      { key: "needs_review" as MetricKey, label: "Needs review", count: totals?.needs_review },
      { key: "completed" as MetricKey, label: "Completed", count: totals?.completed },
      { key: "failed" as MetricKey, label: "Failed", count: totals?.failed },
    ];
  }, [stats]);

  const liveItems = useMemo(
    () => items.filter((item) => !deletedIds[item._id]),
    [items, deletedIds]
  );

  const visibleItems = useMemo(() => {
    let rows = liveItems;
    if (metric !== "all") {
      rows = rows.filter((item) =>
        metric === "processing" ? ACTIVE_STATES.has(item.status) : item.status === metric
      );
    }
    if (filters.format) {
      rows = rows.filter((item) => item.file_type.toLowerCase() === filters.format);
    }
    const dir = filters.sortAsc ? 1 : -1;
    const sorted = [...rows];
    sorted.sort((a, b) => {
      let av: string | number = "";
      let bv: string | number = "";
      if (filters.sort === "created_at") {
        av = new Date(a.created_at).getTime() || 0;
        bv = new Date(b.created_at).getTime() || 0;
      } else if (filters.sort === "filename") {
        av = a.filename.toLowerCase();
        bv = b.filename.toLowerCase();
      } else if (filters.sort === "status") {
        av = a.status;
        bv = b.status;
      } else if (filters.sort === "total") {
        av = parseFloat(a.total ?? "0") || 0;
        bv = parseFloat(b.total ?? "0") || 0;
      }
      if (av < bv) return -1 * dir;
      if (av > bv) return 1 * dir;
      return 0;
    });
    return sorted;
  }, [liveItems, metric, filters.format, filters.sort, filters.sortAsc]);

  const effectiveTotal = total;
  const totalPages = Math.max(1, Math.ceil(effectiveTotal / filters.pageSize));
  const activeSearch = mode === "search" && Boolean(searchQuery.trim());

  return (
    <section className="feed" aria-label="Document list">
      <div className="feed-head">
        <div className="feed-title">
          <h2>{activeSearch ? "Search results" : "Documents"}</h2>
          <span className="small mono">
            {loading && items.length === 0 ? "Loading…" : `${effectiveTotal} total`}
          </span>
        </div>
        <div className="feed-actions">
          {activeSearch && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={onClearSearch}>
              Clear search
            </button>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-sm refresh-btn"
            onClick={() => void load()}
            disabled={loading}
          >
            <svg
              className={loading ? "is-spinning" : undefined}
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M20 11.5A8 8 0 1 0 18 17" />
              <path d="M20 4.5v7h-7" />
            </svg>
            Refresh
          </button>
        </div>
      </div>

      {stats && mode === "browse" && !hideStateTabs && (
        <div className="metric-tabs" role="tablist" aria-label="Filter documents by state">
          {metrics.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={metric === item.key}
              className={`metric-tab ${metric === item.key ? "is-active" : ""}`}
              onClick={() => {
                setMetric(item.key);
                onFiltersChange({ page: 1 });
              }}
            >
              <span className="metric-label">{item.label}</span>
              <span className="metric-count">{typeof item.count === "number" ? item.count : "—"}</span>
            </button>
          ))}
        </div>
      )}

      <form
        className="feed-tools"
        onSubmit={(e) => {
          e.preventDefault();
          onSearch();
        }}
      >
        <label className="search-box">
          <span className="sr-only">Search documents</span>
          <svg className="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
            <circle cx="10.5" cy="10.5" r="5.5" />
            <path d="m15 15 3.5 3.5" />
          </svg>
          <input
            ref={searchRef}
            type="search"
            value={filters.query}
            onChange={(e) => onFiltersChange({ query: e.target.value, page: 1 })}
            placeholder="Search documents, suppliers, amounts…"
          />
          <kbd className="kbd" aria-hidden="true">/</kbd>
        </label>
        <div className="feed-filters">
          {!hideStatusFilter && (
            <label className="status-select">
              <span>Status</span>
              <select
                value={filters.status}
                onChange={(e) => onFiltersChange({ status: e.target.value, page: 1 })}
              >
                {STATUS_OPTIONS.map(([value, label]) => (
                  <option key={value || "all"} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="submit" className="btn btn-secondary btn-sm">
            Search
          </button>
        </div>
      </form>

      {error && <div className="banner banner-error">{error}</div>}

      <div className="feed-table-wrap">
        <table className="feed-table">
          <thead>
            <tr>
              <th>Document</th>
              <th>Status</th>
              <th>Uploaded · Format</th>
              <th className="cell-num">Amount</th>
              <th className="cell-actions" aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {loading && liveItems.length === 0 ? (
              <tr>
                <td colSpan={5} className="empty-state">
                  Loading documents…
                </td>
              </tr>
            ) : visibleItems.length === 0 ? (
              <tr>
                <td colSpan={5} className="empty-state">
                  {activeSearch
                    ? "No documents match that search."
                    : metric !== "all"
                      ? "No documents in this state right now."
                      : "No documents yet. Drop a file above to begin."}
                </td>
              </tr>
            ) : (
              visibleItems.map((item) => (
                <DocumentRow
                  key={item._id}
                  doc={item}
                  selected={selectedId === item._id}
                  snippet={searchHits[item._id]?.snippet}
                  onOpen={onOpen}
                  onDelete={onDelete}
                />
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="feed-foot">
        <span className="small muted mono feed-foot-count">
          Showing {visibleItems.length} of {effectiveTotal}
          <span className="foot-sep" aria-hidden="true">·</span>
          Page {filters.page} of {totalPages}
        </span>
        <div className="actions">
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={filters.page <= 1 || loading}
            onClick={() => onFiltersChange({ page: filters.page - 1 })}
          >
            Previous
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={filters.page >= totalPages || loading}
            onClick={() => onFiltersChange({ page: filters.page + 1 })}
          >
            Next
          </button>
        </div>
      </div>
    </section>
  );
}
