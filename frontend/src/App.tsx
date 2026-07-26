/** Application shell (IMPLEMENTATION_PLAN.md Task 8.2, trimmed to three
 * routes per this build's reduced Phase 8 scope: Ask, Search, Crawls). */
import { useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";

import { getApiKey, setApiKey } from "./api/client";
import { Input } from "./components/ui/primitives";
import { AskPage } from "./pages/AskPage";
import { CrawlsPage } from "./pages/CrawlsPage";
import { SearchPage } from "./pages/SearchPage";

const NAV_ITEMS = [
  { to: "/", label: "Ask" },
  { to: "/search", label: "Search" },
  { to: "/crawls", label: "Crawls" },
];

function ApiKeyField() {
  const [key, setKey] = useState(getApiKey());
  return (
    <Input
      value={key}
      onChange={(e) => {
        setKey(e.target.value);
        setApiKey(e.target.value);
      }}
      placeholder="X-API-Key"
      className="w-40"
    />
  );
}

export function App() {
  return (
    <div className="min-h-screen bg-slate-50">
      <nav className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
          <div className="flex gap-4">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  `text-sm font-medium ${isActive ? "text-slate-900" : "text-slate-500 hover:text-slate-700"}`
                }
              >
                {item.label}
              </NavLink>
            ))}
          </div>
          <ApiKeyField />
        </div>
      </nav>
      <main className="mx-auto max-w-4xl px-4 py-8">
        <Routes>
          <Route path="/" element={<AskPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/crawls" element={<CrawlsPage />} />
        </Routes>
      </main>
    </div>
  );
}
