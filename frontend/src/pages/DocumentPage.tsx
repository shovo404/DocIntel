import { useCallback, useState } from "react";
import { deleteDocument } from "../api/client";
import { DocumentInspector } from "../components/DocumentInspector";

interface Props {
  documentId: string;
  onBack: () => void;
  onDeleted: () => void;
}

export function DocumentPage({ documentId, onBack, onDeleted }: Props) {
  const [notice, setNotice] = useState<{ message: string; tone: "success" | "error" } | null>(null);

  const notify = useCallback((message: string, tone: "success" | "error" = "success") => {
    setNotice({ message, tone });
    window.setTimeout(() => setNotice(null), 4200);
  }, []);

  async function handleDelete(id: string, filename: string) {
    try {
      await deleteDocument(id);
      notify(`${filename} removed from the workspace`);
      onDeleted();
    } catch (err) {
      notify(
        `Could not remove ${filename}: ${err instanceof Error ? err.message : "The document could not be deleted."}`,
        "error"
      );
    }
  }

  return (
    <div className="document-page">
      <div className="page-header document-page-header">
        <div>
          <h1>Document review</h1>
          <p>Preview the source, correct extracted fields, resolve checks, and approve and save.</p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={onBack}>
          Back to documents
        </button>
      </div>
      {notice && (
        <div className={notice.tone === "success" ? "inline-success" : "inline-error"} role="status">
          {notice.message}
        </div>
      )}
      <DocumentInspector
        documentId={documentId}
        onDelete={handleDelete}
        onNotify={notify}
      />
    </div>
  );
}
