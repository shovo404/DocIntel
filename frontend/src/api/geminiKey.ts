/**
 * Google AI Studio API key handling.
 *
 * The key never leaves this browser except as a request header on the calls that
 * start an extraction run. It is stored in localStorage so a reload keeps it, and
 * an empty value means "use the workspace's default runtime key".
 */

export const GEMINI_KEY_STORAGE_KEY = "docintel_gemini_api_key";
export const GEMINI_KEY_HEADER = "X-Gemini-Api-Key";

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    // Storage can be unavailable (private mode, blocked cookies).
    return null;
  }
}

/** Returns the stored key, or null when the workspace default should be used. */
export function readGeminiApiKey(): string | null {
  const store = storage();
  if (!store) return null;
  try {
    const value = store.getItem(GEMINI_KEY_STORAGE_KEY);
    const trimmed = (value ?? "").trim();
    return trimmed ? trimmed : null;
  } catch {
    return null;
  }
}

/** Stores `key` (trimmed). Blank input clears the stored key. Returns the stored value. */
export function saveGeminiApiKey(key: string): string | null {
  const store = storage();
  const trimmed = key.trim();
  if (!trimmed) {
    if (!store) return null;
    try {
      store.removeItem(GEMINI_KEY_STORAGE_KEY);
    } catch {
      throw new Error("Could not clear the API key from this browser's local storage.");
    }
    return null;
  }
  if (!store) {
    throw new Error("Browser local storage is unavailable, so the API key could not be saved.");
  }
  try {
    store.setItem(GEMINI_KEY_STORAGE_KEY, trimmed);
  } catch {
    throw new Error("Could not save the API key to this browser's local storage.");
  }
  return trimmed;
}

export function clearGeminiApiKey(): void {
  const store = storage();
  if (!store) {
    throw new Error("Browser local storage is unavailable, so the API key could not be cleared.");
  }
  try {
    store.removeItem(GEMINI_KEY_STORAGE_KEY);
  } catch {
    throw new Error("Could not clear the API key from this browser's local storage.");
  }
}

/** Request headers for calls that schedule an extraction run. Empty when no key is set. */
export function geminiKeyHeaders(): Record<string, string> {
  const key = readGeminiApiKey();
  return key ? { [GEMINI_KEY_HEADER]: key } : {};
}

/** Returns a human-readable problem with a pasted key, or null when it is usable. */
export function validateGeminiKey(raw: string): string | null {
  const key = raw.trim();
  if (!key) return null; // blank is valid: fall back to the runtime key
  if (/\s/.test(key)) return "The key contains spaces — paste it as a single value.";
  if (key.length < 20) return "That key looks incomplete. Copy the whole key from Google AI Studio.";
  if (!/^[A-Za-z0-9._-]+$/.test(key)) return "The key contains unexpected characters. Copy it again from Google AI Studio.";
  if (!(key.startsWith("AIza") || key.startsWith("AQ."))) {
    return "Google AI Studio keys start with \"AIza\" or \"AQ.\" — check that you pasted the API key, not a project ID.";
  }
  return null;
}

/** True when an extraction error points at the API key rather than the document. */
export function looksLikeApiKeyError(message: string | null | undefined): boolean {
  if (!message) return false;
  const text = message.toLowerCase();
  return (
    text.includes("api key") ||
    text.includes("api_key") ||
    text.includes("invalid key") ||
    text.includes("unauthenticated") ||
    text.includes("permission denied") ||
    text.includes("incorrect api key")
  );
}

/** Masked form for display, e.g. `AIzaSy…7f3d`. */
export function maskGeminiApiKey(key: string): string {
  if (key.length <= 10) return `${key.slice(0, 2)}…${key.slice(-2)}`;
  return `${key.slice(0, 6)}…${key.slice(-4)}`;
}
