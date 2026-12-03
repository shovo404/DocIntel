import { DragEvent, useEffect, useRef, useState } from "react";
import { fetchDocument, uploadDocumentsWithProgress } from "../api/client";
import { StatusBadge, formatStatus } from "../components/StatusBadge";
import type { UploadFileOutcome } from "../types";

const ALLOWED_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".xlsx", ".xls", ".csv"];
const MAX_SIZE_MB = 100;
const MAX_SIZE_BYTES = MAX_SIZE_MB * 1024 * 1024;

const FORMAT_PILLS = ["PDF", "PNG", "JPG", "TIFF", "XLSX", "XLS", "CSV"];

const PIPELINE_STAGES = ["Uploaded", "Text extraction", "AI extraction", "Validation", "Complete"];

const ACTIVE_STATES = new Set(["uploaded", "queued", "extracting_text", "ai_extracting", "validating"]);

const SAMPLE_FILENAME = "sample-invoice-INV-2026-0481.csv";
const SAMPLE_INVOICE = [
  "Invoice Number,Invoice Date,Supplier,Currency,Subtotal,Tax,Total",
  "INV-2026-0481,2026-11-18,Northwind Supply Co.,USD,4820.00,409.70,5229.70",
  "",
  "Description,Quantity,Unit Price,Amount",
  "Managed detection & response,1,3200.00,3200.00",
  "Log retention add-on,4,405.00,1620.00",
].join("\n");

interface QueuedFile {
  file: File;
  validationError: string | null;
}

interface Props {
  onUploaded: (items: UploadFileOutcome[]) => void;
}

type StageState = "done" | "active" | "pending" | "warn" | "skipped";

function pipelineStates(phase: string | null, currentStage: string | null): StageState[] {
  const p = (phase ?? "").toLowerCase();
  const stage = (currentStage ?? "").toLowerCase();
  if (p === "uploading") return ["active", "pending", "pending", "pending", "pending"];
  if (p === "failed" || p === "error") return ["done", "pending", "pending", "pending", "pending"];
  if (p === "needs_review") return ["done", "done", "done", "done", "warn"];
  if (p === "completed" || p === "approved") {
    if (stage === "extracting_text") return ["done", "done", "skipped", "skipped", "done"];
    return ["done", "done", "done", "done", "done"];
  }
  if (p === "validating") return ["done", "done", "done", "active", "pending"];
  if (p === "ai_extracting") return ["done", "done", "active", "pending", "pending"];
  if (p === "extracting_text") return ["done", "active", "pending", "pending", "pending"];
  if (p === "uploaded" || p === "queued") return ["done", "pending", "pending", "pending", "pending"];
  return ["pending", "pending", "pending", "pending", "pending"];
}

function pipelineTone(phase: string | null): "success" | "warning" | "danger" | "progress" {
  const p = (phase ?? "").toLowerCase();
  if (p === "failed" || p === "error") return "danger";
  if (p === "needs_review") return "warning";
  if (p === "completed" || p === "approved") return "success";
  return "progress";
}

