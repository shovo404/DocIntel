interface Props {
  status: string;
  className?: string;
}

function normalize(status: string): string {
  return status.toLowerCase().trim();
}

export function statusTone(status: string): "success" | "warning" | "danger" | "info" | "progress" | "neutral" {
  const s = normalize(status);
  if (s === "completed" || s === "approved" || s === "ok") return "success";
  if (s === "needs_review" || s === "warning") return "warning";
  if (s === "failed" || s === "error") return "danger";
  if (s === "extracting_text" || s === "ai_extracting" || s === "validating" || s === "processing") return "progress";
  if (s === "uploaded" || s === "queued") return "info";
  return "neutral";
}

const STATUS_LABELS: Record<string, string> = {
  uploaded: "Queued",
  queued: "Queued",
  extracting_text: "Text extraction",
  ai_extracting: "Field extraction",
  validating: "Validating",
  needs_review: "Needs review",
  completed: "Completed",
  failed: "Failed",
  approved: "Approved",
  processing: "Processing",
  success: "Success",
  error: "Error",
  retrying: "Retrying",
};

export function formatStatus(status: string): string {
  return STATUS_LABELS[normalize(status)] ?? status.replace(/_/g, " ");
}

export function StatusBadge({ status, className = "" }: Props) {
  const tone = statusTone(status);
  return (
    <span className={`badge badge-${tone} ${className}`.trim()} title={status}>
      {formatStatus(status)}
    </span>
  );
}
