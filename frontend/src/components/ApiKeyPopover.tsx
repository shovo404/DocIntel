import { useEffect, useId, useRef, useState } from "react";
import {
  clearGeminiApiKey,
  GEMINI_KEY_STORAGE_KEY,
  maskGeminiApiKey,
  readGeminiApiKey,
  saveGeminiApiKey,
  validateGeminiKey,
} from "../api/geminiKey";

interface Props {
  onKeyChanged?: () => void;
}

const GEMINI_KEY_CHANGE_EVENT = "docintel:gemini-key-changed";

function KeyIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="8" cy="12" r="3.4" />
      <path d="M11.4 12H20" />
      <path d="M17 12v3M14.2 12v2.2" />
    </svg>
  );
}

/**
 * User control for a Google AI Studio key.
 * The key is only ever persisted in localStorage and is sent as a request header
 * on the calls that schedule extraction, never rendered unmasked unless revealed.
 */
export function ApiKeyPopover({ onKeyChanged }: Props) {
  const [open, setOpen] = useState(false);
  const [savedKey, setSavedKey] = useState<string | null>(() => readGeminiApiKey());
  const [draft, setDraft] = useState("");
  const [revealed, setRevealed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const instanceId = useId().replace(/:/g, "");
  const inputId = `gemini-key-input-${instanceId}`;
  const helpId = `gemini-key-help-${instanceId}`;

  const isSet = Boolean(savedKey);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  useEffect(() => {
    function syncSavedKey() {
      const next = readGeminiApiKey();
      setSavedKey(next);
      setDraft(next ?? "");
      setRevealed(false);
      setError(null);
    }

    function onLocalKeyChange(event: Event) {
      syncSavedKey();
      if ((event as CustomEvent<{ source?: string }>).detail?.source !== instanceId) {
        onKeyChanged?.();
      }
    }

    function onStorage(event: StorageEvent) {
      if (event.key === null || event.key === GEMINI_KEY_STORAGE_KEY) {
        syncSavedKey();
        onKeyChanged?.();
      }
    }

    window.addEventListener(GEMINI_KEY_CHANGE_EVENT, onLocalKeyChange);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(GEMINI_KEY_CHANGE_EVENT, onLocalKeyChange);
      window.removeEventListener("storage", onStorage);
    };
  }, [instanceId, onKeyChanged]);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    inputRef.current?.select();
  }, [open]);

  function toggle() {
    if (!open) {
      setDraft(savedKey ?? "");
      setRevealed(false);
      setError(null);
    }
    setOpen((value) => !value);
  }

  function handleDone() {
    const problem = validateGeminiKey(draft);
    if (problem) {
      setError(problem);
      inputRef.current?.focus();
      return;
    }
    try {
      const next = saveGeminiApiKey(draft);
      window.dispatchEvent(
        new CustomEvent(GEMINI_KEY_CHANGE_EVENT, { detail: { source: instanceId } }),
      );
      setSavedKey(next);
      setDraft(next ?? "");
      setRevealed(false);
      setError(null);
      setOpen(false);
      onKeyChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the API key.");
      inputRef.current?.focus();
    }
  }

  function handleClear() {
    try {
      clearGeminiApiKey();
      window.dispatchEvent(
        new CustomEvent(GEMINI_KEY_CHANGE_EVENT, { detail: { source: instanceId } }),
      );
      setSavedKey(null);
      setDraft("");
      setRevealed(false);
      setError(null);
      inputRef.current?.focus();
      onKeyChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not clear the API key.");
    }
  }

  return (
    <div className="key-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`key-pill ${isSet ? "is-set" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={isSet ? "Google AI Studio API key set" : "Add a Google AI Studio API key"}
        onClick={toggle}
        title={
          isSet
            ? `Google AI Studio key ${savedKey ? maskGeminiApiKey(savedKey) : ""} saved locally; not yet verified`
            : "Add a Google AI Studio API key for extraction"
        }
      >
        <span className="key-icon" aria-hidden="true">
          <KeyIcon />
        </span>
        <span className="key-pill-label">{isSet ? "AI Studio Key Set" : "API Key"}</span>
        <svg
          className={`key-caret ${open ? "is-open" : ""}`}
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      {open && (
        <div className="key-popover" role="dialog" aria-label="Google AI Studio API key">
          <div className="key-popover-head">
            <span className="eyebrow">Google AI Studio</span>
            <span className={`key-state-chip ${isSet ? "is-set" : ""}`}>
              {isSet ? "Saved · unverified" : "Runtime fallback"}
            </span>
          </div>

          <div className="key-field">
            <label className="key-field-label" htmlFor={inputId}>
              API key
            </label>
            <div className="key-input-row">
              <input
                id={inputId}
                ref={inputRef}
                type={revealed ? "text" : "password"}
                className="key-input mono"
                value={draft}
                onChange={(event) => {
                  setDraft(event.target.value);
                  if (error) setError(null);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    handleDone();
                  }
                }}
                placeholder="AIzaSy..."
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="off"
                spellCheck={false}
                aria-invalid={Boolean(error)}
                aria-describedby={helpId}
              />
              <button
                type="button"
                className="key-reveal"
                onClick={() => setRevealed((value) => !value)}
                aria-label={revealed ? "Hide API key" : "Show API key"}
                aria-pressed={revealed}
              >
                {revealed ? "Hide" : "Show"}
              </button>
            </div>
          </div>

          {error ? (
            <p className="key-error" id={helpId} role="alert">
              {error}
            </p>
          ) : (
            <p className="key-help" id={helpId}>
              {isSet && savedKey
                ? `Key ${maskGeminiApiKey(savedKey)} is saved locally and sent with extraction requests. Google validates it when tested or used; saving it does not confirm validity.`
                : "Using the configured runtime/environment key. No custom browser key is sent."}{" "}
              The custom key is stored only in this browser&rsquo;s localStorage. Leave the field
              blank to use the configured runtime/environment key.
            </p>
          )}

          <div className="key-actions">
            {isSet && (
              <button type="button" className="btn btn-ghost btn-sm" onClick={handleClear}>
                Clear key
              </button>
            )}
            <button type="button" className="btn btn-primary btn-sm" onClick={handleDone}>
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
