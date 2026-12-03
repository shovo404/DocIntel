import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as apiClient from "../api/client";
import { DocumentsPage } from "./DocumentsPage";

describe("DocumentsPage review queue", () => {
  it("requests only needs-review documents and hides general status filters", async () => {
    const fetchDocuments = vi.spyOn(apiClient, "fetchDocuments").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 30,
    });
    vi.spyOn(apiClient, "fetchJobStats").mockResolvedValue({
      total: 0,
      queued: 0,
      processing: 0,
      completed: 0,
      needs_review: 0,
      failed: 0,
    });

    render(
      <DocumentsPage
        heading="Review queue"
        description="Review flagged documents."
        initialStatus="needs_review"
        hideStatusFilter
        hideStateTabs
        onOpenDocument={() => {}}
      />
    );

    await waitFor(() => {
      expect(fetchDocuments).toHaveBeenCalledWith({
        page: 1,
        page_size: 30,
        status: "needs_review",
        supplier: undefined,
      });
    });
    expect(screen.getByRole("heading", { name: "Review queue" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Status")).not.toBeInTheDocument();
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });
});