export function validateClientFile(file: File): string | null {
  const lower = file.name.toLowerCase();
  const hasExt = ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext));
  if (!hasExt) {
    return `Unsupported format. Allowed: ${ALLOWED_EXTENSIONS.join(", ")}`;
  }
  if (file.size === 0) {
    return "File is empty (0 bytes).";
  }
  if (file.size > MAX_SIZE_BYTES) {
    return `File exceeds ${MAX_SIZE_MB} MB limit.`;
  }
  return null;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function UploadBar({ onUploaded }: Props) {
  const [queue, setQueue] = useState<QueuedFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [outcomes, setOutcomes] = useState<UploadFileOutcome[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [trackedId, setTrackedId] = useState<string | null>(null);
  const [trackedStatus, setTrackedStatus] = useState<string | null>(null);
  const [trackedCurrentStage, setTrackedCurrentStage] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  function addFiles(files: FileList | File[]) {
    const incoming = Array.from(files).map((file) => ({
      file,
      validationError: validateClientFile(file),
    }));
    setQueue((prev) => [...prev, ...incoming]);
    setOutcomes(null);
    setError(null);
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files);
  }

  function removeQueued(index: number) {
    setQueue((prev) => prev.filter((_, i) => i !== index));
  }

  async function uploadFiles(files: File[]) {
    if (files.length === 0) {
      setError("No valid files to upload.");
      return;
    }
    setUploading(true);
    setProgress(0);
    setError(null);
    setOutcomes(null);
    setTrackedId(null);
    setTrackedStatus(null);
    setTrackedCurrentStage(null);
    try {
      const res = await uploadDocumentsWithProgress(files, setProgress);
      setOutcomes(res.items);
      setQueue((prev) => prev.filter((q) => q.validationError !== null));
      const first = res.items.find((item) => item.document_id && !item.duplicate);
      if (first?.document_id) {
        setTrackedId(first.document_id);
        setTrackedStatus(first.status);
        setTrackedCurrentStage(null);
      }
      onUploaded(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function handleUpload() {
    const valid = queue.filter((q) => !q.validationError).map((q) => q.file);
    await uploadFiles(valid);
  }

  async function handleSample() {
    const file = new File([SAMPLE_INVOICE], SAMPLE_FILENAME, { type: "text/csv" });
    const validationError = validateClientFile(file);
    if (validationError) {
      setError(validationError);
      return;
    }
    setQueue((prev) => [
      ...prev.filter((q) => q.file.name !== SAMPLE_FILENAME),
      { file, validationError: null },
    ]);
    await uploadFiles([file]);
  }

  // Follow the uploaded document through extraction stages while it is active.
  useEffect(() => {
    if (!trackedId) return;
    if (!ACTIVE_STATES.has((trackedStatus ?? "").toLowerCase())) return;
    const id = window.setInterval(() => {
      void fetchDocument(trackedId)
        .then((doc) => {
          setTrackedStatus(doc.status);
          setTrackedCurrentStage(doc.current_stage);
        })
        .catch(() => {
          // transient polling errors are ignored; the outcome list still reflects the upload
        });
    }, 2500);
    return () => window.clearInterval(id);
  }, [trackedId, trackedStatus]);

  const validCount = queue.filter((q) => !q.validationError).length;
  const hasError = Boolean(error) || queue.some((q) => q.validationError);

  const phase = uploading
    ? "uploading"
    : trackedStatus ??
      (outcomes?.some((o) => o.status === "failed" || o.error)
        ? "failed"
        : outcomes?.some((o) => o.document_id && !o.duplicate)
          ? "queued"
          : null);
  const stages = pipelineStates(phase, trackedCurrentStage);

  return (
    <section className="intake" aria-label="Upload documents">
      <div
        className={`dropzone-card ${dragging ? "is-dragging" : ""}`}
        role="button"
        tabIndex={0}
        aria-label="Upload documents dropzone"
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <span className="dropzone-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 16V4" />
            <path d="M7.5 8.5 12 4l4.5 4.5" />
            <path d="M4 15v3.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V15" />
          </svg>
        </span>

        <div className="dropzone-copy">
          <span className="dropzone-title">Drop files here to begin extraction</span>
          <span className="dropzone-hint">
            Invoices, scans, and spreadsheets — up to {MAX_SIZE_MB} MB each
          </span>
          <div className="format-pills">
            {FORMAT_PILLS.map((format) => (
              <span className="format-pill" key={format}>
                {format}
              </span>
            ))}
          </div>
        </div>

        <div className="dropzone-actions">
          <button
            type="button"
            className="btn btn-secondary btn-sm dropzone-sample"
            onClick={(e) => {
              e.stopPropagation();
              void handleSample();
            }}
            onKeyDown={(e) => e.stopPropagation()}
            disabled={uploading}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.4l-1.9-5.6L4.5 10.9 10.1 9 12 3.5Z" />
            </svg>
            Try sample invoice
          </button>
          <span className="btn btn-primary dropzone-cta">Browse files</span>
        </div>

        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ALLOWED_EXTENSIONS.join(",")}
          hidden
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files);
            e.currentTarget.value = "";
          }}
        />
      </div>

      {phase && (
        <div className="pipeline" aria-label="Processing pipeline">
          <ol className="pipeline-stages">
            {PIPELINE_STAGES.map((stage, index) => {
              const state = stages[index];
              return (
                <li className={`pipeline-stage is-${state}`} key={stage}>
                  <span className="pipeline-node" aria-hidden="true">
                    {state === "done" ? (
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                        <path d="m5.5 12.5 4 4 9-9" />
                      </svg>
                    ) : (
                      <span className="pipeline-step mono">
                        {state === "skipped" ? "—" : String(index + 1).padStart(2, "0")}
                      </span>
                    )}
                  </span>
                  <span className="pipeline-label">
                    {state === "skipped" ? `${stage} · not enabled` : stage}
                  </span>
                </li>
              );
            })}
          </ol>
          <span className={`pipeline-status ${pipelineTone(phase)}`}>
            <span className="pipeline-status-dot" aria-hidden="true" />
            <span className="mono">
              {phase === "uploading"
                ? `${progress}%`
                : phase === "failed" || phase === "error"
                  ? "Failed"
                  : formatStatus(trackedStatus ?? phase)}
            </span>
          </span>
        </div>
      )}

      {(queue.length > 0 || uploading || outcomes) && (
        <div className="intake-panel">
          <div className="intake-panel-head">
            <div className="actions">
              <span className="eyebrow">Upload queue</span>
              <span className="small muted mono">{validCount} ready</span>
            </div>
            <div className="actions">
              {queue.length > 0 && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setQueue([]);
                    setOutcomes(null);
                    setError(null);
                  }}
                  disabled={uploading}
                >
                  Clear
                </button>
              )}
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void handleUpload()}
                disabled={uploading || validCount === 0}
              >
                {uploading ? `Uploading ${progress}%` : `Upload ${validCount} file${validCount === 1 ? "" : "s"}`}
              </button>
            </div>
          </div>

          {uploading && (
            <div className="progress-track" aria-label="Upload progress">
              <div className="progress-fill" style={{ width: `${progress}%` }} />
            </div>
          )}

          {queue.length > 0 && (
            <ul className="intake-list">
              {queue.map((item, idx) => (
                <li key={`${item.file.name}-${idx}`}>
                  <div className="intake-file">
                    <span className="file-name truncate">{item.file.name}</span>
                    <span className="file-meta">
                      {formatBytes(item.file.size)}
                      {item.validationError ? ` · ${item.validationError}` : ""}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => removeQueued(idx)}
                    disabled={uploading}
                    aria-label={`Remove ${item.file.name}`}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}

          {outcomes && outcomes.length > 0 && (
            <ul className="intake-list intake-outcomes">
              {outcomes.map((o, i) => (
                <li key={`${o.filename}-${i}`}>
                  <div className="intake-file">
                    <span className="file-name truncate">{o.filename}</span>
                    <span className="file-meta">
                      {o.duplicate ? "Duplicate — linked to existing document" : o.error?.message || "Queued for processing"}
                    </span>
                  </div>
                  <StatusBadge status={o.duplicate ? "completed" : o.status} />
                </li>
              ))}
            </ul>
          )}

          {error && <div className="inline-error">{error}</div>}
        </div>
      )}

      {hasError && !error && queue.some((q) => q.validationError) && (
        <div className="inline-warning">
          Some files cannot be uploaded. Remove the flagged items or choose different files.
        </div>
      )}
    </section>
  );
}
