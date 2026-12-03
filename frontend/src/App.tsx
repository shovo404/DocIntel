import { useCallback, useEffect, useRef, useState } from "react";
import { ensureSession, fetchHealth } from "./api/client";
import { ApiKeyPopover } from "./components/ApiKeyPopover";
import { AdminPage } from "./pages/AdminPage";
import { ComparePage } from "./pages/ComparePage";
import { DashboardPage } from "./pages/DashboardPage";
import { DocumentPage } from "./pages/DocumentPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { InvoiceGeneratorPage } from "./pages/InvoiceGeneratorPage";
import { SearchPage } from "./pages/SearchPage";
import { UploadPage } from "./pages/UploadPage";
import type { UploadFileOutcome } from "./types";

interface HealthState {
  status: "checking" | "ok" | "degraded" | "down";
  api: "checking" | "ok" | "down";
  mongodb: ServiceState;
  redis: ServiceState;
  latencyMs: number | null;
}

type ServiceState = "ok" | "degraded" | "down" | "unknown" | "checking";
type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "docintel_theme";

type Route =
  | { type: "dashboard" }
  | { type: "upload" }
  | { type: "documents" }
  | { type: "review" }
  | { type: "search" }
  | { type: "compare" }
  | { type: "invoice-generator" }
  | { type: "admin" }
  | { type: "document"; documentId: string };

function routeFromPath(pathname: string): Route {
  const documentMatch = pathname.match(/^\/documents\/([^/]+)$/);
  if (documentMatch) {
    try {
      return { type: "document", documentId: decodeURIComponent(documentMatch[1]) };
    } catch {
      return { type: "documents" };
    }
  }
  switch (pathname) {
    case "/dashboard":
      return { type: "dashboard" };
    case "/documents":
      return { type: "documents" };
    case "/review":
      return { type: "review" };
    case "/search":
      return { type: "search" };
    case "/compare":
      return { type: "compare" };
    case "/invoice-generator":
      return { type: "invoice-generator" };
    case "/admin":
      return { type: "admin" };
    default:
      return { type: "upload" };
  }
}

type WorkspaceRoute = Exclude<Route["type"], "admin" | "document">;

const NAV_ITEMS: Array<{ label: string; path: string; route: WorkspaceRoute }> = [
  { label: "Dashboard", path: "/dashboard", route: "dashboard" },
  { label: "Upload", path: "/upload", route: "upload" },
  { label: "Documents", path: "/documents", route: "documents" },
  { label: "Review queue", path: "/review", route: "review" },
  { label: "Search", path: "/search", route: "search" },
  { label: "Cross-check", path: "/compare", route: "compare" },
  { label: "Invoice Generator", path: "/invoice-generator", route: "invoice-generator" },
];

function readInitialTheme(): Theme {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === "light" || stored === "dark") return stored;
  } catch {
    // storage may be unavailable (private mode); fall through to the system preference
  }
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return "light";
}

function SunIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.6v2.2M12 19.2v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M2.6 12h2.2M19.2 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20 14.6A8.2 8.2 0 0 1 9.4 4a8.4 8.4 0 1 0 10.6 10.6Z" />
    </svg>
  );
}

function serviceState(value?: string): ServiceState {
  if (!value) return "unknown";
  const normalized = value.toLowerCase().trim();
  if (["ok", "up", "healthy", "connected", "ready"].includes(normalized)) return "ok";
  if (["down", "error", "unreachable", "unavailable"].includes(normalized)) return "down";
  if (normalized === "degraded") return "degraded";
  return "unknown";
}

function serviceLabel(state: ServiceState): string {
  if (state === "ok") return "Operational";
  if (state === "degraded") return "Degraded";
  if (state === "down") return "Unavailable";
  if (state === "checking") return "Checking";
  return "Unknown";
}

