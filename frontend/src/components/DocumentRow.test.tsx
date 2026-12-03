import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DocumentRow } from "./DocumentRow";
import type { DocumentSummary } from "../types";

const document: DocumentSummary = {
  _id: "doc-1",
  filename: "invoice.pdf",
  file_type: "pdf",
  size_bytes: 100,
  sha256: "hash",
  page_count: 1,
  pages_done: 1,
  progress: 100,
  status: "completed",
  current_stage: "completed",
  uploaded_by: "reviewer",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:01Z",
  flag_count: 0,
};

describe("DocumentRow deletion", () => {
  it("requires confirmation and awaits the persisted delete action", async () => {
    const onDelete = vi.fn().mockResolvedValue(undefined);
    render(
      <table>
        <tbody>
          <DocumentRow
            doc={document}
            selected={false}
            onOpen={() => {}}
            onDelete={onDelete}
          />
        </tbody>
      </table>
    );

    fireEvent.click(screen.getByRole("button", { name: "Delete invoice.pdf" }));
    expect(onDelete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Confirm deletion of invoice.pdf" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith(document));
  });
});
