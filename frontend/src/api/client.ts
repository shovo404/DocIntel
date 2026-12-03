import { geminiKeyHeaders } from "./geminiKey";
import type {
  ApproveResponse,
  DocumentHistoryResponse,
  DocumentListResponse,
  DocumentResultResponse,
  DocumentSummary,
  DocumentTextResponse,
  LLMConnectionResponse,
  JobStats,
  SearchResponse,
  UploadResponse,
} from "../types";

const ENV = (import.meta as unknown as { env?: Record<string, string> }).env ?? {};

const API_BASE = ENV.VITE_API_BASE_URL || "http://localhost:8000/api/v1";
const DEMO_EMAIL = ENV.VITE_DEMO_EMAIL || "admin@docintel.local";
const DEMO_PASSWORD = ENV.VITE_DEMO_PASSWORD || "admin";

const TOKEN_STORAGE_KEY = "docintel_jwt_token";
const USER_STORAGE_KEY = "docintel_user";

export interface SessionInfo {
  email: string;
  role: string;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function getStoredUser(): SessionInfo | null {
  const raw = localStorage.getItem(USER_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as SessionInfo;
  } catch {
    return null;
  }
}

export function saveAuthSession(token: string, email: string, role: string): void {
  localStorage.setItem(TOKEN_STORAGE_KEY, token);
  localStorage.setItem(USER_STORAGE_KEY, JSON.stringify({ email, role }));
}

export function clearAuthSession(): void {
  localStorage.removeItem(TOKEN_STORAGE_KEY);
  localStorage.removeItem(USER_STORAGE_KEY);
}

function authHeaders(extra?: HeadersInit): Record<string, string> {
  const headers: Record<string, string> = {};
  if (extra) {
    if (extra instanceof Headers) {
      extra.forEach((value, key) => {
        headers[key] = value;
      });
    } else if (Array.isArray(extra)) {
      for (const [key, value] of extra) headers[key] = value;
    } else {
      Object.assign(headers, extra);
    }
  }
  const token = getStoredToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

export class APIError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "APIError";
    this.status = status;
    this.code = code;
  }
}

async function parseJsonOrThrow(res: Response): Promise<unknown> {
  let text = "";
  if (typeof res.text === "function") {
    try {
      text = await res.text();
    } catch {
      text = "";
    }
  }
  let parsed: unknown;
  if (!text) {
    if (typeof res.json === "function") {
      try {
        parsed = await res.json();
      } catch {
        parsed = undefined;
      }
    }
    if (parsed === undefined) {
      if (!res.ok) throw new APIError(res.status, `Request failed (${res.status})`);
      return {};
    }
  } else {
    try {
      parsed = JSON.parse(text);
    } catch {
      if (!res.ok) throw new APIError(res.status, text.slice(0, 300));
      return text;
    }
  }
  if (!res.ok) {
    const detail = (parsed as { detail?: { message?: string; code?: string } | string })?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : detail?.message || (parsed as { message?: string })?.message || `Request failed (${res.status})`;
    const code = typeof detail === "object" && detail ? detail.code : undefined;
    throw new APIError(res.status, message, code);
  }
  return parsed;
}

async function acquireSession(): Promise<SessionInfo> {
  const storedToken = getStoredToken();
  if (storedToken) {
    try {
      const meRes = await fetch(`${API_BASE}/auth/me`, {
        headers: { Authorization: `Bearer ${storedToken}` },
      });
      if (meRes.ok) {
        const me = (await meRes.json()) as SessionInfo;
        saveAuthSession(storedToken, me.email, me.role);
        return me;
      }
    } catch {
      // fall through to a fresh demo session
    }
    clearAuthSession();
  }

  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: DEMO_EMAIL, password: DEMO_PASSWORD }),
  });
  const parsed = (await parseJsonOrThrow(res)) as {
    access_token: string;
    email: string;
    role: string;
  };
  saveAuthSession(parsed.access_token, parsed.email, parsed.role);
  return { email: parsed.email, role: parsed.role };
}

let sessionPromise: Promise<SessionInfo> | null = null;

/**
 * Zero-friction bootstrap: silently establishes a demo session so the
 * workspace opens directly without a login screen or account UI.
 */