function formatClock(date: Date | null): string {
  if (!date) return "—";
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function NavigationIcon({ route }: { route: Exclude<Route["type"], "document" | "admin"> }) {
  const common = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.7,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true as const,
  };

  switch (route) {
    case "dashboard":
      return <svg {...common}><rect x="3.5" y="3.5" width="7" height="7" rx="1.5" /><rect x="13.5" y="3.5" width="7" height="4" rx="1.5" /><rect x="13.5" y="10.5" width="7" height="10" rx="1.5" /><rect x="3.5" y="13.5" width="7" height="7" rx="1.5" /></svg>;
    case "upload":
      return <svg {...common}><path d="M12 16V4" /><path d="m7.5 8.5 4.5-4.5 4.5 4.5" /><path d="M4.5 15v4a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-4" /></svg>;
    case "documents":
      return <svg {...common}><rect x="5" y="4" width="13" height="16" rx="2" /><path d="M8 8h7M8 12h7M8 16h4" /><path d="M18 7h1a1 1 0 0 1 1 1v12" /></svg>;
    case "review":
      return <svg {...common}><path d="m5 12.5 4.2 4.2L19 7" /><path d="M20 12v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h8" /></svg>;
    case "search":
      return <svg {...common}><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 4 4" /></svg>;
    case "compare":
      return <svg {...common}><path d="M4 6h7M4 12h5M4 18h7M14 6l2 2 4-4M14 14l2 2 4-4" /></svg>;
    case "invoice-generator":
      return <svg {...common}><path d="M6 3.5h12v17l-3-1.8-3 1.8-3-1.8-3 1.8z" /><path d="M9 8h6M9 12h6M9 16h3" /></svg>;
  }
}

function AdminIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="5" y="10" width="14" height="10" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v2" />
    </svg>
  );
}

