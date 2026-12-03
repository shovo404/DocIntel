import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as apiClient from "../api/client";
import { AdminPage } from "../pages/AdminPage";
import { SearchPage } from "../pages/SearchPage";
import { UploadPage, validateClientFile } from "../pages/UploadPage";

describe("AdminPage", () => {
  it("keeps API key controls behind administrator sign-in", () => {
    render(<AdminPage />);

    expect(screen.getByRole("heading", { name: "Administrator sign-in" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("API key")).not.toBeInTheDocument();
  });

  it("does not claim a runtime credential is valid when its model is unavailable", async () => {
    vi.spyOn(apiClient, "loginAdminByPassword").mockResolvedValue({
      access_token: "admin-token",
      email: "admin@docintel.local",
      role: "admin",
    });
    vi.spyOn(apiClient, "checkLLMConnection").mockResolvedValue({
      status: "model_unavailable",
      provider: "openai_compatible",
      model: "gemini-3.5-flash-lite",
      source: "runtime",
      latency_ms: 10,
      credential_valid: null,
      message: "The runtime endpoint could not find or expose the configured model.",
    });

    render(<AdminPage />);
    fireEvent.change(screen.getByLabelText("Admin password"), {
      target: { value: "password" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Model unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Key valid · model unavailable")).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });
});

describe("UploadPage client validation", () => {
  it("validates allowed formats and rejects unsupported extensions", () => {
    const validPdf = new File(["%PDF-1.4"], "invoice.pdf", { type: "application/pdf" });
    const badExe = new File(["MZ"], "malware.exe", { type: "application/octet-stream" });
    const emptyCsv = new File([], "empty.csv", { type: "text/csv" });

    expect(validateClientFile(validPdf)).toBeNull();
    expect(validateClientFile(badExe)).toContain("Unsupported format");
    expect(validateClientFile(emptyCsv)).toContain("empty");
  });

  it("renders UploadPage and shows supported formats", () => {
    render(<UploadPage onOpenDocument={() => {}} onUploaded={() => {}} />);
    expect(screen.getByText("Upload Documents")).toBeInTheDocument();
    expect(screen.getByText(/PDF, JPG, PNG, TIFF, XLSX, XLS, CSV/i)).toBeInTheDocument();
  });
});

describe("SearchPage", () => {
  it("toggles search mode and renders search results", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        query: "Acme",
        mode: "semantic",
        total: 1,
        page: 1,
        page_size: 20,
        items: [
          {
            document_id: "doc-1",
            filename: "acme_inv.pdf",
            file_type: "pdf",
            status: "completed",
            page_no: 1,
            snippet: "Acme Cloud Hosting 1200.00 USD",
            score: 0.9123,
            matched_modes: ["semantic"],
            supplier_name: "Acme Corp",
            invoice_number: "INV-1",
            total: "1200.00",
            currency: "USD",
          },
        ],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const openSpy = vi.fn();
    render(<SearchPage onOpenDocument={openSpy} />);

    fireEvent.click(screen.getByRole("button", { name: "SEMANTIC" }));
    fireEvent.change(
      screen.getByPlaceholderText(/Search invoices, suppliers/i),
      { target: { value: "Acme" } }
    );
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(screen.getByText("acme_inv.pdf")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("acme_inv.pdf"));
    expect(openSpy).toHaveBeenCalledWith("doc-1");
    vi.unstubAllGlobals();
  });
});
