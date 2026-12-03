import { useEffect, useState } from "react";
import { fetchDocuments, fetchJobStats } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import type { DocumentSummary, JobStats } from "../types";

interface Props {
  onOpenDocument: (id: string) => void;
  onOpenDocuments: () => void;
  onOpenReviewQueue: () => void;
}

function formatDate(value: string): string {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function DashboardPage({ onOpenDocument, onOpenDocuments, onOpenReviewQueue }: Props) {
  const [stats, setStats] = useState<JobStats | null>(null);
  const [recentDocuments, setRecentDocuments] = useState<DocumentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([
      fetchJobStats(),
      fetchDocuments({ page: 1, page_size: 6 }),
    ])
      .then(([nextStats, documents]) => {
        if (cancelled) return;
        setStats(nextStats);
        setRecentDocuments(documents.items);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unable to load dashboard data.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [refreshToken]);

  const metrics = stats
    ? [
        { label: "Total documents", value: stats.total, tone: "neutral" },
        { label: "Completed", value: stats.completed, tone: "success" },
        { label: "In progress", value: stats.queued + stats.processing, tone: "progress" },
        { label: "Needs review", value: stats.needs_review, tone: "warning" },
        { label: "Failed", value: stats.failed, tone: "danger" },
      ]
    : [];

  return (
    <div className="dashboard-page">
      <header className="page-header dashboard-header">
        <div>
          <span className="eyebrow">Workspace overview</span>
          <h1>Dashboard</h1>
          <p>Live processing totals and recently uploaded documents.</p>
        </div>
        <div className="dashboard-header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setRefreshToken((token) => token + 1)}
            disabled={loading}
          >
            Refresh
          </button>
          <button type="button" className="btn btn-primary" onClick={onOpenDocuments}>
            View documents
          </button>
        </div>
      </header>

      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => setRefreshToken((token) => token + 1)}
          >
            Try again
          </button>
        </div>
      )}

      <section className="dashboard-metrics" aria-label="Document processing totals">
        {metrics.map((metric) => (
          <article className={`dashboard-metric dashboard-metric-${metric.tone}`} key={metric.label}>
            <span className="dashboard-metric-label">{metric.label}</span>
            <strong className="dashboard-metric-value">
              {loading && !stats ? <span className="dashboard-skeleton" aria-label="Loading" /> : metric.value.toLocaleString()}
            </strong>
          </article>
        ))}
        {loading && !stats && Array.from({ length: 5 }, (_, index) => (
          <article className="dashboard-metric" key={`loading-${index}`} aria-hidden="true">
            <span className="dashboard-skeleton dashboard-skeleton-label" />
            <span className="dashboard-skeleton dashboard-skeleton-value" />
          </article>
        ))}
      </section>

      {stats && stats.needs_review > 0 && (
        <button type="button" className="dashboard-review-callout" onClick={onOpenReviewQueue}>
          <span>
            <strong>{stats.needs_review.toLocaleString()} {stats.needs_review === 1 ? "document needs" : "documents need"} review</strong>
            <span>Open the review queue to resolve flagged fields and validation checks.</span>
          </span>
          <span className="dashboard-callout-arrow" aria-hidden="true">→</span>
        </button>
      )}

      <section className="dashboard-recent">
        <div className="dashboard-section-heading">
          <div>
            <h2>Recent documents</h2>
            <p>Latest records from the document service.</p>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenDocuments}>
            All documents
          </button>
        </div>
        <div className="dashboard-table-wrap">
          <table className="dashboard-table">
            <thead>
              <tr>
                <th>Document</th>
                <th>Supplier</th>
                <th>Status</th>
                <th>Uploaded</th>
                <th className="cell-num">Total</th>
              </tr>
            </thead>
            <tbody>
              {recentDocuments.length === 0 ? (
                <tr>
                  <td colSpan={5} className="empty-state">
                    {loading ? "Loading recent documents…" : "No documents have been uploaded yet."}
                  </td>
                </tr>
              ) : (
                recentDocuments.map((document) => (
                  <tr key={document._id}>
                    <td>
                      <button
                        type="button"
                        className="dashboard-document-link"
                        onClick={() => onOpenDocument(document._id)}
                      >
                        {document.filename}
                      </button>
                    </td>
                    <td>{document.supplier_name || "—"}</td>
                    <td><StatusBadge status={document.status} /></td>
                    <td>{formatDate(document.created_at)}</td>
                    <td className="cell-num">
                      {document.total
                        ? `${document.currency ? `${document.currency} ` : ""}${document.total}`
                        : "—"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
