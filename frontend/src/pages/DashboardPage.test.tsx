import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as apiClient from "../api/client";
import { DashboardPage } from "./DashboardPage";

describe("DashboardPage", () => {
  it("renders live backend totals and opens the review queue", async () => {
    vi.spyOn(apiClient, "fetchJobStats").mockResolvedValue({
      total: 17,
      queued: 2,
      processing: 3,
      completed: 8,
      needs_review: 3,
      failed: 1,
    });
    vi.spyOn(apiClient, "fetchDocuments").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 6,
    });
    const openReviewQueue = vi.fn();

    render(
      <DashboardPage
        onOpenDocument={() => {}}
        onOpenDocuments={() => {}}
        onOpenReviewQueue={openReviewQueue}
      />
    );

    await waitFor(() => {
      expect(screen.getByText("17")).toBeInTheDocument();
      expect(screen.getByText("5")).toBeInTheDocument();
    });
    expect(screen.getByText("8")).toBeInTheDocument();
    expect(screen.getByText("3 documents need review")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /3 documents need review/i }));
    expect(openReviewQueue).toHaveBeenCalledOnce();
    vi.restoreAllMocks();
  });
});