export function ensureSession(): Promise<SessionInfo> {
  if (!sessionPromise) {
    sessionPromise = acquireSession().finally(() => {
      sessionPromise = null;
    });
  }
  return sessionPromise;
}

async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const doFetch = () =>
    fetch(`${API_BASE}${path}`, {
      ...init,
      headers: authHeaders(init.headers),
    });

  let res = await doFetch();
  if (res.status === 401) {
    clearAuthSession();
    await ensureSession();
    res = await doFetch();
  }
  return res;
}

export async function login(
  email: string,
  password: string
): Promise<{ access_token: string; email: string; role: string }> {
  const parsed = await requestLogin(email, password);
  saveAuthSession(parsed.access_token, parsed.email, parsed.role);
  return parsed;
}

export async function loginAdminByPassword(
  password: string
): Promise<{ access_token: string; email: string; role: string }> {
  const res = await fetch(`${API_BASE}/auth/admin-login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  const parsed = (await parseJsonOrThrow(res)) as {
    access_token: string;
    email: string;
    role: string;
  };
  if (parsed.role !== "admin") throw new APIError(403, "Administrator access was not granted.");
  saveAuthSession(parsed.access_token, parsed.email, parsed.role);
  return parsed;
}

async function requestLogin(
  email: string,
  password: string
): Promise<{ access_token: string; email: string; role: string }> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const parsed = (await parseJsonOrThrow(res)) as {
    access_token: string;
    email: string;
    role: string;
  };
  return parsed;
}

export async function fetchHealth(): Promise<{ status: string; mongodb: string; redis: string }> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 5000);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/health`, { signal: controller.signal });
  } finally {
    window.clearTimeout(timeout);
  }
  return (await parseJsonOrThrow(res)) as { status: string; mongodb: string; redis: string };
}

export async function checkLLMConnection(): Promise<LLMConnectionResponse> {
  const res = await apiFetch("/health/llm", {
    method: "POST",
    headers: geminiKeyHeaders(),
  });
  return (await parseJsonOrThrow(res)) as LLMConnectionResponse;
}

export async function fetchDocuments(params: {
  page?: number;
  page_size?: number;
  status?: string;
  needs_review?: boolean;
  supplier?: string;
}): Promise<DocumentListResponse> {
  const query = new URLSearchParams();
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.page_size ?? 50));
  if (params.status) query.set("status", params.status);
  if (params.needs_review !== undefined) query.set("needs_review", String(params.needs_review));
  if (params.supplier) query.set("supplier", params.supplier);
  const res = await apiFetch(`/documents?${query.toString()}`);
  return (await parseJsonOrThrow(res)) as DocumentListResponse;
}

export async function fetchDocument(documentId: string): Promise<DocumentSummary> {
  const res = await apiFetch(`/documents/${documentId}`);
  return (await parseJsonOrThrow(res)) as DocumentSummary;
}

export async function fetchDocumentText(documentId: string): Promise<DocumentTextResponse> {
  const res = await apiFetch(`/documents/${documentId}/text?page=1&page_size=200`);
  return (await parseJsonOrThrow(res)) as DocumentTextResponse;
}

export async function fetchDocumentResult(documentId: string): Promise<DocumentResultResponse> {
  const res = await apiFetch(`/documents/${documentId}/result`);
  return (await parseJsonOrThrow(res)) as DocumentResultResponse;
}

export async function fetchDocumentHistory(documentId: string): Promise<DocumentHistoryResponse> {
  const res = await apiFetch(`/documents/${documentId}/history`);
  return (await parseJsonOrThrow(res)) as DocumentHistoryResponse;
}

export async function fetchJobStats(): Promise<JobStats> {
  const res = await apiFetch(`/jobs/stats`);
  return (await parseJsonOrThrow(res)) as JobStats;
}

export async function deleteDocument(documentId: string): Promise<void> {
  const res = await apiFetch(`/documents/${documentId}`, { method: "DELETE" });
  await parseJsonOrThrow(res);
}

