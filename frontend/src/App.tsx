/** Application shell (Priority 10) — top navigation, a live backend health
 * indicator, and the API-key control. */
import { useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";

import { getApiKey, setApiKey } from "./api/client";
import { useStats } from "./api/hooks";
import { Badge, Input } from "./components/ui/primitives";
import { ToastProvider } from "./components/ui/Toast";
import { AskPage } from "./pages/AskPage";
import { CrawlDetailPage } from "./pages/CrawlDetailPage";
import { CrawlsPage } from "./pages/CrawlsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { SearchPage } from "./pages/SearchPage";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: "▦" },
  { to: "/crawls", label: "Crawls", icon: "🕸" },
  { to: "/search", label: "Search", icon: "🔍" },
  { to: "/ask", label: "Ask", icon: "💬" },
];

function ApiKeyField() {
  const [key, setKey] = useState(getApiKey());
  return (
    <Input
      value={key}
      onChange={(event) => {
        setKey(event.target.value);
        setApiKey(event.target.value);
      }}
      placeholder="X-API-Key"
      type="password"
      aria-label="API key"
      className="w-44"
    />
  );
}

/** Live reachability indicator driven by the polled /stats query. */
function BackendStatus() {
  const stats = useStats();
  if (stats.isLoading) return <Badge tone="neutral">Connecting…</Badge>;
  if (stats.isError)
    return (
      <Badge tone="danger" dot>
        Backend unreachable
      </Badge>
    );
  const workers = Object.values(stats.data?.workers_by_role ?? {}).reduce((a, b) => a + b, 0);
  return (
    <Badge tone="success" dot>
      {workers} worker{workers === 1 ? "" : "s"} online
    </Badge>
  );
}

export function App() {
  return (
    <ToastProvider>
      <div className="min-h-screen bg-slate-50">
        <header className="sticky top-0 z-40 border-b border-slate-200 bg-white/90 backdrop-blur">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="flex items-center gap-6">
              <span className="text-sm font-semibold tracking-tight text-slate-900">ragcrawl</span>
              <nav className="flex gap-1">
                {NAV_ITEMS.map((item) => (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.to === "/"}
                    className={({ isActive }) =>
                      `flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
                        isActive
                          ? "bg-slate-900 text-white"
                          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                      }`
                    }
                  >
                    <span aria-hidden className="text-xs">
                      {item.icon}
                    </span>
                    {item.label}
                  </NavLink>
                ))}
              </nav>
            </div>
            <div className="flex items-center gap-3">
              <BackendStatus />
              <ApiKeyField />
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl px-4 py-8">
          <Routes>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/crawls" element={<CrawlsPage />} />
            <Route path="/crawls/:jobId" element={<CrawlDetailPage />} />
            <Route path="/search" element={<SearchPage />} />
            <Route path="/ask" element={<AskPage />} />
          </Routes>
        </main>
      </div>
    </ToastProvider>
  );
}