export default function App() {
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [bootToken, setBootToken] = useState(0);
  const [health, setHealth] = useState<HealthState>({
    status: "checking",
    api: "checking",
    mongodb: "checking",
    redis: "checking",
    latencyMs: null,
  });
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [healthOpen, setHealthOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(readInitialTheme);
  const [route, setRoute] = useState<Route>(() => routeFromPath(window.location.pathname));
  const [documentsNotice, setDocumentsNotice] = useState<string | null>(null);
  const healthRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (window.location.pathname === "/") {
      window.history.replaceState(null, "", "/upload");
    }
    function onPopState() {
      setRoute(routeFromPath(window.location.pathname));
    }
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigate = useCallback((path: string) => {
    if (window.location.pathname !== path) window.history.pushState(null, "", path);
    setRoute(routeFromPath(path));
    window.scrollTo({ top: 0, behavior: "auto" });
  }, []);

  const refreshHealth = useCallback(async () => {
    const startedAt = performance.now();
    try {
      const res = await fetchHealth();
      const mongodb = serviceState(res.mongodb);
      const redis = serviceState(res.redis);
      setHealth({
        status: res.status === "ok" && mongodb === "ok" && redis === "ok" ? "ok" : "degraded",
        api: "ok",
        mongodb,
        redis,
        latencyMs: Math.round(performance.now() - startedAt),
      });
    } catch {
      setHealth({
        status: "down",
        api: "down",
        mongodb: "unknown",
        redis: "unknown",
        latencyMs: null,
      });
    } finally {
      setCheckedAt(new Date());
    }
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // non-fatal: the theme simply will not persist
    }
  }, [theme]);

  useEffect(() => {
    let cancelled = false;
    setBooting(true);
    setBootError(null);
    ensureSession()
      .catch((err) => {
        if (!cancelled) {
          setBootError(err instanceof Error ? err.message : "Unable to reach the document service.");
        }
      })
      .finally(() => {
        if (!cancelled) setBooting(false);
      });
    return () => {
      cancelled = true;
    };
  }, [bootToken]);

  useEffect(() => {
    void refreshHealth();
    const id = window.setInterval(() => void refreshHealth(), 15000);
    return () => window.clearInterval(id);
  }, [refreshHealth]);

  useEffect(() => {
    if (!healthOpen) return;
    function onPointerDown(event: MouseEvent) {
      if (healthRef.current && !healthRef.current.contains(event.target as Node)) {
        setHealthOpen(false);
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setHealthOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [healthOpen]);

  const healthLabel =
    health.api === "checking"
      ? "Checking API…"
      : health.api === "down"
        ? "API unreachable"
        : health.status === "degraded"
          ? "API connected · service issue"
          : "API connected";

  const apiState: ServiceState = health.api;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand">
            <span className="brand-badge" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none">
                <path d="M12 2.5 20.5 7.1v9.8L12 21.5 3.5 16.9V7.1L12 2.5Z" fill="currentColor" />
                <path d="M12 8.1 16.2 10.4v4.6L12 17.3 7.8 15v-4.6L12 8.1Z" style={{ fill: "var(--solid)" }} />
              </svg>
            </span>
            <span className="brand-mark">DocIntel</span>
            <span className="brand-sub">Document workspace</span>
          </div>
        </div>
        <div className="topbar-right">
          <div className="health-wrap" ref={healthRef}>
            <button
              type="button"
              className={`health-pill ${health.status}`}
              aria-haspopup="dialog"
              aria-expanded={healthOpen}
              onClick={() => {
                setHealthOpen((open) => !open);
                void refreshHealth();
              }}
              title={healthLabel}
            >
              <span className={`health-dot ${health.status}`} aria-hidden="true" />
              <span className="health-label">{healthLabel}</span>
              {health.latencyMs !== null && health.api === "ok" && (
                <span className="health-meta">{health.latencyMs} ms</span>
              )}
              <svg
                className={`health-caret ${healthOpen ? "is-open" : ""}`}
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

            {healthOpen && (
              <div className="health-popover" role="dialog" aria-label="System health">
                <div className="health-popover-head">
                  <span className="eyebrow">System health</span>
                  <span className={`health-state-chip ${health.status}`}>{healthLabel}</span>
                </div>
                <ul className="health-services">
                  <li className="health-service">
                    <span className={`health-dot ${apiState}`} aria-hidden="true" />
                    <span className="health-service-name">API gateway</span>
                    <span className="health-service-value mono">
                      {health.api === "ok" ? `${health.latencyMs} ms` : health.api === "down" ? "unreachable" : "checking"}
                    </span>
                    <span className={`health-service-state ${apiState}`}>{serviceLabel(apiState)}</span>
                  </li>
                  <li className="health-service">
                    <span className={`health-dot ${health.mongodb}`} aria-hidden="true" />
                    <span className="health-service-name">MongoDB</span>
                    <span className="health-service-value mono">{serviceLabel(health.mongodb)}</span>
                    <span className={`health-service-state ${health.mongodb}`}>{serviceLabel(health.mongodb)}</span>
                  </li>
                  <li className="health-service">
                    <span className={`health-dot ${health.redis}`} aria-hidden="true" />
                    <span className="health-service-name">Redis</span>
                    <span className="health-service-value mono">{serviceLabel(health.redis)}</span>
                    <span className={`health-service-state ${health.redis}`}>{serviceLabel(health.redis)}</span>
                  </li>
                </ul>
                <div className="health-popover-foot mono">
                  Last check {formatClock(checkedAt)} · auto-check every 15s
                </div>
              </div>
            )}
          </div>

          <ApiKeyPopover />

          <div className="theme-switch" role="group" aria-label="Color theme">
            <button
              type="button"
              className={`theme-option ${theme === "light" ? "is-active" : ""}`}
              aria-pressed={theme === "light"}
              onClick={() => setTheme("light")}
              title="Light theme"
            >
              <SunIcon />
              <span className="sr-only">Light theme</span>
            </button>
            <button
              type="button"
              className={`theme-option ${theme === "dark" ? "is-active" : ""}`}
              aria-pressed={theme === "dark"}
              onClick={() => setTheme("dark")}
              title="Dark theme"
            >
              <MoonIcon />
              <span className="sr-only">Dark theme</span>
            </button>
          </div>
          <button
            type="button"
            className={`admin-access-btn ${route.type === "admin" ? "is-active" : ""}`}
            aria-label="Admin sign in"
            title="Admin sign in"
            aria-current={route.type === "admin" ? "page" : undefined}
            onClick={() => navigate("/admin")}
          >
            <AdminIcon />
          </button>
        </div>
      </header>

      <div className={`app-layout ${booting || bootError ? "is-state" : ""}`}>
        {booting || bootError ? (
          <main className="app-main app-main-state">
            {booting ? (
              <div className="boot-state" role="status" aria-live="polite">
                <span className="eyebrow">Opening workspace</span>
                <h1>Preparing your documents</h1>
                <p className="muted">Connecting to intake, extraction, and validation services…</p>
                <div className="boot-bar">
                  <span />
                </div>
              </div>
            ) : (
              <div className="boot-state boot-error" role="alert">
                <span className="eyebrow">Workspace unavailable</span>
                <h1>Could not reach the document service</h1>
                <p className="muted">{bootError}</p>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setBootToken((token) => token + 1)}
                >
                  Try again
                </button>
              </div>
            )}
          </main>
        ) : (
          <>
            <aside className="workspace-sidebar">
              <span className="sidebar-label">Workspace</span>
              <nav className="app-nav" aria-label="Workspace pages">
                {NAV_ITEMS.map((item) => {
                  const active =
                    route.type === item.route ||
                    (route.type === "document" && item.route === "documents");
                  return (
                    <button
                      key={item.path}
                      type="button"
                      className={`app-nav-link ${active ? "is-active" : ""}`}
                      aria-current={active ? "page" : undefined}
                      onClick={() => navigate(item.path)}
                    >
                      <NavigationIcon route={item.route} />
                      <span>{item.label}</span>
                    </button>
                  );
                })}
              </nav>
            </aside>
            <main className="app-main">
              <div className="app-page">
                {route.type === "upload" && (
                  <UploadPage
                    onOpenDocument={(id) => navigate(`/documents/${encodeURIComponent(id)}`)}
                    onUploaded={(items: UploadFileOutcome[]) => {
                      const available = items.filter((item) => item.document_id);
                      const failed = items.length - available.length;
                      if (available.length === 0 || failed > 0) return;
                      const newlyUploaded = available.filter((item) => !item.duplicate).length;
                      const duplicates = available.length - newlyUploaded;
                      const details = [
                        newlyUploaded ? `${newlyUploaded} uploaded` : "",
                        duplicates ? `${duplicates} existing duplicate${duplicates === 1 ? "" : "s"} linked` : "",
                      ].filter(Boolean);
                      setDocumentsNotice(
                        `${available.length} document${available.length === 1 ? "" : "s"} ready in the workspace (${details.join("; ")}).`
                      );
                      navigate("/documents");
                    }}
                  />
                )}
                {route.type === "review" && (
                  <DocumentsPage
                    key="review-queue"
                    heading="Review queue"
                    description="Documents flagged for review, ordered by recent activity."
                    initialStatus="needs_review"
                    hideStatusFilter
                    hideStateTabs
                    onOpenDocument={(id) => navigate(`/documents/${encodeURIComponent(id)}`)}
                  />
                )}
                {route.type === "dashboard" && (
                  <DashboardPage
                    onOpenDocument={(id) => navigate(`/documents/${encodeURIComponent(id)}`)}
                    onOpenDocuments={() => navigate("/documents")}
                    onOpenReviewQueue={() => navigate("/review")}
                  />
                )}
                {route.type === "documents" && (
                  <DocumentsPage
                    notice={documentsNotice}
                    onOpenDocument={(id) => navigate(`/documents/${encodeURIComponent(id)}`)}
                  />
                )}
                {route.type === "document" && (
                  <DocumentPage
                    documentId={route.documentId}
                    onBack={() => navigate("/documents")}
                    onDeleted={() => navigate("/documents")}
                  />
                )}
                {route.type === "search" && (
                  <SearchPage onOpenDocument={(id) => navigate(`/documents/${encodeURIComponent(id)}`)} />
                )}
                {route.type === "compare" && <ComparePage />}
                {route.type === "invoice-generator" && <InvoiceGeneratorPage />}
                {route.type === "admin" && <AdminPage />}
              </div>
            </main>
          </>
        )}
      </div>
    </div>
  );
}
