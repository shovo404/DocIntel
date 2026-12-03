import { FormEvent, useCallback, useEffect, useState } from "react";
import { checkLLMConnection, loginAdminByPassword } from "../api/client";
import { ApiKeyPopover } from "../components/ApiKeyPopover";
import type { LLMConnectionResponse } from "../types";

function connectionLabel(connection: LLMConnectionResponse): string {
  switch (connection.status) {
    case "connected":
      return "Connected";
    case "model_unavailable":
      return connection.credential_valid === true
        ? "Key valid · model unavailable"
        : "Model unavailable";
    case "invalid_key":
      return "Key rejected";
    case "permission_denied":
      return "Permission denied";
    case "rate_limited":
      return "Rate limited";
    case "unreachable":
      return "Provider unreachable";
    case "not_configured":
      return "Not configured";
    case "error":
      return "Check failed";
  }
}

export function AdminPage() {
  const [password, setPassword] = useState("");
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connection, setConnection] = useState<LLMConnectionResponse | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(false);
  const [connectionCheckedAt, setConnectionCheckedAt] = useState<Date | null>(null);

  const testConnection = useCallback(async () => {
    setConnectionLoading(true);
    setConnectionError(null);
    setConnection(null);
    setConnectionCheckedAt(null);
    try {
      setConnection(await checkLLMConnection());
    } catch (err) {
      setConnection(null);
      setConnectionError(err instanceof Error ? err.message : "The connection check failed.");
    } finally {
      setConnectionCheckedAt(new Date());
      setConnectionLoading(false);
    }
  }, []);

  useEffect(() => {
    if (authenticated) void testConnection();
  }, [authenticated, testConnection]);

  async function handleLogin(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      await loginAdminByPassword(password);
      setAuthenticated(true);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Administrator sign-in failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className={`admin-page ${authenticated ? "" : "admin-page-login"}`}>
      <div className="page-header">
        <div>
          <h1>Admin panel</h1>
          <p>API key configuration only. Sign in with the configured administrator account.</p>
        </div>
      </div>
      {authenticated ? (
        <section className="card admin-settings" aria-label="API key settings">
          <div className="card-header">
            <h2>Google AI Studio API key</h2>
          </div>
          <div className="card-pad admin-key-settings">
            <div className="admin-key-controls">
              <p className="muted">
                The custom key stays in this browser. Saving or clearing it immediately checks the
                real provider connection; blank uses the runtime/environment provider.
              </p>
              <ApiKeyPopover onKeyChanged={() => void testConnection()} />
            </div>
            <section
              className={`provider-connection ${connection?.status ?? (connectionLoading ? "checking" : "error")}`}
              aria-live="polite"
              aria-label="LLM provider connection"
            >
              <div className="provider-connection-top">
                <span className="provider-connection-dot" aria-hidden="true" />
                <strong>
                  {connectionLoading
                    ? "Checking provider connection…"
                    : connection
                      ? connectionLabel(connection)
                      : "Connection not confirmed"}
                </strong>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => void testConnection()}
                  disabled={connectionLoading}
                >
                  {connectionLoading ? "Checking…" : "Test connection"}
                </button>
              </div>
              {connectionError ? (
                <p className="provider-connection-message" role="alert">{connectionError}</p>
              ) : connection ? (
                <>
                  <p className="provider-connection-message">{connection.message}</p>
                  <p className="provider-connection-meta mono">
                    {connection.provider} · {connection.model} ·{" "}
                    {connection.source === "browser_key" ? "browser key" : "runtime key"}
                    {connection.latency_ms !== null ? ` · ${connection.latency_ms} ms` : ""}
                    {connectionCheckedAt ? ` · checked ${connectionCheckedAt.toLocaleTimeString()}` : ""}
                  </p>
                </>
              ) : (
                <p className="provider-connection-message">
                  {connectionLoading
                    ? "Contacting the configured provider now."
                    : "No successful live connection check has been recorded."}
                </p>
              )}
            </section>
          </div>
        </section>
      ) : (
        <section className="card admin-login">
          <div className="card-header">
            <h2>Administrator sign-in</h2>
          </div>
          <form className="card-pad" onSubmit={(event) => void handleLogin(event)}>
            <div className="field">
              <label htmlFor="admin-password">Admin password</label>
              <input
                id="admin-password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>
            {error && <div className="inline-error" role="alert">{error}</div>}
            <button type="submit" className="btn btn-primary" disabled={loading}>
              {loading ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </section>
      )}
    </div>
  );
}
