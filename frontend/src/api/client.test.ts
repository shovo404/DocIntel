import { afterEach, describe, expect, it, vi } from "vitest";
import {
  checkLLMConnection,
  deleteDocument,
  loginAdminByPassword,
  reprocessDocument,
} from "./client";

describe("deleteDocument", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.removeItem("docintel_jwt_token");
    window.localStorage.removeItem("docintel_user");
    window.localStorage.removeItem("docintel_gemini_api_key");
  });

  describe("loginAdminByPassword", () => {
    afterEach(() => {
      vi.unstubAllGlobals();
      window.localStorage.removeItem("docintel_jwt_token");
      window.localStorage.removeItem("docintel_user");
    });

    describe("checkLLMConnection", () => {
      afterEach(() => {
        vi.unstubAllGlobals();
        window.localStorage.removeItem("docintel_jwt_token");
        window.localStorage.removeItem("docintel_user");
        window.localStorage.removeItem("docintel_gemini_api_key");
      });

      it("checks the live provider with the browser key without putting the key in the URL", async () => {
        window.localStorage.setItem("docintel_gemini_api_key", "AIzaSyExampleValidLookingKey123");
        const fetchMock = vi.fn().mockResolvedValue({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            status: "connected",
            provider: "Google AI Studio",
            model: "gemini-3-flash-preview",
            source: "browser_key",
            latency_ms: 42,
            credential_valid: true,
            message: "Google accepted the key and the configured model is available.",
          }),
        });
        vi.stubGlobal("fetch", fetchMock);

        const response = await checkLLMConnection();

        expect(response.status).toBe("connected");
        expect(fetchMock).toHaveBeenCalledWith(
          "http://localhost:8000/api/v1/health/llm",
          expect.objectContaining({
            method: "POST",
            headers: { "X-Gemini-Api-Key": "AIzaSyExampleValidLookingKey123" },
          })
        );
      });
    });

    it("sends only the password to the configured admin login endpoint", async () => {
      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          access_token: "admin-token",
          email: "configured-admin@example.com",
          role: "admin",
        }),
      });
      vi.stubGlobal("fetch", fetchMock);

      await loginAdminByPassword("secret");

      expect(fetchMock).toHaveBeenCalledWith(
        "http://localhost:8000/api/v1/auth/admin-login",
        expect.objectContaining({ body: JSON.stringify({ password: "secret" }) })
      );
      expect(window.localStorage.getItem("docintel_jwt_token")).toBe("admin-token");
    });

    it("does not save a session when the admin password is rejected", async () => {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        text: async () => JSON.stringify({
          detail: { message: "Invalid administrator password", code: "INVALID_ADMIN_CREDENTIALS" },
        }),
      }));

      await expect(loginAdminByPassword("wrong-password")).rejects.toThrow("Invalid administrator password");
      expect(window.localStorage.getItem("docintel_jwt_token")).toBeNull();
    });
  });

  it("sends a DELETE request to the document API", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 204,
      text: async () => "",
    });
    vi.stubGlobal("fetch", fetchMock);

    await deleteDocument("doc-1");

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/documents/doc-1",
      expect.objectContaining({ method: "DELETE" })
    );
  });

  it("uses the current browser key when reprocessing an extraction", async () => {
    window.localStorage.setItem("docintel_gemini_api_key", "AIzaSyExampleValidLookingKey123");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 202,
      text: async () => JSON.stringify({ document_id: "doc-1", status: "queued" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await reprocessDocument("doc-1");

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/documents/doc-1/reprocess",
      expect.objectContaining({
        method: "POST",
        headers: { "X-Gemini-Api-Key": "AIzaSyExampleValidLookingKey123" },
      })
    );
  });
});