export async function uploadDocumentsWithProgress(
  files: File[],
  onProgress: (percent: number) => void
): Promise<UploadResponse> {
  function send(retry: boolean): Promise<UploadResponse> {
    return new Promise<UploadResponse>((resolve, reject) => {
      const form = new FormData();
      for (const file of files) form.append("files", file, file.name);

      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE}/documents/upload`);
      const token = getStoredToken();
      if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      // A user-supplied Google AI Studio key takes precedence for this extraction run.
      for (const [name, value] of Object.entries(geminiKeyHeaders())) {
        xhr.setRequestHeader(name, value);
      }
      xhr.upload.onprogress = (evt) => {
        if (!evt.lengthComputable) return;
        onProgress(Math.round((evt.loaded / evt.total) * 100));
      };
      xhr.onerror = () => reject(new APIError(0, "Network error during upload"));
      xhr.onload = () => {
        if (xhr.status === 401 && retry) {
          clearAuthSession();
          ensureSession()
            .then(() => send(false))
            .then(resolve, reject);
          return;
        }
        try {
          const parsed = JSON.parse(xhr.responseText || "{}");
          if (xhr.status < 200 || xhr.status >= 300) {
            const detail = parsed?.detail;
            const message =
              typeof detail === "string" ? detail : detail?.message || `Upload failed (${xhr.status})`;
            reject(new APIError(xhr.status, message, typeof detail === "object" ? detail?.code : undefined));
            return;
          }
          resolve(parsed as UploadResponse);
        } catch {
          reject(new APIError(xhr.status, "Invalid upload response"));
        }
      };
      xhr.send(form);
    });
  }

  return send(true);
}

export async function reprocessDocument(documentId: string): Promise<void> {
  const res = await apiFetch(`/documents/${documentId}/reprocess`, {
    method: "POST",
    headers: geminiKeyHeaders(),
  });
  await parseJsonOrThrow(res);
}

export async function patchDocumentResult(
  documentId: string,
  payload: {
    fields: Record<string, unknown>;
    line_items: Array<Record<string, unknown>>;
    reason?: string | null;
  }
): Promise<DocumentResultResponse> {
  // The backend expects the correction fields at the top level of the body.
  const body = { ...payload.fields, line_items: payload.line_items };
  const res = await apiFetch(`/documents/${documentId}/result`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return (await parseJsonOrThrow(res)) as DocumentResultResponse;
}

export async function approveDocument(documentId: string, note?: string): Promise<ApproveResponse> {
  const res = await apiFetch(`/documents/${documentId}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(note ? { note } : {}),
  });
  return (await parseJsonOrThrow(res)) as ApproveResponse;
}

export async function searchDocuments(params: {
  query: string;
  mode?: "keyword" | "semantic" | "hybrid";
  page?: number;
  page_size?: number;
  supplier?: string;
  currency?: string;
  status?: string;
  date_from?: string;
  date_to?: string;
  amount_min?: string;
  amount_max?: string;
}): Promise<SearchResponse> {
  const query = new URLSearchParams();
  query.set("q", params.query);
  query.set("mode", params.mode ?? "hybrid");
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.page_size ?? 20));
  if (params.supplier) query.set("supplier", params.supplier);
  if (params.currency) query.set("currency", params.currency);
  if (params.status) query.set("status", params.status);
  if (params.date_from) query.set("date_from", params.date_from);
  if (params.date_to) query.set("date_to", params.date_to);
  if (params.amount_min) query.set("amount_min", params.amount_min);
  if (params.amount_max) query.set("amount_max", params.amount_max);

  const res = await apiFetch(`/search?${query.toString()}`);
  return (await parseJsonOrThrow(res)) as SearchResponse;
}

export async function fetchAuthorizedFileUrl(documentId: string): Promise<string> {
  const res = await apiFetch(`/documents/${documentId}/file`);
  if (!res.ok) {
    await parseJsonOrThrow(res);
    throw new APIError(res.status, "Unable to load document file");
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export async function fetchDocumentPdfReport(documentId: string): Promise<Blob> {
  const res = await apiFetch(`/documents/${encodeURIComponent(documentId)}/report.pdf`);
  if (!res.ok) {
    await parseJsonOrThrow(res);
    throw new APIError(res.status, "Unable to generate the PDF report");
  }
  return res.blob();
}
