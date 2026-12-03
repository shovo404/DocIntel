import { useState } from "react";
import { UploadBar, validateClientFile } from "../components/UploadBar";
import { StatusBadge } from "../components/StatusBadge";
import type { UploadFileOutcome } from "../types";

export { validateClientFile };

interface Props {
  onOpenDocument: (id: string) => void;
  onUploaded: (items: UploadFileOutcome[]) => void;
}

export function UploadPage({ onOpenDocument, onUploaded }: Props) {
  const [outcomes, setOutcomes] = useState<UploadFileOutcome[] | null>(null);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Upload Documents</h1>
          <p>
            Ingest files for extraction, validation, and review. Supported formats: PDF, JPG, PNG,
            TIFF, XLSX, XLS, CSV.
          </p>
        </div>
      </div>

      <UploadBar
        onUploaded={(items) => {
          setOutcomes(items);
          onUploaded(items);
        }}
      />

      {outcomes && outcomes.length > 0 && (
        <div className="card" style={{ marginTop: "1rem" }}>
          <div className="card-header">
            <h2>Upload results</h2>
            <span className="small muted mono">
              {outcomes.length} file{outcomes.length === 1 ? "" : "s"}
            </span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Filename</th>
                  <th>Status</th>
                  <th>Document</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {outcomes.map((o, i) => (
                  <tr key={`${o.filename}-${i}`}>
                    <td>{o.filename}</td>
                    <td>
                      <StatusBadge status={o.duplicate ? "completed" : o.status} />
                    </td>
                    <td>
                      {o.document_id ? (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => onOpenDocument(o.document_id!)}
                        >
                          Open
                        </button>
                      ) : (
                        <span className="cell-muted">—</span>
                      )}
                    </td>
                    <td className="cell-muted small">
                      {o.duplicate ? "Duplicate detected; existing document linked." : o.error?.message || "—"}
                    </td>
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
