import { useCallback, useState } from "react";
import { deleteDocument } from "../api/client";
import { DocumentFeed, type FeedFilters, type FeedMode } from "../components/DocumentFeed";
import type { DocumentSummary } from "../types";

type ToastTone = "success" | "error";

interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
}

const DEFAULT_FILTERS: FeedFilters = {
  status: "",
  format: "",
  supplier: "",
  query: "",
  sort: "created_at",
  sortAsc: false,
  page: 1,
  pageSize: 30,
};

interface Props {
  onOpenDocument: (id: string) => void;
  notice?: string | null;
  heading?: string;
  description?: string;
  initialStatus?: string;
  hideStatusFilter?: boolean;
  hideStateTabs?: boolean;
}

export function DocumentsPage({
  onOpenDocument,
  notice,
  heading = "Processed documents",
  description = "Monitor processing, review validation status, and open extracted records.",
  initialStatus = "",
  hideStatusFilter = false,
  hideStateTabs = false,
}: Props) {
  const [filters, setFilters] = useState<FeedFilters>(() => ({
    ...DEFAULT_FILTERS,
    status: initialStatus,
  }));
  const [mode, setMode] = useState<FeedMode>("browse");
  const [searchQuery, setSearchQuery] = useState("");
  const [reloadToken, setReloadToken] = useState(0);
  const [deletedIds, setDeletedIds] = useState<Record<string, string>>({});
  const [toasts, setToasts] = useState<Toast[]>([]);

  const pushToast = useCallback((message: string, tone: ToastTone = "success") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-2), { id, message, tone }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((toast) => toast.id !== id));
    }, 4200);
  }, []);

  async function removeDocument(id: string, filename: string, status: string) {
    try {
      await deleteDocument(id);
    } catch (err) {
      const message = err instanceof Error ? err.message : "The document could not be deleted.";
      pushToast(`Could not remove ${filename}: ${message}`, "error");
      return;
    }
    setDeletedIds((prev) => ({ ...prev, [id]: status }));
    setReloadToken((token) => token + 1);
    pushToast(`${filename} removed from the workspace`, "success");
  }

  async function handleDeleteFromFeed(doc: DocumentSummary) {
    await removeDocument(doc._id, doc.filename, doc.status);
  }

  function patchFilters(patch: Partial<FeedFilters>) {
    setFilters((prev) => ({ ...prev, ...patch }));
  }

  function handleSearch() {
    const query = filters.query.trim();
    if (!query) {
      setMode("browse");
      setSearchQuery("");
      setReloadToken((token) => token + 1);
      return;
    }
    setMode("search");
    setSearchQuery(query);
    patchFilters({ page: 1 });
    setReloadToken((token) => token + 1);
  }

  function clearSearch() {
    setMode("browse");
    setSearchQuery("");
    patchFilters({ query: "", page: 1 });
    setReloadToken((token) => token + 1);
  }

  return (
    <div className="documents-page">
      <div className="page-header">
        <div>
          <h1>{heading}</h1>
          <p>{description}</p>
        </div>
      </div>
      {notice && <div className="inline-success documents-notice">{notice}</div>}
      <div className="workspace">
        <DocumentFeed
          mode={mode}
          filters={filters}
          searchQuery={searchQuery}
          selectedId={null}
          onFiltersChange={patchFilters}
          onOpen={onOpenDocument}
          onSearch={handleSearch}
          onClearSearch={clearSearch}
          reloadToken={reloadToken}
          deletedIds={deletedIds}
          onDelete={handleDeleteFromFeed}
          hideStatusFilter={hideStatusFilter}
          hideStateTabs={hideStateTabs}
        />
      </div>

      <div className="toast-stack" role="status" aria-live="polite">
        {toasts.map((toast) => (
          <div key={toast.id} className={`toast toast-${toast.tone}`}>
            <span className="toast-icon" aria-hidden="true">
              {toast.tone === "success" ? (
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="m5 12.5 4.5 4.5L19 7.5" />
                </svg>
              ) : (
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 7.5v6M12 16.5v.5" />
                  <circle cx="12" cy="12" r="8.5" />
                </svg>
              )}
            </span>
            <span className="toast-message">{toast.message}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
