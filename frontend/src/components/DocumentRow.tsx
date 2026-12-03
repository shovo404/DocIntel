import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { StatusBadge } from "../components/StatusBadge";
import type { DocumentSummary } from "../types";

interface Props {
  doc: DocumentSummary;
  selected: boolean;
  snippet?: string;
  onOpen: (id: string) => void;
  onDelete: (doc: DocumentSummary) => Promise<void>;
}

const ACTIVE = new Set(["uploaded", "queued", "extracting_text", "ai_extracting", "validating"]);

function formatBytes(bytes: number): string {
  if (!bytes) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDuration(doc: DocumentSummary): string {
  if (ACTIVE.has(doc.status)) {
    if (typeof doc.progress === "number" && doc.progress > 0) return `${Math.round(doc.progress)}%`;
    return "processing";
  }
  const start = new Date(doc.created_at).getTime();
  const end = new Date(doc.updated_at).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return "";
  const seconds = (end - start) / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  return `${Math.round(seconds / 60)}m`;
}

function formatDate(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { month: "short", day: "2-digit", year: "numeric" });
}

type Kind = "pdf" | "image" | "sheet" | "csv" | "file";

function fileKind(type: string): Kind {
  const t = type.toLowerCase();
  if (t === "pdf") return "pdf";
  if (["jpg", "jpeg", "png", "tiff", "tif"].includes(t)) return "image";
  if (["xlsx", "xls"].includes(t)) return "sheet";
  if (t === "csv") return "csv";
  return "file";
}

function FileGlyph({ kind }: { kind: Kind }) {
  if (kind === "image") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
        <circle cx="8.75" cy="9.75" r="1.4" />
        <path d="m5 17 4.6-4.6a1.6 1.6 0 0 1 2.26 0l1.9 1.9a1.6 1.6 0 0 0 2.26 0L20 10.9" />
      </svg>
    );
  }
  if (kind === "sheet" || kind === "csv") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
        <path d="M3.5 9.5h17M9.5 9.5v10M15 9.5v10" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13.5 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9z" />
      <path d="M13.5 3.5V9H19" />
      <path d="M8.75 13h6.5M8.75 16.5h4.5" />
    </svg>
  );
}

export function DocumentRow({ doc, selected, snippet, onOpen, onDelete }: Props) {
  const [armed, setArmed] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timerRef.current) window.clearTimeout(timerRef.current);
    },
    []
  );

  async function handleDelete(e: ReactMouseEvent<HTMLButtonElement>) {
    e.stopPropagation();
    if (deleting) return;
    if (!armed) {
      setArmed(true);
      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => {
        timerRef.current = null;
        setArmed(false);
      }, 4000);
      return;
    }
    if (timerRef.current) window.clearTimeout(timerRef.current);
    timerRef.current = null;
    setArmed(false);
    setDeleting(true);
    try {
      await onDelete(doc);
    } finally {
      setDeleting(false);
    }
  }

  const type = doc.file_type ? doc.file_type.toUpperCase() : "";
  const size = formatBytes(doc.size_bytes);
  const timing = formatDuration(doc);
  const kind = fileKind(doc.file_type || "");

  return (
    <tr
      className={`feed-row ${selected ? "is-selected" : ""}`}
      onClick={() => onOpen(doc._id)}
      tabIndex={0}
      aria-selected={selected}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen(doc._id);
        }
      }}
    >
      <td>
        <div className="doc-cell">
          <span className={`file-icon file-icon-${kind}`}>
            <FileGlyph kind={kind} />
          </span>
          <div className="doc-cell-body">
            <div className="feed-doc-name" title={doc.filename}>
              {doc.filename}
            </div>
            <div className="feed-doc-meta">
              {doc.invoice_number && (
                <span className="meta-badge meta-invoice" title={`Invoice ${doc.invoice_number}`}>
                  {doc.invoice_number}
                </span>
              )}
              {doc.supplier_name && (
                <span className="meta-badge meta-supplier" title={doc.supplier_name}>
                  {doc.supplier_name}
                </span>
              )}
              {size && <span className="meta-plain">{size}</span>}
              {timing && <span className="meta-plain">{timing}</span>}
            </div>
            {snippet && <div className="feed-snippet">{snippet}</div>}
          </div>
        </div>
      </td>
      <td>
        <div className="feed-status">
          <StatusBadge status={doc.status} />
          {doc.flag_count > 0 && (
            <span className="feed-date">
              {doc.flag_count} {doc.flag_count === 1 ? "check" : "checks"}
            </span>
          )}
        </div>
      </td>
      <td>
        <div className="feed-date">{formatDate(doc.created_at) || "—"}</div>
        <div className="feed-date">{type || "—"}</div>
      </td>
      <td className="cell-num">
        {doc.total ? (
          <span className="feed-amount">
            {doc.currency && <span className="amount-currency">{doc.currency}</span>}
            <span className="amount-value">{doc.total}</span>
          </span>
        ) : (
          <span className="amount-empty">—</span>
        )}
      </td>
      <td className="cell-actions">
        <button
          type="button"
          className={`row-delete ${armed || deleting ? "is-armed" : ""}`}
          onClick={handleDelete}
          onKeyDown={(e) => e.stopPropagation()}
          aria-label={
            deleting
              ? `Deleting ${doc.filename}`
              : armed
                ? `Confirm deletion of ${doc.filename}`
                : `Delete ${doc.filename}`
          }
          disabled={deleting}
          title={armed ? "Click again to confirm" : "Delete document"}
        >
          {deleting ? (
            <span className="row-delete-label">Deleting…</span>
          ) : armed ? (
            <span className="row-delete-label">Confirm</span>
          ) : (
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4.5 7h15" />
              <path d="M9.5 7V4.8a1.3 1.3 0 0 1 1.3-1.3h2.4a1.3 1.3 0 0 1 1.3 1.3V7" />
              <path d="M6.5 7 7.4 19a1.5 1.5 0 0 0 1.5 1.4h6.2a1.5 1.5 0 0 0 1.5-1.4L17.5 7" />
              <path d="M10.5 11v5.5M13.5 11v5.5" />
            </svg>
          )}
        </button>
      </td>
    </tr>
  );
}
